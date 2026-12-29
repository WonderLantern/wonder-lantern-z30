# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF-C hysteresis module (research/af/modules/af_hyst) and the afsel_hook stub.

Usage: emulate_afhyst.py AF_HYST.bin
1. The wrapper from src/z30_extensions/features/afsel_hook.py is assembled at
   a scratch address over a stubbed stock body (0x101ACF28 / 0x101ACF54): with
   the cell zero it returns the stock pick; with a cell, only for the return
   address 0x101AAD4F, it returns cb(picked, list); r4 and sp are preserved.
2. The module: Run arms preset 0 ("near median", keep = count / 4). A 9-entry
   candidate list (points 20..28 with values 0..800, plus the previous main
   point 30 from block +0x60 at rank 5, one from the median rank 4) with stock
   pick 24 must return 30 in AF-C and 24 in AF-S; with the previous point missing it returns 21; at rank 8 it
   returns 21 for preset 0 and 30 for preset 2 ("always"). Each Run saves an
   AFHYST1 file; after the third the hooks are released.
"""
import struct, sys
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
BLOCK, CELL, IMU = 0xC21A23C0, 0xC1832D40, 0xC1832D48


def stub_test():
    from z30_extensions.features.research import afsel_hook as h
    from z30_extensions.assembly import assemble
    STUB, LIST, CB = 0x30100000, 0x20004000, 0x30200000
    raw = assemble(h.source(), STUB, 80)
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((0x30100000, 0x200000), (0x20000000, 0x10000), (0x101AA000, 0x4000), (0xC1832000, 0x1000)):
        u.mem_map(a, n)
    u.mem_write(STUB, raw)
    u.mem_write(h.BODY, bytes.fromhex('0520 0021 70bd'))          # movs r0,#5; movs r1,#0; pop {r4-r6,pc}
    u.mem_write(h.ONE, bytes.fromhex('0720 70bd'))                # movs r0,#7; pop {r4-r6,pc}
    u.mem_write(CB, bytes.fromhex('0846 7047'))                   # mov r0,r1; bx lr
    def run(count, lr):
        u.reg_write(UC_ARM_REG_R0, count); u.reg_write(UC_ARM_REG_R1, LIST); u.reg_write(UC_ARM_REG_SP, 0x20008000)
        u.reg_write(UC_ARM_REG_R4, 0x1234)
        u.reg_write(UC_ARM_REG_LR, lr); u.emu_start(STUB | 1, lr & ~1, count=1000)
        assert u.reg_read(UC_ARM_REG_R4) == 0x1234 and u.reg_read(UC_ARM_REG_SP) == 0x20008000
        return u.reg_read(UC_ARM_REG_R0)
    assert run(9, h.CALLER_RETURN) == 5 and run(1, h.CALLER_RETURN) == 7
    u.mem_write(CELL, struct.pack('<I', CB | 1))
    assert run(9, h.CALLER_RETURN) == LIST, 'callback must get the list pointer'
    assert run(9, 0x101AA101) == 5, 'other callers keep the stock pick'
    u.mem_write(CELL, struct.pack('<I', 0))
    return True


def main(path):
    stub_test()
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC4000000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x100000), (0xC1832000, 0x1000), (0xC1885000, 0x1000),
                 (0xC2370000, 0x10000), (0xC21A0000, 0x10000), (0xC2ABC000, 0x1000), (0xC18EB000, 0x1000),
                 (0xC2A1C000, 0x1000), (0x10000000, 0x400000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0x1021C360, bytes.fromhex('00f0')); u.mem_write(0x101ACF20, bytes.fromhex('dff8'))
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2)); u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
    u.mem_write(0xC18852E4, struct.pack('<2hI', 11, 9, 1)); u.mem_write(0xC18851AA, struct.pack('<2h', 3, 3))
    st = dict(handler=0, text='', files={}, fd=None)
    def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
    def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    def hook(uc, addr, size, _):
        if addr == 0x10300010: st['text'] = bytes(u.mem_read(r(0), 49)).split(b'\0')[0].decode(); ret(1)
        elif addr == 0x10300020: st['handler'] = r(0); ret(1)
        elif addr == 0x101D8300: u.mem_write(r(0), struct.pack('<Q', 5_000_000)); ret(0)
        elif addr == 0x10211F4C: assert r(0) <= 0x100000, hex(r(0)); ret(POOL)
        elif addr == 0x10035AAC: ret(1)
        elif addr == 0x102C8AFC: name = bytes(u.mem_read(r(0), 32)).split(b'\0')[0].decode(); st['files'][name + str(len(st['files']))] = bytearray(); st['fd'] = name + str(len(st['files']) - 1); ret(3)
        elif addr == 0x102C8A6A: st['files'][st['fd']] += bytes(u.mem_read(r(1), r(2))); u.mem_write(r(3), struct.pack('<I', r(2))); ret(0)
        elif addr == 0x102C89EE: ret(0)
    for a in (0x10300010, 0x10300020, 0x101D8300, 0x10211F4C, 0x10035AAC, 0x102C8AFC, 0x102C8A6A, 0x102C89EE):
        u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
    RET = 0x10310000
    def call(fn, *args):
        for i, v in enumerate(args): u.reg_write((UC_ARM_REG_R0, UC_ARM_REG_R1)[i], v)
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(fn | 1, RET, count=5_000_000)
        return u.reg_read(UC_ARM_REG_R0)
    LIST = 0x20004000
    def pick(mode, prev, prev_value):
        pts = [(20 + i, 100 * i) for i in range(9)]
        pts = [(p, v) for p, v in pts if p != 30] + ([(30, prev_value)] if prev_value is not None else [])
        u.mem_write(LIST, struct.pack('<HH', len(pts), (len(pts) - 1) // 2 + 1) + b''.join(struct.pack('<HHi', p, 0, v) for p, v in pts))
        u.mem_write(0xC237C7F8, bytes([6, mode])); u.mem_write(BLOCK + 0x60, struct.pack('<H', prev))
        return call(struct.unpack('<I', u.mem_read(CELL, 4))[0], 24, LIST)
    assert call(LOAD, API, CTX) == 1 and st['text'] == 'AF-C hold ready, Run=next', st['text']
    call(st['handler'], API, CTX); assert st['text'] == 'Hold prev point: near median', st['text']
    assert pick(2, 30, 450) == 30            # 10 candidates: rank 5, median rank 4, keep 10 // 4 = 2
    assert pick(1, 30, 450) == 24            # AF-S: stock
    assert pick(2, 30, None) == 24           # previous point not a candidate
    assert pick(2, 30, 10_000) == 24         # rank 9, 5 away from the median rank
    u.mem_write(0xC237C7F8, bytes([6, 2])); call(struct.unpack('<I', u.mem_read(IMU, 4))[0], 0)
    assert struct.unpack('<2h', u.mem_read(0xC18852E4, 4)) == (7, 5) and struct.unpack('<2h', u.mem_read(0xC18851AA, 4)) == (5, 5)
    call(st['handler'], API, CTX); assert st['text'] == 'Hold prev point: wide', st['text']
    call(st['handler'], API, CTX); assert st['text'] == 'Hold prev point: always', st['text']
    assert pick(2, 30, 10_000) == 30
    call(st['handler'], API, CTX); assert st['text'] == 'Saved. Stock (off)', st['text']
    assert struct.unpack('<2I', u.mem_read(CELL, 8)) == (0, 0) and struct.unpack('<I', u.mem_read(IMU, 4)) == (0,)
    assert struct.unpack('<2h', u.mem_read(0xC18852E4, 4)) == (11, 9)
    files = list(st['files'].values())
    assert len(files) == 3 and all(f[:8] == b'AFHYST1\0' for f in files)
    assert [struct.unpack_from('<2I', f, 8) for f in files] == [(3, 0), (0, 1), (1, 2)], [struct.unpack_from('<2I', f, 8) for f in files]
    q = struct.unpack_from('<I5Hh4i', files[0], 32)
    assert q[1:7] == (10, 5, 24, 30, 30, 5), q
    print('af_hyst + afsel_hook stub - OK')
    return files


if __name__ == '__main__':
    main(sys.argv[1])
