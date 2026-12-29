# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Score integer outputs. COCO has no eye truth."""

import json
from pathlib import Path
import numpy as np

ROOT = Path(__file__).parent / 'runs_v2/targeted'


class Replay:
    def __init__(self, name, a=None, root=None):
        folder = root or ROOT
        if a is None:
            a = np.load(folder / (name + '.npy'))
        self.a = a
        self.truth = json.loads((folder / (name + '.json')).read_text())
        self.i = a[:, 0]
        self.s = a[:, 1]
        self.g = a[:, 16]
        self.v = a[:, 12]
        self.size = np.sqrt(a[:, 4] * a[:, 5]) / 8
        self.xy = (
            np.where(a[:, 9:10] >= 110, a[:, 6:8] + np.trunc(a[:, 8:9] * (a[:, 13:15] * 10 - 1275) / 2550), a[:, 2:4])
            / 16
        )
        self.ex = (a[:, 6:8] + np.trunc(a[:, 8:9] * (a[:, 10:12] * 12 - 1530) / 2550)) / 16
        truth = self.truth
        self.i = self.i.astype(int)
        self.n = len(truth)
        self.neg = np.array([truth[i][0] == 'neg' for i in self.i])
        self.hit = np.zeros(len(a), bool)
        self.bins = np.full(len(a), -1)
        self.eyes = np.zeros((len(a), 2, 3))
        self.scale = np.ones(len(a))
        self.visible = 0
        self.wild = 0
        for i, (src, gs) in enumerate(truth):
            lo, hi = np.searchsorted(self.i, [i, i + 1])
            if src == 'fine':
                t = gs[0]
                self.visible += int(t[14] > 0 and max(t[10], t[13]) > 0)
                self.eyes[lo:hi] = np.reshape(t[8:14], (2, 3))
                self.scale[lo:hi] = max(1, t[6])
            if src == 'wild':
                self.wild += int(any(t[14] > 0 for t in gs))
            for j in range(lo, hi):
                x, y = self.xy[j]
                for t in gs:
                    l, u, r, b = t[:4]
                    if t[14] > 0 and l <= x <= r and u <= y <= b:
                        self.hit[j] = True
                        if src == 'wild':
                            self.bins[j] = np.searchsorted([40, 80], np.sqrt((r - l) * (b - u)), side='right')
                        break
        self.eye = self.good(self.ex)

    def good(self, ex):
        return (
            self.hit
            & (self.v >= 128)
            & (
                (np.linalg.norm(ex[:, None] - self.eyes[:, :, :2], axis=2) <= self.scale[:, None] * 0.1)
                & (self.eyes[:, :, 2] > 0)
            ).any(1)
        )

    def score(self, k, eye=None):
        return tuple(
            len(np.unique(self.i[k & z]))
            for z in [
                self.neg,
                self.bins >= 0,
                self.bins == 0,
                self.bins == 1,
                self.bins == 2,
                self.eye if eye is None else eye,
            ]
        )

    def baseline(self):
        return (self.s >= 132) & (self.g >= 100)

    def targeted(self):
        small = self.a[:, 4] * self.a[:, 5] <= 320**2
        return (
            ((self.s >= 126) & small & (self.g >= 56))
            | ((self.s >= 132) & (self.g >= 120))
            | ((self.s >= 128) & (self.g >= 180))
        )

    def boxes(self, k):
        seen = set()
        counts = [0, 0, 0]
        for j in np.flatnonzero(k):
            i = self.i[j]
            src, boxes = self.truth[i]
            if src != 'wild':
                continue
            x, y = self.xy[j]
            for n, t in enumerate(boxes):
                l, u, r, b = t[:4]
                if (i, n) not in seen and t[14] > 0 and l <= x <= r and u <= y <= b:
                    seen.add((i, n))
                    counts[np.searchsorted([40, 80], np.sqrt((r - l) * (b - u)), side='right')] += 1
                    break
        return counts


if __name__ == '__main__':
    for split in ['dev', 'cal', 'test', 'hw']:
        r = Replay(split)
        print(split, 'eligible wild', r.wild, 'visible', r.visible, 'negative', sum(t[0] == 'neg' for t in r.truth))
        for name, k in [('baseline', r.baseline()), ('targeted', r.targeted())]:
            print(name, 'FP, hits, small/mid/large boxes, correct eyes:', r.score(k)[:2], r.boxes(k), r.score(k)[-1])
        if split == 'hw':
            raw = np.load(Path(__file__).parent / 'data/results/bird_v2_hw250.npz')['raw'][:, -1].copy().view('<u4')
            for i, w in enumerate(raw):
                rows = np.flatnonzero((r.i == i) & r.baseline())
                assert len(rows) == w[30]
                for j, row in enumerate(rows):
                    x, y = (r.xy[row] + [32, 16]) * 16
                    assert tuple(w[40 + j * 8 : 42 + j * 8]) == (x, y)
            print('Baseline candidate count and center match camera for all 250 images')
