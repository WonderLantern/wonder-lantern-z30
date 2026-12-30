# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Scene-level evidence from pooled backbone features, for weak detections only."""

import torch
import numpy as np
from wide_data import OUT, Frozen, read


def features(p):
    a = p[:, 40040:46760].reshape(-1, 14, 20, 24).astype(np.int32)
    h = p[:, :17640].reshape(-1, 1470, 12).astype(np.int32)
    return np.concatenate(
        [
            a.sum((1, 2)) // 280,
            a.max((1, 2)),
            (a * a).sum((1, 2)) // (280 * 64),
            np.abs(a[:, 1:] - a[:, :-1]).sum((1, 2)) // 260,
            np.abs(a[:, :, 1:] - a[:, :, :-1]).sum((1, 2)) // 266,
            *[
                z
                for t in [h[:, :1120], h[:, 1120:1400], h[:, 1400:]]
                for z in (t.max(1), t.min(1), t.sum(1) // t.shape[1])
            ],
        ],
        1,
    )


def collect():
    model = Frozen()
    for split in ['dev', 'cal', 'mine', 'train']:
        im, truth = read(split)
        x = np.concatenate([features(model(im[j : j + 128], packed=True)) for j in range(0, len(im), 128)])
        src = np.array([{'neg': 0, 'wild': 1, 'fine': 2}[k] for k, _ in truth])
        np.savez(OUT / (split + '_scene.npz'), x=x, src=src)
        print(split, len(x), flush=True)


if __name__ == '__main__':
    torch.set_num_threads(3)
    collect()
