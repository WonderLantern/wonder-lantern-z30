# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Independent full-frame proposals and integer replay of the existing eye cascade."""

import numpy as np
import torch
from dense_data import OUT, frames, SPLITS
from train_p2_local import Local
import net_bird as nb
from body_data import crop
from body_eval import model
from train_pupil import Pupil


def decode(split, width):
    a = np.load(OUT / f'{split}_{width}.npy', mmap_mode='r').reshape(-1, 4480)
    j = a.argmax(1)
    return np.stack([j // 4 % 40 * 8 + j % 2 * 4 + 2, j // 160 * 8 + j % 4 // 2 * 4 + 2, a.max(1), j], 1)


def replay(split, width, span, m, p):
    pics = frames(split)
    props = decode(split, width)
    crops = np.stack([crop(pic, x * 16, y * 16, span * 16) for pic, (x, y, *_) in zip(pics, props, strict=True)])
    h = nb._int_exec(m, crops, 2, ['head'], 512, 'cuda')[0].permute(0, 2, 3, 1).reshape(-1, 16, 4).numpy().astype(int)
    g = (h[:, :, 3].sum(1) + 8) // 16
    i = np.arange(len(h))
    j = h[:, :, 0].argmax(1)
    peak = h[i, j, 0]
    loc = np.arange(16)
    grid = np.stack([loc % 4 * 2 - 3, loc // 4 * 2 - 3], 1)
    delta = h[i, j, 1:3] * 4 - 510 + grid[j] * 255
    eye = props[:, :2] * 16 + np.trunc(delta * span * 16 / 2040).astype(int)
    pupil_span = max(128, span * 16 // 6)
    small = np.stack([crop(pics[n], x, y, pupil_span, 16) for n, (x, y) in enumerate(eye)])
    result = (
        nb._int_exec(p, small, 2, ['head'], 512, 'cuda')[0].permute(0, 2, 3, 1).reshape(-1, 16, 4).numpy().astype(int)
    )
    at = (result[:, :, 0] - 10 * ((grid**2).sum(1) - 2) // 8).argmax(1)
    dx = result[i, at, 1:3] * 4 - 510 + grid[at] * 255
    fine = eye + np.trunc(dx * pupil_span * 3 / 8160).astype(int) * (result[i, at, 0:1] >= 96)
    np.savez(OUT / f'{split}_{width}_{span}.npz', props=props, g=g, peak=peak, eye=eye, fine=fine, raw=h)
    print(split, width, span, flush=True)


if __name__ == '__main__':
    torch.set_num_threads(3)
    m = Local().eval().fuse()
    p = model(Pupil, 'pupil_qat.pt')
    m.load_state_dict(torch.load(OUT / 'local_qat.pt', weights_only=True, map_location='cpu'))
    for width in [4, 8]:
        for span in [32]:
            for split in SPLITS:
                if split != 'train':
                    replay(split, width, span, m, p)
