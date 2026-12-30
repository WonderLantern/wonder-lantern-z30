# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fit a spatial residual to the frozen be24 head using only train and mine."""

import json
import torch
import numpy as np
from sparse_data import OUT
import net_bird as nb
import usb_v2_check as usb
import v2_candidates as c
import v2_data as d
import tune_eye_xy as xy
import gate_metrics as gm


def features(eye, crops):
    layer = eye.steps[-1][2][0]
    a, h = nb._int_exec(eye, np.stack(crops), 2, [layer, 'head'], 256, 'cuda')
    x = a[:, :, 1:5, 1:5].permute(0, 2, 3, 1).reshape(len(crops), -1)
    return x, (h[:, :2, 2:4, 2:4].long().sum((2, 3)) + 2) >> 2


def train_data(cache, eye, extract=features):
    crops, labels = xy.train_pairs(cache)
    rng = np.random.default_rng(455)
    extra = []
    for row in cache.groups['train', 'fine']:
        g = np.asarray(row['gt'][0])
        if g[7] != 1 or max(g[10], g[13]) <= 0:
            continue
        pos = g[4:6] + rng.normal(0, 0.13, 2) * g[6]
        side = g[6] * 1.6 * rng.uniform(0.75, 1.3)
        box = np.rint(np.r_[pos, side] * 16).astype(int)
        if box[2] < 128:
            continue
        t = c.target(g, *box)
        if t is not None and max(t[2], t[5]) > 0:
            crops.append(c.crop(cache.raw(row), *box))
            extra.append(t)
    t = torch.cat([labels, torch.from_numpy(np.stack(extra))])
    x, base = extract(eye, crops)
    print('Eye crops', len(t), flush=True)
    return x, base, t


def evaluation(cache, eye, split, extract=features, correct=None):
    r = gm.Replay(split)
    rows = [row for src in d.SOURCES for row in cache.groups[split, src]]
    k = r.targeted()
    j = np.flatnonzero(k & r.hit & (r.v >= 128) & (r.eyes[:, :, 2] > 0).any(1))
    x, base = extract(eye, [c.crop(cache.frame(rows[r.i[i]])[0], *r.a[i, 6:9]) for i in j])
    np.testing.assert_array_equal(base, r.a[j, 10:12])

    def hits(w, b=None):
        delta = correct(x, w) if correct else ((x.int() @ w.T + b + 8192) >> 14)
        z = base + delta.clamp(-16, 16)
        pred = r.ex.copy()
        pred[j] = (r.a[j, 6:8] + np.trunc(r.a[j, 8:9] * (z.numpy() * 12 - 1530) / 2550)) / 16
        return r.score(k, r.good(pred))[-1]

    return r.score(k)[-1], hits


def main():
    torch.set_num_threads(3)
    torch.manual_seed(873)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    eye = usb.model('be24')
    x, base, labels = train_data(cache, eye)
    baseline, dev = evaluation(cache, eye, 'dev')
    x = x.float()
    mean = x.mean(0)
    w = torch.zeros(2, x.size(1), requires_grad=True)
    opt = torch.optim.AdamW([w], lr=0.00045)
    best = baseline, 0, w.detach().int(), torch.zeros(2, dtype=torch.int)
    eyes = labels[:, :6].reshape(-1, 2, 3)
    scale = labels[:, 8].exp() / 1.6
    for epoch in range(1, 25):
        for j in torch.randperm(len(x)).split(384):
            delta = ((x[j] - mean) / 32) @ w.T
            pred = ((base[j] + delta.clamp(-16, 16)) - 127.5) * (1.2 / 255)
            dist = torch.linalg.vector_norm(pred[:, None] - eyes[j, :, :2], dim=2) / scale[j, None]
            err = dist.masked_fill(eyes[j, :, 2] <= 0, 1e4).amin(1)
            loss = torch.sigmoid((err - 0.1) / 0.035).mean() + 0.25 * err.mean() + 0.00015 * delta.square().mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
        weights = (w.detach() * 512).round().clamp(-127, 127).int()
        bias = -(weights.float() @ mean).round().int()
        score = dev(weights, bias)
        if score > best[0]:
            best = score, epoch, weights, bias
            print('dev', epoch, score, baseline, flush=True)
    score, epoch, weights, bias = best
    np.savez(OUT / 'eye.npz', w=weights.numpy().astype(np.int8), b=bias.numpy())
    report = dict(epoch=epoch, dev=[baseline, score])
    for split in ('cal', 'test'):
        base, check = evaluation(cache, eye, split)
        report[split] = [base, check(weights, bias)]
    (OUT / 'eye.json').write_text(json.dumps(report, indent=2))
    print(report)


if __name__ == '__main__':
    main()
