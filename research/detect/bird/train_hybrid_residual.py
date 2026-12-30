# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train the final eye correction head on frozen Flow predictions.

Prepare after the eye, screen and tiny networks. Each crop starts at the
actual first candidate's eye. Only the previously trained heads are used
to generate examples. The final correction cannot affect the tracker.
The train and mine partitions provide examples. Dev selects checkpoints.
"""

import argparse
import copy
from concurrent.futures import ThreadPoolExecutor
import itertools
import json
from pathlib import Path
import time

import numpy as np
import torch
import torch.nn.functional as F

import body_data as bd
import export_bird as ex
from hybrid_replay import Replay, compile_host, controls
from hybrid_tiny_data import synthetic
import net_bird as nb
import rank_data as rd
from train_p2_local import Local
import v2_data as vd

DEFAULT = rd.OUT.parent / 'hybrid01'


def batches(cache, name):
    split, source = name.split('_')
    if source == 'native':
        for row in cache.groups[split, 'fine']:
            image, gt = cache.frame(row)
            yield image, ('fine', gt.tolist())
    else:
        yield from synthetic(cache, split, 3 if split == 'train' else 1, 2)


def collect(model, batch):
    images = np.stack([image for image, _ in batch])
    # A new epoch per frame discards all temporal state.
    result = model.run(images, controls(len(images), 1))
    samples = []
    for j in np.flatnonzero((result[:, 30] > 0) & (result[:, 47] > 0)):
        row = result[j]
        cx, cy, size, ex, ey, score, gate = map(int, row[40:47])
        cx -= 512
        cy -= 256
        ex -= 512
        ey -= 256
        span = min(2560, max(320, size * 5 // 4))
        gt = batch[j][1][1][0]
        eyes = np.reshape(gt[8:14], (2, 3))
        eyes = eyes[eyes[:, 2] > 0, :2]
        if not len(eyes) or not gt[14] or gt[6] <= 0:
            continue
        if not (gt[0] <= cx / 16 <= gt[2] and gt[1] <= cy / 16 <= gt[3]):
            continue
        delta = eyes * 16 - [ex, ey]
        d = delta[np.argmin(np.linalg.norm(delta, axis=1))]
        err = np.linalg.norm(d) / 16 / gt[6]
        patch = bd.crop(images[j], ex, ey, span, 32)
        label = [*d * 32 / span, gt[6] * 16 * 32 / span, err, size, score, gate, int(row[12]), span]
        samples.append((patch, label))
    return samples


def prepare(folder, base, workers):
    folder.mkdir(parents=True, exist_ok=True)
    root = vd.ROOT / 'all'
    cache = vd.Cache(root, json.loads((root / 'manifest.json').read_text()))
    compile_host(folder / 'host', prepare_residual=True, hybrid_dir=base)
    model = Replay(folder / 'host')
    with ThreadPoolExecutor(workers) as pool:
        for name in ['dev_native', 'dev_aug', 'train_native', 'mine_native', 'train_aug']:
            dest = folder / (name + '.npz')
            if dest.is_file():
                continue
            samples = []
            it = batches(cache, name)
            while groups := list(itertools.islice(it, 3072)):
                jobs = [pool.submit(collect, model, groups[j : j + 48]) for j in range(0, len(groups), 48)]
                for job in jobs:
                    samples.extend(job.result())
                print(name, len(samples), flush=True)
            x, t = zip(*samples, strict=True)
            np.savez(dest, x=np.stack(x), t=np.array(t, 'f4'))


def pool(folder, groups):
    batches = []
    for k in groups:
        with np.load(folder / (k + '.npz')) as data:
            batches.append((data['x'], data['t']))
    return [torch.from_numpy(np.concatenate(v)).cuda() for v in zip(*batches, strict=True)]


def anchor():
    p = torch.arange(16, device='cuda')
    return torch.stack([p % 4, p // 4], 1) - 1.5


def decode(pred):
    conf = pred[:, :, 3].mean(1)
    heat = pred[:, :, 0]
    # Average the four central cell estimates. The integer confidence
    # weighting suppresses cells whose true offset is out of range.
    k = [5, 6, 9, 10]
    xy = (pred[:, k, 1:3] + anchor()[k]) * 8
    w = (heat[:, k] + 3.0).clamp(0.0, 5.0).square()
    val = (w[:, :, None] * xy).sum(1) / (w.sum(1, keepdim=True) + 1.0e-5)
    return val, conf, heat.amax(1)


@torch.no_grad()
def evaluate(m, x, y):
    pred = torch.cat([m(v.float()) for v in x.split(768)])
    z, gate, peak = decode(pred)
    ok = (gate > 0.0) & (peak > -1.9) & (z.norm(dim=1) < 4.5)
    tr = y[:, :2]
    scale = y[:, 2]
    old = tr.norm(dim=1) <= scale * 0.1
    d = []
    metric = 0.0
    for ratio in [0.5, 0.8]:
        val = (ok[:, None] * z) * ratio
        error = (val - tr).norm(dim=1) / scale
        new = error <= 0.10
        for mask in [y[:, 4] <= 640, y[:, 4] > 640]:
            gained = int((~old & new & mask).sum())
            lost = int((old & ~new & mask).sum())
            d.append([int((old & mask).sum()), int((new & mask).sum()), gained, lost])
            metric += gained - 1.20 * lost + 0.18 * int(((error < 0.05) & mask).sum())
    return metric, d


def fit(folder, dest, base, smoke=False):
    torch.manual_seed(22316)
    torch.set_num_threads(3)
    dest.mkdir(exist_ok=True, parents=True)
    x, y = pool(folder, ['train_native', 'mine_native', 'train_aug'])
    vx, vy = pool(folder, ['dev_native', 'dev_aug'])
    m = Local()
    m.load_state_dict(torch.load(base / 'float.pt', map_location='cpu', weights_only=True))
    m = m.cuda()
    g = anchor()
    print('train', len(x), 'dev', len(vx), 'before', evaluate(m, vx, vy), flush=True)
    fg = torch.where((y[:, 4] <= 640) & (y[:, 3] < 0.5))[0]
    bg = torch.where((y[:, 4] > 640) & (y[:, 3] < 0.5))[0]
    miss = torch.where((y[:, 3] >= 0.5))[0]
    for phase, epochs, lr in [('float', 24, 0.0016), ('qat', 8, 0.00026)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        steps = 130 if not smoke else 11
        if smoke:
            epochs = 1
        ema = copy.deepcopy(m).eval()
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.024, fused=True)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.175)
        best = -1e9
        for ep in range(epochs):
            t = time.monotonic()
            ids = torch.cat(
                [v[torch.randint(len(v), (steps, n), device='cuda')] for v, n in [(fg, 200), (bg, 150), (miss, 34)]], 1
            )
            axis = torch.arange(32, device='cuda')
            for j in ids:
                q = y[j].clone()
                r = torch.rand(6, len(j), 1, 1, device='cuda')
                offset = (r[:2].reshape(2, -1) * 3.8 - 1.9).round().long()
                z = x[
                    j[:, None, None],
                    (axis[:, None] + offset[1, :, None, None]).clamp(0, 31),
                    (axis + offset[0, :, None, None]).clamp(0, 31),
                ].float()
                q[:, :2] -= offset.T
                z = torch.where(r[2] < 0.5, z.flip(2), z)
                q[:, 0] *= 1 - 2 * (r[2].flatten() < 0.5).float()
                z = ((z - 120) * (0.65 + 0.68 * r[3]) + 90 + 60 * r[4] + torch.randn_like(z) * r[5] * 4).clamp(0, 255)
                pred = m(z)
                value, conf, _ = decode(pred)
                ref = q[:, :2]
                good = (ref.abs().amax(1) < 5.25).float()
                residual = ref[:, None] / 8 - g
                weight = (-3.5 * residual.square().sum(-1)).softmax(1) * good[:, None]
                heat = F.binary_cross_entropy_with_logits(pred[:, :, 0], weight, reduction='none')
                reg = F.smooth_l1_loss(pred[:, :, 1:3], residual, beta=0.085, reduction='none').sum(-1)
                frac = (value - ref).square().sum(1) / ((q[:, 2] * 0.1).clamp(0.7, 3).square())
                loss = F.binary_cross_entropy_with_logits(conf, good) * 0.55
                loss += ((heat + weight * reg * 4.8).sum(1) * (0.14 + 0.86 * good)).mean()
                loss += 1.7 * ((1 - (1 + frac).reciprocal()) * good).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.022, 4 / (4 + sched.last_epoch))
                    )
                    for u, v in zip(ema.buffers(), m.buffers(), strict=True):
                        u.copy_(v)
            metric, stats = evaluate(ema, vx, vy)
            print(
                phase,
                ep + 1,
                round(loss.item(), 4),
                round(time.monotonic() - t, 2),
                round(metric, 2),
                stats,
                flush=True,
            )
            if metric > best:
                torch.save(ema.state_dict(), dest / ('residual_' + phase + '.pt'))
                best = metric
        m.load_state_dict(torch.load(dest / ('residual_' + phase + '.pt'), weights_only=True))
    m = m.cpu().eval()
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (16, 16, 4)
    for k in [0, 30, -1]:
        im = vx[k].cpu().numpy()
        trace = ex.qnn.run(net, ex._unshuffle_np(im, 2))
        out = nb._int_exec(m, im[None], 2, ['head'], 1)[0][0].permute(1, 2, 0)
        np.testing.assert_array_equal(out, trace['head'])
        if k == 0:
            blob, info = ex.qnn.pack(net, trace)
            print('qnn', len(blob), sum(info['macs']))
            (dest / 'residual.qnn').write_bytes(blob)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, default=DEFAULT, help='Five frozen hybrid QNN files and eye float.pt')
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--cache', type=Path)
    parser.add_argument('--workers', type=int, default=6)
    parser.add_argument('--prepare', action='store_true', help='Prepare missing examples before training')
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--smoke', action='store_true', help='Short training and export to an isolated smoke folder')
    args = parser.parse_args()
    cache = args.cache or args.out / 'residual_cache'
    if args.prepare or args.prepare_only:
        prepare(cache, args.base, args.workers)
    if not args.prepare_only:
        fit(cache, args.out / 'smoke' if args.smoke else args.out, args.base, args.smoke)


if __name__ == '__main__':
    main()
