# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Calibrate supplemental verification only on development and calibration data."""

import numpy as np
import torch
from field_data import OUT, KD
from train_p2_local import Local
import net_bird as nb
import dense_data as dd


def scores(model, x):
    h = (
        nb._int_exec(model, np.stack(x), 2, ['head'], 512, 'cuda')[0]
        .permute(0, 2, 3, 1)
        .reshape(-1, 16, 4)
        .numpy()
        .astype(int)
    )
    return (h[:, :, 3].sum(1) + 8) // 16, h[:, :, 0].max(1)


def cal(split, m):
    w = np.load(KD / 'guard' / (split + '_raw.npy')).astype(int)
    truth = dd.truth(split)
    im = dd.frames(split)
    patches = []
    rows = []
    primary = []
    bodies = []
    for i, ((src, gt), a) in enumerate(zip(truth, w, strict=True)):

        def crop(x, y):
            return im[i][np.arange(y - 16, y + 16).clip(0, 223)[:, None], np.arange(x - 16, x + 16).clip(0, 319)]

        def positive(x, y):
            if src == 'neg':
                return 0
            for l, t, r, b, *q in gt:
                if q[-1] and l <= x <= r and t <= y <= b:
                    return 1 if (r - l) * (b - t) < 40**2 else 2
            return -1

        idx, s, z, v, slot, context, local, action = a[72:80]
        if a[30] and not action % 2:
            for cx, cy, sz, ex, ey, b, g, vis in a[40 : 40 + a[30] * 8].reshape(-1, 8):
                x = (cx - 512 + 8) // 16
                y = (cy - 256 + 8) // 16
                bodies.append(crop(x, y))
                primary.append([positive(x, y), b, g, sz // 16, vis])
            continue
        if not local:
            continue
        x = idx // 4 % 40 * 8 + idx % 2 * 4 + 2
        y = idx // 160 * 8 + idx // 2 % 2 * 4 + 2
        g = local % 256
        p = local // 256
        dist = (x - 160) ** 2 + (y - 112) ** 2
        evidence = 3 * g + z + min(max(p - 100, 0), 45) + max(0, 84 - dist // 32) + min(max(v - 100, 0), 32)
        patches.append(crop(x, y))
        rows.append([positive(x, y), s, z, v, g, p, evidence, action % 2, i])
    v = np.column_stack([np.array(rows), *scores(m, patches)])
    d = np.column_stack([np.array(primary), *scores(m, bodies)])
    np.savez(OUT / (split + '_scores.npz'), rank=v, primary=d)
    print(
        split,
        'rejected small [label,s,z,v,g,peak,ev,accepted,i,new,eye]',
        v[(v[:, 0] == 1) & (v[:, 7] == 0)].tolist(),
        flush=True,
    )
    for k in (0, 1, 2):
        a = d[(d[:, 0] == k) & (d[:, 3] <= 40)]
        print('primary', k, len(a), np.percentile(a[:, 5], [0, 10, 25, 50, 90]))
    print('neg rank', np.percentile(v[v[:, 0] == 0, 9], [25, 50, 80, 90, 95, 98, 99, 100]))


if __name__ == '__main__':
    torch.set_num_threads(3)
    model = Local().eval().fuse()
    model.load_state_dict(torch.load(OUT / 'qat.pt', map_location='cpu', weights_only=True))
    for split in ['dev', 'cal']:
        cal(split, model)
