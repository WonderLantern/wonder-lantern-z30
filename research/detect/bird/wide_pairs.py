# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Aligned, border-replicated 32px and 64px image pairs for the four hypotheses."""

import torch
import numpy as np
from wide_data import OUT, RANK, read


def pairs(images, props):
    n = len(images)
    out = np.empty((n, 4, 2, 32, 32), 'u1')
    for start in range(0, n, 128):
        im = images[start : start + 128]
        x, y = props[start : start + 128, :, :2].transpose(2, 0, 1)
        px = (x[:, :, None, None] + np.arange(-32, 32)).clip(0, 319)
        py = (y[:, :, None, None] + np.arange(-32, 32)[:, None]).clip(0, 223)
        z = im[np.arange(len(im))[:, None, None, None], py, px]
        o = out[start : start + 128]
        o[:, :, 0] = z[:, :, 16:48, 16:48]
        o[:, :, 1] = (z.reshape(len(im), 4, 32, 2, 32, 2).sum((3, 5), dtype='u2') + 2) // 4
    return out


if __name__ == '__main__':
    torch.set_num_threads(3)
    for split in ['dev', 'cal', 'mine', 'train']:
        f = np.load(RANK / (split + '.npz'))
        ims, _ = read(split)
        a = pairs(ims, f['props'])
        np.testing.assert_array_equal(a[:, :, 0], f['x'])
        np.save(OUT / (split + '_pairs.npy'), a)
        print(split, len(a), flush=True)
