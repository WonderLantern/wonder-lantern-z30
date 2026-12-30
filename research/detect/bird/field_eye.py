# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Subpixel pupil refinement at the native 8px field of view."""

import numpy as np
import torch
import torch.nn.functional as F
from train_pupil import train
from field_data import OUT, extract
from PIL import Image


def crops(x, y, repeats):
    x = torch.tensor(x, device='cuda').float()
    y = torch.tensor(y, device='cuda').float()
    mask = (y[:, 3] > 0) & (y[:, 1:3].abs().amax(1) < 0.35)
    x = x[mask].repeat_interleave(repeats, 0)
    eye = 16 + y[mask, 1:3].repeat_interleave(repeats, 0) * 32
    center = (eye + torch.randn_like(eye) * 1.55).mul(16).round() / 16
    truth = (eye - center) / 8
    # Same half-pixel convention as b_scale_from_then.
    j = (torch.arange(16, device='cuda') - 7.5) * 0.5
    offset = torch.stack(torch.meshgrid(j, j, indexing='xy'), -1)
    grid = (center[:, None, None, :] + offset) / 16 - 1
    patch = F.grid_sample(x[:, None], grid, padding_mode='border', align_corners=False)
    return patch[:, 0].round(), truth


def samples(cache):
    rng = np.random.default_rng(7361)
    f = np.load(OUT / 'fine.npz')
    dev = []
    for row in cache.groups['dev', 'fine']:
        dev.extend(extract(Image.fromarray(cache.raw(row)), row['gt'][0], rng, 4))
    x, y = zip(*dev, strict=True)
    return crops(f['x'], f['y'], 2), crops(np.stack(x), np.array(y), 1)


if __name__ == '__main__':
    train(samples, OUT)
