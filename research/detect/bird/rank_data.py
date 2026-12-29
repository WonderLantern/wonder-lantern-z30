# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build sparse heatmap candidates in stable score order. Train and mine never read test labels."""

import json
import numpy as np
import torch
import dense_data as dd
import dense_extra
import train_dense
import v2_data as data
from p2_data import OUT as P2, Frozen

OUT = P2.parent / 'rank01'
K = 4
LIMIT = 40
SPLITS = ['dev', 'train', 'mine', 'cal', 'hw', 'test', 'field', 'tiny', 'fresh']
dd.EXTRA['fresh'] = dense_extra.FRESH


def read(split):
    if split == 'mine':
        cache = data.Cache(data.ROOT / 'all', data.build(data.ROOT / 'all'))
        gray = []
        truth = []
        for src in ['wild', 'neg']:
            for r in cache.groups[split, src]:
                im, gt = cache.frame(r)
                gray.append(im)
                truth.append((src, gt.tolist()))
        return np.stack(gray), truth
    return dd.frames(split), dd.truth(split)


def proposals(idx, s, heat):
    # Four spatially distinct winners. Ties go to the earlier S1 cell, then earlier subcell.
    q = heat.argmax(2)
    x = idx % 40 * 8 + q % 2 * 4 + 2
    y = idx // 40 * 8 + q // 2 * 4 + 2
    score = heat.max(2).astype(int)
    ids = np.arange(len(x))
    picks = []
    for _ in range(K):
        j = score.argmax(1)
        cx, cy = x[ids, j], y[ids, j]
        picks.append(j)
        mask = (x - cx[:, None]) ** 2 + (y - cy[:, None]) ** 2 <= 144
        score[mask] = -1
    sel = np.stack(picks, 1)
    rows = (ids[:, None], sel)
    return sel, np.stack([x[rows], y[rows], heat.max(2)[rows], s[rows], idx[rows] * 4 + q[rows]], 2).astype('i4')


def features(split, im):
    if split in dd.EXTRA or split == 'mine':
        net = Frozen()
        groups = [net(im[i : i + 128]) for i in range(0, len(im), 128)]
        x, idx, s = map(np.concatenate, zip(*groups, strict=True))
    else:
        f = np.load(P2 / (split + '.npz'))
        x, idx, s = f['x'], f['idx'], f['s']
    idx = idx[:, :LIMIT].astype(int)
    # Recreate the four local means directly from luma, even on frames not in dense01.
    z = x[:, :LIMIT, 80:100]
    fg = []
    for a in range(0, len(im), 256):
        i = idx[a : a + 256]
        blocks = im[a : a + 256].reshape(-1, 28, 8, 40, 8).transpose(0, 1, 3, 2, 4)
        r = blocks[np.arange(len(i))[:, None], i // 40, i % 40].reshape(len(i), LIMIT, 2, 4, 2, 4)
        v = ((r.sum((3, 5), dtype=np.int32) + 8) >> 4).reshape(len(i), LIMIT, 4)
        fg.append((v - ((v.sum(2, keepdims=True) + 2) >> 2) + 128).clip(0, 255))
    m = train_dense.Dense(8).eval().fuse()
    m.load_state_dict(torch.load(dd.OUT / 'qat8.pt', map_location='cpu', weights_only=True))
    a = np.concatenate([z, np.concatenate(fg)], 2).astype('u1')
    heat = train_dense.exact(m, a)
    if (dd.OUT / f'{split}_8.npy').exists():
        orig = np.load(dd.OUT / f'{split}_8.npy', mmap_mode='r').reshape(len(im), -1, 4)
        np.testing.assert_array_equal(heat, orig[np.arange(len(idx))[:, None], idx])
    sel, props = proposals(idx, s, heat)
    rows = (np.arange(len(idx))[:, None], sel)
    return props, x[rows], heat[rows], a[:1]


def labels(props, truth):
    y = np.zeros((len(props), K, 5), 'f4')
    y[:, :, 4] = 1
    for i, (src, gt) in enumerate(truth):
        if src == 'neg':
            continue
        for j, (x, z, *_) in enumerate(props[i].tolist()):
            for b in gt:
                l, t, r, u = b[:4]
                if not (l - 2 <= x <= r + 2 and t - 2 <= z <= u + 2):
                    continue
                y[i, j, 4] = 0
                if not (b[14] and l <= x <= r and t <= z <= u and 9**2 <= (r - l) * (u - t) <= 52**2):
                    continue
                y[i, j] = [1, 0, 0, 0, 2 if src == 'wild' else 1]
                for ex, ey, vis in np.reshape(b[8:14], (2, 3)):
                    if vis and max(abs(ex - x), abs(ey - z)) < 15:
                        y[i, j, 1:4] = [(ex - x) / 32, (ey - z) / 32, 1]
                        break
                break
    return y


def collect(split):
    im, truth = read(split)
    props, feat, heat, example = features(split, im)
    y = labels(props, truth)
    crops = np.empty((len(im), K, 32, 32), 'u1')
    for a in range(0, len(im), 256):
        p = props[a : a + 256]
        dy = np.clip(p[:, :, 1, None, None] + np.arange(-16, 16)[:, None], 0, 223)
        dx = np.clip(p[:, :, 0, None, None] + np.arange(-16, 16), 0, 319)
        crops[a : a + 256] = im[a : a + 256][np.arange(len(p))[:, None, None, None], dy, dx]
    src = np.array([{'neg': 0, 'wild': 1, 'fine': 2}[s] for s, g in truth])
    np.savez(OUT / (split + '.npz'), props=props, feat=feat, heat=heat, x=crops, y=y, src=src, example=example)
    if split == 'mine':
        (OUT / 'mine.json').write_text(json.dumps(truth))
    print(split, len(im), y[:, :, 0].sum(0), flush=True)


if __name__ == '__main__':
    torch.set_num_threads(4)
    torch.backends.cuda.matmul.allow_tf32 = False
    OUT.mkdir(exist_ok=True)
    for split in SPLITS:
        if not (OUT / (split + '.npz')).is_file():
            collect(split)
