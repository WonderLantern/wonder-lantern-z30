# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Export a fixed twelve-cell head and verify both new ARM kernels."""

import os
import struct
import tempfile
import torch
import numpy as np
from train_p2 import P2, infer
from train_p2_local import Local
from p2_data import OUT
from p2_replay import COUNT
import export_bird as ex
import usb_v2_check as usb
import net_bird as nb


def header(path):
    lines = []
    for name, features, output in [('p2', COUNT * 240, COUNT * 8), ('local', 1024, 64)]:
        blob = (OUT / (name + '_arm.qnn')).read_bytes()
        h = struct.unpack_from('<16I', blob)
        assert h[0] == 0x314E4E51 and h[1] == len(blob) and h[3] <= 25280
        assert h[4] + features <= h[3] and h[11] == output and h[9] + output <= h[3]
        lines.append(f'static const uint8_t {name}_data[] __attribute__((aligned(8))) = {{')
        for i in range(0, len(blob), 32):
            lines.append(','.join(map(str, blob[i : i + 32])) + ',')
        lines.append('};')
    path.write_text('\n'.join(lines) + '\n', encoding='ascii')


def verify():
    os.environ['QNN_UNROLL'] = '1'
    os.environ.pop('QNN_EXPAND_PAIR', None)
    q = ex.qnn
    torch.set_num_threads(3)
    with tempfile.TemporaryDirectory() as tmp:
        code, syms = q.build(tmp)
    # These two feature maps must still be live after all three output heads.
    main = (usb.OUT / 'b7m_320/bird.qnn').read_bytes()
    assert struct.unpack_from(q.HEAD, main)[2] == 37
    for op, start, end in [(34, 35584, 57984), (35, 6464, 13184)]:
        assert struct.unpack_from(q.OP, main, 64 + op * 36)[10] == start
        for i in range(op, 37):
            o = struct.unpack_from(q.OP, main, 64 + i * 36)
            assert o[12] >= end or o[12] + o[5] * o[8] * o[9] <= start
    for name, cls in [('p2', P2), ('local', Local)]:
        m = cls().eval().fuse()
        m.load_state_dict(torch.load(OUT / (name + '_qat.pt'), map_location='cpu', weights_only=True))
        net = ex.model_to_qnn_net(m, False)
        if name == 'p2':
            x = np.load(OUT / 'dev.npz')['x'][:1, :COUNT]
            ref = infer(m, x)
        else:
            img = np.load(OUT / 'dev_local.npz')['x'][:1]
            x = ex._unshuffle_np(img[0], 2)
            ref = nb._int_exec(m, img, 2, ['head'], 1)[0][0].permute(1, 2, 0).numpy()
        net['shape'] = x.shape
        t = q.run(net, x.astype('i8'))
        np.testing.assert_array_equal(t['head'], ref)
        blob, info = q.pack(net, t)
        emu = q.Emu(code, syms)
        emu.u.mem_write(emu.MODEL, blob)
        emu.u.mem_write(emu.ARENA + info['at']['input'], x.astype('u1').tobytes())
        _, steps = emu.call('qnn_run', emu.MODEL, emu.ARENA, 0, len(net['ops']))
        assert emu.u.mem_read(emu.ARENA + info['at']['head'], ref.size) == ref.tobytes()
        print(name, 'bytes', len(blob), 'MACs', sum(info['macs']), 'ARM instructions', steps, flush=True)
        (OUT / (name + '_arm.qnn')).write_bytes(blob)


if __name__ == '__main__':
    verify()
