# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Bit-compare both sparse KD graphs to their PyTorch checkpoints on ARM."""

import os
import struct
import tempfile
import numpy as np
import torch
from kd_peak import Peak, OUT
from kd_guard import usb, ex


def check():
    os.environ['QNN_UNROLL'] = '1'
    os.environ['QNN_FIRST_PAIR'] = '1'
    os.environ.pop('QNN_EXPAND_PAIR', None)
    q = ex.qnn
    peak = Peak().eval().fuse()
    peak.load_state_dict(torch.load(OUT / 'peak.pt', map_location='cpu', weights_only=True))
    a = ex.model_to_qnn_net(peak, False)
    a['shape'] = (1, 4, 240)
    b = ex.model_to_qnn_net(usb.model('b7m_320', OUT / 'ep09'))
    b.update(shape=(1, 4, 20), outputs=['head8'], ops=[op for op in b['ops'] if op['name'] in ('p3_pw', 'head8')])
    b['ops'][0]['ins'] = ['input']
    rng = np.random.default_rng(4128)
    with tempfile.TemporaryDirectory() as tmp:
        code, syms = q.build(tmp)
    for path, net in [(OUT / 'peak4.qnn', a), (OUT / 'guard/tail.qnn', b)]:
        blob = path.read_bytes()
        h = struct.unpack_from(q.HEAD, blob)
        emu = q.Emu(code, syms)
        emu.u.mem_write(emu.MODEL, blob)
        shape = net['shape']
        for x in [np.zeros(shape), np.full(shape, 255), rng.integers(256, size=shape), rng.integers(65, size=shape)]:
            ref = q.run(net, x.astype('i8'))[net['outputs'][0]]
            emu.u.mem_write(emu.ARENA + h[4], x.astype('u1').tobytes())
            _, steps = emu.call('qnn_run', emu.MODEL, emu.ARENA, 0, h[2])
            assert emu.u.mem_read(emu.ARENA + h[9], ref.size) == ref.astype('u1').tobytes()
        print(path.name, h[13], 'MACs', steps, 'ARM instructions, 4/4 matched')


if __name__ == '__main__':
    check()
