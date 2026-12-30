# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train the 32 px local eye verifier for the optional hybrid worker.

Only use the original train and development splits. Sample eye-centred
crops with the same fixed-point resize as the camera and include the
background proposals mined by body_data. Requires the existing field01
float checkpoint, body01 crops and p2_01 caches. Does not access USB.
"""

import argparse
import copy
import json
from pathlib import Path
import time

import numpy as np
from PIL import Image
import torch
import torch.nn.functional as F

from body_data import crop, OUT
from dense_data import frames, truth
import export_bird as ex
import net_bird as nb
from train_p2_local import Local
from train_rank_local import predict
from v2_data import Cache, ROOT

DEFAULT = OUT.parent / 'hybrid01'


def prepare(cache, split, dest):
    rng = np.random.default_rng(1213)
    data = []
    y = []

    def add(im, g, n):
        t = np.array(g, float)
        eyes = t[8:14].reshape(2, 3)
        eyes = eyes[eyes[:, 2] > 0, :2]
        if not len(eyes) or t[6] < 6 or not t[14]:
            return
        for j in range(n):
            span = int(np.clip(t[6] * rng.uniform(0.92, 2.1), 13, 145) * 16)
            pt = eyes[rng.integers(len(eyes))]
            center = np.rint(pt * 16 + span * rng.normal(0, 0.102 if j == 0 else 0.17, 2).clip(-0.34, 0.34)).astype(int)
            uv = (eyes * 16 - center) / span
            which = uv[np.linalg.norm(uv, axis=1).argmin()]
            data.append(crop(im, *center, span))
            y.append([1, *which, t[6] * 16 / span])

    for i, row in enumerate(cache.groups[split, 'fine']):
        im, g = cache.frame(row)
        add(im, g[0], 3 if split == 'train' else 2)
        if i % 5000 == 0:
            print(split, 'native', i, flush=True)
    ims = frames(split)
    for j, (src, labels) in enumerate(truth(split)):
        if src != 'fine' or not labels:
            continue
        if split == 'train':
            add(ims[j], labels[0], 3)
        else:
            im = ims[j]
            scale = rng.uniform(0.18, 0.5)
            h, w = im.shape
            a = np.asarray(Image.fromarray(im).resize((round(w * scale), round(h * scale)), Image.Resampling.BILINEAR))
            v = np.array(labels[0], float)
            v[[0, 2, 4, 8, 11]] *= a.shape[1] / w
            v[[1, 3, 5, 9, 12]] *= a.shape[0] / h
            v[6] *= scale
            add(a, v, 2)
    d = np.load(OUT / (split + '.npz'))
    neg = d['x'][d['y'] == 0]
    print(split, 'targets', len(data), 'negative', len(neg), flush=True)
    np.savez(dest / (split + '.npz'), x=np.stack(data), y=np.array(y, 'f4'), neg=neg)


def export(m, x, folder):
    m = copy.deepcopy(m).cpu().eval()
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (16, 16, 4)
    for j in (0, 5, -1):
        frame = x[j].cpu().numpy().astype(np.uint8)
        tensors = ex.qnn.run(net, ex._unshuffle_np(frame, 2))
        raw = nb._int_exec(m, frame[None], 2, ['head'], 1)[0]
        np.testing.assert_array_equal(raw[0].permute(1, 2, 0), tensors['head'])
        if j == 0:
            blob, info = ex.qnn.pack(net, tensors)
            (folder / 'eye.qnn').write_bytes(blob)
            print('Bytes', len(blob), 'MACs', sum(info['macs']), flush=True)


def data(dest, name):
    a = np.load(dest / (name + '.npz'))
    x = torch.from_numpy(np.concatenate([a['x'], a['neg']])).cuda()
    y = torch.tensor(np.concatenate([a['y'], np.zeros((len(a['neg']), 4), 'f4')]), device='cuda')
    return x, y


def train(dest, smoke=False):
    torch.manual_seed(4126)
    torch.set_num_threads(3)
    folder = dest / 'smoke' if smoke else dest
    folder.mkdir(exist_ok=True)
    x, y = data(dest, 'train')
    tx, ty = data(dest, 'dev')
    pos = torch.where(y[:, 0] > 0)[0]
    neg = torch.where(y[:, 0] == 0)[0]
    n = int(ty[:, 0].sum())
    m = Local()
    m.load_state_dict(torch.load(OUT.parent / 'field01/float.pt', weights_only=True, map_location='cpu'))
    m = m.cuda()
    grid = torch.arange(16, device='cuda')
    grid = torch.stack([grid % 4, grid // 4], 1) - 1.5
    for phase, epochs, lr in [('float', 21, 0.0014), ('qat', 6, 0.00024)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        steps = 192 if not smoke else 8
        if smoke:
            epochs = 1
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.01, fused=True)
        sch = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.19)
        ema = copy.deepcopy(m).eval()
        best = -1e9
        for e in range(epochs):
            t = time.monotonic()
            if e % 4 == 0:
                with torch.no_grad():
                    v = predict(ema, x[neg])[:, :, 3].mean(1)
                    hard = neg[v.topk(len(neg) // 6).indices]
            m.train()
            batch = torch.cat(
                [
                    pool[torch.randint(len(pool), (steps, k), device='cuda')]
                    for pool, k in [(pos, 304), (neg, 156), (hard, 52)]
                ],
                1,
            )
            for j in batch:
                im = x[j].float()
                q = y[j]
                r = torch.rand(4, len(j), 1, 1, device='cuda')
                flip = r[0] < 0.5
                im = torch.where(flip, im.flip(2), im)
                q[:, 1] *= 1 - 2 * flip.flatten().float()
                im = ((im - 120) * (0.65 + 0.7 * r[1]) + 100 + 40 * r[2] + torch.randn_like(im) * r[3] * 5).clamp(
                    0, 255
                )
                out = m(im)
                conf = out[:, :, 3].mean(1)
                det = F.binary_cross_entropy_with_logits(conf, q[:, 0], reduction='none')
                delta = q[:, None, 1:3] * 4 - grid
                soft = (-5 * delta.square().sum(2)).softmax(1) * q[:, :1]
                cls = F.binary_cross_entropy_with_logits(out[:, :, 0], soft, reduction='none')
                reg = F.smooth_l1_loss(out[:, :, 1:3], delta, beta=0.075, reduction='none').sum(-1)
                loss = (det * (0.6 + (conf.sigmoid() - q[:, 0]).abs())).mean()
                loss += 0.7 * ((cls + reg * soft * 4.2).sum(1) * (0.08 + 0.92 * q[:, 0])).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sch.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.017, 4 / (4 + sch.last_epoch))
                    )
                    for u, v in zip(ema.buffers(), m.buffers(), strict=True):
                        u.copy_(v)
            with torch.no_grad():
                o = predict(ema, tx)
                gate = o[:, :, 3].mean(1)
                k = o[:, :, 0].argmax(1)
                eye = (grid[k] + o[torch.arange(len(k)), k, 1:3]) / 4
                err = (eye[:n] - ty[:n, 1:3]).norm(dim=1) / ty[:n, 3]
                hit = (err < 0.1) & (gate[:n] > 0.5)
                fp = int((gate[n:] > 0.5).sum())
                metric = int(hit.sum()) + 0.35 * int((err < 0.05).sum()) - 0.8 * fp
                print(
                    phase,
                    e + 1,
                    'err',
                    round(err.median().item(), 4),
                    'hit',
                    int(hit.sum()),
                    n,
                    'fp',
                    fp,
                    len(tx) - n,
                    'loss',
                    round(loss.item(), 3),
                    'sec',
                    round(time.monotonic() - t, 1),
                    flush=True,
                )
                if metric > best:
                    best = metric
                    torch.save(ema.state_dict(), folder / (phase + '.pt'))
        m.load_state_dict(torch.load(folder / (phase + '.pt'), weights_only=True))
    export(m, tx, folder)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--rebuild-data', action='store_true')
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    root = ROOT / 'all'
    cache = Cache(root, json.loads((root / 'manifest.json').read_text()))
    for name in ('dev', 'train'):
        if args.rebuild_data or not (args.out / (name + '.npz')).exists():
            prepare(cache, name, args.out)
    train(args.out, args.smoke)
