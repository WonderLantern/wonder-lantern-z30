# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Test hybrid AF with motion reversals, scale changes, cuts, and no AF hints."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import numpy as np

from hybrid_replay import DEFAULT, HERE, Replay, controls, measure


def sequence(image, truth):
    # Coordinates of the 320x224 input in the original annotated image.
    origin = np.array([191.5, 127.5])
    frames, labels = [], []
    for step, dx in enumerate([0, 2, 4, 7, 11, 14, 12, 9, 5, 1, -4, -9, -12, -14, -13, -10, -6, -1, 4, 10]):
        zoom = 1 + 0.006 * min(step, 20 - step)
        shift = np.array([dx, round(4 * np.sin(step * 0.52))])
        y, x = np.ogrid[:224, :320]
        col = np.rint((x - 159.5 - dx) / zoom + 159.5).astype(int).clip(0, 319)
        row = np.rint((y - 111.5 - shift[1]) / zoom + 111.5).astype(int).clip(0, 223)
        frames.append(image[row, col])
        t = dict(truth)
        if t['is_bird']:
            boxes = np.array(t['boxes'], float).reshape(-1, 2)
            eyes = np.array(t['eyes'], float).reshape(-1, 3)
            t['boxes'] = ((boxes - origin) * zoom + origin + shift).reshape(-1, 4).tolist()
            eyes[:, :2] = (eyes[:, :2] - origin) * zoom + origin + shift
            t['eyes'] = eyes.tolist()
            t['scale'] *= zoom
        labels.append(t)
    frames += [np.full_like(image, 119)] * 2
    labels += [dict(is_bird=False)] * 2
    return np.stack(frames), labels


def evaluate(runtime, group, workers):
    path = HERE / 'data' / ('inject_' + group)
    images = np.load(path / 'pictures.npy', mmap_mode='r')[:, 16:240, 32:352]
    truth = json.loads((path / 'truth.json').read_text())

    def evaluate_one(i):
        frames, labels = sequence(images[i], truth[i])
        meta = controls(len(frames), len(frames))
        full = runtime.run(frames, meta, False)
        trial = runtime.run(frames, meta)
        a, b = [measure(labels[:-2], w[:-2]) for w in (full, trial)]
        local = trial[:-2, 0]
        return np.array(
            [
                len(a),
                int(local.any()),
                local.sum(),
                trial[-2:, 30].sum(),
                *a.sum(0),
                *b.sum(0),
                *(b > a).sum(0),
                *(b < a).sum(0),
            ],
            dtype=int,
        )

    def include(t):
        if group == 'bird':
            return not t['is_bird']
        x, y, r, b = t['boxes'][0]
        return group != 'eyes' or (r - x) * (b - y) >= 80**2

    ids = [i for i, t in enumerate(truth) if include(t)]
    with ThreadPoolExecutor(workers) as pool:
        total = np.stack(list(pool.map(evaluate_one, ids))).sum(0).tolist()
    return dict(
        sources=len(ids),
        frames=total[0],
        sources_with_local=total[1],
        local=total[2],
        detections_after_cut=total[3],
        metrics=['bird', 'eye10', 'false_image', 'wrong_subject'],
        full=total[4:8],
        hybrid=total[8:12],
        gained=total[12:16],
        lost=total[16:20],
    )


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=DEFAULT, help='Compiled hybrid replay directory')
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    runtime = Replay(args.out)
    results = {}
    for group in ['eyes', 'tiny_eyes', 'bird', 'p2_field', 'rank_holdout']:
        results[group] = evaluate(runtime, group, args.workers)
        print(group, results[group], flush=True)
        (args.out / 'stress.json').write_text(json.dumps(results, indent=2))
