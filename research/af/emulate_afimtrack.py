# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF-C image tracker (research/af/modules/af_imtrack, v53).

Usage: emulate_afimtrack.py AF_IMTRACK.bin
A synthetic live view in the camera's four rotating Y buffers (v46 / v47:
bank-0 address rotating every tick, 720 x 480, pitch 768): a smooth background
with light speckle, object A (64 x 64 random texture) moving 4 px a tick, and
object B (another texture) still. The on-screen zone list follows what the
camera would show. Checks, in the shadow preset: lock on A three ticks after
the camera shows its zones, A followed within a few pixels; A hidden for eight
ticks: lost, and the camera's new choice B locked; A shown again: switched back
to A. In the steer preset: the group centre is the zone under the track and the
zone list is trimmed around it. Every frame read is preceded by an op-2
invalidate; the file is AFITRK1 with records and lock snapshots.
"""
import random, struct, sys
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import *

ROOT = Path(__file__).resolve().parents[2]
IMU, WCELL, ZCELL, LCD = 0xC1832D48, 0xC1832D30, 0xC1832D2C, 0x20144000
BUFS = [0xEEE5A800, 0xEF01E800, 0xEF1E2800, 0xEF3A6800]
PITCH = 768
rng = random.Random(7)
OBJ = 96                                              # object side, pixels (the template is 80 px)
def blocks(levels):                                   # 8 x 8-pixel blocks: spatially correlated like a real image
    cells = [[rng.choice(levels) for _ in range(OBJ // 8)] for _ in range(OBJ // 8)]
    return [bytes(cells[y // 8][x // 8] for x in range(OBJ)) for y in range(OBJ)]
TEX_A = blocks((20, 60, 200, 240))
TEX_B = blocks((40, 90, 160, 230))
BG = [bytes(((100 + x // 12 + y // 10 + rng.randrange(3)) & 0xFF) for x in range(PITCH)) for y in range(480)]


def render(objs):
    rows = [bytearray(r) for r in BG]
    for tex, ox, oy in objs:
        for j in range(OBJ):
            if 0 <= oy + j < 480:
                rows[oy + j][ox:ox + OBJ] = tex[j]
    return b''.join(bytes(r) for r in rows)


def zone_of(px, py):
    zx = min(8, max(0, (px * 5568 // 720 - 800 + 248) // 496))
    zy = min(8, max(0, (py * 3712 // 480 - 552 + 163) // 326))
    return zy * 9 + zx


def main(path):
    code = open(path, 'rb').read()
    LOAD, API, CTX, STACK, POOL = 0x30000000, 0x20000000, 0x20000100, 0x20008000, 0xC6000000
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (POOL, 0x200000), (0xC1832000, 0x1000), (0x20144000, 0x2000),
                 (0xC2370000, 0x10000), (0xC2ABC000, 0x1000), (0xC18EB000, 0x1000), (0xC2A1C000, 0x1000),
                 (0x10000000, 0x400000), (0xEEE00000, 0x800000), (0xC1885000, 0x1000), (0xC21A0000, 0x20000)):
        u.mem_map(a, n)
    u.mem_write(LOAD, code)
    u.mem_write(0x1021C360, bytes.fromhex('00f0')); u.mem_write(0x101D8F54, bytes.fromhex('dff8')); u.mem_write(0x101AB016, bytes.fromhex('dff8')); u.mem_write(0x101ACF20, bytes.fromhex('dff8'))
    u.mem_write(0xC18851AA, struct.pack('<2h', 3, 3))
    u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2)); u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
    u.mem_write(API, struct.pack('<5I', 2, 20, 0x10300001, 0x10300011, 0x10300021))
    for o, v in {0x110: 1, 0x1200: 0x13, 0x200: 0x300104, 0x204: 720 | 480 << 16, 0x240: PITCH, 0x250: PITCH, 0x260: 0}.items():
        u.mem_write(LCD + o, struct.pack('<I', v))
    st = dict(handler=0, text='', files=[], cache=[])
    def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
    def ret(v): u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
    clock = [5_000_000]
    def hook(uc, addr, size, _):
        if addr == 0x10300010:
            st['text'] = bytes(u.mem_read(r(0), 49)).split(b'\0')[0].decode(); assert len(st['text']) <= 40, st['text']; ret(1)
        elif addr == 0x10300020: st['handler'] = r(0); ret(1)
        elif addr == 0x101D8300: clock[0] += 500; u.mem_write(r(0), struct.pack('<Q', clock[0])); ret(0)
        elif addr == 0x10211F4C: assert r(0) <= 0x200000, hex(r(0)); ret(POOL)
        elif addr == 0x10035AAC: st['cache'].append((r(0), r(1), r(2), r(3))); ret(1)
        elif addr == 0x102C8AFC: st['files'].append(bytearray()); ret(3)
        elif addr == 0x102C8A6A: st['files'][-1] += bytes(u.mem_read(r(1), r(2))); u.mem_write(r(3), struct.pack('<I', r(2))); ret(0)
        elif addr == 0x102C89EE: ret(0)
    for a in (0x10300010, 0x10300020, 0x101D8300, 0x10211F4C, 0x10035AAC, 0x102C8AFC, 0x102C8A6A, 0x102C89EE):
        u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)
    RET = 0x10310000
    def call(fn, *args, r5=0):
        for i, v in enumerate(args): u.reg_write((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[i], v)
        u.reg_write(UC_ARM_REG_R5, r5)
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(fn | 1, RET, count=200_000_000)
        assert u.reg_read(UC_ARM_REG_SP) == STACK
        return u.reg_read(UC_ARM_REG_R0)
    seq = [0]
    def frame(objs, zones, half=1):
        seq[0] += 1
        a = BUFS[seq[0] % 4]
        u.mem_write(a, render(objs)); u.mem_write(LCD + 0x210, struct.pack('<I', a))
        u.mem_write(0xC237C7F8, bytes([6, 2])); u.mem_write(0xC237F680, struct.pack('<I', half))
        u.mem_write(0xC237D5B0, struct.pack('<I', len(zones)))
        if zones: u.mem_write(0xC237D5BA, struct.pack(f'<{len(zones)}H', *zones))
        n0 = len(st['cache'])
        call(struct.unpack('<I', u.mem_read(IMU, 4))[0], 0)
        return st['cache'][n0:]
    from importlib.machinery import SourceFileLoader
    parse = SourceFileLoader('pit', str(ROOT / 'research' / 'af' / 'parse_afimtrack.py')).load_module()

    def session(steer):
        # A moves right from (150, 200); B sits at (520, 120).
        ax, ay, bx, by = 150, 200, 520, 120
        za, zb = zone_of(ax + OBJ // 2, ay + OBJ // 2), zone_of(bx + OBJ // 2, by + OBJ // 2)
        log = []
        frame([], [], half=0)
        for i in range(14):                              # the camera shows A's zone; A moves 4 px a tick
            frame([(TEX_A, ax, ay), (TEX_B, bx, by)], [za]); ax += 4
            log.append((ax + OBJ // 2, ay + OBJ // 2))
        for i in range(10):                              # A hidden; the camera now shows B's zone
            frame([(TEX_B, bx, by)], [zb])
        for i in range(8):                               # A back where it was last seen
            frame([(TEX_A, ax, ay), (TEX_B, bx, by)], [zb])
        group = None
        if steer:                                        # the group and zone hooks, while tracking
            cen = 0x20005000
            u.mem_write(cen, struct.pack('<2h', 1, 1))
            call(struct.unpack('<I', u.mem_read(WCELL, 4))[0], 0x101A9F9D, cen, cen + 8, cen + 16)
            group = struct.unpack('<2h', u.mem_read(cen, 4))
            blk = 0x20006000
            zx, zy = group[0] - 1, group[1] - 1
            near = [zy * 9 + zx, zy * 9 + zx + 1, (zy + 1) * 9 + zx, 0]       # last one far and isolated
            for _ in range(3):
                u.mem_write(blk + 0xBC, struct.pack('<5H', 4, *near))
                call(struct.unpack('<I', u.mem_read(ZCELL, 4))[0], blk)
            n = struct.unpack('<H', u.mem_read(blk + 0xBC, 2))[0]
            group = (group, list(struct.unpack(f'<{n}H', u.mem_read(blk + 0xBE, 2 * n))))
            # main point: candidates 7 (cell under the track) and 9 (far away); the camera picked 9
            GRID = 0xC21B1200
            u.mem_write(GRID, b'\xff' * 5600); u.mem_write(GRID + 0xA, struct.pack('<4h', 0, 0, 24, 10))
            # the newest record (the count reaches the pool only when saving): scan for the last written one
            base = 0xC6000000 + 128 + 16 * 64   # header 128 bytes (v50)
            k = 0
            while struct.unpack('<B', u.mem_read(base + 24 * k + 4, 1))[0] == 1: k += 1
            tx, ty = struct.unpack('<HH', bytes(u.mem_read(base + 24 * (k - 1), 24))[10:14])
            near = (round((tx * 5568 / 720 - 800) / 248) + 1, round(((ty * 3712 / 480 - 552) / 326) * 8 / 7) + 1)
            win = struct.unpack('<2h', u.mem_read(0xC21A23C0 + 0x7E, 4))        # v53: window centre on the track
            assert win == near, (win, near)
            far = (22 if near[0] < 12 else 2, 1 if near[1] > 5 else 9)
            # point 8 sits on the track too but is type 3 (skipped by the stock scan)
            beside = (near[0] + (1 if near[0] < 24 else -1), near[1])
            for idx, (cx, cy) in ((7, near), (8, beside), (9, far)):
                u.mem_write(GRID + 0x14 + cy * 500 + cx * 20, struct.pack('<H', idx))
            REQ, TABLE = 0xC21A8000, 0xC21A9000                  # the stock caller's request (its r5) and point table
            u.mem_write(REQ, struct.pack('<2I', 0, TABLE))
            types = {7: 0, 8: 3, 9: 1}
            for idx, ty_ in types.items(): u.mem_write(TABLE + 16 * idx + 8, struct.pack('<I', ty_))
            lst = 0x20007000
            pick_fn = struct.unpack('<I', u.mem_read(0xC1832D40, 4))[0]
            u.mem_write(lst, struct.pack('<2H', 2, 1) + struct.pack('<HHi', 9, 0, 0) + struct.pack('<HHi', 7, 0, 0))
            got = call(pick_fn, 9, lst, r5=REQ)
            u.mem_write(lst, struct.pack('<2H', 1, 1) + struct.pack('<HHi', 9, 0, 0))
            alone = call(pick_fn, 9, lst, r5=REQ)              # 7 is not in this class list but valid and on the track
            u.mem_write(TABLE + 16 * 7 + 8, struct.pack('<I', 3))
            invalid = call(pick_fn, 9, lst, r5=REQ)            # the only points near the track are type 3
            group = group + ((got, alone, invalid),)
        frame([], [], half=0)
        return (ax + OBJ // 2, ay + OBJ // 2), group

    assert call(LOAD, API, CTX) == 1 and st['text'] == 'Image tracker ready, Run=start', st['text']
    call(st['handler'], API, CTX); assert st['text'] == '1/2 Track (shadow), Run=next', st['text']
    a_end, _ = session(False)
    call(st['handler'], API, CTX); assert st['text'].startswith('S1 L2 X1 R1 F0/0 ms'), st['text']
    s = parse.load(bytes(st['files'][0]))
    recs = s['records']
    events = [(e['ms'], e['event']) for e in recs if e['event']]
    assert [ev for _, ev in events] == [1, 2, 1, 3], events
    track = [e for e in recs if e['state'] == 2 and e['ms'] < events[1][0]]
    assert track, recs[:5]
    lock = [e for e in recs if e['event'] == 1][0]
    good = [e for e in track if e['score'] <= e['thr']]
    last = good[-1]                                       # the lock point moves with A: 4 px a tick
    expect = lock['x'] + 4 * (last['ms'] - lock['ms']) // 50
    assert abs(last['x'] - expect) <= 8 and abs(last['y'] - lock['y']) <= 6, (last, expect)
    hidden_at = lock['x'] + (a_end[0] - OBJ // 2 - 4 - 150) - 4 * ((lock['ms'] - 100) // 50)   # A's last position, lock point
    back = [e for e in recs if e['event'] == 3][0]
    assert abs(back['x'] - hidden_at) <= 8 and abs(back['y'] - lock['y']) <= 6, (back, hidden_at)
    assert [e['event'] for e in recs if e['ms'] > back['ms'] and e['event']] == []        # no flip back to B
    assert len(s['snaps']) == 3 and all(sn['w'] == 180 for sn in s['snaps'])
    inv = [c for c in st['cache'] if c[2] == 2]
    assert inv and all(c[3] == 2 and c[0] % 64 == 0 for c in inv)
    # steer preset
    a_end, (group, zl, (got, alone, invalid)) = session(True)
    assert (got, alone, invalid) == (7, 7, 9), (got, alone, invalid)   # nearest valid point on the track, any class
    zx, zy = (lambda z: (z % 9 + 1, z // 9 + 1))(zone_of(*a_end))
    assert abs(group[0] - zx) <= 1 and abs(group[1] - zy) <= 1, (group, zx, zy)
    gz = (group[1] - 1) * 9 + group[0] - 1
    assert zl[0] == gz and 0 not in zl and len(zl) == 3, zl
    call(st['handler'], API, CTX); assert st['text'].startswith('S2 L2 X1 R1 F2/3 ms') and not st['text'].endswith(' off'), st['text']
    # preset 3: record 180 x 120 every second tick while half-pressed
    frame([], [], half=0)
    for i in range(10):
        frame([(TEX_A, 150 + 4 * i, 200), (TEX_B, 520, 120)], [40, 41])
    frame([], [], half=0)
    call(st['handler'], API, CTX); assert st['text'] == 'S3 frames 5 off', st['text']
    rc = bytes(st['files'][-1])
    assert rc[:8] == b'AFRECD1\0' and struct.unpack_from('<2I', rc, 8) == (5, 32 + 180 * 120)
    f0 = rc[32:32 + 32 + 180 * 120]
    assert f0[4] == 2 and list(f0[5:7]) == [40, 41]
    px = f0[32:]
    want = render([(TEX_A, 150 + 4 * 1, 200), (TEX_B, 520, 120)])
    assert px == bytes(want[(r * 4) * 768 + c * 4] for r in range(120) for c in range(180))
    assert struct.unpack('<I', u.mem_read(WCELL, 4)) == (0,) and struct.unpack('<I', u.mem_read(IMU, 4)) == (0,)
    print('af_imtrack - OK')
    return [bytes(f) for f in st['files']]


if __name__ == '__main__':
    main(sys.argv[1])
