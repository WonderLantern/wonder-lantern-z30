# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF-C background tracker (research/af/modules/af_track, v45).

Usage: emulate_aftrack.py AF_TRACK.bin
Plants candidate cells in the stock grid 0xC21B1200 (+0x14 point index per
20-byte cell, 25 per row), sets this call's window at G + 0xA (equal to block
+0x92 for an A call, different for B), calls the pick callback the way
afsel_hook does (cb(picked, list)) and checks: shadow returns the stock pick
but logs the track; tracking returns the candidate nearest the predicted
track, keeps it through a far stock jump, steers B calls without moving the
track, keeps returning the nearest candidate while coasting, restarts after
LOST misses, leaves an unmapped pick alone and drops the track when the
half-press is released; IMU ticks log the on-screen zone list when it
changes; Runs save one AFTRAK2 file per preset and the last one releases both
hooks.
"""
import struct, sys
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *

ROOT = Path(__file__).resolve().parents[2]
BLOCK, GRID, CELL, IMU, WCELL, ZCELL = 0xC21A23C0, 0xC21B1200, 0xC1832D40, 0xC1832D48, 0xC1832D30, 0xC1832D2C


def zone_stub_test():
    sys.path.insert(0, str(ROOT / 'src'))
    from z30_extensions.features.research import afzone_hook as h
    from z30_extensions.assembly import assemble, jump
    STUB, CB = 0x30100000, 0x30200000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((0x30100000, 0x200000), (0x20000000, 0x10000), (0x101AA000, 0x2000), (0xC1832000, 0x1000)):
        u.mem_map(a, n)
    u.mem_write(STUB, assemble(h.source(), STUB, 64))
    u.mem_write(h.SITE, h.STOCK)
    u.mem_write(h.SITE, jump(h.SITE, STUB, len(h.STOCK)))
    # lister stub: r0 = r0 + r1 + r2 + r3 (checks the arguments), clobbers r1-r3, bx lr
    u.mem_write(h.LISTER, bytes.fromhex('0844 1044 1844 0021 0022 0023 7047'))
    # cb: store r0 at 0x20001000, clobber r0-r4, bx lr
    u.mem_write(CB, assemble('movw r1, #0x1000; movt r1, #0x2000; str r0, [r1]; movs r0, #0; movs r4, #0; bx lr;', CB, 32))
    def run():
        u.reg_write(UC_ARM_REG_R6, 0x20004000); u.reg_write(UC_ARM_REG_R10, 0x100)
        u.reg_write(UC_ARM_REG_R2, 0x20); u.reg_write(UC_ARM_REG_R3, 0x3); u.reg_write(UC_ARM_REG_R4, 0x77)
        u.reg_write(UC_ARM_REG_SP, 0x20008000)
        u.emu_start(h.SITE | 1, h.RETURN, count=1000)
        assert u.reg_read(UC_ARM_REG_SP) == 0x20008000 + 0x54 and u.reg_read(UC_ARM_REG_R6) == 0x20004000
        assert u.reg_read(UC_ARM_REG_R4) == 0x77
        return u.reg_read(UC_ARM_REG_R0)
    expect = 0x100 + 0x20004000 + 0x20 + 0x3          # sl + r6 + count + list (as passed)
    assert run() == expect
    assert struct.unpack('<I', u.mem_read(0x20001000, 4)) == (0,)      # dormant: no callback
    u.mem_write(0xC1832D2C, struct.pack('<I', CB | 1))
    assert run() == expect                                             # return value kept across cb
    assert struct.unpack('<I', u.mem_read(0x20001000, 4)) == (0x20004000,)
    return True


def main(path):
    zone_stub_test()
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL, LIST = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC4000000, 0x20004000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x100000), (0xC1832000, 0x1000),
                 (0xC2370000, 0x10000), (0xC21A0000, 0x20000), (0xC1885000, 0x1000), (0xC2ABC000, 0x1000), (0xC18EB000, 0x1000),
                 (0xC2A1C000, 0x1000), (0x10000000, 0x400000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0x1021C360, bytes.fromhex('00f0')); u.mem_write(0x101ACF20, bytes.fromhex('dff8')); u.mem_write(0x101D8F54, bytes.fromhex('dff8')); u.mem_write(0x101AB016, bytes.fromhex('dff8'))
    u.mem_write(0xC1885000, bytes(0x1000)); u.mem_write(0xC18851AA, struct.pack('<2h', 3, 3))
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
        elif addr == 0x10211F4C: assert r(0) <= 0x100000, hex(r(0)); ret(POOL)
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
        assert u.reg_read(UC_ARM_REG_SP) == STACK
        return u.reg_read(UC_ARM_REG_R0)
    # grid: every cell empty, then candidate points at fixed cells
    u.mem_write(GRID, b'\xff' * (11 * 500 + 0x40))
    cells = {10: (5, 5), 11: (6, 5), 12: (15, 3), 13: (5, 6), 14: (7, 5), 15: (8, 5)}
    for idx, (x, y) in cells.items():
        u.mem_write(GRID + 0x14 + y * 500 + x * 20, struct.pack('<H', idx))
    u.mem_write(BLOCK + 0x92, struct.pack('<4h', 0, 0, 24, 10)); u.mem_write(BLOCK + 0x9A, struct.pack('<4h', 0, 0, 24, 9))
    def state(mode=2, half=1):
        u.mem_write(0xC237C7F8, bytes([6, mode])); u.mem_write(0xC237F680, struct.pack('<I', half))
    def pick(picked, pts, b=False, **kw):
        state(**kw)
        u.mem_write(GRID + 0xA, bytes(u.mem_read(BLOCK + (0x9A if b else 0x92), 8)))
        u.mem_write(LIST, struct.pack('<2H', len(pts), (len(pts) - 1) // 2 + 1)
                    + b''.join(struct.pack('<HHi', p, 0, 100 + p) for p in pts))
        return call(struct.unpack('<I', u.mem_read(CELL, 4))[0], picked, LIST)
    run = lambda: call(st['handler'], API, CTX)
    assert call(LOAD, API, CTX) == 1 and st['text'] == 'AF-C tracker ready, Run=start', st['text']
    run(); assert st['text'] == '1/3 Shadow: stock + track log', st['text']
    assert pick(10, [10, 11, 12]) == 10                  # start at (5,5)
    assert pick(12, [10, 11, 12]) == 12                  # shadow: stock jump returned, track stays near (5,5)
    CEN = 0x20005000
    def grp(z, lr=0x101A9F9D, **kw):
        state(**kw); u.mem_write(CEN, struct.pack('<2h', *z))
        call(struct.unpack('<I', u.mem_read(WCELL, 4))[0], lr, CEN, CEN + 8, CEN + 16)
        return struct.unpack('<2h', u.mem_read(CEN, 4))
    def zones(lst, **kw):
        state(**kw); u.mem_write(BLOCK + 0xBC, struct.pack(f'<{len(lst) + 1}H', len(lst), *lst))
        call(struct.unpack('<I', u.mem_read(ZCELL, 4))[0], BLOCK)
        n = struct.unpack('<H', u.mem_read(BLOCK + 0xBC, 2))[0]
        return list(struct.unpack(f'<{n}H', u.mem_read(BLOCK + 0xBE, 2 * n)))
    SPREAD = [40, 41, 49, 60, 22]                               # (4,4) (5,4) (4,5) | (6,6) and (4,2) not touching
    assert zones(SPREAD) == SPREAD                              # shadow: list kept (one cycle of history: nothing counted)
    assert grp((5, 5)) == (5, 5) and grp((7, 2)) == (7, 2)      # shadow: untouched
    assert grp((3, 3), lr=0x101AB0CB) == (3, 3)                 # other callers: untouched
    run(); assert st['text'] == 'S1 c2 g1/1 d0', st['text']
    u.mem_write(0xC237C7F8, bytes([6, 1])); tick_ = lambda: call(struct.unpack('<I', u.mem_read(IMU, 4))[0], 0)
    tick_(); assert struct.unpack('<2h', u.mem_read(0xC18851AA, 4)) == (3, 3)   # AF-S: stock group
    u.mem_write(0xC237C7F8, bytes([6, 2])); tick_(); assert struct.unpack('<2h', u.mem_read(0xC18851AA, 4)) == (5, 5)   # preset 2 in AF-C
    def zref(lists, hw=2, hh=2):                                # the v45 zone rule in Python
        hist = [0] * 81; res = []; dropped = 0
        for lst in lists:
            occ = set(lst)
            cx, cy = (lst[0] % 9, lst[0] // 9) if lst else (4, 4)
            show = set()
            for z in range(81):
                hist[z] = ((hist[z] << 1) | (z in occ)) & 7
                if bin(hist[z]).count('1') >= 2 and abs(z % 9 - cx) <= hw and abs(z // 9 - cy) <= hh:
                    show.add(z)
            out = [z for z in range(81) if z in show and any(nb in show for nb in
                   ((z - 1) if z % 9 > 0 else -1, (z + 1) if z % 9 < 8 else -1, z - 9, z + 9))]
            c = cy * 9 + cx
            if c in out: out.remove(c); out.insert(0, c)
            if out: dropped += max(len(lst) - len(out), 0)
            res.append(out or list(lst))
        return res, dropped
    ZSEQ = [SPREAD, SPREAD, [40, 41, 49, 50], [40, 50], [60, 22], [40, 41, 49, 50, 51, 23], [41, 40, 49, 50, 51], [41, 40]]
    zexp, zdrop = zref(ZSEQ)
    zgot = [zones(l) for l in ZSEQ]
    assert zgot == zexp, (zgot, zexp)
    assert zgot[0] == SPREAD                                    # one cycle of history: stock list kept, never blank
    assert zgot[1] == [40, 41, 49]                              # isolated (6,6) and (4,2) given up, centre first
    assert zgot[4] == [60, 22]                                  # everything isolated: stock list kept
    assert zgot[6][0] == 41                                     # the centre (first stock zone) first
    assert pick(12, [12, 14], b=True) == 12              # B before any A: stock, no track started
    assert pick(10, [10, 11, 12]) == 10                  # start
    assert pick(12, [10, 11, 12]) == 10                  # stock jumps to (15,3): tracker keeps (5,5)
    assert pick(12, [11, 12, 13]) == 11                  # nearest the track: (6,5)
    assert pick(12, [12, 14], b=True) == 14              # B steered to (7,5), track not moved
    assert pick(14, [14, 15]) == 14                      # (7,5) kept
    for _ in range(7): assert pick(12, [12]) == 12       # only a far candidate: it is the nearest, coasting
    assert pick(12, [12]) == 12                          # 8th miss: restart on (15,3)
    assert pick(10, [10, 12]) == 12                      # now the track is at (15,3)
    assert pick(99, [99]) == 99                          # unmapped: untouched
    assert pick(10, [10, 12], half=0) == 10              # released: stock, track dropped
    assert pick(10, [10, 12]) == 10                      # fresh start at (5,5)
    assert pick(12, [12, 15]) == 15                      # coast: (8,5) is outside radius 2 but nearer than (15,3)
    assert pick(10, [10, 12], mode=1) == 10              # AF-S: stock
    u.mem_write(0xC237D5B0, struct.pack('<I', 3)); u.mem_write(0xC237D5BA, struct.pack('<3H', 40, 41, 49))
    tick = lambda: call(struct.unpack('<I', u.mem_read(IMU, 4))[0], 0)
    state(); tick(); tick()                              # second tick unchanged: one screen record
    u.mem_write(0xC237D5BA, struct.pack('<H', 31)); tick()
    seq = [(5, 5), (6, 5), (5, 5), (4, 5), (5, 6), (5, 5), (8, 3), (8, 3), (8, 3), (8, 3), (8, 3), (8, 3)]
    def ref(seq):                                               # the filter in Python
        out = []; fx = fy = gx = gy = None
        for zx, zy in seq:
            if fx is None: fx, fy, gx, gy, hold = zx * 16, zy * 16, zx, zy, 0
            else:
                st4 = lambda d: int((d + (3 if d > 0 else -3 if d < 0 else 0)) / 4)
                fx += st4(zx * 16 - fx); fy += st4(zy * 16 - fy); hold += 1
                if hold >= 2:
                    moved = False
                    if fx - gx * 16 >= 16 and gx < 9: gx += 1; moved = True
                    elif fx - gx * 16 <= -16 and gx > 1: gx -= 1; moved = True
                    if fy - gy * 16 >= 16 and gy < 9: gy += 1; moved = True
                    elif fy - gy * 16 <= -16 and gy > 1: gy -= 1; moved = True
                    if moved: hold = 0
            out.append((gx, gy))
        return out
    seq += [(8, 3)] * 10
    got = [grp(z) for z in seq]
    assert got == ref(seq), (got, ref(seq))
    assert got[:7] == [(5, 5)] * 7 and got[-1] == (8, 3), got   # +-1 dither and the first jump held, a real move followed
    assert all(max(abs(a[0] - b[0]), abs(a[1] - b[1])) <= 1 for a, b in zip(got, got[1:]))   # one zone per step
    assert grp((2, 2), half=0) == (2, 2)                        # released: untouched, filter dropped
    assert grp((2, 2)) == (2, 2)                                # fresh start
    sm = sum(1 for a, b in zip(seq, seq[1:]) if a != b) + 1     # + the jump to the fresh start (2,2)
    om = sum(1 for a, b in zip(got, got[1:]) if a != b) + 1
    run(); assert st['text'] == f'S2 c18 g{sm}/{om} d{zdrop}', (st['text'], sm, om, zdrop)
    assert pick(10, [10, 11]) == 10                      # preset 2 (radius 3) tracks too
    run(); assert st['text'] == 'S3 c1 g0/0 d0 off', st['text']
    assert struct.unpack('<2h', u.mem_read(0xC18851AA, 4)) == (3, 3) and struct.unpack('<I', u.mem_read(ZCELL, 4)) == (0,)
    assert struct.unpack('<I', u.mem_read(WCELL, 4)) == (0,)
    assert struct.unpack('<I', u.mem_read(CELL, 4)) == (0,) and struct.unpack('<I', u.mem_read(IMU, 4)) == (0,)
    files = [bytes(f) for f in st['files']]
    assert len(files) == 3 and all(f[:8] == b'AFTRAK2\0' for f in files)
    from importlib.machinery import SourceFileLoader
    s = SourceFileLoader('ptk', str(ROOT / 'research' / 'af' / 'parse_aftrack.py')).load_module().load(files[1])
    scr = [e for e in s['records'] if e['kind'] == 2]
    assert [(e['count'], e['zones']) for e in scr] == [(0, []), (3, [40, 41, 49]), (3, [31, 41, 49])], scr
    assert [e['call'] for e in s['records'] if e['kind'] == 1][:6] == [1, 0, 0, 0, 1, 0]
    print('af_track - OK')
    return files


if __name__ == '__main__':
    main(sys.argv[1])
