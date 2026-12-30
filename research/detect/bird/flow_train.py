# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fit a quantized candidate score with noisy AF hints and adjacent views.
Only the train split is used to fit. Adjacent frames are perturbed photos."""

import numpy as np
import torch
from wide_data import OUT as WIDE, Frozen, relative, wide
from rank_data import read, proposals
import dense_data as dd
from train_dense import Dense, exact
from train_rank import Rank
from train_wide import Wide
from train_p2_local import Local
import net_bird as nb

OUT = WIDE.parent / 'flow01'


def previous(im):
    def model(m, path):
        m.eval().fuse()
        m.load_state_dict(torch.load(path, map_location='cpu', weights_only=True))
        return m

    net = Frozen()
    dense = model(Dense(8), dd.OUT / 'qat8.pt')
    rank = model(Rank(), WIDE.parent / 'rank01/rank_qat.pt')
    ctx = model(Wide(), WIDE / 'qat.pt')
    local = model(Local(), WIDE.parent / 'rank01/context_qat.pt')
    result = []
    for start in range(0, len(im), 128):
        a = im[start : start + 128]
        rows = np.arange(len(a))
        feat, idx, s = net(a)
        idx = idx.astype(int)
        raw = a.reshape(-1, 28, 2, 4, 40, 2, 4).transpose(0, 1, 4, 2, 5, 3, 6).reshape(len(a), 1120, 4, 16)
        light = (raw[rows[:, None], idx].sum(-1, dtype='i4') + 8) // 16
        light = (light - (light.sum(2, keepdims=True) + 2) // 4 + 128).clip(0, 255)
        heat = exact(dense, np.concatenate([feat[:, :, 80:100], light], 2).astype('u1'))
        sel, p = proposals(idx, s, heat)
        keys = rows[:, None], sel
        f = np.concatenate([feat[keys], (4 * heat[keys].astype(int) - 312).clip(0, 255)], 2).astype('u1')
        r = exact(rank, f)
        z = np.concatenate([f, wide(net(a, packed=True), p), relative(p, r)], 2)
        w = exact(ctx, z)
        v = p[:, :, 2] * 2 + r[:, :, 0] + w[:, :, 0]
        at = v.argmax(1)
        x, y, s = p[rows, at, :3].T
        crop = a[
            rows[:, None, None],
            (y[:, None, None] + np.arange(-16, 16)[:, None]).clip(0, 223),
            (x[:, None, None] + np.arange(-16, 16)).clip(0, 319),
        ]
        h = nb._int_exec(local, crop, 2, ['head'], 128, 'cuda')[0].numpy()
        g = (h[:, 3].sum((1, 2), dtype='i4') + 8) // 16
        result.append(np.stack([x, y, s, g], 1))
    return np.concatenate(result)


def collect():
    rng = np.random.default_rng(10981)
    f = np.load(WIDE / 'train.npz')
    src = f['src']
    ids = np.concatenate(
        [rng.choice(np.flatnonzero(src == k), n, replace=False) for k, n in enumerate([7000, 6500, 5500])]
    )
    im, _ = read('train')
    prev = []
    for j in range(0, len(ids), 128):
        a = im[ids[j : j + 128]]
        n = len(a)
        yy, xx = rng.integers(-6, 7, (2, n, 1, 1))
        v = a[
            np.arange(n)[:, None, None], (np.arange(224)[:, None] + yy).clip(0, 223), (np.arange(320) + xx).clip(0, 319)
        ]
        v = (v.astype('i2') + rng.integers(-8, 9, (n, 1, 1)) + rng.integers(-3, 4, v.shape, dtype='i2')).clip(0, 255)
        prev.append(v.astype('u1'))
    prev = previous(np.concatenate(prev))
    np.savez(OUT / 'motion.npz', ids=ids, prev=prev)
    print('paired training frames', len(ids), flush=True)


def train():
    f = np.load(WIDE / 'train.npz')
    m = np.load(OUT / 'motion.npz')
    ids = m['ids']
    x, y, s = f['props'][ids, :, :3].transpose(2, 0, 1)
    z, v = f['rank'][ids, :, :2].astype(int).transpose(2, 0, 1)
    w = np.load(WIDE / 'train_wide.npy')[ids, :, 0].astype(int)
    h = f['local'][ids].astype(int)
    g = (h[:, :, :, 3].sum(2) + 8) // 16
    peak = h[:, :, :, 0].max(2)
    q = f['y'][ids, :, 0]
    valid = f['y'][ids, :, 4] > 0
    px, py, ps, pg = m['prev'].T[:, :, None]
    dist = (x - px) ** 2 + (y - py) ** 2
    history = (ps >= 113) & (pg >= 116)
    rng = np.random.default_rng(7216)
    data = []
    for epoch in range(4):
        # Include wrong locks, initial acquisitions, and negatives with a distracting AF point.
        ix = np.arange(len(x)), np.argmax(q + rng.random(q.shape) * 0.25, axis=1)
        focus = np.stack([x[ix], y[ix]], 1) + rng.normal(0, 15, (len(x), 2))
        if epoch == 0:
            focus[:] = rng.uniform([0, 0], [320, 224], focus.shape)
        if epoch == 1:
            focus = np.stack([px[:, 0], py[:, 0]], 1) + rng.normal(0, 14, focus.shape)
        fd = (x - focus[:, 0, None]) ** 2 + (y - focus[:, 1, None]) ** 2
        af = (48 - fd // 32).clip(0, 48)
        if epoch == 3:
            af[:] = 0
        past = (32 - dist // 12).clip(0, 32) * history
        if epoch == 2:
            past[:] = 0
        features = np.stack([s, z, v, w, g, peak, af, past, (pg - 116).clip(0, 60) * (past > 0)], 2)
        data.append(features[valid])
    X = torch.tensor(np.concatenate(data), dtype=torch.float64)
    label = torch.tensor(np.tile(q[valid], 4), dtype=torch.float64)
    weight = torch.where(label > 0, 2.5, 1.0)
    mu = X.mean(0)
    sd = X.std(0).clamp_min(4)
    a = (X - mu) / sd
    coeff = torch.zeros(a.shape[1], dtype=a.dtype, requires_grad=True)
    bias = torch.tensor(0.0, dtype=a.dtype, requires_grad=True)
    opt = torch.optim.LBFGS([coeff, bias], max_iter=80, line_search_fn='strong_wolfe')

    def step():
        opt.zero_grad()
        out = a @ coeff + bias
        loss = (
            torch.nn.functional.binary_cross_entropy_with_logits(out, label, weight=weight)
            + 0.007 * coeff.square().sum()
        )
        loss.backward()
        return loss

    opt.step(step)
    weight = (coeff.detach() / sd * 4096).round().long()
    b = round(float(bias.detach() * 4096 - mu @ weight.double()))
    assert weight.abs().max() < 32768 and abs(b) + weight.abs().sum() * 255 < 2**31
    np.savez(OUT / 'flow.npz', w=weight.numpy().astype('i2'), b=b)
    print('samples', len(label), 'positive', int(label.sum()), 'w', weight.tolist(), 'b', b)


def header(path):
    f = np.load(OUT / 'flow.npz')
    assert f['w'].shape == (9,)
    path.write_text(
        '#define FLOW_BIAS ('
        + str(int(f['b']))
        + ')\nstatic const int16_t flow_w[9]={'
        + ','.join(map(str, f['w']))
        + '};\n',
        encoding='ascii',
    )


if __name__ == '__main__':
    torch.set_num_threads(3)
    OUT.mkdir(exist_ok=True)
    if not (OUT / 'motion.npz').is_file():
        collect()
    train()
