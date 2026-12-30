# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay the exact cascade, including the two-output budget and background checks."""

import json
import numpy as np
from eval_sparse import Sparse
from body_data import OUT


def run(split, fast=True, one=False, skip=False):
    r = Sparse(split)
    guard = np.load(OUT / 'guard.npz')
    f = np.load(OUT / (split + '_guard.npz'))
    z = np.zeros(len(r.i), np.int32)
    z[f['ids']] = f['x'] @ guard['w'] + guard['b']
    body = np.load(OUT / (split + '_score.npy')).astype(int)
    primary = r.base & ((z >= -314573) | (r.s >= 138) | (r.g >= 180)) & ((r.size > 40) | (body >= 116) | (r.g >= 150))
    if fast:
        primary |= r.base & (r.size >= 160) & (r.g >= 150)
    if skip:
        assert one
        h = np.load(OUT / (split + '_pupil.npz'))
        peak = np.zeros(len(primary), dtype=int)
        peak[h['idx']] = h['raw'][:, 0].reshape(-1, 16).max(axis=1)
        rows = np.flatnonzero(r.tried)
        pairs = np.diff(r.i[rows]) == 0
        first, second = rows[:-1][pairs], rows[1:][pairs]
        delta = r.a[first, 6:8] - r.a[second, 6:8]
        close = 64 * (delta * delta).sum(1) < 9 * r.a[first, 4] * r.a[first, 5]
        early = primary[first] & (r.size[first] >= 80) & (r.size[second] >= 80) & close
        early &= (peak[first] >= 116) & (r.v[first] >= 150) & (r.s[first] - r.s[second] >= 14)
        primary[second[early]] = False
    if one:
        assert fast
        ids = np.flatnonzero(primary)
        adjacent = np.diff(r.i[ids]) == 0
        a, b = ids[:-1][adjacent], ids[1:][adjacent]
        dist = np.linalg.norm(r.xy[b] - r.xy[a], axis=1)
        primary[b[(dist <= np.maximum(r.size[a], r.size[b]) * 0.25) & (r.v[b] < 168)]] = False
    support = np.bincount(r.i[primary], minlength=r.n)
    extra = 2 * (r.s - 120) + r.logits // 2048
    lower = (r.size <= 48) & (r.s >= 111) & (r.s < 126) & (r.logits >= 0) & (extra >= -4)
    selected = primary.copy()
    penalty = np.where(support[r.i] > 0, 140, 156)
    if one:
        small = np.bincount(r.i[primary & (r.size <= 56)], minlength=r.n)[r.i] > 0
        used = support[r.i]
        pool = lower & (r.s >= 117) & (used < 2) & (r.logits >= np.where(used > 0, 2048, 8192))
        j = np.flatnonzero(pool)
        j = j[np.unique(r.i[j], return_index=True)[1]]
        score = body + extra
        single = (score >= 156) | ((extra >= 15) & (body >= 128) & (score >= 144) & (r.logits >= 7 * 2048))
        accepted = np.where(used > 0, score >= np.where(small, 134, 148), single) & (body >= 56)
        selected[j] = accepted[j]
    else:
        for j in np.flatnonzero(lower & (body + extra >= penalty) & (body >= 56)):
            if support[r.i[j]] < 2:
                selected[j] = True
                support[r.i[j]] += 1
    secondary = selected & ~primary
    r.xy[secondary] = r.a[secondary, 2:4] / 16
    # A rescued detection uses its body centre, not the be24 head centre.
    for row in np.flatnonzero(secondary):
        src, boxes = r.truth[r.i[row]]
        x, y = r.xy[row]
        r.bins[row] = -1
        r.hit[row] = False
        for l, t, right, bottom, *fields in boxes:
            if fields[-1] > 0 and l <= x <= right and t <= y <= bottom:
                r.hit[row] = True
                if src == 'wild':
                    r.bins[row] = np.searchsorted([40, 80], np.sqrt((right - l) * (bottom - t)), side='right')
                break
    r.ex = np.load(OUT / (split + '_xy.npy'))
    r.eye = r.good(r.ex) & primary
    report = r.metrics(selected, [])
    report.pop('added_crops')
    report['guard_rejected'] = int((r.base & ~primary).sum())
    report['body_only'] = int(secondary.sum())
    report['negative_boxes'] = int((selected & r.neg).sum())
    report['base_negative_boxes'] = int((r.base & r.neg).sum())
    report['pupil_calls'] = int((primary & (r.v >= 128)).sum())
    if skip:
        report['skipped_crops'] = int(early.sum())
    if one:
        report['rescue_calls'] = len(j)
        if split == 'test':
            base = Sparse(split)
            scales = np.array(
                [
                    np.sqrt((g[0][2] - g[0][0]) * (g[0][3] - g[0][1]))
                    if s == 'fine' and g[0][14] > 0 and max(g[0][10], g[0][13]) > 0
                    else -1
                    for s, g in r.truth
                ]
            )
            for name, lo, hi in [('small', 0, 40), ('medium', 40, 80), ('large', 80, np.inf)]:
                mask = (scales >= lo) & (scales < hi)
                report[name + '_eyes'] = dict(
                    visible=int(mask.sum()),
                    base=len(np.unique(base.i[base.base & base.eye & mask[base.i]])),
                    current=len(np.unique(r.i[primary & r.eye & mask[r.i]])),
                )
    return report, r, primary, secondary, body


if __name__ == '__main__':
    for mode in ['one', 'skip']:
        results = {}
        for split in ['dev', 'cal', 'hw', 'test']:
            results[split] = run(split, one=True, skip=mode == 'skip')[0]
            print(mode, split, results[split])
        (OUT / f'cascade_{mode}.json').write_text(json.dumps(results, indent=2))
