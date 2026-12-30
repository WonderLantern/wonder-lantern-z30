# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import numpy as np
import torch
import v2_data as d
import v2_candidates as c
from usb_v2_check import model
import net_bird as nb


def evaluate(split):
    rows, crops = [], []
    neg = wild = visible = 0
    for i, (r, im, g, ds) in enumerate(c.replay(s1, cache, split, None, True)):
        src = r['src']
        neg += int(src == 'neg')
        wild += int(src == 'wild' and (g[:, 14] > 0).any())
        visible += int(src == 'fine' and g[0, 14] > 0 and max(g[0, 10], g[0, 13]) > 0)
        for q in ds[:2]:
            crops.append(c.crop(im, *q[5:8]))
            rows.append((i, src, g, q))
    preds = nb.int_forward_bird_eye(s2, np.stack(crops))
    rec = []
    for (i, src, g, q), p in zip(rows, preds):
        x, y, s = np.array(q[5:8]) / 16
        xy = np.array(q[1:3]) / 16 if q[8] < 110 else np.array([x, y]) + s * p[3:5]
        ok = c.inside(g, *xy).any()
        err = 100.0
        if ok and src == 'fine' and p[2] >= 0:
            e = g[0, 8:14].reshape(2, 3)
            if (e[:, 2] > 0).any():
                err = np.linalg.norm(e[e[:, 2] > 0, :2] - ([x, y] + s * p[:2]), axis=1).min() / g[0, 6]
        rec.append((i, q[0], round((p[6] + 8) * 255 / 16), src == 'neg', ok and src == 'wild', err <= 0.1))
    a = np.array(rec)

    def score(t, u):
        b = a[(a[:, 1] >= t) & (a[:, 2] >= u)]
        fp, hits, eyes = [len(set(b[b[:, j] > 0, 0])) for j in [3, 4, 5]]
        return (hits / wild + eyes / visible if fp / neg <= 0.03 else -1, hits, eyes, -fp, t, u)

    print(split, wild, visible, neg, 'original', score(132, 100), flush=True)
    if split == 'dev':
        best = max(score(t, u) for t in range(96, 149, 2) for u in range(80, 231, 2))
        print('candidate', best, flush=True)
        return best[-2:]
    print('validation', score(*cut), flush=True)


if __name__ == '__main__':
    torch.set_num_threads(3)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    s1 = model('b7m_320').cuda()
    s2 = model('be24').cuda()
    cut = evaluate('dev')
    evaluate('cal')
