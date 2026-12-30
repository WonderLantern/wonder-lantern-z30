# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""An integer rejection score conditioned on both the head and its wider context."""

import numpy as np
import torch
from field_data import OUT


def train():
    torch.set_num_threads(4)
    ds = np.load(OUT / 'train_joint.npz')
    x = torch.tensor(ds['x'], dtype=torch.float64)
    stats = torch.tensor(ds['y'], dtype=torch.float64)
    y = (stats[:, 2] > 0).double()
    # Protect small birds and genuine detections near the existing gate.
    weight = 1 + 2 * (stats[:, 4] > 0).double() + 1.5 * ((stats[:, 2] > 0) & (stats[:, 2] < 55)).double()
    weight *= torch.where(y > 0, 1.0, weight[y > 0].sum() / weight[y == 0].sum())
    mu = x.mean(0)
    scale = x.std(0).clamp_min(7)
    x = (x - mu) / scale
    w = torch.zeros(x.shape[1], dtype=x.dtype, requires_grad=True)
    bias = torch.tensor(0.0, dtype=x.dtype, requires_grad=True)
    opt = torch.optim.LBFGS([w, bias], max_iter=160, line_search_fn='strong_wolfe')

    def step():
        opt.zero_grad()
        loss = (
            torch.nn.functional.binary_cross_entropy_with_logits(x @ w + bias, y, weight=weight)
            + 0.012 * w.square().sum()
        )
        loss.backward()
        return loss

    opt.step(step)
    q = (w.detach() / scale * 65536).round().long()
    b = round(float(bias.detach() * 65536 - mu @ q.double()))
    assert q.abs().sum() * 255 + abs(b) < 2**31 and q.abs().max() < 32768
    q = q.numpy()
    np.savez(OUT / 'joint.npz', w=q.astype('i2'), b=b)
    for split in ['dev', 'cal']:
        f = np.load(OUT / (split + '_joint.npz'))
        z = (f['x'] @ q + b) / 65536
        _, g, size, ok, wild = f['y'].T
        select = (ok > 0) & (g >= 56)
        for k in [size == 0, (size > 0) & (size < 40), size >= 40]:
            sub = z[select & k]
            print(split, len(sub), np.round(np.percentile(sub, [0, 1, 5, 10, 25, 50, 90]), 2), flush=True)
        for cut in [-4, -3, -2, -1.5, -1, -0.5, 0]:
            bad = (z < cut) & select
            print(
                split,
                cut,
                'neg,small,med,large',
                np.histogram(size[bad], [-1, 0.1, 40, 80, 999])[0].tolist(),
                flush=True,
            )


def header(path):
    f = np.load(OUT / 'joint.npz')
    w = f['w']
    assert w.shape == (576,) and w.dtype == np.int16
    lines = [f'#define FIELD_BIAS {int(f["b"])}', 'static const int16_t field_w[576] = {']
    lines.extend(','.join(map(str, v)) + ',' for v in w.reshape(-1, 16))
    lines.append('};')
    path.write_text('\n'.join(lines) + '\n', encoding='ascii')


if __name__ == '__main__':
    train()
