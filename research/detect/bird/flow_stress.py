# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Matched replay. Synthetic motion. Assisted AF uses truth; random AF does not."""

import sys

import json
import torch
import numpy as np
from field_data import KD
from kd_replay import dd, Replay, measure


def evaluate(mode):
    torch.set_num_threads(3)
    folder = KD.parent / 'flow01'
    model = Replay(KD / 'guard', field=True, wide=True, flow=True)
    x = dd.frames('test')
    rng = np.random.default_rng(44152)
    af = rng.integers(24, 296, len(x), dtype='u4') | (rng.integers(20, 204, len(x), dtype='u4') << 16) | 0x80000000
    if mode == 'history_only':
        af.fill(0)
    elif mode == 'assisted':
        for i, (source, truth) in enumerate(dd.truth('test')):
            candidates = [t for t in truth if t[14] > 0]
            if source == 'neg' or not candidates:
                continue
            x0, y0, x1, y1 = candidates[0][:4]
            px, py = np.clip(
                np.array([(x0 + x1) / 2, (y0 + y1) / 2]) + rng.integers(-12, 13, 2), [0, 0], [319, 223]
            ).astype(int)
            af[i] = 0x80000000 | (int(py) << 16) | int(px)
    elif mode != 'stress':
        raise ValueError(mode)
    output = []
    for j in range(0, len(x), 64):
        v = x[j : j + 64]
        u = np.repeat(v, 2, axis=0)
        u[::2, :, 2:] = v[:, :, :-2]
        u[::2, :, :2] = v[:, :, :1]
        tag = np.repeat(np.column_stack([np.arange(j + 1, j + len(v) + 1), af[j : j + 64]]), 2, axis=0).astype('u4')
        raw = model.raw(u, hints=tag)
        output.append(raw[1::2])
    result = np.concatenate(output)
    old = np.load(folder / 'test_raw.npy')
    stats = measure('test', result)
    stats['neg'] = sum(k == 'neg' for k, t in dd.truth('test'))
    stats['previous_fp'] = measure('test', old)['fp']
    np.save(folder / f'{mode}.npy', result)
    print(stats)
    (folder / f'{mode}.json').write_text(json.dumps(stats, indent=2))


if __name__ == '__main__':
    for mode in sys.argv[1:] or ['stress']:
        evaluate(mode)
