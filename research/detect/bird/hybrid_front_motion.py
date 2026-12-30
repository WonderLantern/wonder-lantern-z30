# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Measure AF-list eye continuity on moving frontal or profile examples. No AF hints."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import numpy as np
from hybrid_replay import Replay, controls
from hybrid_stress import sequence


def score(rows, targets):
    present = np.array([t['is_bird'] for t in targets])
    shown = rows[:, 31] > 0
    boxes = np.array([t['boxes'][0] for t in targets if t['is_bird']])
    eyes = np.array([t['eyes'] for t in targets if t['is_bird']])
    scale = np.array([t['scale'] for t in targets if t['is_bird']])
    r = rows[present]
    center = r[:, 32:34].view('i4')
    inside = shown[present] & (center >= boxes[:, :2]).all(1) & (center <= boxes[:, 2:]).all(1)
    error = np.linalg.norm(r[:, None, 35:37].view('i4') - eyes[:, :, :2], axis=2)
    error = np.where(eyes[:, :, 2] > 0, error, np.inf)
    good = inside & (r[:, 37] > 0) & (error.min(1) <= 0.1 * scale)
    side = error.argmin(1)
    pairs = good[1:] & good[:-1]
    swapped = pairs & (side[1:] != side[:-1])
    return [
        inside.sum(),
        good.sum(),
        (pairs & ~swapped).sum(),
        swapped.sum(),
        int(shown.sum()) - int(inside.sum()),
        shown[~present].sum(),
        rows[:, 0].sum(),
        present.sum(),
        int(good.any()),
    ]


def evaluate(images, labels, hosts, workers, group='front', limit=None):
    with np.load(labels, allow_pickle=False) as f:
        ids = np.flatnonzero(f['tag'] == group)
        g = f['g']
    x = np.load(images, mmap_mode='r')
    n_visible = (g[ids][:, [10, 13]] > 0).sum(1)
    if not len(ids) or len(g) != len(x) or not (n_visible == (2 if group == 'front' else 1)).all():
        raise ValueError('Expected aligned inputs and visible eyes matching the pose')
    if limit is not None:
        if limit < 1:
            raise ValueError('Need at least one sequence')
        ids = np.random.default_rng(81734).permutation(ids)[:limit]
    nets = [Replay(path) for path in hosts]

    def one(i):
        item = dict(is_bird=True, boxes=[g[i, :4]], eyes=g[i, 8:14].reshape(2, 3), scale=g[i, 6])
        frames, truth = sequence(x[i], item)
        ctrl = controls(len(frames), len(frames))
        return [score(net.run(frames, ctrl), truth) for net in nets]

    with ThreadPoolExecutor(workers) as pool:
        data = np.asarray(list(pool.map(one, ids)), dtype='i8')
    fields = 'body eye same_eye_pairs switched_pairs wrong empty_fp local positive clips_with_eye'.split()
    return {
        path.name: dict(
            total=dict(zip(fields, items.sum(0).tolist(), strict=True)),
            clips_gain_eye=int((items[:, 1] > data[:, 0, 1]).sum()),
            clips_lose_eye=int((items[:, 1] < data[:, 0, 1]).sum()),
            clips_gain_same_eye=int((items[:, 2] > data[:, 0, 2]).sum()),
            clips_lose_same_eye=int((items[:, 2] < data[:, 0, 2]).sum()),
        )
        for path, items in zip(hosts, data.transpose(1, 0, 2), strict=True)
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('images', type=Path)
    parser.add_argument('labels', type=Path)
    parser.add_argument('hosts', nargs='+', type=Path)
    parser.add_argument('--workers', type=int, default=8)
    parser.add_argument('--group', choices=['front', 'profile'], default='front')
    parser.add_argument('--limit', type=int)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    result = json.dumps(evaluate(args.images, args.labels, args.hosts, args.workers, args.group, args.limit), indent=2)
    if args.out:
        args.out.write_text(result + '\n')
    print(result)
