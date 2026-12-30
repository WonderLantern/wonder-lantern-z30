# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF-C tuning module (research/af/modules/af_tune) on a stubbed camera.

Usage: emulate_aftune.py AF_TUNE.bin [--log]
Stock tables: search window entry 4 at 0xC18852E4 = 11 x 9, AF-C group size at
0xC18851AA = 3 x 3. Run arms preset 1 (window 9 x 7, group 7 x 7): AF-C ticks
must write it, an AF-S tick must put the stock values back. Runs 2 and 3 select
the next presets; run 4 is stock: the IMU hook is released and the tables are
stock again. --log (-DLOG build): AF-C half-press ticks copy the selection
block 0xC21A23C0, and runs 2..4 each save an AFCSEQ3 file for the preset used.
"""
import struct, sys
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *

WIN, GRP = 0xC18852E4, 0xC18851AA


def main(path, log=False):
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK = 0x30000000, 0x20000000, 0x20000100, 0x20008000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (0xC1832000, 0x1000), (0xC1885000, 0x1000),
                 (0xC2370000, 0x10000), (0xC21A0000, 0x10000), (0xC25A0000, 0x10000), (0xC2ABC000, 0x1000),
                 (0xC18EB000, 0x1000), (0xC2A1C000, 0x1000), (0xC4000000, 0x100000), (0x10000000, 0x400000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0x1021C360, bytes.fromhex('00f0'))
    u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
    u.mem_write(WIN, struct.pack('<2hI', 11, 9, 1)); u.mem_write(GRP, struct.pack('<2h', 3, 3))
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2)); u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    st = dict(handler=0, text='', files={}, fd=None)
    t = [1_000_000]
    def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
    def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    def hook(uc, addr, size, _):
        if addr == 0x10300010: st['text'] = bytes(u.mem_read(r(0), 49)).split(b'\0')[0].decode(); ret(1)
        elif addr == 0x10300020: st['handler'] = r(0); ret(1)
        elif addr == 0x101D8300: u.mem_write(r(0), struct.pack('<Q', t[0])); ret(0)
        elif addr == 0x10211F4C: assert r(0) <= 0x100000, hex(r(0)); ret(0xC4000000)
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
        u.emu_start(fn | 1, RET, count=1_000_000)
        return u.reg_read(UC_ARM_REG_R0)
    tables = lambda: struct.unpack('<2h', u.mem_read(WIN, 4)) + struct.unpack('<2h', u.mem_read(GRP, 4))
    def tick(mode, main=0):
        u.mem_write(0xC237C7F8, bytes([6, mode])); u.mem_write(0xC237F680, struct.pack('<I', 1))
        u.mem_write(0xC21A23C0 + 0x60, struct.pack('<H', main)); t[0] += 1_000_000
        call(struct.unpack('<I', u.mem_read(0xC1832D48, 4))[0], 0)
    ready = 'AF-C tune+log ready, Run=next' if log else 'AF-C tune ready, Run=next'
    assert call(LOAD, API, CTX) == 1 and st['text'] == ready, st['text']
    call(st['handler'], API, CTX); assert st['text'] == 'AF-C window 9x7, group 7x7', st['text']
    tick(2, 30); assert tables() == (9, 7, 7, 7), tables()
    assert struct.unpack('<I', u.mem_read(WIN + 4, 4))[0] == 1
    tick(1); assert tables() == (11, 9, 3, 3), tables()
    tick(2, 31); assert tables() == (9, 7, 7, 7), tables()
    call(st['handler'], API, CTX); assert st['text'] == 'AF-C window 7x7, group 9x7', st['text']
    tick(2, 40); assert tables() == (7, 7, 9, 7), tables()
    call(st['handler'], API, CTX); assert st['text'] == 'AF-C window 7x5, group 5x5', st['text']
    tick(2); assert tables() == (7, 5, 5, 5), tables()
    call(st['handler'], API, CTX); assert st['text'] == 'Stock (off)', st['text']
    assert tables() == (11, 9, 3, 3) and struct.unpack('<I', u.mem_read(0xC1832D48, 4))[0] == 0
    call(st['handler'], API, CTX); assert st['text'] == 'AF-C window 9x7, group 7x7', st['text']
    if log:
        files = list(st['files'].values())
        assert len(files) == 3, list(st['files'])
        presets = [struct.unpack_from('<I', f, 28)[0] for f in files]
        counts = [struct.unpack_from('<I', f, 8)[0] for f in files]
        assert presets == [0, 1, 2] and counts == [2, 1, 1], (presets, counts)
        assert all(f[:8] == b'AFCSEQ3\0' for f in files)
        assert struct.unpack_from('<H', files[0], 32 + 128 + 0x60)[0] == 30
        assert struct.unpack_from('<H', files[0], 32 + 2 * (128 + 0x1C0) - 0x1C0 + 0x60)[0] == 31
        st['files_out'] = files
    else:
        assert not st['files']
    print('af_tune presets - OK')
    return True


if __name__ == '__main__':
    main(sys.argv[1], '--log' in sys.argv)
