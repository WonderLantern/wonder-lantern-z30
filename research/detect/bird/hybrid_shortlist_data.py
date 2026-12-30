# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Extract the frozen top-four features, labels and crops for reranking weak proposals."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes
from pathlib import Path
import numpy as np
from hybrid_pose import cache_data, poses
from hybrid_replay import Replay
from body_data import crop


def collect(src, dest, host, workers):
    cache = cache_data()
    pose = poses()
    replay = Replay(host)
    fn = ctypes.CDLL(str((host / 'hybrid.dll').resolve())).hybrid_top4
    fn.argtypes = [ctypes.c_int] + [ctypes.c_void_p] * 4
    fn.restype = None
    dest.mkdir(exist_ok=True, parents=True)
    for split in ['dev', 'cal', 'mine', 'train']:
        output = dest / (split + '.npz')
        if output.exists():
            continue
        with np.load(src / (split + '.npz')) as raw:
            rows = raw['rows']
            fine = int(raw['fine'])
        items = cache.groups[split, 'fine'] + cache.groups[split, 'neg']
        if len(rows) != len(items) or fine != len(cache.groups[split, 'fine']):
            raise ValueError('Mismatched frozen proposal cache')
        cand = rows[:, 80:].view('<i4').reshape(-1, 4, 12)
        valid = (np.arange(4) < rows[:, 79, None]) & (cand[:, :, 6] >= 24 * 16) & (cand[:, :, 6] <= 150 * 16)
        ids = np.flatnonzero(valid.any(1))

        def batch(ix):
            data = [cache.frame(items[i]) for i in ix]
            images = np.stack([x for x, _ in data])
            centers = np.ascontiguousarray(cand[ix, :, 4:7])
            feat = np.empty((len(ix), 4, 416), dtype='u1')
            packed = np.ascontiguousarray(images.reshape(-1, 56, 4, 80, 4).transpose(0, 1, 3, 2, 4))
            fn(len(ix), replay.net, packed.ctypes.data, centers.ctypes.data, feat.ctypes.data)
            out = []
            for j, i in enumerate(ix):
                image, truth = data[j]
                gt = truth[0] if i < fine else np.zeros(15)
                front = int(i < fine and pose.get(items[i]['id']) == 'front')
                for k in np.flatnonzero(valid[i]):
                    x, y, size = map(int, centers[j, k])
                    patch = crop(image, x, y, size * 3 // 2, 48)
                    out.append((feat[j, k], patch, gt, front, i, k, cand[i, k], int(rows[i, 30])))
            return out

        entries = []
        with ThreadPoolExecutor(workers) as pool:
            for data in pool.map(batch, [ids[t : t + 48] for t in range(0, len(ids), 48)]):
                entries.extend(data)
        fields = ['features', 'patch', 'gt', 'front', 'image', 'rank', 'cand', 'selected']
        d = {key: np.stack(col) for key, col in zip(fields, zip(*entries, strict=True), strict=True)}
        np.savez(output, **d)
        print(split, len(ids), len(entries), d['front'].sum(), flush=True)
        del entries, d


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--host', type=Path, required=True)
    ap.add_argument('--proposals', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--workers', type=int, default=9)
    args = ap.parse_args()
    collect(args.proposals, args.out, args.host, args.workers)
