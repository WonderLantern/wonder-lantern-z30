# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Rejected BE24 veto experiment. Kept for comparison, never linked into the wide build."""

import numpy as np
import torch
from torch import nn
from wide_data import OUT


def raw(split):
    f = np.load(OUT.parent / 'field01' / (split + '_joint.npz'))
    return torch.tensor(f['x'], dtype=torch.float32), torch.tensor(f['y'], dtype=torch.float32)


def quant(model, mu, sd):
    a, b = model[1], model[-1]
    w = torch.round(a.weight.detach() / sd * 8192).long()
    bias = (a.bias.detach() * 8192 - (w * mu).sum(1)).round().long() + 128
    v = (b.weight.detach().flatten() * 2048).round().long()
    offset = round(b.bias.item() * 65536)
    assert w.abs().max() < 32768 and (w.abs().sum(1) * 255 + bias.abs()).max() < 2**31
    assert v.abs().max() < 32768 and (v.abs().sum() * 192 + abs(offset)) < 2**31
    return [a.numpy() for a in (w, bias, v)], offset


def train():
    torch.manual_seed(7511)
    torch.set_num_threads(4)
    x, y = raw('train')
    mu = x.mean(0)
    sd = x.std(0).clamp_min(9)
    x = (x - mu) / sd
    label = (y[:, 2] > 0).float()
    w = 1 + label * (((y[:, 2] < 80).float() * 2) + y[:, 4] * 2)
    w[label == 0] *= w[label > 0].sum() / w[label == 0].sum()
    model = nn.Sequential(nn.Dropout(0.16), nn.Linear(576, 20), nn.Hardtanh(0, 6), nn.Dropout(0.22), nn.Linear(20, 1))
    opt = torch.optim.AdamW(model.parameters(), lr=0.002, weight_decay=0.04)
    for epoch in range(16):
        for j in torch.randperm(len(x)).split(768):
            loss = nn.functional.binary_cross_entropy_with_logits(model(x[j]).flatten(), label[j], weight=w[j])
            opt.zero_grad()
            loss.backward()
            opt.step()
    (w, b, v), offset = quant(model, mu, sd)
    np.savez(OUT / 'veto.npz', w=w, b=b, v=v, offset=offset)
    for split in ('dev', 'cal'):
        x, y = raw(split)
        x = x.numpy().astype(int)
        a = ((((x @ w.T + b) >> 8).clip(0, 192) @ v) + offset) / 65536
        idx, g, size, ok, wild = y.numpy().T
        for cut in [-4, -3, -2.5, -2, -1.5, -1]:
            eligible = (ok > 0) & (g >= 56) & (g < 180) & (x[:, -1] < 145)
            bad = eligible & (a < cut)
            print(split, cut, np.histogram(size[bad], [-1, 0.5, 40, 80, 1e5])[0], 'wild', int((bad & (wild > 0)).sum()))


def header(path):
    f = np.load(OUT / 'veto.npz')
    lines = [f'#define VETO_BIAS ({int(f["offset"])})']
    for name, dtype in [('w', 'int16_t'), ('b', 'int32_t'), ('v', 'int16_t')]:
        a = f[name].ravel()
        lines.append(f'static const {dtype} veto_{name}[{len(a)}] = {{')
        lines.extend(','.join(map(str, a[i : i + 16])) + ',' for i in range(0, len(a), 16))
        lines.append('};')
    path.write_text('\n'.join(lines) + '\n', encoding='ascii')


if __name__ == '__main__':
    train()
