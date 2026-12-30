# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Distill the decision to request a high-resolution pupil check from frozen full-frame features."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
from pathlib import Path

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F
from hybrid_peak_data import head
from hybrid_pose import cache_data
from hybrid_replay import Replay
from train_hybrid_peak import PeakNet


def regions(folder, host, workers):
    cache = cache_data()
    runtime = Replay(host)
    fn = ctypes.CDLL(str((host / 'hybrid.dll').resolve())).hybrid_regions
    fn.argtypes = [ctypes.c_int] + 4 * [ctypes.c_void_p]
    fn.restype = None
    for split in ['dev', 'cal', 'mine', 'train']:
        dest = folder / (split + '_region.npz')
        if dest.exists():
            continue
        with np.load(folder / (split + '.npz')) as f:
            rows, t = f['rows'], f['t']
        items = cache.groups[split, 'fine'] + cache.groups[split, 'neg']
        ix = np.flatnonzero((t[:, 3] == 1) & (t[:, 14] >= 48 * 16))
        ids = t[ix, 4].astype(int)

        def batch(numbers):
            frames = np.stack([cache.frame(items[i])[0] for i in numbers])
            xy = np.asarray([head(rows[i]) for i in numbers], dtype='i4')
            pixels = np.ascontiguousarray(frames.reshape(-1, 56, 4, 80, 4).transpose(0, 1, 3, 2, 4))
            result = np.zeros((len(numbers), 416), dtype='u1')
            fn(len(frames), runtime.net, pixels.ctypes.data, xy.ctypes.data, result.ctypes.data)
            return result

        with ThreadPoolExecutor(workers) as pool:
            x = np.concatenate(list(pool.map(batch, [ids[i : i + 48] for i in range(0, len(ids), 48)])))
        np.savez(dest, x=x, ix=ix)
        print(split, 'regions', len(x), flush=True)


@torch.no_grad()
def targets(folder, split, teacher):
    with np.load(folder / (split + '_region.npz')) as f:
        x, ix = f['x'], f['ix']
    with np.load(folder / (split + '.npz')) as f:
        y = f['t'][ix, 1]
        raw = torch.tensor(f['x'][ix], device='cuda')
        if raw.shape[1:] != (48, 48):
            raise ValueError('The pose teacher uses a 48px crop')
    p = torch.cat([teacher(a.float()) for a in raw.split(384)])
    logits = p[:, :, 7].mean(1)
    hint = 0.55 * torch.sigmoid(1.5 * logits) + 0.45 * torch.tensor(y, device='cuda')
    hard = (logits > 0) & (p[:, :, 0].amax(1) > -0.55) & (p[:, :, 3].mean(1) > 1.0)
    return torch.tensor(x, device='cuda').float(), hint, hard, torch.tensor(y, device='cuda')


def integer_model(m, center, den):
    a = m[1].weight.detach() / den
    b = m[1].bias.detach() - (a * center).sum(1)
    w = (a * 32768).round().cpu().numpy().astype('i8')
    bias = (b * 32768).round().cpu().numpy().astype('i8')
    v = (m[3].weight.detach() * 1024).round().cpu().numpy()[0].astype('i8')
    base = int(round(float(m[3].bias.detach()) * 1024 * 32))
    bound = 255 * np.abs(w).sum(1) + np.abs(bias)
    if (
        np.abs(w).max() > 32767
        or np.abs(v).max() > 32767
        or bound.max() >= 2**31
        or (bound // 1024) @ np.abs(v) + abs(base) >= 2**31
    ):
        raise ValueError('Pose hint exceeds signed accumulator range')
    return w, bias, v, base


def fit(folder):
    torch.manual_seed(190713)
    torch.set_num_threads(3)
    net = PeakNet(True, 48).eval().fuse()
    net.load_state_dict(torch.load(folder / 'fusion/peak_qat.pt', weights_only=True, map_location='cpu'))
    net.cuda()
    x, y, eligible, labels = [
        torch.cat(v) for v in zip(*(targets(folder, s, net) for s in ['train', 'mine']), strict=True)
    ]
    dx, _, de, dl = targets(folder, 'dev', net)
    cx, _, ce, cl = targets(folder, 'cal', net)
    center = x.mean(0)
    den = x.std(0).clamp_min(8)
    m = nn.Sequential(nn.Dropout(0.08), nn.Linear(416, 16), nn.ReLU(), nn.Linear(16, 1)).cuda()
    opt = torch.optim.AdamW(m.parameters(), lr=0.002, weight_decay=0.07, fused=True)
    pos = torch.where((labels > 0) | eligible)[0]
    best = -1
    print('training', len(x), 'proposed', len(pos), flush=True)
    for epoch in range(16):
        m.train()
        for _ in range(100):
            ids = torch.cat(
                [pos[torch.randint(len(pos), (64,), device='cuda')], torch.randint(len(x), (320,), device='cuda')]
            )
            pred = m((x[ids] - center) / den)[:, 0]
            loss = F.binary_cross_entropy_with_logits(pred, y[ids])
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
        m.eval()
        with torch.no_grad():
            score = m((dx - center) / den)[:, 0]
            priority = de & (dl > 0)
            val = (
                sum(float(priority[score.topk(k).indices].sum()) for k in (200, 400, 800))
                + float(de[score.topk(400).indices].sum()) * 0.2
            )
            if val > best:
                best = val
                w, bias, v, base = integer_model(m, center, den)
                print('epoch', epoch + 1, val, flush=True)

    def predict(x):
        return ((x.cpu().numpy().astype('i8') @ w.T + bias).clip(0) // 1024) @ v + base

    # A false rejection can only preserve the unmodified output. Require
    # all confident frontal teacher examples on both held-out folds.
    thresholds = []
    for part, inputs, likely, front in [('dev', dx, de, dl), ('cal', cx, ce, cl)]:
        h = predict(inputs)
        mask = (likely & (front > 0)).cpu().numpy()
        thresholds.append(int(h[mask].min()))
        print(
            part,
            len(h),
            int(mask.sum()),
            np.round(np.percentile(h, [5, 10, 25, 50, 75, 95])).astype(int),
            thresholds[-1],
            flush=True,
        )
    limit = min(thresholds) - 1024
    print('cut', limit, 'skips', [(int(np.sum(predict(z) < limit)), len(z)) for z in [dx, cx]], flush=True)
    np.savez(folder / 'hint.npz', w=w, b=bias, v=v, base=base, limit=limit)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data', type=Path, required=True)
    ap.add_argument('--host', type=Path, required=True)
    ap.add_argument('--workers', type=int, default=8)
    args = ap.parse_args()
    regions(args.data, args.host, args.workers)
    fit(args.data)
