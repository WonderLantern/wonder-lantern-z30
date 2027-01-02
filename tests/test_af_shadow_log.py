# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF shadow log (docs/af-shadow-log.md) around the real stock AF functions.

With the log installed, everything the stock code leaves in memory is byte for byte that of stock.
"""
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'tests')]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                                   UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC)
except ImportError:                                   # pragma: no cover
    Uc = None

from z30_extensions.features.research import af_shadow_log as hook

SAVED = 'R4 R5 R6 R7 R8 R9 R10 R11'
POOL, CTX, PAGE, OUT = 0xD0000000, 0xC2100000, 0xC2140000, 0xC2150000
TAIL, STACK, RET = 0x20000000, 0x28008000, 0x2800F000
DECISION, CLOCK, HALF, VIEW, MODE = 0xC18858B4, 0xC18EB098, 0xC237F680, 0xC18292AC, 0xC237C7F9
NONE, ALLOC, TIMER, FACTOR = 0x7FFFFFFF, 0x10211F4C, 0x101DEBE8, 0x101DF260


@unittest.skipUnless(Uc and SOURCE.exists() and shutil.which('arm-none-eabi-gcc'), 'needs unicorn, the compiler and Z_30_0120.bin')
class LogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.plan import Plan
        cls.stock = bytes(extract_eg(SOURCE.read_bytes()))
        cls.code = hook.compile_code(ROOT)
        plan = cls.plan = Plan(cls.stock, tail_base=TAIL, card=True, resident=dict(cjk_font_table=0x10001000))
        hook.add(plan, cls.code)
        cls.info = plan.features['af_shadow_log']
        image = bytearray(cls.stock)
        for e in plan.edits:
            assert image[e.offset:e.offset + len(e.expected)] == e.expected
            image[e.offset:e.offset + len(e.replacement)] = e.replacement
        cls.image, cls.tail = bytes(image), bytes(plan.tail)

    def attach(self, u, room=4 << 20):
        """Pool memory and the load-time function. (A Unicorn write hook corrupts stock's own block stores:
        compare memory instead.)"""
        u.mem_map(POOL, 4 << 20)
        u.mem_write(POOL, b'\xA5' * (4 << 20))
        self.asked = []

        def alloc(*_):
            size = u.reg_read(UC_ARM_REG_R0)
            self.asked.append((size, u.reg_read(UC_ARM_REG_R1)))
            u.reg_write(UC_ARM_REG_R0, POOL if size <= room else 0)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        u.hook_add(UC_HOOK_CODE, alloc, begin=ALLOC, end=ALLOC)
        self.run_at(u, int(self.info['functions']['load'], 16))
        self.assertEqual(u.reg_read(UC_ARM_REG_R0), 1)

    def run_at(self, u, address, *args, count=5000000):
        import unicorn.arm_const as k
        saved = [getattr(k, f'UC_ARM_REG_{n}') for n in SAVED.split()]
        for i, r in enumerate(saved):
            u.reg_write(r, 0x44440000 + i)
        for r, v in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
            u.reg_write(r, v)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(address | 1, RET, count=count)
        self.assertEqual(u.reg_read(UC_ARM_REG_PC) & ~1, RET)
        self.assertEqual([u.reg_read(r) for r in saved], [0x44440000 + i for i in range(len(saved))])
        self.assertEqual(u.reg_read(UC_ARM_REG_SP), STACK)
        return u.reg_read(UC_ARM_REG_R0)

    def state(self, u):
        return struct.unpack('<16I', u.mem_read(self.info['state'], 64))

    def records(self, u):
        import af_shadow_log as reader
        w = self.state(u)
        n, k = min(w[8], w[4]), min(w[9], w[6])
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / 'log'
            f.write_bytes(reader.FILE_MAGIC + bytes(u.mem_read(self.info['state'], 64))
                          + bytes(u.mem_read(w[1], n * w[3] * 4)) + bytes(u.mem_read(w[1] + w[7], k * w[5] * 4)))
            return reader.load(f)

    # -- the AF-C decision

    LENS_FACTOR = 256

    def machine(self, logged, **kw):
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        image = self.image if logged else self.stock
        u.mem_map(0x10000000, (len(image) + 0x2FFFFF) & ~0xFFFFF)
        u.mem_write(0x10020000, image)
        u.mem_map(0xC1800000, 0x1800000)
        u.mem_write(0xC1800000, self.plan.image.read(0xC1800000, 0xF8258))
        u.mem_map(0x28000000, 0x10000)
        u.mem_map(TAIL, (len(self.tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(TAIL, self.tail)

        def timer(*_):                                            # the hardware clock runs on its own
            u.reg_write(UC_ARM_REG_R0, struct.unpack('<I', u.mem_read(CLOCK, 4))[0])
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        u.hook_add(UC_HOOK_CODE, timer, begin=TIMER, end=TIMER)

        def factor(*_):                                           # the attached lens's own factor
            u.mem_write(u.reg_read(UC_ARM_REG_R0), struct.pack('<3I', 0, 0, 256))
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        u.hook_add(UC_HOOK_CODE, factor, begin=FACTOR, end=FACTOR)
        if logged:
            self.attach(u, **kw)
        return u

    def decisions(self, logged, path, half=1, view=0, mode=2, lock_on=False, **kw):
        """Samples (ms, position or None) through the stock decision. Returns (machine, what stock left)."""
        u = self.machine(logged, **kw)
        w = lambda at, *v: u.mem_write(at, struct.pack(f'<{len(v)}I', *(x & 0xFFFFFFFF for x in v)))
        page = {0: 58, 4: 768, 0x10: 2000, 0x30: 2500, 0x38: 100, 0x4C: 1, 0x50: 150, 0xC8: 4000, 0x114: 6553,
                0x120: 65536, 0x124: 80, 0x158: 89600, 0x1B0: 1966, 0x214: 1, 0x218: 16, 0x260: 1024, 0x28C: 256,
                0x2D0: 153600, 0x2D4: 13107, 0x2D8: 262144, 0x318: 256, 0x348: 4, 0x380: 1, 0x39C: 1310}
        for at, v in page.items():
            w(PAGE + at, v)
        w(CTX + 0x124C, PAGE, PAGE + 0x1000, PAGE + 0x2000)
        w(CTX + 0x238 + 0x74, NONE, NONE)
        for i in range(7, 23):                                  # what the stock start-up code sets
            if i not in (12, 13, 14, 17, 18):
                w(DECISION + 4 * i, 0xC2160000 + i * 0x1000)
        w(CTX + 0x238 + 0xC, 5000, 0, 5000)                      # lens data, constant
        w(CTX + 700, 0, 0, self.LENS_FACTOR)                           # position to image: a plain factor
        w(CTX + 0x1EC + 0x3C, 256, 0, 0)
        for i in range(8):
            w(0xC216A000 + 16 * i, 5000, 0, 5000, 0)
        w(HALF, half); u.mem_write(VIEW, bytes([view])); u.mem_write(MODE, bytes([mode]))
        seen, other, lens = [], CTX + 0x129C, None
        for i, (ms, x) in enumerate(path):
            w(CLOCK, ms)
            w(CTX + 4, ms * 1000, 1, 1 if i else 0, 0)
            if lock_on:                                           # auto area, level 3, and the camera's own values
                w(CTX + 4 + 4, 0, 2 if i else 1, 0, 4); w(CTX + 4 + 0x74, 1); w(CTX + 4 + 0x54, 3)
                w(CTX + 0x238 + 8, 0x3200)
                w(CTX + 0x1EC + 0x3C, self.LENS_FACTOR)
                w(PAGE + 0x68, 4, 8, 8); w(PAGE + 0x80, 16); w(PAGE + 0x17C, 1); w(PAGE + 0x384, 500, 500, 500, 500, 700, 1000)
                w(PAGE + 0x2000 + 4, 0, 2 if i else 1, 1, 4); w(PAGE + 0x2000 + 0x54, 3)
                u.mem_write(0xC1883694 + 2, b'\1')
                if i >= 3:
                    w(DECISION + 4 * 13, 1)
            sample = other + 0xEDA0
            w(sample, 0, 0 if x is not None else 3, 0 if x is not None else NONE, 0, 0, 0, x * 10 if x is not None else 0,
              ms, 0, 0)
            if lock_on and x is not None:                          # measured from where the lens was last sent
                target, = struct.unpack('<i', u.mem_read(OUT + 16, 4))
                lens = x if not i else target if struct.unpack('<I', u.mem_read(OUT + 4, 4))[0] == 1 else lens
                w(sample, 0, 0, (lens - x) * 65536000 // self.LENS_FACTOR, 0, 0, lens, lens * 10, ms, lens, 0)
            code = self.run_at(u, hook.DECIDE, CTX, other, OUT)
            seen.append((code, bytes(u.mem_read(OUT, 76)), bytes(u.mem_read(0xC1800000, 0x1800000 - 0x100))))
        return u, seen

    PATH = [(1000 + 33 * i, None if i in (9, 10) else 5000 + 12 * i) for i in range(24)]

    def test_decision_is_stock(self):
        stock = self.decisions(False, self.PATH)[1]
        u, logged = self.decisions(True, self.PATH)
        self.assertEqual([a[:2] for a in logged], [a[:2] for a in stock])
        self.assertTrue(all(a[2] == b[2] for a, b in zip(stock, logged)))
        self.assertEqual({a[0] for a in stock}, {0})                 # the whole function ran
        rows, track = self.records(u)
        self.assertEqual((len(rows), track), (24, []))
        import af_shadow_log as reader
        for (ms, x), r, (_, out, _) in zip(self.PATH, rows, stock):
            self.assertEqual((r[1], r[2] >> 16 & 255, r[3]), (ms, 2, 1))
            self.assertEqual(struct.pack('<19I', *r[reader.OUT:reader.OUT + 19]), out)
            self.assertEqual(reader.signed(r[reader.RAW + 1]), NONE if x is None else x)
            self.assertEqual((r[reader.SAMPLE] == 0, r[reader.SAMPLE + 5], r[reader.SAMPLE + 6]),
                             (x is not None, (x or 0) * 10, ms))
        slope, x = (reader.signed(rows[-1][reader.SPEED + k]) for k in (2, 7))
        self.assertAlmostEqual(slope / 65536, 12 / 33, delta=.01)      # what the report calls stock's line
        self.assertAlmostEqual(reader.stock_line(rows[-1], 0), self.PATH[-1][1], delta=2)

    def test_report_counts_stalls_and_jumps(self):
        import af_shadow_log as reader

        def row(i, x, lens, verdict):
            r = [0] * 174
            r[0], r[1], r[2], r[reader.OUT + 1], r[reader.OUT + 4] = i + 1, 1000 + 33 * i, 2 << 16 | 1, 1, lens
            r[reader.RAW + 1], r[reader.CONFIRM:reader.CONFIRM + 4] = x, (2, verdict, x, 76)
            return tuple(r)
        xs = [700] * 40
        xs[10] = xs[25] = 1000
        lens = [1000 if 10 <= i < 20 else 700 for i in range(40)]      # stock stays at the first jump
        rows = [row(i, x, l, {10: 5, 25: 2}.get(i, 1)) for i, (x, l) in enumerate(zip(xs, lens))]
        self.assertEqual([(a[0], b[0]) for a, b in reader.stalls(rows)], [(12, 20)])
        self.assertEqual(reader.jumps(rows), {reader.PASSED: [8 * 33], reader.HELD: [0]})
        self.assertEqual(reader.jumps([r[:168] for r in rows]), {reader.PASSED: [], reader.HELD: []})   # an older log

    def test_report_counts_waits(self):
        import af_shadow_log as reader

        def row(i, x, lens, verdict, wait):
            r = [0] * 174
            r[0], r[1], r[2], r[4], r[reader.OUT] = i + 1, 1000 + 33 * i, 2 << 16 | 1, lens, 7 if wait else 4
            r[reader.RAW + 1], r[reader.CONFIRM:reader.CONFIRM + 2] = x, (2, verdict)
            return tuple(r)
        rows = [row(i, 900, 700, {5: 9}.get(i, 7), i < 12) for i in range(15)]
        self.assertEqual(reader.waits(rows), {reader.LEFT: [(True, 7 * 33)], reader.RELEASED: []})
        rows = [row(i, 900 if i < 6 else 700, 700, {5: 8}.get(i, 7), i < 5) for i in range(15)]
        self.assertEqual(reader.waits(rows), {reader.LEFT: [], reader.RELEASED: [(False, 0)]})

    def test_report(self):
        """The report finds a steady speed, and every rule predicts it."""
        import contextlib
        import io
        import af_shadow_log as reader
        u, _ = self.decisions(True, [(1000 + 33 * i, 5000 + 12 * i) for i in range(40)])
        w = self.state(u)
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / 'log'
            f.write_bytes(reader.FILE_MAGIC + bytes(u.mem_read(self.info['state'], 64))
                          + bytes(u.mem_read(w[1], w[8] * w[3] * 4)))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                reader.report(f)
            rows, _ = reader.load(f)
        self.assertIn('40 AF cycles', out.getvalue())
        self.assertIn('stock time unit: 1.00 per ms', out.getvalue())
        for table in reader.prediction(rows, 100).values():
            self.assertAlmostEqual(reader.quantile(table['hold'], .5), 36.4, delta=1)
            for name in ('stock', 'fit150', 'fit300'):
                self.assertLess(reader.quantile(table[name], .9), 3, name)

    def test_nothing_without_half_press_or_in_movie(self):
        for kw in (dict(half=0), dict(view=1)):
            with self.subTest(kw):
                u, _ = self.decisions(True, self.PATH[:4], **kw)
                self.assertEqual(self.state(u)[8:10], (0, 0))
                self.assertEqual(self.state(u)[12], 4)

    def test_memory(self):
        u, _ = self.decisions(True, self.PATH[:2], room=1 << 20)
        self.assertEqual(self.asked, [(m << 20, 0) for m in (3, 2, 1)])
        self.assertEqual((self.state(u)[2], self.state(u)[8]), (1 << 20, 2))
        stock = self.decisions(False, self.PATH[:6])[1]
        u, logged = self.decisions(True, self.PATH[:6], room=0)          # no memory: nothing but stock
        self.assertEqual(self.state(u), (0,) * 16)
        self.assertTrue(stock == logged)
        self.assertEqual(bytes(u.mem_read(POOL, 4096)), b'\xA5' * 4096)

    def test_ring_wraps_inside_its_part(self):
        u = self.machine(True)
        w = self.state(u)
        self.assertGreater(w[4], 3900)
        self.assertLessEqual(w[4] * w[3] * 4, w[7])
        self.assertEqual(w[7] + w[6] * w[5] * 4, w[2])
        u.mem_write(self.info['state'] + 32, struct.pack('<2I', w[4] - 1, w[6] - 1))
        u.mem_write(HALF, struct.pack('<I', 1))
        guard = bytes(u.mem_read(POOL + w[7], 256))
        for i in range(2):
            self.run_at(u, int(self.info['payload'], 16) & ~1, 2, self.info['state'], OUT, 0)
        self.assertEqual(self.state(u)[8], w[4] + 1)
        self.assertEqual(struct.unpack('<I', u.mem_read(POOL, 4))[0], w[4] + 1)
        self.assertEqual(struct.unpack('<I', u.mem_read(POOL + (w[4] - 1) * w[3] * 4, 4))[0], w[4])
        self.assertEqual(bytes(u.mem_read(POOL + w[7], 256)), guard)
        for i in range(2):
            self.run_at(u, int(self.info['payload'], 16) & ~1, 3, self.info['state'], 1, 0)
        self.assertEqual(struct.unpack('<I', u.mem_read(POOL + w[7], 4))[0], w[6] + 1)

    def test_windows(self):
        """12 bytes each, no call and no branch target inside."""
        from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
        read = self.plan.image.read
        for site, stock, start, size in ((hook.SELECT, hook.SELECT_STOCK, hook.SELECT, 0x400), (hook.DECIDE, hook.DECIDE_STOCK, hook.DECIDE, 0x400),
                                         (hook.TRACK, hook.TRACK_STOCK, 0x100AC7E8, 0x8C)):
            self.assertEqual(read(site, 12), stock)
            for i in Cs(CS_ARCH_ARM, CS_MODE_THUMB).disasm(read(start, size), start):
                if i.mnemonic.startswith(('b', 'cb')) and '#' in i.op_str:
                    self.assertFalse(site <= i.address < site + 12)
                    self.assertFalse(site <= int(i.op_str.split('#')[-1], 16) < site + 12)

    # -- the phase selector, on the scenes of the subject shield tests

    def test_b_grid_of_thirty_keeps_the_last_selected_point(self):
        import test_subject_shield as t
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(0xC1800000, 0x1000000)
        u.mem_map(0x28000000, 0x10000)
        u.mem_map(TAIL, 0x10000)
        u.mem_write(TAIL, self.tail)
        u.mem_map(ALLOC & ~4095, 4096)
        self.attach(u)
        s = t.Scene(u)
        s.subject()
        s.w32(t.HALF, 1)
        s.w32(t.MEAS + 0x64, 0)
        s.put(t.MEAS + 0x60, '<H', 29)
        s.put(t.TABLE + 0x76CC, '<H', 30)
        for i in range(30):
            s.put(t.B + 16 * i, '<2HiII', i % 5, 2 + i // 5, -148515, 2, 3)
        self.run_at(u, int(self.info['payload'], 16), 1, self.info['state'], 0, 0)
        row = struct.unpack('<174I', u.mem_read(POOL, 174 * 4))
        self.assertEqual(row[17] & 65535, 30)
        self.assertIn(29, [row[74 + i * 2] >> 24 for i in range(row[17] >> 24)])

    def test_selector_is_stock_and_replays(self):
        import test_subject_shield as t
        from af_shadow_replay import Shield

        def run(image, logged, k):
            u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
            u.mem_map(0x10000000, (len(image) + 0x2FFFFF) & ~0xFFFFF)
            u.mem_write(0x10020000, image)
            u.mem_map(0xC1800000, 0x1000000)
            u.mem_write(0xC1800000, self.plan.image.read(0xC1800000, 0xF8258))
            u.mem_map(0x28000000, 0x10000)
            u.mem_map(TAIL, 0x10000)
            u.mem_write(TAIL, self.tail)
            if logged:
                self.attach(u)
            s = t.Scene(u)
            s.w32(t.G - 0x80 + 0x68, t.USED + 0x1000); s.w32(t.G - 0x80 + 0x5C, t.USED + 0x2000)
            helper, seen = t.HookTests('raw'), []
            for cells in (t.covered(0), t.covered(k), t.covered(k), t.covered(k)):
                s.subject(size=(650, 900))
                helper.raw(s, cells)
                u.mem_write(t.BLOCK + 0x100, struct.pack('<3I', NONE, NONE, 0))
                code = self.run_at(u, hook.SELECT, t.BLOCK, t.BLOCK + 0x100, t.MEAS)
                seen.append((code, s.result(), bytes(u.mem_read(0xC21A2000, 0x16000)), bytes(u.mem_read(0xC1800000, 0xF8000))))
                if logged:
                    self.run_at(u, int(self.info['payload'], 16) & ~1, 2, self.info['state'], t.USED, 0)
            return u, seen
        changed = {}
        for k in range(6):
            with self.subTest(covered=k):
                stock = run(self.stock, False, k)[1]
                u, logged = run(self.image, True, k)
                self.assertTrue(stock == logged)
                rows, _ = self.records(u)
                self.assertEqual([r[2] & 0xFFFF for r in rows], [1] * 4)
                self.assertEqual([struct.unpack('<i', struct.pack('<I', r[13]))[0] for r in rows], [x[1][1] for x in stock])
                replay = Shield()
                changed[k] = [replay.step(r) for r in rows]
        self.assertEqual([k for k, v in changed.items() if any(v)], [3, 4])      # as on the camera's own code
        self.assertTrue(all(v[i] == (900, 10) for v in (changed[3], changed[4]) for i in (1, 2, 3)), changed)

    # -- the tracker

    def test_tracker_is_stock(self):
        import test_track_recover as t

        def run(logged):
            k = t.Tracker(self.image if logged else self.stock, self.tail, None, None)
            if logged:
                self.attach(k.u)
            places = [k.frame((85, 55), (85, 55, 40, 40) if 5 <= i < 20 else None) for i in range(23)]
            return k, places, [bytes(k.u.mem_read(a, n)) for a, n in ((0xC1800000, 0x1800000),)]
        stock, (k, places, memory) = run(False)[1:], run(True)
        self.assertTrue((places, memory) == stock)
        track = self.records(k.u)[1]
        self.assertEqual(len(track), 23)
        self.assertEqual([(r[5] + 6, r[6] + 6) for r in track[:5]], places[:5])
        self.assertTrue(any(r[3] & 0xFFFF for r in track))


if __name__ == '__main__':
    unittest.main()
