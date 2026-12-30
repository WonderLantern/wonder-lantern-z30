# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Exercise a built MF07 patch at three RAM bases with synthetic LCD, AF and USB services."""

import json
import struct
import sys
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_PC, UC_ARM_REG_LR
from build_mf_log import card, usb, WORKER, WORKER_SLOTS
from mf_overlay import osd, level, CACHE
from mf_log import GRID, cells, EXT, ROW, HEAD, CAP, OPCODE, capture, decode, unpack_head

POOL = 0xC3000000
LCD = 0x20144000
Y = 0xC4000000
M = 0xC21A23C0
REQ = 0x28001000
BUF = 0x28010000
STACK = 0x2800C000
END = 0x2800F000
ALLOC = 0x10211F4C


def verify(patch, info, base, stock):
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    for at, size in [
        (base, 0x40000),
        (0x10000000, 0x800000),
        (0x28000000, 0x20000),
        (0xC1800000, 0x1000000),
        (POOL, 3 << 20),
        (LCD, 4096),
        (Y, 0x60000),
    ]:
        u.mem_map(at, size)
    u.mem_write(base, card.relocate(patch.tail, patch.relocs, base - card.LINK_BASE))
    f = {k: base + v for k, v in info['offsets'].items()}
    edits = {e.address: card.relocate(e.replacement, e.relocs, base - card.LINK_BASE) for e in patch.edits}
    assert len(edits) == 9
    for slot in WORKER_SLOTS:
        assert edits[slot] == struct.pack('<I', f['tick'] | 1)
    assert struct.unpack_from('<I', edits[usb.LOOKUP], 4)[0] == f['lookup'] | 1
    assert patch.init[0] == f['init'] - base

    def put(a, *v):
        u.mem_write(a, struct.pack('<%dI' % len(v), *v))

    def get(a):
        return struct.unpack('<I', u.mem_read(a, 4))[0]

    def invoke(at, *v, end=END):
        for i, x in enumerate(v):
            u.reg_write(UC_ARM_REG_R0 + i, x)
        u.reg_write(UC_ARM_REG_LR, END | 1)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.emu_start(at | 1, end, count=250000)
        assert u.reg_read(UC_ARM_REG_PC) == end and u.reg_read(UC_ARM_REG_SP) == STACK
        return u.reg_read(UC_ARM_REG_R0)

    class Camera:
        pool = 0

        def run(self, op, params):
            assert invoke(f['lookup'], op) == f['record']
            self.data = b''
            self.code = 0
            put(REQ, 12 + 4 * len(params), op, 0, *params)
            assert invoke(get(f['record'] + 16), 0, REQ) == 0
            return self.code, self.data

    camera = Camera()

    def stub(machine, pc, size, ctx):
        a, b, c = [u.reg_read(UC_ARM_REG_R0 + i) for i in range(3)]
        result = 0
        if pc == ALLOC:
            assert (a, b) == (3 << 20, 0)
            result = camera.pool
        elif pc == usb.DATA_CAPACITY:
            result = 32768
        elif pc == usb.DATA_BUFFER:
            result = BUF
        elif pc == usb.MEMCPY:
            assert (a == BUF and c <= 32768) or (c == 8 and (STACK - 256 <= a < STACK or a in (M + 0x92, M + 0x9A)))
            u.mem_write(a, bytes(u.mem_read(b, c)))
        elif pc == usb.SEND_DATA:
            camera.data = bytes(u.mem_read(b, c))
            result = 1
        elif pc == usb.RESPOND:
            camera.code = b
        u.reg_write(UC_ARM_REG_R0, result)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for pc in (ALLOC, usb.DATA_CAPACITY, usb.DATA_BUFFER, usb.MEMCPY, usb.SEND_DATA, usb.RESPOND, usb.CACHE_CLEAN):
        u.hook_add(UC_HOOK_CODE, stub, begin=pc, end=pc)

    def writes(machine, access, address, size, value, data):
        assert any(
            lo <= address and address + size <= hi
            for lo, hi in ((base, base + 1252), (POOL, POOL + (3 << 20)), (STACK - 1024, STACK))
        ), hex(address)

    guard = u.hook_add(UC_HOOK_MEM_WRITE, writes)

    def sample(ms):
        put(0xC18EB098, ms)
        args = [11, 22, 33, 44]
        assert invoke(f['tick'], *args, end=WORKER & ~1) == 11
        assert [u.reg_read(UC_ARM_REG_R0 + i) for i in range(4)] == args
        assert u.reg_read(UC_ARM_REG_LR) == END | 1

    assert invoke(f['init']) == 1
    sample(100)
    assert get(base) == 0
    camera.pool = POOL
    assert invoke(f['init']) == 1
    assert unpack_head(camera.run(OPCODE, [0, 0])[1]) == (0, 0)
    for params in ([], [0], [1, 0], [0, 1], [0, 33], [0, 129], [0, 257], [0xFFFFFFFF, 2], [CAP, 1]):
        assert camera.run(OPCODE, params) == (usb.INVALID_PARAMETER, b'')
    sample(130)
    assert get(base + 4) == 0
    put(0xC181F6FC, 1)
    put(M + 0x7E, 0x50009)
    put(0xC237C7F9, 1)
    put(M, 1, 0xFFFFFF9C, 10, 20)
    put(M + 0x18, 777)
    put(M + 0x50, 0x30005, 0xFFFFFFBA)
    put(M + 0x60, 0, 1)
    put(0xC21B7354, 0x30005, 0xFFFFFFBA, 0, 3)
    put(LCD + 0x204, (480 << 16) | 720)
    put(LCD + 0x210, Y)
    put(LCD + 0x240, 720)
    u.mem_write(Y, bytes([0, 100]) * 360 * 480)
    sample(160)
    sample(168)
    assert get(base + 4) == 1
    (row,) = decode(capture(camera))
    assert (row['grade'], row['kind'], row['base'], row['D'], row['point_D'], row['guide']) == (
        1,
        0,
        -100,
        -70,
        -70,
        0,
    )
    assert row['center'] == 40000 and row['gradient'] == 0 and row['clipped'] == 576
    put(M + 0x60, 65535, 1)
    put(LCD + 0x210, 0xFFFFFFFF)
    sample(190)
    row = list(decode(capture(camera)))[1]
    assert row['kind'] is None and row['slot'] is None
    put(base + 4, CAP - 1)
    put(M + 0x60, 1, 0)
    put(0xC21B7684, 0x40006, 321, 2, 3)
    sample(220)
    sample(250)
    rows = list(decode(capture(camera)))
    assert [r['seq'] for r in rows] == [2, CAP, CAP + 1] and rows[-1]['point_D'] == 321
    put(POOL + 1020, 0)
    assert len(list(decode(capture(camera)))) == 2
    # Compare complete stock postprocessing with the wrapped version in the same
    # initial RAM. Capture all side effects outside the logger and its own stack.
    u.hook_del(guard)
    u.mem_write(0x10020000, stock[:0x300000])
    site = 0x101ACB28
    table, recipe, lens = 0xC2600000, 0xC2700000, 0xC2710000
    put(0xC1885218, table, recipe, lens)
    put(lens + 4, 0, 0, 65536)
    put(lens + 0x28, 1)
    put(lens + 0x48, 10000)
    put(recipe + 0x78, 300)
    put(base + 4, 0)
    side = []

    def watch(machine, access, address, size, value, data):
        if not (
            STACK - 2048 <= address < STACK or base + 36 <= address < base + 96 or base + 212 <= address < base + 976
        ):
            side.append((address, size, value))

    u.hook_add(UC_HOOK_MEM_WRITE, watch)
    for number, (bank, q, d) in enumerate([(1, 0, 9000), (1, 0, 9000), (0, 2, -18000), (1, 3, 0)], 1):
        # Saturate both banks, then test bad counts, empty banks and no primary.
        for j, (cnt, at, arr) in enumerate(((50, 4, 0xC21B7354), (25, 0x76CC, 0xC21B7674))):
            put(table + at, [cnt, cnt + 1, 0, cnt][number - 1])
            for z in range(cnt):
                xy = z % 16 + ((z // 16) << 16)
                put(arr + 16 * z, xy, (z - 500) & 0xFFFFFFFF, 0, 2)
                put(table + at + 12 + 0x260 * z + 4, 0)
                put(table + at + 12 + 0x260 * z + 0x1E8, xy)
        raw = table + (0x10 if bank else 0x76D8)
        put(raw, d & 0xFFFFFFFF, q)
        put(raw + 0x28, (-100) & 0xFFFFFFFF)
        D = (d + 200) & 0xFFFFFFFF if q != 3 else 0x7FFFFFFF
        put(M + 0x50, 0, D)
        put(M + 0x60, 0 if q != 3 else 65535, bank)
        put(0xC18EB098, 300 + 20 * number)
        initial = [
            (addr, bytes(u.mem_read(addr, sz))) for addr, sz in ((M, 512), (0xC1885100, 512), (STACK - 2048, 2048))
        ]
        u.mem_write(site, stock[site - 0x10020000 : site - 0x10020000 + 12])
        u.ctl_remove_cache(site, site + 128)
        side.clear()
        assert invoke(site, 0, M) == 0
        expected = list(side)
        for addr, data in initial:
            u.mem_write(addr, data)
        u.mem_write(site, edits[site])
        u.ctl_remove_cache(site, site + 128)
        side.clear()
        assert invoke(site, 0, M) == 0
        assert side == expected
        sample(301 + 20 * number)
        data = capture(camera)
        last = list(decode(data))[-1]
        points = list(cells(GRID.unpack(data[-1024:])))
        assert last['grid_ok'] and len(points) == [75, 0, 0, 75][number - 1]
        if points:
            assert points[-1]['bank'] == 'B' and points[-1]['index'] == 24 and points[-1]['D'] == -476
            assert points[49]['prior'] == 2 and points[49]['index'] == 49
            assert sum(p['selected'] for p in points) == int(number == 1)
            assert last['unselected_usable'] == 74
        else:
            assert not any(data[-1024 + 84 * 4 : -4])
        assert (last['af_seq'], last['af_ms'], last['af_grade'], last['af_D'] & 0xFFFFFFFF, last['torn']) == (
            number,
            300 + 20 * number,
            q,
            D,
            0,
        )
    sample(400)
    assert get(base + 4) == 4
    # Use the real stage prologue/epilogue and decision function. Substitute
    # synthetic inputs for predictive AF and stub the lens and time services.
    stage, judge = 0x101B0E32, 0x101B14E0
    ctx = M - 0x10040
    cfg, hist, speed, motion, drive, trace, report, params, out = [0xC2740000 + i * 4096 for i in range(9)]
    put(ctx + 0x124C, cfg)
    put(ctx + 0x128C, 2)
    put(ctx + 0x2B8, 77)
    put(base + 92, 77)
    put(cfg + 0x218, 16, 8)
    put(cfg + 0x318, 128)
    put(motion + 0x30, 0x7FFFFFFF)
    put(M - 4, 200)
    put(hist, 9300)
    put(0xC1885910, 9300)
    put(params, ctx, M, 9400, 1, 1, 0, hist, speed, motion, drive, trace, report)

    def substitute(machine, pc, size, data):
        if pc == stage + 10:
            assert u.reg_read(UC_ARM_REG_SP) == STACK - 8 - 32 - 0x160
            if skip:
                u.reg_write(UC_ARM_REG_R0, 7)
                u.reg_write(UC_ARM_REG_PC, 0x101B1111)
                return
            u.reg_write(UC_ARM_REG_R0, params)
            u.reg_write(UC_ARM_REG_R0 + 1, out)
            u.reg_write(UC_ARM_REG_LR, 0x101B1111)
            u.reg_write(UC_ARM_REG_PC, judge | 1)
            return
        if pc == 0x101B1110:
            if not skip:
                put(ctx + 0x101C4 + 0x30, get(out + 8), 3, 99)
            return
        if pc == 0x101DEA96:
            put(u.reg_read(UC_ARM_REG_R0 + 1), 0)
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for addr in (stage + 10, 0x101B1110, 0x101DEC00, 0x101DF260, 0x101DF276, 0x101DEBE8, 0x101DEB2A, 0x101DEA96):
        u.hook_add(UC_HOOK_CODE, substitute, begin=addr, end=addr)
        u.ctl_remove_cache(addr, addr + 4)
    for site in (stage, judge):
        u.mem_write(site, edits[site])
        u.ctl_remove_cache(site, site + 32)
    before = bytes(u.mem_read(params, 48))
    for idx, skip in enumerate((False, True)):
        assert invoke(stage, ctx, ctx + 0x129C, M + 0x184) == (7 if skip else 0)
        assert bytes(u.mem_read(params, 48)) == before
        put(base + 1232, 0)
        sample(420 + idx * 16)
        r = list(decode(capture(camera)))[-1]
        assert r['matched'] == 1 and r['stage_seq'] == idx + 1
        if skip:
            assert r['decision_seen'] == 0 and r['T'] is None and r['native_state'] is None and r['stage_rc'] == 7
        else:
            assert (
                r['R'],
                r['U'],
                r['T'],
                r['native_state'],
                r['verdict'],
                r['delayed_state'],
                r['k318'],
                r['k218'],
                r['k21c'],
            ) == (9300, 9300, 9400, 1, 1, 3, 128, 16, 8)
    skip = False
    put(0xC237C7F9, 0)
    put(params + 8, 0)
    put(params + 16, 0)

    def trial(d, q=0, condition=1):
        d &= 0xFFFFFFFF
        put(hist, d)
        put(hist + 0x28, q)
        put(M, q, d)
        put(params + 12, condition)
        put(0xC1885910, d)
        prior = bytes(u.mem_read(params, 48))
        assert invoke(stage, ctx, ctx + 0x129C, M + 0x184) == 0
        assert bytes(u.mem_read(params, 48)) == prior
        return get(base + 124), get(base + 164)

    for d in (-9401, -9400, -1, 0, 1, 9400, 9401, 0x7FFFFFFF):
        assert trial(d) == ((2, 1) if abs(d) <= 9400 else (1, 2)), d
    for a, v, orig in [
        (0xC237C7F9, 1, 0),
        (0xC2502438, 1, 0),
        (0xC18292AC, 1, 0),
        (ctx + 12, 1, 0),
        (ctx + 0x38, 1, 0),
        (cfg + 0x218, 8, 16),
        (params + 8, 500, 0),
    ]:
        put(params + 16, int(a == ctx + 12))
        put(a, v)
        assert trial(1000) == (1, 2), hex(a)
        put(a, orig)
    assert trial(1000, 2) == (1, 2)
    assert trial(1000, 0, 0) == (1, 2)
    assert trial(9300) == (2, 1)
    put(0xC237C7F9, 1)
    put(base + 96, 5)
    put(base + 1232, 0)
    sample(452)
    assert list(decode(capture(camera)))[-1]['stage_seq'] is None
    put(base + 36, 9)
    sample(468)
    assert list(decode(capture(camera)))[-1]['torn'] & 64
    images, clears, events = [], [], []

    def gui(machine, pc, size, ctx):
        a, b, c = [u.reg_read(UC_ARM_REG_R0 + i) for i in range(3)]
        assert u.reg_read(UC_ARM_REG_SP) % 8 == 0
        if pc == 0x10199BDC:
            assert c == 92
            u.mem_write(a, bytes(u.mem_read(b, c)))
        if pc == osd.IMAGE:
            w, h = get(a + 76), get(a + 80)
            pixels = get(a + 8)
            assert base <= pixels <= base + len(patch.tail) - w * h * 4 and pixels % 256 == 0
            images.append((w, h))
        if pc == osd.RECT:
            clears.append((get(a), get(a + 4), get(a + 8), get(a + 12)))
            assert get(a + 16) == 0
        if pc == level.SET_FLAG:
            assert b == level.PROPERTY_EVENT
            events.append(pc)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    for pc in (0x10199BDC, osd.IMAGE, osd.RECT, osd.VG_GETI, osd.VG_SETI, level.GUI_FLAG, level.SET_FLAG):
        u.hook_add(UC_HOOK_CODE, gui, begin=pc, end=pc)
    put(0xC237C7F9, 0)
    put(M + 0x7E, 0x50009)
    put(LCD + 0x210, Y)
    put(osd.TARGET, 2)
    sample(500)
    assert u.mem_read(CACHE + 7, 1)[0] == 255
    assert len(events) == 1 and get(base + 52) & 255 == 1
    for status in [3, 15, 4, 1, 2, 0]:
        images.clear()
        clears.clear()
        put(base + 52, (status | 3072 | ((360 << 12 | 218 << 22) if status == 3 else 0)) if status else 0)
        put(osd.MS_CLOCK, get(osd.MS_CLOCK) + 50)
        put(base + 8, get(osd.MS_CLOCK))
        invoke(f['draw'])
        assert images == ([(32, 16), (128, 8)] if status else [])
        assert len(clears) == (2 if not status else 0)
    assert get(base + 28) == 5
    put(base + 52, 3)
    put(osd.OVERLAY_BUSY[0], 1)
    invoke(f['draw'])
    assert not images
    put(osd.OVERLAY_BUSY[0], 0)
    put(osd.MS_CLOCK, 1000)
    invoke(f['draw'])
    assert not images

    def decision(r):
        u.mem_write(REQ, ROW.pack(*r))
        invoke(f['guide'], base, REQ)
        assert get(REQ + 16) == get(base + 192)
        return get(base + 192) & 255

    u.mem_write(base + 52, bytes(40))
    row = [0] * 32
    row[1] = row[10] = 1000
    row[9] = 2
    row[11] = row[16] = row[17] = 0x60008
    row[21] = row[22] = 1
    row[23] = row[25] = 576 * 400
    assert decision(row) == decision(row) == 2
    row[9] += 2
    assert decision(row) == 3
    for cell in (0x50008, 0x50009):
        row[11] = row[16] = row[17] = cell
        row[9] += 2
        assert decision(row) == 2
        row[9] += 2
        assert decision(row) == 3
    row[1] += 90
    assert decision(row) == 1
    row[10] = row[1]
    row[5] = row[19] = row[20] = 2
    for gen, expected in [(14, 2), (16, 2), (18, 3)]:
        row[9] = gen
        assert decision(row) == expected
    row[23] = row[25] = 0
    assert decision(row) == 2
    row[12] = row[15] = row[18] = 0x7FFFFFFF
    assert decision(row) == 1
    if base == 0xC5000000:
        from collections import Counter

        for path in sys.argv[2:]:
            put(base + 96, 0)
            raw = Path(path).read_bytes()
            u.mem_write(base + 52, bytes(40))
            u.mem_write(base + 192, bytes(20))
            counts = Counter()
            layout = GRID if raw[:4] in (b'MF06', b'MF07') else EXT if raw[:4] in (b'MF04', b'MF05') else ROW
            for packed in layout.iter_unpack(raw[HEAD.size :]):
                r = list(packed)
                assert r[0] == r[-1]
                if raw[:4] == b'MF01':
                    r[27] = 0
                    r[9], r[10], r[15], r[20], r[23] = 2 * r[0], r[1], r[12], r[5], r[25]
                if layout is ROW:
                    decision(r)
                    continue
                r = r[:64]
                old = r[4]
                if raw[:4] == b'MF04':
                    # Re-evaluate with stock code, synthetic services and no post-filter.
                    # Repeated rows share a decision. Cache by stage id.
                    if r[36] and r[36] == r[60] and not r[36] & 1 and r[43] and r[39] == r[51] == 0:
                        if counts['last'] != r[36]:
                            applied, verdict = trial(r[44], r[45], r[47])
                            counts['last'] = r[36]
                            counts['adjusted'] += applied == 2
                        r[43], r[53], r[41] = applied, verdict, verdict
                u.mem_write(REQ, EXT.pack(*r))
                invoke(f['guide'], base, REQ)
                if raw[:4] == b'MF04':
                    assert get(REQ + 16) == old & 4095
                invoke(f['native'], base, REQ)
                ui = get(REQ + 16) & 255
                assert get(base + 52) == get(REQ + 16)
                if raw[:4] == b'MF06':
                    # MF06 saved only one of two display ticks. The bar uses both.
                    counts['cue_diff'] += ui != (old & 255)
                    counts['green_diff'] += (ui == 3) != ((old & 255) == 3)
                if raw[:4] == b'MF05':
                    assert get(REQ + 16) == old & 4095
                if ui == 3:
                    assert r[43] == 2 and r[53] == 1 and r[5] < 2 and r[9] == r[37] and not r[29]
                    counts['green'] += 1
                    if r[1] - HEAD.unpack_from(raw, HEAD.size)[1] > 41692:
                        counts['late_green'] += 1
                if r[5] == 3 or r[29]:
                    assert ui in (0, 1)
            if raw[:4] == b'MF04':
                assert counts['adjusted'] == len(
                    {
                        r[36]
                        for r in EXT.iter_unpack(raw[HEAD.size :])
                        if r[36]
                        and r[36] == r[60]
                        and not r[36] & 1
                        and r[43]
                        and r[45] < 2
                        and r[47] == 1
                        and min(r[44], 2**32 - r[44]) <= 9400
                    }
                )
            print(path, counts)
    # Execute the real style routine through its final tail dispatch.
    u.mem_write(0x1039C930, stock[0x37C930:0x37CE00])
    u.mem_write(0x107277B0, stock[0x7077B0 : 0x7077B0 + 616])
    u.mem_write(0x1039CB18, edits[0x1039CB18])
    state = 0xC181A27C
    u.mem_write(state, bytes(128))
    put(M + 0x7E, 0x50009)
    put(base + 208, 0x50009)
    put(base + 8, 1000)
    put(base + 40, 1000)
    put(0xC181F6FC, 1)
    put(0xC18292AC, 0)
    put(0xC2502438, 0)
    for mode, ui, ms, cell, col, flag, original, result in [
        (0, 3, 1000, 9, 0, 1, 1, 2),
        (0, 3, 1000, 9, 0, 0x20001, 4, 2),
        (0, 1, 1000, 9, 0, 1, 1, 1),
        (0, 3, 1091, 9, 0, 1, 1, 1),
        (0, 3, 1000, 8, 0, 1, 1, 1),
        (1, 3, 1000, 9, 0, 1, 1, 1),
        (0, 3, 1000, 9, 8, 1, 0, 0),
    ]:
        put(state, mode << 8 | col << 16, flag)
        put(0xC237C7F9, mode)
        put(base + 52, ui)
        put(M + 0x7E, 0x50000 + cell)
        put(osd.MS_CLOCK, ms)
        put(REQ, 123, 456, 0xABCD)
        assert invoke(0x1039C930, REQ, end=0x1039D516) == original
        assert get(REQ + 8) == 0x01000000 | (result << 16) | 0xABCD
        assert get(REQ) == 123 and get(REQ + 4) == 456
    assert get(base + 1244) == 2
    # Exercise the actual stock builder, including the displaced prologue.
    q = ctx + 0x10224
    put(0xC1885218, ctx + 0x12A8, ctx + 4, lens)
    put(0xC18852C4, 0x10001, 0)
    put(0xC188531C, 0x10001, 0)
    for a in (ctx + 4 + 0x1BC, ctx + 4 + 0x1C4, 0xC21B79C4):
        put(a, 0, 0xA0012)
    for off in (0x74, 0x78, 0x7E, 0x82):
        put(M + off, 0x50009)
    put(M + 0xB8, 0)
    put(ctx + 0x11E0, 4096, 81920)
    put(ctx + 0x11F0, 18 << 16, 10 << 16)
    u.mem_write(0x101AC44E, edits[0x101AC44E])
    invoke(0x101AC44E, M, q, 0)
    assert get(base + 1236) == 1 and get(q) & 65535 == 1 and get(q + 4) == 0x50009
    put(q + 16, 0x50008)
    put(M + 0x60, 65535, 0)
    put(base + 36, 200)
    put(0xC18EB098, 5000)
    assert invoke(0x101ACB28, 0, M) == 0
    sample(5001)
    row = list(decode(capture(camera)))[-1]
    assert row['window_ok'] and row['window_calls'] == 1 and row['green_calls'] == 2
    assert row['req_a'] == 0x50009 and row['map_a'] == 0x50008
    assert row['stride_x'] == 4096 and row['bounds_y'] == 10 << 16
    print(f'{base:#x} passed')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions required')
    from build_mf_log import ROOT, extract_eg

    stock = extract_eg((ROOT / 'Z_30_0120.bin').read_bytes())
    folder = Path(sys.argv[1])
    info = json.loads((folder / 'mf07.json').read_text())
    blob = (folder / card.PATCH_PATH).read_bytes()
    assert blob == (folder / card.PAT_PATH).read_bytes()
    for base in (0xC5000000, 0xC9340000, 0xD1230000):
        verify(card.parse(blob), info, base, stock)
