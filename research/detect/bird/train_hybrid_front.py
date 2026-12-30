# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train the optional frontal-eye verifier on train/mine candidates only."""

import argparse
import copy
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

from body_data import crop, OUT
import export_bird as ex
from hybrid_pose import cache_data, poses
from hybrid_replay import Replay, controls
import net_bird as nb
from train_p2_local import LO, HI


def prepare(folder, host, workers):
    cache, pose, model = cache_data(), poses(), Replay(host)
    for split in ('dev', 'train', 'mine'):
        sources = cache.groups[split, 'fine'] + cache.groups[split, 'neg']
        training = split in ('train', 'mine')

        def process(item):
            index, row = item
            rng = np.random.default_rng([58121, index, len(sources)])
            tag = pose.get(row['id'])
            im, gt = cache.frame(row)
            is_front = tag == 'front' and gt[0, 14] and min(gt[0, 10], gt[0, 13]) > 0
            if row['src'] == 'fine' and not is_front and tag != 'profile':
                return []
            v = model.run(im[None], controls(1, 1))[0]
            patches = []
            if is_front:
                eyes = gt[0, 8:14].reshape(2, 3)[:, :2].astype(float)
                eyes = eyes[eyes[:, 0].argsort()]
                width = float(gt[0, 6])
                if eyes[1, 0] - eyes[0, 0] < 0.12 * width:
                    return []

            def add(x, y, span, actual):
                if span < 16 * 16:
                    return
                target = np.zeros(4, dtype='f4')
                if is_front:
                    uv = (eyes * 16 - [x, y]) / span
                    if abs(uv).max() > 0.44 or (uv[1, 0] - uv[0, 0]) < 0.075:
                        return
                    target[:] = uv.ravel()
                kind = 1 if is_front else 0 if row['src'] == 'neg' else -1
                patches.append((crop(im, x, y, span, 48), [kind, *target, actual, index]))

            for k in range(min(int(v[79]), 2)):
                c = v[80 + k * 12 : 92 + k * 12].view('<i4').astype(int)
                if c[6] >= 20 * 16 and c[2] * c[3] > 320**2:
                    add(c[4], c[5], c[6] * 6554 >> 12, 1)
            if training and is_front:
                for _ in range(32):
                    span = round(width * 16 * rng.uniform(1.25, 2.65))
                    center = np.rint(eyes.mean(0) * 16 + span * rng.normal(0, 0.14, 2)).astype(int)
                    add(*center, span, 0)
            if training and tag == 'profile' and gt[0, 7] and gt[0, 6] > 12:
                span = round(float(gt[0, 6]) * 16 * rng.uniform(1.2, 2.4))
                center = np.rint(gt[0, 4:6] * 16 + span * rng.normal(0, 0.1, 2)).astype(int)
                add(*center, span, 0)
            return patches

        with ThreadPoolExecutor(workers) as pool:
            pairs = [p for batch in pool.map(process, enumerate(sources)) for p in batch]
        x, labels = zip(*pairs, strict=True)
        t = np.asarray(labels, dtype='f4')
        print(split, 'patches', len(t), 'positive', sum(t[:, 0] == 1), 'background', sum(t[:, 0] == 0), flush=True)
        np.savez(folder / (split + '.npz'), x=np.stack(x), t=t)


class Frontal(nb.BirdEyeNet):
    """Two 6x6 heatmaps predict the screen-left and screen-right eyes independently."""

    def __init__(self):
        super().__init__('be24')
        self.layers['head'] = nb.ConvV2(80, 8, head=True, lo=LO * 2, hi=HI * 2)

    def forward(self, x):
        tensors = {'input': F.pixel_unshuffle(x[:, None], 2) * nb.STEP}
        for name, kind, ins in self.steps:
            a = tensors[ins[0]]
            tensors[name] = (a + tensors[ins[1]]).clamp(0, 6) if kind == nb.ADD_SIGNED else self.layers[name](a)
        y = nb._quant_head(tensors['head'], LO * 2, HI * 2, self.layers['head'].quant)
        return y.flatten(2).transpose(1, 2).reshape(-1, 36, 2, 4)


def load(folder, *splits):
    assert set(splits) <= {'train', 'mine', 'dev'}
    batch = []
    for split in splits:
        with np.load(folder / f'{split}.npz') as data:
            batch.append((data['x'], data['t']))
    return [torch.from_numpy(np.concatenate(a)).cuda() for a in zip(*batch, strict=True)]


@torch.no_grad()
def predict(model, x):
    return torch.cat([model(v.float()) for v in x.split(512)])


def train(folder):
    torch.manual_seed(862013)
    torch.set_num_threads(3)
    x, y = load(folder, 'train', 'mine')
    dx, dy = load(folder, 'dev')
    m = Frontal()
    state = torch.load(OUT.parent / 'local01/full/be24/float.pt', map_location='cpu', weights_only=True)['state']
    state = {k: v for k, v in state.items() if not k.startswith('layers.head.')}
    missing, unexpected = m.load_state_dict(state, strict=False)
    if unexpected or set(missing) != {'layers.head.conv.weight', 'layers.head.conv.bias'}:
        raise ValueError(f'Unexpected be24 checkpoint: {missing}, {unexpected}')
    m.cuda()
    grid = torch.arange(36, device='cuda')
    grid = torch.stack([grid % 6, grid // 6], dim=1).float() - 2.5
    positive, side, neg = [torch.where(y[:, 0] == k)[0] for k in (1, -1, 0)]
    actual = torch.where((y[:, 0] == 1) & (y[:, 5] == 1))[0]
    negatives = torch.cat([side, neg])
    print('pools', list(map(len, (positive, actual, side, neg))), flush=True)
    steps = 104
    for phase, epochs, lr in [('float', 25, 0.0017), ('qat', 8, 0.00028)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        ema = copy.deepcopy(m).eval()
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.018, fused=True)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.18)
        best = -1e9
        for epoch in range(epochs):
            if epoch % 4 == 0:
                gates = predict(ema, x[negatives])[:, :, :, 3].mean((1, 2))
                hard = negatives[gates.topk(len(negatives) // 9).indices]
            draws = [(positive, 160), (actual, 32), (side, 136), (neg, 128), (hard, 56)]
            ids = torch.cat([pool[torch.randint(len(pool), (steps, k), device='cuda')] for pool, k in draws], dim=1)
            m.train()
            for j in ids:
                im = x[j].float()
                truth = y[j]
                r = torch.rand(4, len(j), 1, 1, device='cuda')
                flip = r[0] < 0.5
                im = torch.where(flip, im.flip(2), im)
                uv = truth[:, 1:5].reshape(-1, 2, 2)
                uv = torch.where(flip, uv.flip(1) * uv.new_tensor([-1, 1]), uv)
                im = ((im - 120) * (0.65 + 0.7 * r[1]) + 92 + 56 * r[2] + torch.randn_like(im) * r[3] * 5).clamp(0, 255)
                out = m(im)
                present = (truth[:, 0] > 0).float()[:, None]
                conf = out[:, :, :, 3].mean(1)
                det = F.binary_cross_entropy_with_logits(conf, present.expand_as(conf), reduction='none')
                delta = uv[:, None] * 6 - grid[None, :, None]
                soft = (-5 * delta.square().sum(-1)).softmax(1) * present[:, None]
                cls = F.binary_cross_entropy_with_logits(out[:, :, :, 0], soft, reduction='none')
                reg = F.smooth_l1_loss(out[:, :, :, 1:3], delta, beta=0.07, reduction='none').sum(-1)
                loss = (det * (0.8 + (conf.sigmoid() - present).abs())).mean()
                loss += 0.55 * ((cls + reg * soft * 4).sum(1) * (0.08 + 0.92 * present)).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.018, 4 / (4 + sched.last_epoch))
                    )
                    for u, v in zip(ema.buffers(), m.buffers(), strict=True):
                        u.copy_(v)
            out = predict(ema, dx)
            k = out[:, :, :, 0].argmax(1)
            v = out[torch.arange(len(out), device='cuda')[:, None], k, torch.arange(2, device='cuda')]
            eyes = (grid[k] + v[:, :, 1:3]) / 6
            error = (eyes - dy[:, 1:5].reshape(-1, 2, 2)).norm(dim=-1)
            gate = out[:, :, :, 3].mean((1, 2))
            pos = dy[:, 0] > 0
            hits = [int(((gate > a) & pos & (error.max(1).values < 0.055)).sum()) for a in (1, 2, 3)]
            fp = [int(((gate > a) & ~pos).sum()) for a in (1, 2, 3)]
            err = float(error[pos].median())
            score = sum(hits) - 0.42 * sum(fp) - 150 * err
            print(phase, epoch + 1, 'both', hits, 'other', fp, 'median', round(err, 4), flush=True)
            if score > best:
                torch.save(ema.state_dict(), folder / f'{phase}.pt')
                best = score
        m.load_state_dict(torch.load(folder / f'{phase}.pt', weights_only=True))
    m.cpu().eval()
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (24, 24, 4)
    for i in [0, 11, -1]:
        raw = dx[i].cpu().numpy()
        tensors = ex.qnn.run(net, ex._unshuffle_np(raw, 2))
        ref = nb._int_exec(m, raw[None], 2, ['head'], 1)[0]
        np.testing.assert_array_equal(ref[0].permute(1, 2, 0), tensors['head'])
        if i == 0:
            blob, info = ex.qnn.pack(net, tensors)
            (folder / 'front.qnn').write_bytes(blob)
            print('bytes', len(blob), 'MAC', sum(info['macs']), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--prepare', type=Path, help='Host replay directory with frozen proposal logging')
    parser.add_argument('--workers', type=int, default=8)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.prepare:
        prepare(args.out, args.prepare, args.workers)
    train(args.out)
