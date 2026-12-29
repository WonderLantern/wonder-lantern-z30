# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Mine cold-start head crops with frozen Flow. No official test images or AF hints."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from body_data import crop
from hybrid_pose import cache_data, poses
from hybrid_replay import Replay, controls


def head(row):
    """Use the selected parent, or the first rejected head for hard examples. Q4 coordinates."""
    if row[30]:
        x, y, size = row[40:43]
        return int(x) - 512, int(y) - 256, int(size)
    return tuple(map(int, row[84:87]))


def span(size):
    return min(216 * 16, max(32 * 16, size * 3 // 2))


def extract(folder, host, workers, splits, pixels=32, proposals=None):
    cache, pose, model = cache_data(), poses(), Replay(host)
    folder.mkdir(parents=True, exist_ok=True)
    for split in splits:
        if split not in ('train', 'mine', 'dev', 'cal'):
            raise ValueError('Invalid mining partition')
        training = split in ('train', 'mine')
        fine = cache.groups[split, 'fine']
        sources = fine + cache.groups[split, 'neg']
        dest = folder / (split + '.npz')
        if dest.exists():
            with np.load(dest) as saved_data:
                if saved_data['x'].shape[1:] != (pixels, pixels):
                    raise ValueError('Cache size changed. Use a separate output directory.')
            continue
        prior = None
        if proposals:
            with np.load(proposals / (split + '.npz')) as saved_data:
                prior = saved_data['rows']
                if len(sources) != len(prior) or len(fine) != int(saved_data['fine']):
                    raise ValueError('The saved proposals use a different partition')

        def collect(start):
            examples = []
            batch = sources[start : start + 48]
            pairs = [cache.frame(r) for r in batch]
            frames = np.stack([p[0] for p in pairs])
            rows = (
                model.run(frames, controls(len(batch), 1)).view('<i4')
                if prior is None
                else prior[start : start + len(batch)]
            )
            for k, (row, rec, (im, labels)) in enumerate(zip(rows, batch, pairs, strict=True)):
                idx = start + k
                rng = np.random.default_rng([713628, idx, len(sources)])
                bird = idx < len(fine)
                front = bird and pose.get(rec['id']) == 'front'
                if bird:
                    g = labels[0]
                    eyes = g[8:14].reshape(2, 3)
                    eyes = eyes[eyes[:, 2] > 0, :2]
                    if not g[14] or not len(eyes) or g[6] < 9:
                        continue

                def add(x, y, side, actual):
                    if side < 16 * 16:
                        return
                    xy = np.zeros((2, 3), dtype='f4')
                    box = np.zeros(3, dtype='f4')
                    valid = False
                    if bird:
                        uv = (eyes * 16.0 - [x, y]) / side
                        uv = uv[np.max(np.abs(uv), axis=1) < 0.46]
                        if not len(uv):
                            return
                        xy[: len(uv), :2] = uv
                        xy[: len(uv), 2] = 1
                        valid = g[0] <= x / 16 <= g[2] and g[1] <= y / 16 <= g[3]
                        if not valid:
                            return
                        box[:2] = (g[4:6] * 16 - [x, y]) / side
                        box[2] = g[6] * 16 / side
                    t = [int(valid), int(front), int(row[30] > 0), int(actual), idx, *xy.ravel(), *box, side]
                    examples.append((crop(im, x, y, side, pixels), t))

                if row[30] or row[79]:
                    cx, cy, size = head(row)
                    if size >= 16 * 16:
                        add(cx, cy, span(size), True)
                if training and bird:
                    for _ in range(12 if front else 1):
                        side = round(float(g[6]) * 16 * rng.uniform(1.23, 2.10))
                        xy = np.rint(g[4:6] * 16 + rng.normal(0, 0.115, 2) * side).astype(int)
                        add(*xy, side, False)
            return rows, examples

        saved, examples = [], []
        with ThreadPoolExecutor(workers) as pool:
            for rows, more in pool.map(collect, range(0, len(sources), 48)):
                saved.append(rows)
                examples.extend(more)
                if len(saved) % 160 == 0:
                    print(split, 'frames', len(saved) * 48, 'crops', len(examples), flush=True)
        x, t = zip(*examples, strict=True)
        t = np.array(t, 'f4')
        np.savez(dest, x=np.stack(x), t=t, rows=np.concatenate(saved), fine=len(fine))
        print(split, 'crops', len(x), 'front', int(t[:, 1].sum()), 'negative', int((t[:, 0] == 0).sum()), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--host', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=8)
    parser.add_argument('--pixels', type=int, choices=(32, 48), default=32)
    parser.add_argument('--proposals', type=Path, help='Reuse proposals on the same ordered cache')
    args = parser.parse_args()
    extract(args.out, args.host, args.workers, ('dev', 'mine', 'train', 'cal'), args.pixels, args.proposals)
