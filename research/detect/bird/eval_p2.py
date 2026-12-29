# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Evaluate P2 without changing the legacy detector's accepted primary boxes."""

import json
import math
import numpy as np
from p2_data import OUT
from eval_body import run
import inject_eyes


def det(r, j, primary, body):
    t = r.a[j]
    size = math.isqrt(int(4 * t[4] * t[5]))
    if primary and t[9] >= 110:
        scale = round(1024 * math.exp(1.6 * t[15] / 255 - 0.8))
        size = ((t[8] * scale) >> 10) * 10 // 16
    return np.r_[
        (r.xy[j] + [32, 16]) * 16,
        np.clip(size, 256, 2880),
        (r.ex[j] + [32, 16]) * 16 if primary else [0, 0],
        r.s[j],
        r.g[j] if primary else body[j],
        int(primary and r.v[j] >= 128),
    ].astype(int)


def results(split):
    _, r, k, e, body = run(split, one=True)
    preds = [[] for _ in r.truth]
    for mask, primary in [(k, True), (e, False)]:
        for j in np.flatnonzero(mask):
            preds[r.i[j]].append(det(r, j, primary, body))
    primary = np.bincount(r.i[k], minlength=r.n)
    f = np.load(OUT / (split + '_12.npz'))
    x, y, size, s, rank = f['props'].T
    g, peak = f['g'], f['peak']
    idx = np.arange(r.n)
    raw = np.load(OUT / (split + '_out.npy'))[:, :12]
    unique = (raw[idx, rank, :4] == s[:, None]).sum(1) == 1
    high = np.load(OUT / (split + '.npz'))['s'][:, 0] >= 116
    score = g + 2 * (s - 120) + np.clip(32 - size, 0, 16)
    accept = (s >= 120) & (size <= 32) & (score >= 180) & (g >= 160) & unique & ((rank < 2) | (peak >= 130))
    traces = np.zeros((r.n, 4), int)
    eye = f['fine']
    for i, items in enumerate(preds):
        # Refine small, eye-less birds without replacing an existing eye.
        if primary[i] and not any(not d[7] and d[2] <= 48 * 16 for d in items):
            continue
        if not high[i]:
            if not primary[i]:
                items.clear()
            continue
        traces[i, 0] = int(s[i]) + 256 * int(rank[i])
        traces[i, 1] = int(x[i] + 256 * y[i] + 65536 * size[i])
        xy = np.array([x[i] + 32, y[i] + 16]) * 16
        use = (s[i] >= 120 and size[i] <= 32 and unique[i]) or (items and s[i] >= 127 and size[i] <= 44)
        if not use:
            if not primary[i]:
                items.clear()
            continue
        traces[i, 2] = g[i] + 256 * peak[i]

        def agrees(d):
            return ((d[:2] - xy) ** 2).sum() <= (size[i] * 8) ** 2

        if not primary[i]:
            keep = items and s[i] >= 127 and (g[i] >= 144 or s[i] >= 132) and size[i] <= 44 and agrees(items[0])
            if not keep:
                items.clear()
                if accept[i]:
                    items.append(np.r_[xy, max(256, size[i] * 16), 0, 0, s[i], g[i], 0])
        if peak[i] >= 120 and g[i] >= 144:
            for d in items:
                if not d[7] and d[2] <= 48 * 16 and agrees(d):
                    d[3:5] = eye[i] + [512, 256]
                    d[7] = 1
                    traces[i, 3] = 1
                    break
    return r, preds, traces


def measure(split, replay=results):
    r, preds, traces = replay(split)
    bins = np.zeros((3, 2), int)
    eyes = np.zeros((3, 4), int)
    fp = boxes = hit = 0
    errors = []
    for (src, gt), items in zip(r.truth, preds, strict=True):
        if src == 'neg':
            fp += bool(items)
            boxes += len(items)
            continue
        matched = set()
        error = 999.0
        for d in items:
            x, y = d[:2] / 16 - [32, 16]
            for j, t in enumerate(gt):
                l, u, right, b = t[:4]
                if not (t[14] > 0 and l <= x <= right and u <= y <= b):
                    continue
                if src == 'fine' and d[7]:
                    for ex, ey, vis in np.reshape(t[8:14], (2, 3)):
                        if vis > 0:
                            error = min(error, np.linalg.norm(d[3:5] / 16 - [32 + ex, 16 + ey]) / max(t[6], 1))
                if j not in matched:
                    matched.add(j)
                    break
        if src == 'wild' or split in ('tiny', 'field', 'fresh'):
            hit += bool(matched)
        if src == 'fine':
            errors.append(float(error))
        for j, t in enumerate(gt):
            if not t[14]:
                continue
            group = np.searchsorted([40, 80], np.sqrt((t[2] - t[0]) * (t[3] - t[1])), side='right')
            if src == 'wild' or split in ('tiny', 'field', 'fresh'):
                bins[group] += [j in matched, 1]
            if src == 'fine' and max(t[10], t[13]) > 0:
                eyes[group] += [error <= 0.05, error <= 0.1, error <= 0.15, 1]
    result = dict(
        boxes=bins.tolist(),
        fp=fp,
        negative_boxes=boxes,
        hits=hit,
        eyes=eyes.tolist(),
        calls=(traces != 0).sum(0).tolist(),
    )
    if split == 'test':
        ids = [t['index'] for t in json.loads((inject_eyes.ROOT / 'truth.json').read_text())]
        a = np.array(errors)[ids]
        result['subset'] = [int((a <= v).sum()) for v in [0.05, 0.1, 0.15]]
    return result


if __name__ == '__main__':
    report = {}
    for split in ['dev', 'cal', 'hw', 'test']:
        report[split] = measure(split)
        print(split, report[split])
    (OUT / 'metrics.json').write_text(json.dumps(report, indent=2))
