# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The stock faces, all candidates of the camera's hardware and our detector put together.

  python research/detect/face/fuse.py SET OUT.npz RUN [RUN ...]

OUT as for candidates.py. Boxes at the same place become one, with what each side says about it; a logistic
regression turns that into one score. It is fitted on four fifths of the pictures and scores the last fifth,
in turn. Recall is given at the stock detector's number of false alarms and at 25 and 40, for all faces and
by size; the range is that of the gain over stock when the pictures are drawn again (95 %).
"""
import argparse
import json
from pathlib import Path

import numpy as np

import candidates as cd
import inject_test as it
import screen_test as st

N, CX, CY, SIZE, STOCK, POINTS, LEVEL, OURS = range(8)
NONE = -6.0                                             # OURS where our detector has nothing


def places(stock, hardware, ours, areas, stock_ratio, our_ratio):
    """Rows (frame, cx, cy, size of the face, on the stock list, its points, hardware level or -1, our logit)."""
    out = []
    for n, area in enumerate(areas):
        rows = []

        def put(cx, cy, size, column, value):
            for r in rows:
                if np.hypot(r[CX] - cx, r[CY] - cy) < 0.5 * max(r[SIZE], size) and 0.5 < r[SIZE] / size < 2:
                    r[column] = max(r[column], value)
                    return r
            rows.append([n, cx, cy, size, 0, 0, -1, NONE])
            rows[-1][column] = value
            return rows[-1]
        for cx, cy, size, points in stock[n]:
            put(cx, cy, size / stock_ratio, STOCK, 1)[POINTS] = (points - 700) / 100
        for cx, cy, size, level in hardware[n]:
            put(cx, cy, size / stock_ratio, LEVEL, level)
        for cx, cy, size, score in ours[n]:
            if area[0] <= cx <= area[2] and area[1] <= cy <= area[3]:
                p = np.clip(score, 1e-4, 1 - 1e-4)
                put(cx, cy, size / our_ratio, OURS, np.log(p / (1 - p)))
        out += rows
    return np.array(out, float).reshape(-1, 8)


def fit(x, y):
    """Logistic regression by damped Newton steps: a function from rows to log-odds."""
    mean, spread = x.mean(0), x.std(0) + 1e-6

    def ready(z):
        return np.c_[(z - mean) / spread, np.ones(len(z))]
    x, w = ready(x), np.zeros(x.shape[1] + 1)

    def loss(w):
        return np.logaddexp(0, -(2 * y - 1) * (x @ w)).sum() + w @ w / 2
    for _ in range(60):
        p = 1 / (1 + np.exp(-np.clip(x @ w, -30, 30)))
        step, k = np.linalg.solve((x.T * (p * (1 - p))) @ x + np.eye(len(w)), x.T @ (p - y) + w), 1.0
        while loss(w - k * step) > loss(w) and k > 1e-6:
            k /= 2
        w = w - k * step
        if k * np.abs(step).max() < 1e-6:
            break
    return lambda z: ready(z) @ w


def fuse(rows, use, columns, truths, folds=5):
    """Per frame [(cx, cy, size, log-odds)] of the places USE, scored without their own picture's fifth."""
    x = np.c_[rows[:, columns], np.log(rows[:, SIZE]), rows[:, LEVEL] >= 0][:, :len(columns) + 1 + (LEVEL in columns)]
    kind, frame = np.full(len(rows), -1), rows[:, N].astype(int)
    first = 1e3 * rows[:, STOCK] + rows[:, OURS] + rows[:, LEVEL]
    for n in range(len(truths)):
        i = np.flatnonzero((frame == n) & use)
        i = i[np.argsort(-first[i], kind='stable')]
        if len(i):
            kind[i] = [k for _, k in st.judge([(*rows[j, CX:SIZE + 1], first[j]) for j in i], truths[n], 1.0)[0]]
    fold = (np.random.default_rng(0).permutation(len(truths)) % folds)[frame]
    out = [[] for _ in truths]
    for f in range(folds):
        known, asked = use & (fold != f) & (kind >= 0), np.flatnonzero(use & (fold == f))
        for j, s in zip(asked, fit(x[known], kind[known].astype(float))(x[asked])):
            out[frame[j]].append((*rows[j, CX:SIZE + 1], s))
    return out


def show(name, found, truths, base):
    rows, (false, had, of, _) = st.tally(found, truths)[0], st.numbers(base, -np.inf)
    line = f'{name:28}'
    for f in (false, 25, 40):
        _, got, _, parts = st.numbers(rows, st.level_for(rows, f))
        line += f'  {f}: {got / of:.1%} ' + '/'.join(f'{a / max(b, 1):.0%}' for a, b in parts)
    rng, gain = np.random.default_rng(0), []
    for _ in range(300):
        k = rng.integers(0, len(rows), len(rows))
        a, b = st.numbers([base[i] for i in k], -np.inf), [rows[i] for i in k]
        gain.append((st.numbers(b, st.level_for(b, a[0]))[1] - a[1]) / max(a[2], 1))
    print(line + '  against stock {:+.1%} to {:+.1%}'.format(*np.percentile(gain, (2.5, 97.5))), flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('set', type=Path)
    p.add_argument('out', type=Path)
    p.add_argument('runs', nargs='+')
    p.add_argument('--image', type=Path, default=cd.IMAGE)
    a = p.parse_args()
    raw, tables = np.load(a.out)['raw'], cd.Tables(a.image)
    results = [[it.parse(r.tobytes()) for r in frames] for frames in raw]
    pictures, truth = np.load(a.set / 'pictures.npy', mmap_mode='r'), json.loads((a.set / 'truth.json').read_text())
    images, truths, areas, stock, kept = it.prepare(pictures, truth, results)
    hardware = [cd.candidates(raw[n, -1].tobytes(), tables)[0] for n in kept]
    hardware = [cd.merge(h) if h is not None else [] for h in hardware]
    base = st.tally(stock, truths)[0]
    false, got, of, parts = st.numbers(base, -np.inf)
    print(f'{"stock":28}  {false}: {got / of:.1%} ' + '/'.join(f'{x / max(y, 1):.0%}' for x, y in parts))
    ratio = st.usual_ratio(stock, truths)
    for run in a.runs:
        ours = [[((x1 + x2) / 2, (y1 + y2) / 2, np.sqrt(max((x2 - x1) * (y2 - y1), 1e-6)), s) for x1, y1, x2, y2, s in f.tolist()]
                for f in st.network_boxes(np.stack(images), run)]
        rows = places(stock, hardware, ours, areas, ratio, st.usual_ratio([[d for d in f if d[3] > 0.5] for f in ours], truths))
        stocked, seen, own = rows[:, STOCK] > 0, rows[:, LEVEL] >= 0, rows[:, OURS] > NONE
        if run == a.runs[0]:
            show('stock + candidates', fuse(rows, stocked | seen, [STOCK, POINTS, LEVEL], truths), truths, base)
        show(f'stock + {run}', fuse(rows, stocked | own, [STOCK, POINTS, OURS], truths), truths, base)
        show(f'stock + candidates + {run}', fuse(rows, np.ones(len(rows), bool), [STOCK, POINTS, OURS, LEVEL], truths), truths, base)


if __name__ == '__main__':
    main()
