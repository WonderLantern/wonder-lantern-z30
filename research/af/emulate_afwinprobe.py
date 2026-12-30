# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF window builder probe (afwin_hook + research/af/modules/af_winprobe, v40).

Usage: emulate_afwinprobe.py AF_WINPROBE.bin
1. The real stock builder 0x101D8F54 (bytes from the firmware in the
   repository root) with the afwin_hook jump at its entry: with the cell zero
   the window is stock; with a cell the callback gets (caller return address,
   centre, size, out) with r4 / sp kept, and a centre it rewrites is used.
2. The module: Run arms it; calls from two callers (AF-C half-pressed or not)
   are counted per caller, AF-C calls are recorded with centre / size / out;
   IMU ticks sample the selection block only when it changes; Run saves an
   AFWINP1 file, disarms both hooks and shows the top AF-C caller.
"""
import struct, sys
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
BLOCK, CELL, IMU = 0xC21A23C0, 0xC1832D30, 0xC1832D48
BASE = 0x10020000


def stub_test(eg):
    from z30_extensions.features.research import afwin_hook as h
    from z30_extensions.assembly import assemble, jump
    STUB, CB, RET = 0x30100000, 0x30200000, 0x30300000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((0x30100000, 0x300000), (0x20000000, 0x10000), (0x101D8000, 0x1000), (0xC1832000, 0x1000)):
        u.mem_map(a, n)
    u.mem_write(0x101D8000, eg[0x101D8000 - BASE:0x101D9000 - BASE])
    assert bytes(u.mem_read(h.SITE, 8)) == h.STOCK
    u.mem_write(STUB, assemble(h.source(), STUB, 64))
    u.mem_write(h.SITE, jump(h.SITE, STUB, 8))
    # cb: save r0..r3 at 0x20001000, set centre x = 20, clobber r4, return
    u.mem_write(CB, assemble('''
        movw r12, #0x1000; movt r12, #0x2000; stm r12, {r0, r1, r2, r3};
        movs r3, #20; strh r3, [r1]; movs r4, #0; bx lr;''', CB, 64))
    C, S, O = 0x20002000, 0x20002010, 0x20002020
    def run(centre):
        u.mem_write(C, struct.pack('<2h', *centre)); u.mem_write(S, struct.pack('<2h', 11, 9))
        u.reg_write(UC_ARM_REG_R0, C); u.reg_write(UC_ARM_REG_R1, S); u.reg_write(UC_ARM_REG_R2, O)
        u.reg_write(UC_ARM_REG_R4, 0x1234); u.reg_write(UC_ARM_REG_SP, 0x20008000); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(h.SITE | 1, RET, count=1000)
        assert u.reg_read(UC_ARM_REG_SP) == 0x20008000 and u.reg_read(UC_ARM_REG_R4) == 0x1234
        return struct.unpack('<4h', u.mem_read(O, 8))
    assert run((9, 5)) == (4, 1, 14, 9), run((9, 5))                 # dormant: stock window (v39 example)
    u.mem_write(CELL, struct.pack('<I', CB | 1))
    assert run((9, 5)) == (15, 1, 25, 9)                              # cb moved the centre to x = 20
    assert struct.unpack('<4I', u.mem_read(0x20001000, 16)) == (RET | 1, C, S, O)
    return True


def main(path):
    eg = __import__('z30_extensions.container', fromlist=['extract_eg']).extract_eg((ROOT / 'Z_30_0120.bin').read_bytes())
    stub_test(eg)
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC4000000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x200000), (0xC1832000, 0x1000),
                 (0xC2370000, 0x10000), (0xC21A0000, 0x10000), (0xC2ABC000, 0x1000), (0xC18EB000, 0x1000),
                 (0xC2A1C000, 0x1000), (0x10000000, 0x400000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0x1021C360, bytes.fromhex('00f0')); u.mem_write(0x101D8F54, bytes.fromhex('dff8'))
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2)); u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
    st = dict(handler=0, text='', files=[])
    def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
    def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    def hook(uc, addr, size, _):
        if addr == 0x10300010:
            st['text'] = bytes(u.mem_read(r(0), 49)).split(b'\0')[0].decode(); assert len(st['text']) <= 40, st['text']; ret(1)
        elif addr == 0x10300020: st['handler'] = r(0); ret(1)
        elif addr == 0x101D8300: u.mem_write(r(0), struct.pack('<Q', 5_000_000)); ret(0)
        elif addr == 0x10211F4C: assert r(0) <= 0x200000, hex(r(0)); ret(POOL)
        elif addr == 0x10035AAC: ret(1)
        elif addr == 0x102C8AFC: st['files'].append(bytearray()); ret(3)
        elif addr == 0x102C8A6A: st['files'][-1] += bytes(u.mem_read(r(1), r(2))); u.mem_write(r(3), struct.pack('<I', r(2))); ret(0)
        elif addr == 0x102C89EE: ret(0)
    for a in (0x10300010, 0x10300020, 0x101D8300, 0x10211F4C, 0x10035AAC, 0x102C8AFC, 0x102C8A6A, 0x102C89EE):
        u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
    RET = 0x10310000
    def call(fn, *args):
        for i, v in enumerate(args): u.reg_write((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[i], v)
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(fn | 1, RET, count=5_000_000)
        return u.reg_read(UC_ARM_REG_R0)
    C, S, O = 0x20003000, 0x20003010, BLOCK + 0x92
    def build(lr, centre, mode=2, half=1):
        u.mem_write(0xC237C7F8, bytes([6, mode])); u.mem_write(0xC237F680, struct.pack('<I', half))
        u.mem_write(C, struct.pack('<2h', *centre)); u.mem_write(S, struct.pack('<2h', 11, 9))
        call(struct.unpack('<I', u.mem_read(CELL, 4))[0], lr, C, S, O)
    tick = lambda: call(struct.unpack('<I', u.mem_read(IMU, 4))[0], 0)
    assert call(LOAD, API, CTX) == 1 and st['text'] == 'Window probe ready, Run=start', st['text']
    call(st['handler'], API, CTX); assert st['text'] == 'Probing, Run=save', st['text']
    u.mem_write(BLOCK + 0x92, struct.pack('<4h', 4, 1, 14, 9)); u.mem_write(BLOCK + 0x7E, struct.pack('<2h', 9, 5))
    build(0x101AB0CB, (9, 5)); build(0x101AB0CB, (8, 6)); build(0x101A8E61, (3, 3))
    build(0x101A8E61, (3, 3), mode=1); build(0x101DE1F7, (0, 0), half=0)
    tick(); tick(); u.mem_write(BLOCK + 0x7E, struct.pack('<h', 8)); tick()
    call(st['handler'], API, CTX); assert st['text'] == 'C 101AB0CB 2/3 t3', st['text']
    assert struct.unpack('<I', u.mem_read(CELL, 4)) == (0,) and struct.unpack('<I', u.mem_read(IMU, 4)) == (0,)
    f = bytes(st['files'][0])
    from importlib.machinery import SourceFileLoader
    s = SourceFileLoader('pwp', str(ROOT / 'research' / 'af' / 'parse_afwinprobe.py')).load_module().load(f)
    assert (s['calls'], s['afc'], s['ticks']) == (5, 3, 3), s
    assert s['callers'] == {0x101AB0CB: [2, 2], 0x101A8E61: [2, 1], 0x101DE1F7: [1, 0]}, s['callers']
    kinds = [e['kind'] for e in s['records']]
    assert kinds == [1, 1, 1, 2, 2], kinds
    assert s['records'][0]['v'] == (9, 5, 11, 9) and s['records'][0]['b'] == BLOCK + 0x92
    call(st['handler'], API, CTX); assert st['text'] == 'Probing, Run=save', st['text']      # new session
    call(st['handler'], API, CTX); assert st['text'] == 'C 00000000 0/0 t0', st['text']
    print('afwin_hook + af_winprobe - OK')
    return f


if __name__ == '__main__':
    main(sys.argv[1])
