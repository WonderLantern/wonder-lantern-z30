# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Distill the optional frontal early exit using integer features and heatmaps."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
from pathlib import Path

import numpy as np


def extract(host, data, out):
    fn = ctypes.CDLL(str((host / 'hybrid.dll').resolve())).hybrid_stem
    fn.argtypes = [ctypes.c_int] + 3 * [ctypes.c_void_p]
    fn.restype = ctypes.c_int
    out.mkdir(exist_ok=True, parents=True)
    for name in ('dev', 'cal', 'mine', 'train'):
        dest = out / (name + '.npz')
        with np.load(data / (name + '.npz')) as d:
            x = d['x']
        if x.dtype != np.uint8 or x.shape[1:] != (48, 48):
            raise ValueError('Expected 48px unsigned grayscale crops')

        def one(images):
            n = len(images)
            pixels = np.ascontiguousarray(images.reshape(n, 24, 2, 24, 2).transpose(0, 1, 3, 2, 4))
            features = np.empty((n, 3, 4, 3, 4, 40), 'u1')
            output = np.empty((n, 144, 8), 'u1')
            if not fn(n, pixels.ctypes.data, features.ctypes.data, output.ctypes.data):
                raise ValueError('Unexpected 48px verifier layout')
            inputs = (features.sum((2, 4), dtype='u2') // 16).astype('u1').reshape(n, 360)
            return inputs, output

        with ThreadPoolExecutor(7) as pool:
            parts = pool.map(one, [x[i : i + 96] for i in range(0, len(x), 96)])
            inputs, heat = [np.concatenate(group) for group in zip(*parts, strict=True)]
        np.savez(dest, inputs=inputs, heat=heat)
        print(name, len(inputs), flush=True)


def examples(path):
    with np.load(path) as z:
        x, v = z['inputs'], z['heat'].astype('i4')
    vis = (v[:, :, 3].sum(1) + 72) // 144
    pose = (v[:, :, 7].sum(1) + 72) // 144
    low, high = np.sort(v[:, :, 0])[:, -2:].T
    rescue = np.minimum.reduce((vis - 142, pose - 121, (vis + pose - 272) / 2, low - 107, (low + high - 228) / 2))
    adjust = np.minimum.reduce((vis - 144, pose - 128, high - 119, low - 113, v[:, :, 4].max(1) - 120))
    return x, np.stack((rescue, adjust), 1)


def fit(folder):
    import torch
    from torch import nn
    from train_hybrid_hint import integer_model

    torch.manual_seed(9311732)
    torch.set_num_threads(3)
    data = {s: examples(folder / 'data' / (s + '.npz')) for s in ('train', 'mine', 'dev', 'cal')}
    x, y = [
        torch.tensor(np.concatenate(arr), device='cuda', dtype=torch.float32)
        for arr in zip(data['train'], data['mine'], strict=True)
    ]
    center = x.mean(0)
    den = x.std(0).clamp_min(4)
    norm = (x - center) / den
    risk = y.amax(1)
    target = (risk >= 0).float() * 0.65 + 0.35 * torch.sigmoid(risk * 0.27)
    pos = torch.where(risk >= 0)[0]
    net = nn.Sequential(nn.Dropout(0.08), nn.Linear(360, 16), nn.ReLU(), nn.Linear(16, 1)).cuda()
    opt = torch.optim.AdamW(net.parameters(), lr=0.0025, weight_decay=0.05, fused=True)
    for epoch in range(32):
        for _ in range(120):
            idx = torch.cat(
                (torch.randint(len(x), (320,), device='cuda'), pos[torch.randint(len(pos), (64,), device='cuda')])
            )
            logit = net(norm[idx])[:, 0]
            loss = nn.functional.binary_cross_entropy_with_logits(logit, target[idx])
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
    net.eval()
    w, b, v, base = integer_model(net, center, den)

    def scores(a):
        return ((a.astype('i8') @ w.T + b).clip(0) // 1024) @ v + base

    floors = []
    calibration = []
    for s, (a, t) in data.items():
        p = scores(a)
        allowed = t.max(1) >= 0
        floor = int(p[allowed].min())
        floors.append(floor)
        if s in ('dev', 'cal'):
            # Preserve all plausible normal corrections in both validation folds.
            calibration.append(int(p[t[:, 1] >= 0].min()))
        print(s, len(a), allowed.sum(), floor, np.percentile(p, [5, 10, 25, 50, 75]).astype(int), flush=True)
    limit = min(calibration) - 8192
    print('broad floor', min(floors) - 8192, 'correction floor', limit, flush=True)
    np.savez(folder / 'stem.npz', w=w, b=b, v=v, base=base, limit=limit)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--host', type=Path, required=True)
    ap.add_argument('--data', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    args = ap.parse_args()
    extract(args.host, args.data, args.out / 'data')
    fit(args.out)
