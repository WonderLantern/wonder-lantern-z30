# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Separate small-bird proposal coverage from later rejections on the fixed camera set."""

import csv
from collections import Counter
import numpy as np
from eval_body import OUT, run
from eval_sparse import Sparse
from inject_bird import OUT_NPZ, parse_result


def outputs(name):
    return [parse_result(x[-1].tobytes())['dets'] for x in np.load(OUT_NPZ.with_name(name + '.npz'))['raw']]


def match(boxes, dets):
    seen = set()
    for d in dets:
        for n, (l, t, r, b, *_) in enumerate(boxes):
            if n not in seen and l <= d['cx'] - 32 <= r and t <= d['cy'] - 16 <= b:
                seen.add(n)
                break
    return seen


def audit():
    base = Sparse('hw')
    rows = []
    methods = [outputs(name) for name in ['bird_body_control', 'bird_body_one_hw250', 'bird_body_skip_hw250']]
    for i, (src, boxes) in enumerate(base.truth):
        if src != 'wild':
            continue
        outputs_here = [match(boxes, m[i]) for m in methods]
        for n, (l, t, r, b, *_) in enumerate(boxes):
            size = np.sqrt((r - l) * (b - t))
            m = (base.i == i) & (base.s >= 117)
            x, y = (base.a[:, 2:4] / 16).T
            body = m & (x >= l) & (x <= r) & (y >= t) & (y <= b)
            x, y = base.xy.T
            head = m & base.tried & (x >= l) & (x <= r) & (y >= t) & (y <= b)
            prev, one, skip = [int(n in z) for z in outputs_here]
            why = 'hit' if skip else 'filtered_or_competing' if (head | body).any() else 'no_center'
            rows.append(
                dict(
                    frame=i,
                    box=n,
                    scale_px=round(size, 3),
                    size_bin=['small', 'medium', 'large'][np.searchsorted([40, 80], size, side='right')],
                    base=prev,
                    body_one=one,
                    body_skip=skip,
                    reason=why,
                    max_score=int(base.s[head | body].max(initial=0)),
                )
            )
    with (OUT / 'proposals.csv').open('w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    for key in ['small', 'medium', 'large']:
        print(
            key, Counter((r['base'], r['body_one'], r['body_skip'], r['reason']) for r in rows if r['size_bin'] == key)
        )
    for skip, field in [(False, 'body_one'), (True, 'body_skip')]:
        counts = run('hw', one=True, skip=skip)[0]['boxes']
        assert counts == [sum(r[field] for r in rows if r['size_bin'] == key) for key in ['small', 'medium', 'large']]


if __name__ == '__main__':
    audit()
