# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay the first 12 selected grid cells; other P3 locations incur no new convolution."""

import numpy as np
import torch
from p2_data import OUT
from p2_local import decode
from train_p2_local import Local
import net_bird as nb
from body_data import crop
from body_eval import model
from train_pupil import Pupil

COUNT = 12


def generate(split, m):
    props = decode(split, COUNT)
    a = np.load(OUT / (split + '_local.npz'))
    h = np.load(OUT / (split + '_verify.npy')).copy()
    frames = np.memmap(OUT / (split + '.gray'), dtype='u1', mode='r').reshape(-1, 224, 320)
    change = np.where((props != a['props']).any(1))[0]
    if len(change):
        patches = np.stack(
            [crop(frames[i], x * 16, y * 16, size * 32) for i in change for x, y, size in [props[i, :3]]]
        )
        h[change] = nb._int_exec(m, patches, 2, ['head'], 256, 'cuda')[0].permute(0, 2, 3, 1).reshape(-1, 16, 4).numpy()
    h = h.astype(int)
    g = (h[:, :, 3].sum(1) + 8) // 16
    i = np.arange(len(h))
    j = h[:, :, 0].argmax(1)
    peak = h[i, j, 0]
    delta = h[i, j, 1:3] * 4 - 510 + np.stack([j % 4 * 2 - 3, j // 4 * 2 - 3], 1) * 255
    span = props[:, 2:3] * 32
    eye = props[:, :2] * 16 + np.trunc(delta * span / 2040).astype(int)
    pupil_span = np.maximum(128, span // 6)
    small = np.stack([crop(frames[n], x, y, pupil_span[n, 0], 16) for n, (x, y) in enumerate(eye)])
    result = (
        nb._int_exec(model(Pupil, 'pupil_qat.pt'), small, 2, ['head'], 512, 'cuda')[0]
        .permute(0, 2, 3, 1)
        .reshape(-1, 16, 4)
        .numpy()
        .astype(int)
    )
    loc = np.arange(16)
    grid = np.stack([loc % 4 * 2 - 3, loc // 4 * 2 - 3], 1)
    at = (result[:, :, 0] - 10 * ((grid**2).sum(1) - 2) // 8).argmax(1)
    dx = result[i, at, 1:3] * 4 - 510 + grid[at] * 255
    fine = eye + np.trunc(dx * pupil_span * 3 / 8160).astype(int) * (result[i, at, 0:1] >= 96)
    np.savez(OUT / (split + '_12.npz'), props=props, g=g, peak=peak, eye=eye, fine=fine, raw=h)
    print(split, len(change), flush=True)


if __name__ == '__main__':
    torch.set_num_threads(3)
    m = Local().eval().fuse()
    m.load_state_dict(torch.load(OUT / 'local_qat.pt', weights_only=True, map_location='cpu'))
    for split in ['dev', 'cal', 'hw', 'test']:
        generate(split, m)
