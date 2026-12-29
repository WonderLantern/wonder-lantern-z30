# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Integer replay and development-only selection for the local eye and body nets."""

import json
import numpy as np
import torch
from train_body import Body, infer
from train_pupil import Pupil
from body_data import OUT, crop
import net_bird as nb
from eval_sparse import Sparse
import v2_data as d


def model(cls, name):
    m = cls().eval().fuse()
    m.load_state_dict(torch.load(OUT / name, weights_only=True, map_location='cpu'))
    return m


def pupil_data(cache, split, r):
    path = OUT / (split + '_pupil.npz')
    if not path.exists():
        idx = np.flatnonzero(r.base & (r.v >= 128))
        if split == 'hw':
            frames = np.load(OUT.parents[1] / 'data/inject_bird/pictures.npy')[:, 16:240, 32:352]
        else:
            rows = [row for src in d.SOURCES for row in cache.groups[split, src]]
        crops = []
        for j in idx:
            im = frames[r.i[j]] if split == 'hw' else cache.frame(rows[r.i[j]])[0]
            crops.append(crop(im, *(r.ex[j] * 16), max(128, int(r.a[j, 8]) * 3 // 8), 16))
        out = nb._int_exec(model(Pupil, 'pupil_qat.pt'), np.stack(crops), 2, ['head'], 512, 'cuda')[0]
        np.savez(path, idx=idx, raw=out.numpy())
    a = np.load(path)
    return a['idx'], a['raw'].reshape(-1, 4, 16).astype('i4')


def adjust(r, idx, h, prior, cut, blend):
    grid = np.array([[i % 4 * 2 - 3, i // 4 * 2 - 3] for i in range(16)])
    k = (h[:, 0] - prior * ((grid**2).sum(1) - 2) // 8).argmax(1)
    score = h[np.arange(len(k)), 0, k]
    offset = h[np.arange(len(k)), 1:3, k] * 4 - 510 + grid[k] * 255
    side = np.maximum(128, r.a[idx, 8] * 3 // 8)
    delta = np.trunc(offset * side[:, None] * blend / (2040 * 4))
    xy = r.ex.copy()
    xy[idx[score >= cut]] += delta[score >= cut] / 16
    return xy


def pupil_eval(cache, split, r, params=None):
    idx, h = pupil_data(cache, split, r)
    if params is None:
        best = None
        for prior in [0, 10, 20, 30, 40]:
            for cut in range(80, 161, 8):
                for blend in [2, 3, 4]:
                    xy = adjust(r, idx, h, prior, cut, blend)
                    eye = r.score(r.base, r.good(xy))[-1]
                    key = (eye, cut, prior, blend)
                    if best is None or key > best:
                        best = key
        params = best[2], best[1], best[3]
    xy = adjust(r, idx, h, *params)
    print(split, params, r.score(r.base)[-1], r.score(r.base, r.good(xy))[-1], flush=True)
    return params, xy


if __name__ == '__main__':
    torch.set_num_threads(3)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    params = None
    for split in ['dev', 'cal', 'hw', 'test']:
        r = Sparse(split)
        params, xy = pupil_eval(cache, split, r, params)
        np.save(OUT / (split + '_xy.npy'), xy)
        if split == 'dev':
            (OUT / 'eye_params.json').write_text(json.dumps(params))
        path = OUT / (split + '_score.npy')
        if not path.exists():
            np.save(path, infer(model(Body, 'qat.pt'), np.load(OUT / (split + '.npz'))['x']))
