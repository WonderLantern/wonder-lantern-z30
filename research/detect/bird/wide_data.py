# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Four separated candidates, 80px context and cross-candidate contrast."""

import numpy as np
import torch
from rank_data import read, OUT as RANK, Frozen
from train_rank import inputs
from train_p2_local import Local
import net_bird as nb

OUT = RANK.parent / 'wide01'


def wide(packed, props):
    p3 = packed[:, 17640:40040].reshape(-1, 28, 40, 20)
    p4 = packed[:, 40040:46760].reshape(-1, 14, 20, 24)
    cells = props[:, :, 4] // 4
    idx = np.arange(len(cells))[:, None]
    y, x = cells // 40, cells % 40
    far = [p3[idx, (y + j).clip(0, 27), (x + i).clip(0, 39)] for j in (-3, 0, 3) for i in (-3, 0, 3) if i or j]
    far += [p4[idx, (y // 2 + j).clip(0, 13), (x // 2 + i).clip(0, 19)] for j, i in [(-2, 0), (0, -2), (0, 2), (2, 0)]]
    return np.concatenate(far, 2)


def relative(props, rank):
    # Residual to the other three hypotheses, support within 40px and 80px.
    x, y, s, _, _ = props.astype('i4').transpose(2, 0, 1)
    z, v = rank[:, :, :2].astype('i4').transpose(2, 0, 1)

    def gap(a):
        return (4 * a - a.sum(1, keepdims=True)) * 2 + 128

    def spread(t):
        return (t[:, :, None] - t[:, None, :]) ** 2

    d = spread(x) + spread(y)
    near = ((d <= 1600).sum(2) - 1) * 64
    mid = ((d <= 6400).sum(2) - 1) * 64
    return (
        np.stack([gap(s), gap(z), gap(v), near, mid, 4 * s - 360, 4 * z - 352, 2 * v - 80], -1)
        .clip(0, 255)
        .astype('u1')
    )


def collect(split, model):
    f = np.load(RANK / (split + '.npz'))
    props = f['props']
    rank = np.load(RANK / (split + '_rank.npy'))
    ims, _ = read(split)
    c = []
    for i in range(0, len(ims), 128):
        c.append(wide(model(ims[i : i + 128], packed=True), props[i : i + 128]))
    features = np.concatenate([inputs(f), np.concatenate(c), relative(props, rank)], 2)
    assert features.shape == (len(ims), 4, 508)
    local = Local().eval().fuse()
    local.load_state_dict(torch.load(RANK / 'context_qat.pt', map_location='cpu', weights_only=True))
    h = (
        nb._int_exec(local, f['x'].reshape(-1, 32, 32), 2, ['head'], 512, 'cuda')[0]
        .permute(0, 2, 3, 1)
        .numpy()
        .reshape(-1, 4, 16, 4)
    )
    np.savez(OUT / (split + '.npz'), features=features, props=props, rank=rank, local=h, y=f['y'], src=f['src'])
    print(split, len(ims), flush=True)


if __name__ == '__main__':
    torch.set_num_threads(3)
    OUT.mkdir(exist_ok=True)
    model = Frozen()
    for split in ['dev', 'cal', 'mine', 'train']:
        collect(split, model)
