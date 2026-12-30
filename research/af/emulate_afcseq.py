# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF-C sequence module (research/af/modules/af_cseq) on a stubbed camera.

Usage: emulate_afcseq.py AF_CSEQ.bin [OUT.BIN] [--sel]
--sel: the -DSEL build. Auto-area half-press ticks in AF-S and AF-C (and one idle
tick) with the selection block 0xC21A23C0 holding a moving main point (+0x60)
and point list (+0xBC); every half-press tick must be kept with its afmode and
the block copy, which parse_afsel.py must read back.
AF object pointer 0xC18C73F4 -> object, object + 0x144 -> AF state 0xC3BB6AC0 (odd
groups point 0xC18C73F4 at an object without a state: the last good one is used). Ticks with
an AF-S half-press, an idle tick and AF-C half-press ticks whose 3 x 3 group
moves; a state halfword at +0x1234 holds the group's centre X / 4. Only the
AF-C ticks are kept, each with its frames and a state copy, and the parser
must name +0x1234 (X) as the best-correlated word.
"""
import struct, sys
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *

OBJ, STATE = 0xC2C55EA0, 0xC3BB6AC0


def main(path, out=None, sel=False):
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC4000000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x400000), (0xC2370000, 0x10000), (0xC25A0000, 0x10000),
                 (0xC18C0000, 0x10000), (0xC2C50000, 0x10000), (0xC3BB0000, 0x10000), (0xC1832000, 0x1000), (0xC2ABC000, 0x1000),
                 (0xC18EB000, 0x1000), (0xC2A1C000, 0x1000), (0xC21A0000, 0x10000), (0x10000000, 0x400000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2)); u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    u.mem_write(0x1021C360, bytes.fromhex('00f0'))
    u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
    u.mem_write(0xC18C73F4, struct.pack('<I', OBJ)); u.mem_write(OBJ + 0x144, struct.pack('<I', STATE))
    st = dict(handler=0, text='', files={}, fd=None)
    def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
    def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    t = [1_000_000]
    def hook(uc, addr, size, _):
        if addr == 0x10300010: st['text'] = bytes(u.mem_read(r(0), 41)).split(b'\0')[0].decode(); ret(1)
        elif addr == 0x10300020: st['handler'] = r(0); ret(1)
        elif addr == 0x101D8300: u.mem_write(r(0), struct.pack('<Q', t[0])); ret(0)
        elif addr == 0x10211F4C: assert r(0) <= 0x400000, hex(r(0)); ret(POOL)
        elif addr == 0x10035AAC: ret(1)
        elif addr == 0x102C8AFC: name = bytes(u.mem_read(r(0), 32)).split(b'\0')[0].decode(); st['files'][name] = bytearray(); st['fd'] = name; ret(3)
        elif addr == 0x102C8A6A: st['files'][st['fd']] += bytes(u.mem_read(r(1), r(2))); u.mem_write(r(3), struct.pack('<I', r(2))); ret(0)
        elif addr == 0x102C89EE: ret(0)
    for a in (0x10300010, 0x10300020, 0x101D8300, 0x10211F4C, 0x10035AAC, 0x102C8AFC, 0x102C8A6A, 0x102C89EE):
        u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
    RET = 0x10310000
    def call(fn, *args):
        for i, v in enumerate(args): u.reg_write((UC_ARM_REG_R0, UC_ARM_REG_R1)[i], v)
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(fn | 1, RET, count=50_000_000)
        return u.reg_read(UC_ARM_REG_R0)
    W = lambda a, v: u.mem_write(a, struct.pack('<I', v))
    assert call(LOAD, API, CTX) == 1 and st['text'] == 'AF-C sequence ready', st['text']
    assert call(st['handler'], API, CTX) == 1 and st['text'] == 'AF-C log armed, Run=save', st['text']
    tick = struct.unpack('<I', u.mem_read(0xC1832D48, 4))[0]
    if sel:
        BLK = 0xC21A23C0
        plan = [(1, 1, 40), (1, 1, 40), (0, 2, 0), (1, 2, 30), (1, 2, 41), (1, 2, 22), (1, 2, 50)]
        for half, mode, main_pt in plan:
            W(0xC237F680, half); u.mem_write(0xC237C7F8, bytes([6, mode])); W(0xC25A1E70, 2); W(0xC237CAFC, 0)
            u.mem_write(BLK + 0x60, struct.pack('<H', main_pt))
            u.mem_write(BLK + 0xBC, struct.pack('<4H', 3, main_pt, main_pt + 1, main_pt + 9))
            t[0] += 50_000; call(tick, 0)
        assert call(st['handler'], API, CTX) == 1 and st['text'] == 'Saved, AF-C ticks 6', st['text']
        (name, data), = st['files'].items()
        assert name.startswith('A:\\Z30\\CQ') and data[:8] == b'AFCSEQ3\0', (name, data[:8])
    else:
        tick = struct.unpack('<I', u.mem_read(0xC1832D48, 4))[0]
        def frame_group(c, row):
            x0, y0 = 0x41E + 0x1F0 * c, 0x2D1 + 0x146 * row
            return [(x0 + 0x1F0 * i, y0 + 0x146 * j, x0 + 0x1F0 * i + 484, y0 + 0x146 * j + 314) for j in range(3) for i in range(3)]
        plan = [(1, 1, 0, 0)] * 3 + [(0, 2, 0, 0)] * 2 + [(1, 2, c, row) for c, row in ((0, 1), (1, 1), (2, 2), (4, 3), (3, 1), (5, 4), (2, 0))]
        for half, mode, c, row in plan:
            fr = frame_group(c, row)
            W(0xC237F680, half); u.mem_write(0xC237C7F8, bytes([6, mode])); W(0xC25A1E70, 2)
            W(0xC237CAFC, len(fr)); u.mem_write(0xC237C874, b''.join(struct.pack('<4h', *f) for f in fr))
            u.mem_write(0xC18C73F4, struct.pack('<I', OBJ if c % 2 == 0 else 0xC2C51000))
            cx = sum(a + b for a, _, b, _ in fr) // (2 * len(fr))
            u.mem_write(STATE + 0x1234, struct.pack('<h', cx // 4)); u.mem_write(STATE + 0x2000, struct.pack('<I', t[0]))
            t[0] += 50_000; call(tick, 0)
        assert call(st['handler'], API, CTX) == 1 and st['text'] == 'Saved, AF-C ticks 7', st['text']
        (name, data), = st['files'].items()
        assert name.startswith('A:\\Z30\\CQ') and data[:8] == b'AFCSEQ2\0', name
    if out: open(out, 'wb').write(bytes(data))
    print(name, len(data), 'bytes - OK')
    return bytes(data)


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--sel']
    main(args[0], args[1] if len(args) > 1 else None, '--sel' in sys.argv)
