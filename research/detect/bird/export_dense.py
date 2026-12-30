# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Check footprint, exported int8 model and ARM arithmetic of the independent head."""

import os
import tempfile
import struct
import numpy as np
from dense_data import OUT
import export_bird as ex
import usb_v2_check as usb

WIDTH = 8


def networks():
    yield 'dense', OUT / f'dense{WIDTH}.qnn', 26880, 4480, 76096
    yield 'native', OUT / 'local.qnn', 1024, 64, 25280


def header(path):
    lines = []
    for name, src, features, output, limit in networks():
        blob = src.read_bytes()
        h = struct.unpack_from('<16I', blob)
        assert h[0] == 0x314E4E51 and h[1] == len(blob) and h[3] <= limit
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
    main = (usb.OUT / 'b7m_320/bird.qnn').read_bytes()
    h = struct.unpack_from(q.HEAD, main)
    assert h[5] >= 57984 and h[3] - h[5] >= 76096
    with tempfile.TemporaryDirectory() as tmp:
        code, syms = q.build(tmp)
    for name, src, _, _, _ in networks():
        blob = src.read_bytes()
        h = struct.unpack_from(q.HEAD, blob)
        if name == 'dense':
            x = np.load(OUT / 'dev.npy', mmap_mode='r')[0]
            ref = np.load(OUT / f'dev_{WIDTH}.npy', mmap_mode='r')[0]
        else:
            x = ex._unshuffle_np(np.load(OUT / 'dev_local.npz')['x'][0], 2)
            ref = np.load(OUT / 'dev_verify.npy')[0]
        emu = q.Emu(code, syms)
        emu.u.mem_write(emu.MODEL, blob)
        emu.u.mem_write(emu.ARENA + h[4], x.astype('u1').tobytes())
        _, steps = emu.call('qnn_run', emu.MODEL, emu.ARENA, 0, h[2])
        assert emu.u.mem_read(emu.ARENA + h[9], ref.size) == ref.astype('u1').tobytes()
        print(name, len(blob), h[13], 'MACs', steps, 'ARM instructions', flush=True)


if __name__ == '__main__':
    verify()
