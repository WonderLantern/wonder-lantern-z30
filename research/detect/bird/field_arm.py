# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Bit-compare exported QNNs with checkpoints using the actual ARM kernels."""

import os
import struct
import tempfile
import numpy as np
import torch
from field_data import OUT
from train_pupil import Pupil
from train_p2_local import Local
import export_bird as ex


def check(wide=False):
    os.environ['QNN_UNROLL'] = '1'
    os.environ['QNN_FIRST_PAIR'] = '1'
    os.environ.pop('QNN_EXPAND_PAIR', None)
    q = ex.qnn
    rng = np.random.default_rng(8161)
    with tempfile.TemporaryDirectory() as tmp:
        code, syms = q.build(tmp)
    folder = OUT
    models = [(Local, 'qat.pt', 'qat.qnn', (16, 16, 4)), (Pupil, 'pupil_qat.pt', 'pupil.qnn', (8, 8, 4))]
    if wide:
        from train_wide import Wide

        folder = OUT.parent / 'wide01'
        models = [(Wide, 'qat.pt', 'wide.qnn', (1, 4, 508)), (lambda: Local(2), 'pair_qat.pt', 'pair.qnn', (16, 16, 8))]
    for cls, checkpoint, path, shape in models:
        m = cls().eval().fuse()
        m.load_state_dict(torch.load(folder / checkpoint, map_location='cpu', weights_only=True))
        net = ex.model_to_qnn_net(m, False)
        net['shape'] = shape
        blob = (folder / path).read_bytes()
        h = struct.unpack_from(q.HEAD, blob)
        emu = q.Emu(code, syms)
        emu.u.mem_write(emu.MODEL, blob)
        for x in [np.zeros(shape), np.full(shape, 255), rng.integers(256, size=shape), rng.integers(65, size=shape)]:
            ref = q.run(net, x.astype('i8'))[net['outputs'][0]]
            emu.u.mem_write(emu.ARENA + h[4], x.astype('u1').tobytes())
            _, steps = emu.call('qnn_run', emu.MODEL, emu.ARENA, 0, h[2])
            assert emu.u.mem_read(emu.ARENA + h[9], ref.size) == ref.astype('u1').tobytes()
        print(path, h[13], 'MACs', steps, 'ARM instructions, 4/4 matched')


if __name__ == '__main__':
    import sys

    check('--wide' in sys.argv)
