# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Quantized frame-level bird vs background score, calibrated on dev/cal."""

import torch
from torch import nn
import numpy as np
from wide_data import OUT


def data(k):
    d = np.load(OUT / (k + '_scene.npz'))
    return torch.tensor(d['x']).float(), torch.tensor(d['src'])


def train():
    torch.set_num_threads(4)
    torch.manual_seed(5678)
    x, s = [torch.cat(t) for t in zip(data('train'), data('mine'), strict=True)]
    y = (s > 0).float()
    w = torch.where(s == 0, 1.0, torch.where(s == 1, 1.9, 0.32))
    mu = x.mean(0)
    sd = x.std(0).clamp_min(1.2)
    x = (x - mu) / sd
    model = nn.Sequential(nn.Dropout(0.1), nn.Linear(228, 20), nn.Hardtanh(0, 6), nn.Dropout(0.16), nn.Linear(20, 1))
    opt = torch.optim.AdamW(model.parameters(), lr=0.003, weight_decay=0.03)
    for ep in range(23):
        for j in torch.randperm(len(x)).split(768):
            loss = nn.functional.binary_cross_entropy_with_logits(model(x[j]).flatten(), y[j], weight=w[j])
            opt.zero_grad()
            loss.backward()
            opt.step()
    a, b = model[1], model[-1]
    w = torch.round(a.weight.detach() / sd * 8192).long()
    bias = (a.bias.detach() * 8192 - (w * mu).sum(1)).round().long() + 128
    v = (b.weight.detach().flatten() * 2048).round().long()
    base = round(b.bias.item() * 65536)
    assert w.abs().max() < 32768 and (w.abs().sum(1) * 1024 + bias.abs()).max() < 2**31
    assert v.abs().max() < 32768 and (v.abs().sum() * 192 + abs(base)) < 2**31
    np.savez(OUT / 'scene.npz', w=w.numpy(), b=bias.numpy(), v=v.numpy(), offset=base)
    for k in ['dev', 'cal']:
        x, s = data(k)
        z = ((((x.long() @ w.T + bias) >> 8).clip(0, 192) @ v) + base).numpy() / 65536
        r = np.load(OUT.parent / 'field01' / (k + '_raw.npy')).astype(int)
        print(k)
        for src in (0, 1, 2):
            idx = (s.numpy() == src) & (r[:, 30] > 0)
            print(src, idx.sum(), np.percentile(z[idx], [0, 1, 5, 10, 25, 50, 90]).round(2))
        for cut in [-1, -0.75, -0.5, -0.25, 0, 0.25]:
            idx = (z < cut) & (r[:, 30] > 0) & (r[:, 45] < 145) & (r[:, 46] < 180)
            print(cut, np.bincount(s.numpy()[idx], minlength=3))


def header(path):
    f = np.load(OUT / 'scene.npz')
    lines = [f'#define SCENE_BIAS ({int(f["offset"])})']
    for name, dtype in [('w', 'int16_t'), ('b', 'int32_t'), ('v', 'int16_t')]:
        a = f[name].ravel()
        lines.append(f'static const {dtype} scene_{name}[{len(a)}] = {{')
        lines.extend(','.join(map(str, a[i : i + 16])) + ',' for i in range(0, len(a), 16))
        lines.append('};')
    path.write_text('\n'.join(lines) + '\n', encoding='ascii')


if __name__ == '__main__':
    train()
