# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train a linear verifier from the existing 6x6x80 be24 feature map."""

import numpy as np
import torch
import net_bird as nb
import v2_data as d
import v2_candidates as c
import usb_v2_check as usb
import sparse_data
from body_data import OUT


def collect(cache, split):
    file = OUT / (split + '_guard.npz')
    if file.exists():
        return
    a = np.load(sparse_data.OUT / (split + '.npz'))['a']
    crops = []
    ids = []
    labels = []
    for i, (src, im, gt) in enumerate(sparse_data.examples(cache, split)):
        lo, hi = np.searchsorted(a[:, 0], [i, i + 1])
        for j in range(lo, hi):
            if a[j, 1] < (118 if split == 'train' else 126) or a[j, 10] >= 2:
                continue
            hit = c.inside(gt, *(a[j, 2:4] / 16)).any()
            if split == 'train' and not hit and src != 'neg':
                continue
            crops.append(c.crop(im, *a[j, 6:9]))
            ids.append(j)
            labels.append(int(hit))
    eye = usb.model('be24')
    f, h = nb._int_exec(eye, np.stack(crops), 2, [eye.steps[-1][2][0], 'head'], 512, 'cuda')
    # Sum four spatial quadrants, preserving directional evidence.
    x = f.int().reshape(-1, 80, 2, 3, 2, 3).sum((3, 5)).permute(0, 2, 3, 1).reshape(-1, 320)
    g = (h[:, 6, 2:4, 2:4].int().sum((1, 2)) + 2) >> 2
    np.savez(file, x=x.numpy().astype('i4'), ids=ids, y=labels, g=g.numpy())
    print(split, len(x), sum(labels), flush=True)


def train():
    a = np.load(OUT / 'train_guard.npz')
    x = torch.tensor(a['x'], dtype=torch.float64)
    y = torch.tensor(a['y'], dtype=torch.float64)
    mu = x.mean(0)
    x = (x - mu) / 256
    w = torch.zeros(320, dtype=torch.float64, requires_grad=True)
    opt = torch.optim.LBFGS([w], max_iter=100, line_search_fn='strong_wolfe')

    def step():
        opt.zero_grad()
        loss = torch.nn.functional.binary_cross_entropy_with_logits(x @ w, y) + 0.003 * w.square().sum()
        loss.backward()
        return loss

    opt.step(step)
    q = (w.detach() * 2048).round().clamp(-32767, 32767)
    bias = -int(round(float(mu @ q)))
    assert q.abs().sum() * 2295 + abs(bias) < 2**31
    np.savez(OUT / 'guard.npz', w=q.numpy().astype('i2'), b=bias)


if __name__ == '__main__':
    torch.set_num_threads(3)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    for split in ['dev', 'cal', 'hw', 'train', 'test']:
        collect(cache, split)
        if split == 'train':
            train()
