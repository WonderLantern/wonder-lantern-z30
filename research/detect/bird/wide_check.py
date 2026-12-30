# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Check legacy replay and C trace vs independent Python training features."""

import numpy as np
import torch
from torch.nn import functional as F
from wide_data import OUT
from train_p2_local import Local
import export_bird as ex
from kd_replay import Replay, build, verify, dd


def check():
    torch.set_num_threads(3)
    m = Local(2).eval().fuse()
    m.load_state_dict(torch.load(OUT / 'pair_qat.pt', weights_only=True, map_location='cpu'))
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (16, 16, 8)
    for split in ['dev', 'cal']:
        f = np.load(OUT / (split + '.npz'))
        r = np.load(OUT / (split + '_raw.npy')).astype(int)
        crops = np.load(OUT / (split + '_pairs.npy'), mmap_mode='r')
        context = np.load(OUT / (split + '_wide.npy')).astype(int)
        x, y, s, _, pos = f['props'].transpose(2, 0, 1)
        rank = f['rank'][:, :, 0].astype(int)
        v = rank + 2 * s
        d = (x - 160) ** 2 + (y - 112) ** 2
        idx = np.arange(len(x))
        prior = v.argmax(1)
        original = (idx, prior)
        preserve = (d[original] > 48**2) & (s[original] >= 117) & ((rank + s)[original] >= 242)
        joint = v + context[:, :, 0] + np.maximum(0, 36 - d // 64)
        joint[original] += 9
        j = joint.argmax(1)
        mask = (r[:, 73] > 0) & ((r[:, 30] == 0) | (r[:, 79] % 2 == 1)) & ~preserve
        sel = idx[mask], j[mask]
        np.testing.assert_array_equal(j[mask], r[mask, 76])
        np.testing.assert_array_equal(pos[sel], r[mask, 72])
        np.testing.assert_array_equal(context[sel][:, 0], (r[mask, 77] >> 12) % 256)
        pairs = np.flatnonzero(mask & (r[:, 77] >> 20 > 3))
        assert len(pairs) > 0
        for i in pairs:
            view = torch.from_numpy(crops[i, j[i]].copy()).float()
            inp = F.pixel_unshuffle(view, 2).permute(1, 2, 0).numpy().astype('i8')
            h = ex.qnn.run(net, inp)['head']
            assert (h[:, :, 3].sum() + 8) // 16 == r[i, 77] >> 20
        print(split, mask.sum(), 'joint decisions and', len(pairs), 'dual-view scores matched')
    build(True, True, True)
    legacy = Replay(OUT.parent / 'kd01/guard', field=True)
    for split in ['hw', 'field']:
        images = dd.frames(split)
        verify(np.load(OUT.parent / 'field01' / (split + '_raw.npy')), legacy.raw(images))
        print(split, len(images), 'legacy results unchanged')


if __name__ == '__main__':
    check()
