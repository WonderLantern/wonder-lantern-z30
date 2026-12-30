# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF-C anchor module (research/af/modules/af_anchor) and the afanchor_hook stub.

Usage: emulate_afanchor.py AF_ANCHOR.bin
       emulate_afanchor.py AF_ANCHOR_DIAG.bin --diag   (-DDIAG build, v39)
1. The stub is assembled over a stubbed 0x101D8F54: with the cell zero it calls
   the stock window builder with r0 = r4 + 0x7E and returns to 0x101AC5AC with
   r4 kept; with a cell it first calls cb(r4).
2. The module (preset 0: radius 2, lost after 6), AF-C half-pressed: the first
   main cell (12, 5) is anchored; small moves (13, 5) pull the anchor a quarter
   of the way; jumps (20, 1) are ignored and the centre written back stays on
   the anchor; six jumps in a row re-anchor at the new cell; AF-S or a released
   half-press leaves the centre untouched and drops the anchor. Runs save an
   AFANCH1 file per preset and the fourth Run releases both hooks.
"""
import struct, sys
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
BLOCK, CELL, IMU = 0xC21A23C0, 0xC1832D40, 0xC1832D48


def stub_test():
    from z30_extensions.features.research import afanchor_hook as h
    from z30_extensions.assembly import assemble
    STUB, CB = 0x30100000, 0x30200000
    raw = assemble(h.source(), STUB, 64)
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((0x30100000, 0x200000), (0x20000000, 0x10000), (0x101AC000, 0x1000), (0x101D8000, 0x1000), (0xC1832000, 0x1000)):
        u.mem_map(a, n)
    u.mem_write(STUB, raw)
    u.mem_write(h.WINDOW, bytes.fromhex('0246 7047'))             # mov r2,r0; bx lr  (r2 = centre pointer)
    u.mem_write(CB, bytes.fromhex('0346 0024 7047'))              # mov r3,r0; movs r4,#0 (clobber); bx lr
    def run():
        u.reg_write(UC_ARM_REG_R4, 0x20004000); u.reg_write(UC_ARM_REG_R3, 0); u.reg_write(UC_ARM_REG_SP, 0x20008000)
        u.emu_start(STUB | 1, h.RETURN, count=1000)
        assert u.reg_read(UC_ARM_REG_SP) == 0x20008000 and u.reg_read(UC_ARM_REG_R4) == 0x20004000
        return u.reg_read(UC_ARM_REG_R2), u.reg_read(UC_ARM_REG_R3)
    assert run() == (0x20004000 + 0x7E, 0)
    u.mem_write(CELL, struct.pack('<I', CB | 1))
    r2, r3 = run()
    assert r2 == 0x2000407E, hex(r2)          # cb ran (it clobbered r4; the stub restored it)
    return True


def main(path, *opts):
    diag = '--diag' in opts
    stub_test()
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC4000000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x100000), (0xC1832000, 0x1000), (0xC1885000, 0x1000),
                 (0xC2370000, 0x10000), (0xC21A0000, 0x10000), (0xC2ABC000, 0x1000), (0xC18EB000, 0x1000),
                 (0xC2A1C000, 0x1000), (0x10000000, 0x400000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0x1021C360, bytes.fromhex('00f0')); u.mem_write(0x101AC5A4, bytes.fromhex('dff8'))
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2)); u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
    u.mem_write(0xC18852E4, struct.pack('<2hI', 11, 9, 1)); u.mem_write(0xC18851AA, struct.pack('<2h', 3, 3))
    st = dict(handler=0, text='', files=[], fd=None)
    def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
    def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    def hook(uc, addr, size, _):
        if addr == 0x10300010: st['text'] = bytes(u.mem_read(r(0), 49)).split(b'\0')[0].decode(); ret(1)
        elif addr == 0x10300020: st['handler'] = r(0); ret(1)
        elif addr == 0x101D8300: u.mem_write(r(0), struct.pack('<Q', 5_000_000)); ret(0)
        elif addr == 0x10211F4C: assert r(0) <= 0x100000, hex(r(0)); ret(POOL)
        elif addr == 0x10035AAC: ret(1)
        elif addr == 0x102C8AFC: st['files'].append(bytearray()); ret(3)
        elif addr == 0x102C8A6A: st['files'][-1] += bytes(u.mem_read(r(1), r(2))); u.mem_write(r(3), struct.pack('<I', r(2))); ret(0)
        elif addr == 0x102C89EE: ret(0)
    for a in (0x10300010, 0x10300020, 0x101D8300, 0x10211F4C, 0x10035AAC, 0x102C8AFC, 0x102C8A6A, 0x102C89EE):
        u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
    RET = 0x10310000
    def call(fn, *args):
        for i, v in enumerate(args): u.reg_write((UC_ARM_REG_R0, UC_ARM_REG_R1)[i], v)
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(fn | 1, RET, count=5_000_000)
        return u.reg_read(UC_ARM_REG_R0)
    def cycle(x, y, mode=2, half=1):
        u.mem_write(0xC237C7F8, bytes([6, mode])); u.mem_write(0xC237F680, struct.pack('<I', half))
        u.mem_write(BLOCK + 0x7E, struct.pack('<h', x)); u.mem_write(BLOCK + 0x80, struct.pack('<h', y))
        call(struct.unpack('<I', u.mem_read(CELL, 4))[0], BLOCK)
        return struct.unpack('<h', u.mem_read(BLOCK + 0x7E, 2))[0], struct.unpack('<h', u.mem_read(BLOCK + 0x80, 2))[0]
    assert call(LOAD, API, CTX) == 1 and st['text'] == 'AF-C anchor ready, Run=next', st['text']
    call(st['handler'], API, CTX); assert st['text'] == 'Anchor: radius 2, lost after 6', st['text']
    if diag:
        return diag_run(u, st, call, cycle, API, CTX)
    assert cycle(12, 5) == (12, 5)                       # anchored
    assert cycle(20, 1) == (12, 5)                       # jump ignored
    assert cycle(14, 5) == (13, 5)                       # 12 + 2/4 -> 12.5 -> rounds to 13
    for _ in range(4): assert cycle(3, 9) == (13, 5)     # jumps 1..4 (the one above was a follow: miss reset)
    assert cycle(3, 9) == (13, 5)                        # 5th
    assert cycle(3, 9) == (3, 9)                         # 6th: lost -> re-anchored there
    assert cycle(7, 7, mode=1) == (7, 7)                 # AF-S: untouched, anchor dropped
    assert cycle(20, 2) == (20, 2)                       # new half-press region anchors afresh
    assert cycle(10, 2, half=0) == (10, 2)               # released: untouched
    call(struct.unpack('<I', u.mem_read(IMU, 4))[0], 0)
    assert struct.unpack('<2h', u.mem_read(0xC18852E4, 4)) == (7, 5)     # AF-C: default zone preset
    call(st['handler'], API, CTX); assert st['text'] == 'Anchor: radius 3, lost after 10', st['text']
    call(st['handler'], API, CTX); assert st['text'] == 'Anchor: radius 1, lost after 4', st['text']
    call(st['handler'], API, CTX); assert st['text'] == 'Saved. Stock (off)', st['text']
    assert struct.unpack('<I', u.mem_read(CELL, 4)) == (0,) and struct.unpack('<I', u.mem_read(IMU, 4)) == (0,)
    f = st['files'][0]
    assert f[:8] == b'AFANCH1\0' and len(st['files']) == 3
    n = struct.unpack_from('<I', f, 8)[0]
    events = [struct.unpack_from('<IhhhhBB', f, 32 + 16 * i)[6] for i in range(n)]
    assert events == [1, 3, 2, 3, 3, 3, 3, 3, 4, 1], events
    print('af_anchor + afanchor_hook stub - OK')
    return bytes(f)


def diag_run(u, st, call, cycle, API, CTX):
    tick = lambda: call(struct.unpack('<I', u.mem_read(IMU, 4))[0], 0)
    u.mem_write(BLOCK + 0x74, struct.pack('<2h', 11, 4)); u.mem_write(BLOCK + 0x92, struct.pack('<4h', 7, 0, 17, 8))
    assert cycle(12, 5) == (12, 5)                       # gated, anchored
    assert cycle(20, 1, mode=1) == (20, 1)               # AF-S: logged, not gated
    assert cycle(30, 40, half=0) == (30, 40)             # released, out of range: logged
    tick(); tick()                                       # second tick: block unchanged -> one sample
    u.mem_write(BLOCK + 0x7E, struct.pack('<h', 9)); tick()
    call(st['handler'], API, CTX); assert st['text'] == 'S1 cb 3 ok 1 t 3', st['text']
    f = st['files'][0]
    assert f[:8] == b'AFANCH2\0', f[:8]
    count, preset, rb, calls, gated, ticks = struct.unpack_from('<6I', f, 8)
    assert (count, preset, rb, calls, gated, ticks) == (5, 0, 24, 3, 1, 3), (count, preset, rb, calls, gated, ticks)
    recs = [struct.unpack_from('<I4B8h', f, 32 + 24 * i) for i in range(count)]
    assert [r[1] for r in recs] == [1, 1, 1, 2, 2], recs
    assert recs[0][1:9] == (1, 1, 2, 6, 12, 5, 11, 4) and recs[0][9:] == (7, 0, 17, 8), recs[0]   # raw, before the anchor rewrote it
    assert recs[1][2:5] == (1, 1, 6) and recs[2][2] == 0 and recs[2][5:7] == (30, 40), recs[1:3]
    assert recs[3][0] == 50 and recs[4][0] == 150 and recs[4][5] == 9, recs[3:]
    call(st['handler'], API, CTX); assert st['text'].startswith('S2 cb 0 ok 0 t 0'), st['text']
    call(st['handler'], API, CTX); assert st['text'] == 'S3 cb 0 ok 0 t 0', st['text']
    assert struct.unpack('<I', u.mem_read(CELL, 4)) == (0,) and struct.unpack('<I', u.mem_read(IMU, 4)) == (0,)
    assert len(st['files']) == 3 and all(x[:8] == b'AFANCH2\0' for x in st['files'])
    print('af_anchor -DDIAG - OK')
    return bytes(f)


if __name__ == '__main__':
    main(*sys.argv[1:])
