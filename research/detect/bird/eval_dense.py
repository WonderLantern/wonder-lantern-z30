# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Reference implementation of the full-frame dense detection and native eye cascade."""

from types import SimpleNamespace
import json
import numpy as np
import torch
import eval_p2
from dense_data import OUT, EXTRA, truth
from export_dense import WIDTH


def baseline(split):
    if split not in EXTRA:
        return eval_p2.results(split)[:2]
    raw = np.load(f'data/results/{split}_p2.npz')['raw'][:, -1].copy().view('<u4')
    items = [[w[40 + j * 8 : 48 + j * 8].view('<i4').astype(int) for j in range(int(w[30]))] for w in raw]
    return SimpleNamespace(n=len(raw), truth=truth(split)), items


def results(split):
    r, items = baseline(split)
    a = np.load(OUT / f'{split}_{WIDTH}_32.npz')
    props, gates, peaks, eyes = a['props'], a['g'], a['peak'], a['fine']
    traces = np.zeros((r.n, 4), int)
    for i, ds in enumerate(items):
        x, y, s, j = props[i]
        traces[i, :2] = [j, s]
        if s < 119:
            continue
        xy = np.array([x + 32, y + 16]) * 16
        d = next((d for d in ds if not d[7] and d[2] <= 768 and ((d[:2] - xy) ** 2).sum() <= 192**2), None)
        if ds and d is None:
            continue
        g, peak = gates[i], peaks[i]
        traces[i, 2] = g + 256 * peak
        if not ds:
            r2 = (x - 160) ** 2 + (y - 112) ** 2
            if g < 176 and not (r2 <= 48**2 and g >= 160 and peak + g >= 278):
                continue
            d = np.r_[xy, 384, 0, 0, s, g, 0]
            ds.append(d)
            traces[i, 3] = 1
        if peak >= 108 and g >= 132:
            d[3:5] = eyes[i] + [512, 256]
            d[7] = 1
            traces[i, 3] += 2
    return r, items, traces


if __name__ == '__main__':
    torch.set_num_threads(3)
    report = {}
    for split in ['hw', 'dev', 'cal', 'test', 'field', 'tiny']:
        report[split] = eval_p2.measure(split, results)
        print(split, report[split], flush=True)
    (OUT / 'metrics.json').write_text(json.dumps(report, indent=2))
