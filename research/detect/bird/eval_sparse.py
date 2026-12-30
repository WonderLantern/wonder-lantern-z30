# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Integer replay with one optional rescue in an unused refinement slot."""

import json
import numpy as np
from train_sparse import predict, OUT
from gate_metrics import Replay


class Sparse(Replay):
    def __init__(self, split, ranks=6):
        data = np.load(OUT / (split + '.npz'))
        a = data['a']
        avg = (data['heads'].astype(int).sum((2, 3)) + 2) >> 2
        super().__init__(split, np.column_stack([a[:, :10], avg]), OUT)
        small = self.size <= 40
        self.base = self.targeted() & (a[:, 10] < 2)
        self.tried = (a[:, 10] < 2) & (self.s >= np.where(small, 126, 128))
        self.free = np.bincount(self.i[self.tried], minlength=self.n)[self.i] < 2
        self.free &= a[:, 10] < ranks
        self.logits = predict(data['x'], np.load(OUT / 'sparse.npz'))
        self.negatives = sum(t[0] == 'neg' for t in self.truth)

    def best(self, limit, floor):
        valid = (self.size <= limit) & (self.s >= floor) & (self.s < 126) & self.free
        ids = np.flatnonzero(valid)
        order = ids[np.argsort(-self.logits[ids], kind='stable')]
        return order[np.unique(self.i[order], return_index=True)[1]]

    def run(self, limit, floor, cut, gate):
        ids = self.best(limit, floor)
        extra = ids[self.logits[ids] >= cut]
        keep = self.base.copy()
        keep[extra] = self.g[extra] >= gate
        return keep, extra

    def metrics(self, keep, extra):
        fp, hits, _, _, _, eye = self.score(keep)
        return dict(
            fp=fp,
            negatives=self.negatives,
            hits=hits,
            eligible=self.wild,
            boxes=self.boxes(keep),
            eyes=eye,
            visible=self.visible,
            frames=self.n,
            base_crops=int(self.tried.sum()),
            added_crops=len(extra),
        )

    def choose(self):
        base_fp = self.score(self.base)[0]
        used = np.zeros(self.n, bool)
        used[self.i[self.base & self.neg]] = True
        best = None
        for limit in [40, 48, 56]:
            for floor in [106, 112, 118]:
                ids = self.best(limit, floor)
                for cut in range(6000, 26001, 1000):
                    q = ids[self.logits[ids] >= cut]
                    if len(q) > self.n * 0.05:
                        continue
                    for gate in [56, 100, 140, 180, 220]:
                        j = q[self.g[q] >= gate]
                        fp = (self.neg[j] & ~used[self.i[j]]).sum()
                        if fp > self.negatives * 0.005:
                            continue
                        k = self.base.copy()
                        k[j] = True
                        f, hit, small, mid, large, eyes = self.score(k)
                        assert f == base_fp + fp
                        key = (4 * small + hit + eyes / 10 - fp * 0.25 - len(q) / 100, -fp, -len(q))
                        if best is None or key > best[0]:
                            best = key, (limit, floor, cut, gate)
        return best[1]


if __name__ == '__main__':
    report = {}
    for split in ['dev', 'cal', 'hw', 'test']:
        r = Sparse(split)
        if split == 'dev':
            report['params'] = params = r.choose()
            print('chosen', params)
        report[split] = dict(base=r.metrics(r.base, []), sparse=r.metrics(*r.run(*params)))
        print(split, report[split], flush=True)
    (OUT / 'report.json').write_text(json.dumps(report, indent=2))
