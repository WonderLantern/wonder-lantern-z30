# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Evaluate bill/eye pose proxies with no AF hints, using the integer worker and AF list."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import numpy as np

import v2_data
from hybrid_replay import Replay, controls


def poses():
    """Use original annotation coordinates. Only labels, never consumed by the worker."""
    groups = {}
    for name, left, right, bill in [('CUB_200_2011', 7, 11, 2), ('nabirds', 3, 4, 0)]:
        root = v2_data.ROOT / name
        files = dict(row.split(maxsplit=1) for row in (root / 'images.txt').read_text().splitlines() if row.strip())
        points = {}
        with (root / 'parts/part_locs.txt').open() as stream:
            for line in stream:
                key, part, x, y, visible, *_ = line.split()
                if visible == '1' and int(part) in (left, right, bill):
                    points.setdefault(key, {})[int(part)] = (float(x), float(y))
        for key, parts in points.items():
            if bill not in parts or key not in files:
                continue
            eyes = [parts[i] for i in (left, right) if i in parts]
            path = name + '/images/' + files[key].strip()
            if len(eyes) == 1:
                dx, dy = np.subtract(eyes[0], parts[bill])
                if abs(dx) > abs(dy):
                    groups[path] = 'profile'
            elif len(eyes) == 2:
                direction = np.subtract(eyes[1], eyes[0])
                width2 = direction @ direction
                # Project the bill onto the line through the eyes. A rotated
                # head is still frontal when the bill lies between the pupils.
                if width2 > 1 and 0 <= np.subtract(parts[bill], eyes[0]) @ direction <= width2:
                    groups[path] = 'front'
    return groups


def cache_data():
    root = v2_data.ROOT / 'all'
    return v2_data.Cache(root, json.loads((root / 'manifest.json').read_text()))


def hits(rows, gt, published):
    offset = 32 if published else 40
    scale = 1 if published else 16
    det = rows[:, offset : offset + 5].view('<i4') / scale
    has = rows[:, 31 if published else 30] > 0
    inside = has & (det[:, 0] >= gt[0]) & (det[:, 0] <= gt[2]) & (det[:, 1] >= gt[1]) & (det[:, 1] <= gt[3])
    eyes = gt[8:14].reshape(2, 3)
    visible = eyes[eyes[:, 2] > 0, :2]
    error = np.linalg.norm(det[:, None, 3:5] - visible[None], axis=2).min(1) / gt[6]
    eye = inside & (rows[:, 37 if published else 47] > 0) & (error <= 0.1)
    return np.stack([has, inside, eye], axis=1)


def evaluate(out, split, workers, repeats=3):
    cache = cache_data()
    pose = poses()
    model = Replay(out)
    meta = controls(repeats, repeats)

    def one(item):
        index, r = item
        group = pose.get(r['id'])
        if not group:
            return None
        im, truth = cache.frame(r)
        gt = truth[0].astype(float)
        if not gt[14] or gt[6] <= 0 or max(gt[10], gt[13]) <= 0:
            return None
        gt[:4] += [32, 16, 32, 16]
        gt[8:14] += [32, 16, 0, 32, 16, 0]
        rows = model.run(np.repeat(im[None], repeats, axis=0), meta)
        return index, group, gt, rows, hits(rows, gt, False), hits(rows, gt, True)

    with ThreadPoolExecutor(workers) as pool:
        result = [x for x in pool.map(one, enumerate(cache.groups[split, 'fine'])) if x is not None]
    ids, group, gt, rows, raw, published = (np.array(x) for x in zip(*result, strict=True))
    np.savez_compressed(out / f'pose_{split}.npz', ids=ids, group=group, gt=gt, rows=rows, raw=raw, published=published)
    size = np.sqrt(np.prod(gt[:, 2:4] - gt[:, :2], axis=1))
    report = {}
    for name in ['front', 'profile']:
        for label, ix in [('all', size > 0), ('small', size < 80), ('large', size >= 80)]:
            use = (group == name) & ix
            first = raw[use, 0].sum(0)
            last = published[use, -1].sum(0)
            report[f'{name}_{label}'] = dict(n=int(use.sum()), first=first.tolist(), published=last.tolist())
    print(split, report, flush=True)
    (out / f'pose_{split}.json').write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=8)
    parser.add_argument('--split', nargs='+', choices=['dev', 'cal', 'test'], default=['dev'])
    args = parser.parse_args()
    for part in args.split:
        evaluate(args.out, part, args.workers)
