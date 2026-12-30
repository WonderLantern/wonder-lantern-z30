# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""A compact background check for ambiguous primary detections. Reuse be24 and 3-scale head features."""

import numpy as np
import torch
from torch import nn
from rank_data import OUT
from body_data import OUT as BODY
from sparse_data import OUT as SPARSE


def features(split):
    g = np.load(BODY / f'{split}_guard.npz')
    x = np.load(SPARSE / f'{split}.npz')['x'][g['ids']]
    return np.column_stack((x, (g['x'] + 4) // 9)), g['y'], g['ids']


def infer(x, p):
    a = ((x.astype('i4') @ p['w'].T + p['b'] + 128) >> 8).clip(0, 384)
    return a @ p['v'] + p['c']


def train():
    torch.manual_seed(17745)
    torch.set_num_threads(3)
    x, y, _ = features('train')
    a = torch.tensor(x, dtype=torch.float32)
    mu = a.mean(0)
    a = (a - mu) / 32
    y = torch.tensor(y, dtype=torch.float32)
    m = nn.Sequential(nn.Dropout(0.13), nn.Linear(656, 32), nn.Hardtanh(0, 6), nn.Dropout(0.25), nn.Linear(32, 1))
    opt = torch.optim.AdamW(m.parameters(), lr=0.003, weight_decay=0.035)
    for _ in range(24):
        for i in torch.randperm(len(x)).split(256):
            z = m(a[i]).flatten()
            loss = nn.functional.binary_cross_entropy_with_logits(z, y[i])
            opt.zero_grad()
            loss.backward()
            opt.step()
    u, v = m[1], m[4]
    w = (u.weight.detach() * 512).round().clamp(-127, 127)
    b = (u.bias.detach() * 16384 - w @ mu).round()
    p = dict(
        w=w.numpy().astype('i1'),
        b=b.numpy().astype('i4'),
        v=(v.weight.detach().flatten() * 128).round().clamp(-127, 127).numpy().astype('i1'),
        c=int((v.bias.detach() * 8192).round().item()),
    )
    np.savez(OUT / 'guard.npz', **p)
    for split in ['dev', 'cal', 'hw', 'test']:
        x, y, ids = features(split)
        np.savez(OUT / f'{split}_guard.npz', ids=ids, z=infer(x, p))


if __name__ == '__main__':
    train()
