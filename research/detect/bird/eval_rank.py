# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Integer replay with stable listwise ranking, one verifier and optional eye refinement."""

import json
import numpy as np
import torch
from rank_data import OUT, SPLITS
from export_rank import VERIFIER
from eval_dense import baseline
import dense_data as dd
from body_data import crop
from body_eval import model
from train_pupil import Pupil
from eval_p2 import measure
import net_bird as nb


def candidates(split):
    f = np.load(OUT / (split + '.npz'))
    p = f['props']
    h = np.load(OUT / f'{split}_{VERIFIER}.npy').astype(int)
    rank = np.load(OUT / f'{split}_rank.npy').astype(int)
    loc = np.arange(16)
    grid = np.stack([loc % 4 * 2 - 3, loc // 4 * 2 - 3], 1)
    at = h[:, :, :, 0].argmax(2)
    hit = h[np.arange(len(p))[:, None], np.arange(4), at]
    g = (h[:, :, :, 3].sum(2) + 8) // 16
    delta = hit[:, :, 1:3] * 4 - 510 + grid[at] * 255
    eye = p[:, :, :2] * 16 + np.trunc(delta * 512 / 2040).astype(int)
    return p, rank, g, hit[:, :, 0], eye


def results(split, *, choices=4, cutoff=688):
    r, items = baseline(split)
    p, rank, gates, peaks, eyes = candidates(split)
    trace = np.zeros((len(p), 8), int)
    refine = []
    for i, ds in enumerate(items):
        slots = [d for d in ds if not d[7] and d[2] <= 768]
        if ds and not slots:
            continue
        s = p[i, :, 2]
        if not ds and s[0] < 117:
            continue
        scores = rank[i, :, 0] + 2 * s
        scores[choices:] = -1
        xy = p[i, :, :2] * 16 + [512, 256]
        d = None
        if slots:
            distance = np.stack([((xy - t[:2]) ** 2).sum(1) for t in slots])
            scores = np.where(distance.min(0) <= 192**2, scores, -1)
            if scores.max() < 0:
                continue
        a = scores.argmax()
        if slots:
            d = slots[distance[:, a].argmin()]
        x, y, s, old, j = p[i, a]
        z, vis = rank[i, a, :2]
        trace[i, :6] = [j, s, z, vis, a, int(scores[a])]
        if d is None and (s < 117 or z + s < 242):
            continue
        g, peak = gates[i, a], peaks[i, a]
        trace[i, 6] = g + peak * 256
        if d is None:
            dist = (x - 160) ** 2 + (y - 112) ** 2
            score = 3 * g + z + min(45, max(0, peak - 100)) + max(0, 84 - dist // 32) + min(32, max(0, vis - 100))
            if score < cutoff or g < 132:
                continue
            d = np.r_[xy[a], 384, 0, 0, s, g, 0]
            ds.append(d)
            trace[i, 7] = 1
        if peak >= 107 and g >= 121:
            refine.append((i, d, eyes[i, a]))
            trace[i, 7] += 2
    if refine:
        pics = dd.frames(split)
        x = np.stack([crop(pics[i], u, v, 128, 16) for i, _, (u, v) in refine])
        t = (
            nb._int_exec(model(Pupil, 'pupil_qat.pt'), x, 2, ['head'], 512, 'cuda')[0]
            .permute(0, 2, 3, 1)
            .reshape(-1, 16, 4)
            .numpy()
            .astype(int)
        )
        loc = np.arange(16)
        grid = np.stack([loc % 4 * 2 - 3, loc // 4 * 2 - 3], 1)
        a = (t[:, :, 0] - 10 * ((grid**2).sum(1) - 2) // 8).argmax(1)
        best = t[np.arange(len(t)), a]
        diff = best[:, 1:3] * 4 - 510 + grid[a] * 255
        offsets = np.trunc(diff * 384 / 8160).astype(int) * (best[:, :1] >= 96)
        for (_, d, eye), delta in zip(refine, offsets, strict=True):
            d[3:5] = eye + delta + [512, 256]
            d[7] = 1
    return r, items, trace


if __name__ == '__main__':
    torch.set_num_threads(3)
    report = {}
    for split in SPLITS:
        if split in ('train', 'mine'):
            continue
        v = measure(split, results)
        report[split] = v
        print(split, v, flush=True)
    (OUT / 'metrics.json').write_text(json.dumps(report, indent=2))
