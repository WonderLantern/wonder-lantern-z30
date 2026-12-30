# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Sparse MLP over 3x3 neighbours on all three frozen detector levels."""

import json
import numpy as np
import torch
from torch import nn
from sparse_data import OUT, WIDTH


def data(split):
    ds = np.load(OUT / (split + '.npz'))
    a = ds['a']
    truth = json.loads((OUT / (split + '.json')).read_text())
    label = np.zeros(len(a), dtype=np.float32)
    enabled = np.ones(len(a), dtype=bool)
    for j, (idx, score, x, y, w, h, *_) in enumerate(a):
        src, boxes = truth[idx]
        if src == 'neg':
            continue
        for l, t, r, b, *fields in boxes:
            if l - 3 <= x / 16 <= r + 3 and t - 3 <= y / 16 <= b + 3:
                enabled[j] = False
                area = (r - l) * (b - t)
                if (
                    fields[-1] > 0
                    and l <= x / 16 <= r
                    and t <= y / 16 <= b
                    and area <= 64**2
                    and 0.16 * area <= w * h / 64 <= 6.25 * area
                ):
                    label[j] = 1
                    enabled[j] = True
                    break
    keep = enabled & (a[:, 4] * a[:, 5] <= 448**2) & (a[:, 1] >= 106) & (a[:, 1] <= 145)
    return torch.from_numpy(ds['x'][keep]).float(), torch.from_numpy(label[keep])


def integer(net, center):
    a, b = net[1], net[4]
    w = (a.weight.detach() * 512).round().clamp(-127, 127)
    bias = (a.bias.detach() * 16384 - w @ center).round()
    v = (b.weight.detach().flatten() * 128).round().clamp(-127, 127)
    return dict(
        w=w.numpy().astype('i1'),
        b=bias.numpy().astype('i4'),
        v=v.numpy().astype('i1'),
        c=int(round(b.bias.item() * 8192)),
    )


def predict(x, model):
    h = (x.astype('i4') @ model['w'].astype('i4').T + model['b'] + 128) >> 8
    return h.clip(0, 384) @ model['v'].astype('i4') + int(model['c'])


def main():
    torch.manual_seed(644)
    torch.set_num_threads(3)
    x, y = data('train')
    val, labels = data('dev')
    center = x.mean(0)
    print('positive peaks', y.sum(), 'total', len(y), labels.sum(), len(labels))
    net = nn.Sequential(nn.Dropout(0.08), nn.Linear(WIDTH, 32), nn.ReLU6(), nn.Dropout(0.15), nn.Linear(32, 1))
    opt = torch.optim.AdamW(net.parameters(), lr=0.0018)
    best = -1
    for epoch in range(24):
        net.train()
        for j in torch.randperm(len(x)).split(512):
            z = net((x[j] - center) / 32).flatten()
            loss = nn.functional.binary_cross_entropy_with_logits(z, y[j], pos_weight=torch.tensor(3.0))
            opt.zero_grad()
            loss.backward()
            opt.step()
            with torch.no_grad():
                net[1].weight.clamp_(-0.246, 0.246)
                net[4].weight.clamp_(-0.98, 0.98)
        params = integer(net, center)
        scores = predict(val.numpy(), params)
        positives = labels.numpy() > 0
        order = np.argsort(-scores)
        # Average precision on development peaks only. No threshold search on test.
        p = positives[order]
        ap = (p.cumsum() / np.arange(1, len(p) + 1))[p].mean()
        if ap > best:
            best = ap
            np.savez(OUT / 'sparse.npz', **params)
            print(epoch + 1, round(ap, 4), p[:50].sum(), flush=True)


if __name__ == '__main__':
    main()
