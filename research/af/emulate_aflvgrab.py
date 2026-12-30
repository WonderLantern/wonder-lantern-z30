# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the live-view grab module (research/af/modules/af_lvgrab, v47).

Usage: emulate_aflvgrab.py AF_LVGRAB.bin
Models the LCD controller registers at 0x20144000 as the camera showed (v46):
bank 0 only, its Y address rotating every tick through four 720 x 480
buffers (pitch 768) at the camera's addresses 0xEEE5A800.. (each holding a
different gradient), plus one rotation step to an address outside the RAM
extents. Checks the register log, that a half-press captures the full frame
of the current buffer, a thumbnail of every distinct address seen and eight
180 x 120 frames with the right pixels, that every read is preceded by an
op-2 (invalidate) cache call covering exactly its rows, that the address
outside RAM is never read, and the saved AFLVGR1 file.
"""
import struct, sys
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *

ROOT = Path(__file__).resolve().parents[2]
IMU, LCD = 0xC1832D48, 0x20144000
BUFS = [0xEEE5A800, 0xEF01E800, 0xEF1E2800, 0xEF3A6800]   # the camera's rotation (v46)
OUTSIDE = 0xE5000000                                       # not in the RAM extents: never read


def pixel(bank, x, y):
    return (x // 3 + y // 2 + 40 * bank) & 0xFF


def main(path):
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC6000000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x200000), (0xC1832000, 0x1000), (0x20144000, 0x2000),
                 (0xC2370000, 0x10000), (0xC2ABC000, 0x1000), (0xC18EB000, 0x1000), (0xC2A1C000, 0x1000),
                 (0x10000000, 0x400000), (0xEEE00000, 0x800000), (0xE5000000, 0x100000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0x1021C360, bytes.fromhex('00f0'))
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2)); u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
    for b in range(4):
        u.mem_write(BUFS[b], b''.join(bytes(pixel(b, x, y) for x in range(768)) for y in range(480)))
    regs = {0x110: 1, 0x1200: 0x13, 0x200: 0x300104, 0x204: 720 | 480 << 16, 0x240: 768, 0x250: 768, 0x260: 0, 0x210: BUFS[0]}
    for o, v in regs.items():
        u.mem_write(LCD + o, struct.pack('<I', v))
    st = dict(handler=0, text='', files=[], cache=[], reads=[])
    def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
    def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    clock = [5_000_000]
    def hook(uc, addr, size, _):
        if addr == 0x10300010:
            st['text'] = bytes(u.mem_read(r(0), 49)).split(b'\0')[0].decode(); assert len(st['text']) <= 40, st['text']; ret(1)
        elif addr == 0x10300020: st['handler'] = r(0); ret(1)
        elif addr == 0x101D8300: clock[0] += 1000; u.mem_write(r(0), struct.pack('<Q', clock[0])); ret(0)
        elif addr == 0x10211F4C: assert r(0) <= 0x200000, hex(r(0)); ret(POOL)
        elif addr == 0x10035AAC: st['cache'].append((r(0), r(1), r(2), r(3))); ret(1)
        elif addr == 0x102C8AFC: st['files'].append(bytearray()); ret(3)
        elif addr == 0x102C8A6A: st['files'][-1] += bytes(u.mem_read(r(1), r(2))); u.mem_write(r(3), struct.pack('<I', r(2))); ret(0)
        elif addr == 0x102C89EE: ret(0)
    for a in (0x10300010, 0x10300020, 0x101D8300, 0x10211F4C, 0x10035AAC, 0x102C8AFC, 0x102C8A6A, 0x102C89EE):
        u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
    RET = 0x10310000
    def call(fn, *args):
        for i, v in enumerate(args): u.reg_write((UC_ARM_REG_R0, UC_ARM_REG_R1)[i], v)
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(fn | 1, RET, count=50_000_000)
        return u.reg_read(UC_ARM_REG_R0)
    from unicorn import UC_HOOK_MEM_READ
    def mread(uc, access, addr, size, value, _):
        if addr >= 0xE5000000 and addr < 0xF0000000: st['reads'].append(addr)
    u.hook_add(UC_HOOK_MEM_READ, mread, begin=0xE5000000, end=0xEFFFFFFF)
    seq = [0]
    def tick():
        seq[0] += 1
        a = OUTSIDE if seq[0] == 7 else BUFS[seq[0] % 4]
        u.mem_write(LCD + 0x210, struct.pack('<I', a))
        call(struct.unpack('<I', u.mem_read(IMU, 4))[0], 0)
    assert call(LOAD, API, CTX) == 1 and st['text'] == 'LV grab ready, Run=start', st['text']
    call(st['handler'], API, CTX); assert st['text'] == 'Grabbing: half-press 3x, Run=save', st['text']
    u.mem_write(0xC237D5B0, struct.pack('<I', 2)); u.mem_write(0xC237D5BA, struct.pack('<2H', 40, 41))
    for _ in range(4): tick()                                      # the four buffers are seen
    u.mem_write(0xC237F680, struct.pack('<I', 1))                  # half-press
    for i in range(30): tick()
    u.mem_write(0xC237F680, struct.pack('<I', 0)); tick()
    call(st['handler'], API, CTX); assert st['text'].startswith('Saved r'), st['text']
    from importlib.machinery import SourceFileLoader
    p = SourceFileLoader('plv', str(ROOT / 'research' / 'af' / 'parse_aflvgrab.py')).load_module()
    s = p.load(bytes(st['files'][0]))
    caps = s['caps']
    assert [c['kind'] for c in caps] == [1, 3, 3, 3, 3] + [2] * 8, [c['kind'] for c in caps]
    full = caps[0]
    fb = BUFS.index(full['y'])
    assert (full['w'], full['h'], full['zones'], full['invalidated']) == (720, 480, [40, 41], 1)
    assert full['pixels'] == b''.join(bytes(pixel(fb, x, y) for x in range(720)) for y in range(480))
    assert sorted(c['y'] for c in caps[1:5]) == BUFS                     # one thumbnail per distinct address
    for c in caps[1:5]:
        b = BUFS.index(c['y'])
        assert c['pixels'] == b''.join(bytes(pixel(b, x * 8, y * 8) for x in range(90)) for y in range(60))
    for c in caps[5:]:
        b = BUFS.index(c['y'])
        assert c['invalidated'] == 1 and c['pixels'] == b''.join(bytes(pixel(b, x * 4, y * 4) for x in range(180)) for y in range(120))
    inv = [c for c in st['cache'] if c[2] == 2]
    assert len(inv) == 13 and all(c[3] == 2 and c[0] % 64 == 0 for c in inv), inv
    assert inv[0] == (full['y'], 768 * 480, 2, 2), inv[0]
    for c, cap in zip(inv, caps):                                         # each read covered by its invalidate
        step = {1: 1, 2: 4, 3: 8}[cap['kind']]
        assert c[0] == cap['y'] and c[1] >= 768 * ((cap['h'] - 1) * step) + cap['w'] * step - step + 1
    assert all(a >= 0xEE000000 for a in st['reads']), 'read outside the RAM extents'
    assert any(r[5] == OUTSIDE for r in s['regs'])                       # the outside address was logged, not read
    print('af_lvgrab - OK')
    return bytes(st['files'][0])


if __name__ == '__main__':
    main(sys.argv[1])
