# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Paired unassisted whole-view translation and noise test with a final cut."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json

import numpy as np

from hybrid_replay import Replay, controls
from hybrid_reuse_audit import score


def sequence(image, g, idx, pan):
    rng = np.random.default_rng([783672, int(idx), int(pan)])
    src = np.pad(image, ((10, 10), (10, 10)), mode='edge')
    frames, truth = [], []
    for j in range(12):
        dx = round(6 * np.sin(j * 0.41)) if pan else 0
        dy = round(3 * np.sin(j * 0.33)) if pan else 0
        tile = src[10 - dy : 234 - dy, 10 - dx : 330 - dx]
        noise = rng.integers(-4, 5, tile.shape, dtype='i2')
        frames.append((tile.astype('i2') + noise).clip(0, 255).astype('u1'))
        eyes = g[8:14].reshape(2, 3) + [dx, dy, 0]
        truth.append(dict(is_bird=True, boxes=[g[:4] + [dx, dy, dx, dy]], eyes=eyes, scale=g[6]))
    for _ in range(2):
        frames.append(np.full_like(image, 118))
        truth.append(dict(is_bird=False))
    return np.stack(frames), truth


def evaluate(data, hosts, count, workers, exclude=(), cached=False):
    with np.load(data / 'official.npz') as z:
        g, tag = z['g'], z['tag']
    x = np.load(data / 'official7.npy', mmap_mode='r')
    size = np.sqrt(np.prod(g[:, 2:4] - g[:, :2], axis=1))
    samplers = [np.random.default_rng(seed) for seed in (173360, 1048879, 4829035)]
    if len(exclude) >= len(samplers) or min(count, workers, *exclude) <= 0:
        raise ValueError('Use positive sizes with up to two prior rounds')
    groups = {
        'front': (tag == 'front') & (size >= 80),
        'profile': (tag == 'profile') & (size >= 80),
        'small': size < 80,
    }
    report = {}
    suffix = '_exclude' + '_'.join(map(str, exclude)) if exclude else ''
    for group, mask in groups.items():
        eligible = np.flatnonzero(mask)
        for sampler, size in zip(samplers, exclude):
            seen = sampler.choice(eligible, size, replace=False)
            eligible = np.setdiff1d(eligible, seen)
        ids = samplers[len(exclude)].choice(eligible, count, replace=False)
        for pan in (False, True):
            name = ('pan_' if pan else 'noise_') + group
            frames, truth = zip(*(sequence(x[i], g[i], i, pan) for i in ids))
            meta = controls(14, 14)
            records = report[name] = {}
            baseline = None
            for host in hosts:
                file = host / f'view_{name}_{count}{suffix}.npz'
                if cached and file.exists():
                    with np.load(file) as z:
                        np.testing.assert_array_equal(z['ids'], ids)
                        rows = z['rows']
                else:
                    net = Replay(host)
                    with ThreadPoolExecutor(workers) as pool:
                        rows = np.stack(list(pool.map(lambda clip: net.run(clip, meta), frames)))
                    np.savez_compressed(file, ids=ids, rows=rows)
                stats, hit, run = score(rows, truth)
                shifts = rows[:, :, 38:40].view('<i4')
                stats['registered'] = int((rows[:, :, 28] > 0).sum())
                stats['translated'] = int(((shifts != 0).any(2) & (rows[:, :, 28] > 0)).sum())
                stats['ordered'] = int(((rows[:, :, 24] & 1) > 0).sum())
                stats['stereo'] = int(((rows[:, :, 24] & 16) > 0).sum())
                if baseline is None:
                    baseline = hit, run
                old, old_run = baseline
                stats.update(
                    added=int((hit & ~old).sum()),
                    lost=int((old & ~hit).sum()),
                    longer=int((run > old_run).sum()),
                    shorter=int((run < old_run).sum()),
                )
                records[host.name] = stats
                print(
                    name,
                    host.name,
                    [
                        stats[k]
                        for k in 'body eye same_pairs switches wrong empty_fp added lost longer shorter cache_on_bird'.split()
                    ],
                    flush=True,
                )
    return report


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('data', type=Path)
    ap.add_argument('hosts', nargs='+', type=Path)
    ap.add_argument('--count', type=int, default=160)
    ap.add_argument('--workers', type=int, default=8)
    ap.add_argument('--exclude', type=int, nargs='+', default=(), help='Sizes of previous rounds to exclude')
    ap.add_argument('--cached', action='store_true', help='Use matching previous replay files when available')
    ap.add_argument('--out', type=Path, required=True)
    args = ap.parse_args()
    result = evaluate(args.data, args.hosts, args.count, args.workers, args.exclude, args.cached)
    args.out.write_text(json.dumps(result, indent=2) + '\n')
