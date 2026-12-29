# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF record finder (research/af/modules/af_find) on a stubbed camera.

Usage: emulate_affind.py AF_FIND.bin [OUT.BIN] [--points]
--points: the -DFIND_POINTS build. The UI point list (count 0xC237D5B0, indices
0xC237D5BA) holds 5 zones; the scan starts at 0xC1800000; an engine result with the same count at +0xE and the
indices at +0x10 is planted at 0xC3A02000 and must be found at +0xE.
The displayed zone list (read 4 bytes shifted, as on the camera) is stable for
a few in-focus ticks; an "AF record" holding the same two rectangles at +0x42
is planted at 0xC3A01000 and a display copy at 0xC237C878. The finder must take
the realigned pattern, scan 0xC2000000..0xC3FFFFFF in 1 MiB steps and report
both addresses with the bytes around them.
"""
import struct, sys
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *


def main(path, out=None, points=False):
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC4000000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x100000), (0xC1800000, 0x2800000), (0x10000000, 0x400000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2)); u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    u.mem_write(0x1021C360, bytes.fromhex('00f0'))
    u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
    st = dict(handler=0, text='', files={}, fd=None)
    def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
    def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    t = [1_000_000]
    def hook(uc, addr, size, _):
        if addr == 0x10300010: st['text'] = bytes(u.mem_read(r(0), 41)).split(b'\0')[0].decode(); ret(1)
        elif addr == 0x10300020: st['handler'] = r(0); ret(1)
        elif addr == 0x101D8300: u.mem_write(r(0), struct.pack('<Q', t[0])); ret(0)
        elif addr == 0x10211F4C: assert r(0) <= 0x100000, hex(r(0)); ret(POOL)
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
        u.emu_start(fn | 1, RET, count=200_000_000)
        return u.reg_read(UC_ARM_REG_R0)
    W = lambda a, v: u.mem_write(a, struct.pack('<I', v))
    ready = 'AF point finder ready' if points else 'AF record finder ready'
    assert call(LOAD, API, CTX) == 1 and st['text'] == ready, st['text']
    assert call(st['handler'], API, CTX) == 1 and st['text'] == 'Finder armed, Run=save', st['text']
    tick = struct.unpack('<I', u.mem_read(0xC1832D48, 4))[0]
    if points:
        idx = [39, 40, 41, 30, 48]
        W(0xC237F680, 1); W(0xC25A1E70, 2)
        W(0xC237D5B0, len(idx)); u.mem_write(0xC237D5BA, struct.pack('<5H', *idx))
        RES = 0xC3A02000
        u.mem_write(RES, bytes([2, 6]) + bytes(range(2, 0xE)) + struct.pack('<6H', len(idx), *idx))
        for k in range(4 + 40 + 2):
            t[0] += 50_000; call(tick, 0)
        assert call(st['handler'], API, CTX) == 1 and st['text'].startswith('Saved hits'), st['text']
        (name, data), = st['files'].items()
        h = struct.unpack_from('<14I', data, 0)
        assert data[:8] == b'AFFIND1\0' and h[3] == 40 and h[13] == 1, h
        assert struct.unpack_from('<5H', data, 24) == (5, 39, 40, 41, 30), data[24:40].hex()
        hitb = h[10]
        hits = [struct.unpack_from('<I', data, 64 + i * hitb)[0] for i in range(h[2])]
        assert RES + 0xE in hits and 0xC237D5B0 not in hits, [hex(a) for a in hits]
    else:
        rects = [(3038, 1047, 3522, 1361), (3534, 1047, 4018, 1361), (4030, 1047, 4514, 1361)]
        blob = b''.join(struct.pack('<4h', *q) for q in rects)
        u.mem_write(0xC237C874, struct.pack('<2h', 4018, 1687) + blob)        # shifted by 4 bytes
        W(0xC237CAFC, 3); W(0xC237F680, 1); W(0xC25A1E70, 2)
        REC = 0xC3A01000
        u.mem_write(REC, bytes(range(0x42)) + blob)
        for k in range(4 + 32 + 2):
            t[0] += 50_000; call(tick, 0)
        assert call(st['handler'], API, CTX) == 1 and st['text'].startswith('Saved hits'), st['text']
        (name, data), = st['files'].items()
        h = struct.unpack_from('<6I', data, 0)
        assert data[:8] == b'AFFIND1\0' and h[3] == 32, h
        pat = struct.unpack_from('<8h', data, 24)
        assert pat == rects[0] + rects[1], pat
        hitb = struct.unpack_from('<I', data, 40)[0]
        hits = [struct.unpack_from('<I', data, 64 + i * hitb)[0] for i in range(h[2])]
        assert 0xC237C878 in hits and REC + 0x42 in hits, [hex(a) for a in hits]
        i = hits.index(REC + 0x42)
        before = data[64 + i * hitb + 4: 64 + i * hitb + 4 + 0x80]
        assert before[0x80 - 0x42:] == bytes(range(0x42)), before.hex()
    if out: open(out, 'wb').write(bytes(data))
    print(name, len(data), 'bytes; hits', [hex(a) for a in hits], '- OK')
    return bytes(data)


if __name__ == '__main__':
    args = [a for a in sys.argv[1:] if a != '--points']
    main(args[0], args[1] if len(args) > 1 else None, '--points' in sys.argv)
