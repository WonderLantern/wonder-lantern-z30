# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fit a low-cost pose score on be24 features without another convolution."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
from pathlib import Path

import numpy as np
from body_data import crop
from hybrid_pose import cache_data
from hybrid_replay import Replay


def collect(folder, host, workers):
    cache = cache_data()
    replay = Replay(host)
    run = ctypes.CDLL(str((host / 'hybrid.dll').resolve())).hybrid_features
    run.argtypes = [ctypes.c_int] + [ctypes.c_void_p] * 3
    run.restype = ctypes.c_int
    for split in ['dev', 'cal', 'mine', 'train']:
        dest = folder / (split + '_be24.npz')
        if dest.exists():
            continue
        with np.load(folder / (split + '.npz')) as f:
            t, rows = f['t'], f['rows']
        records = cache.groups[split, 'fine'] + cache.groups[split, 'neg']
        ix = t[t[:, 3] > 0, 4].astype(int)
        ids = ix[rows[ix, 79] > 0]

        def features(batch):
            patches = []
            for i in batch:
                im = cache.frame(records[i])[0]
                x, y, size = map(int, rows[i, 84:87])
                patches.append(crop(im, x, y, max(128, size * 6554 >> 12), 48))
            packed = np.ascontiguousarray(np.stack(patches).reshape(-1, 24, 2, 24, 2).transpose(0, 1, 3, 2, 4))
            result = np.empty((len(batch), 6, 6, 80), 'u1')
            if run(len(batch), replay.eye, packed.ctypes.data, result.ctypes.data) != 1:
                raise ValueError('Unexpected be24 layout')
            return result

        with ThreadPoolExecutor(workers) as pool:
            arr = np.concatenate(list(pool.map(features, [ids[i : i + 64] for i in range(0, len(ids), 64)])))
        np.savez(dest, x=arr, ids=ids)
        print(split, len(ids), flush=True)


def read(folder, split):
    with np.load(folder / (split + '_be24.npz')) as f:
        x, ids = f['x'], f['ids']
    with np.load(folder / (split + '.npz')) as f:
        t, r = f['t'], f['rows']
    t = t[(t[:, 3] > 0) & (r[t[:, 4].astype(int), 79] > 0)]
    np.testing.assert_array_equal(ids, t[:, 4])
    return x, t, r[ids]


def project(a):
    return a.reshape(-1, 3, 2, 3, 2, 80).sum((2, 4), dtype=np.int32).reshape(-1, 720)


def train(folder):
    x, t, r = [np.concatenate(a) for a in zip(read(folder, 'mine'), read(folder, 'train'), strict=True)]
    good = (r[:, 86] >= 32 * 16) & (r[:, 89] >= 118)
    x = project(x[good]).astype('f8')
    y = t[good, 1].astype('f8')
    # Balance frontal birds against other orientations and hard backgrounds.
    w = np.where(y > 0, 8.0, 1.0)
    mu = np.average(x, axis=0, weights=w)
    scale = x.std(0).clip(12)
    z = (x - mu) / scale
    target = y - np.average(y, weights=w)
    coef = np.linalg.solve((z.T * w) @ z + np.eye(z.shape[1]) * len(z) * 0.06, z.T @ (w * target)) / scale
    bias = np.average(y, weights=w) - mu @ coef
    weights = np.rint(coef * 65536).astype('i4')
    bias = round(bias * 65536)
    assert np.abs(weights).max() < 32768 and abs(bias) + 1020 * np.abs(weights).sum() < 2**31
    np.savez(folder / 'route.npz', w=weights, b=bias)
    for part in ['dev', 'cal']:
        a, t, r = read(folder, part)
        pred = (project(a) @ weights + bias) / 65536
        seen = (r[:, 30] > 0) & (r[:, 42] > 640) & (r[:, 47] > 0) & (r[:, 89] >= 128)
        for lim in [0.35, 0.45, 0.55, 0.65, 0.75]:
            yes = (pred > lim) & seen
            print(
                part,
                lim,
                'calls',
                int(yes.sum()),
                'of',
                int(seen.sum()),
                'front',
                int(t[yes, 1].sum()),
                'of',
                int(t[seen, 1].sum()),
                flush=True,
            )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=8)
    args = parser.parse_args()
    collect(args.data, args.host, args.workers)
    train(args.data)
