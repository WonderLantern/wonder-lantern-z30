# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the subject shield (docs/subject-shield.md).

The payload alone on hand-made phase tables, then the built hook around the real stock selector
0x101AC8F6, with the same tables: OFF leaves every byte the stock code wrote.
"""
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R4, UC_ARM_REG_SP,
                                   UC_ARM_REG_LR, UC_ARM_REG_PC)
except ImportError:                                   # pragma: no cover
    Uc = None

from z30_extensions.build import FULL_FEATURES, PRESETS, resolve_presets
from z30_extensions.features.photo import subject_shield as hook, subject_shield_ui as ui
from z30_extensions.features.photo.subject_shield_payload import CODE

LOAD, STACK, RET, TAIL = 0x30000000, 0x28008000, 0x2800F000, 0x20000000
WORK, MEAS, TABLE, PARAMS, USED = 0xC2192380, 0xC21A23C0, 0xC2600000, 0xC2700000, 0xC2701000
STATE, BLOCK, G = 0xC2705000, 0xC2706000, 0xC1885208
A, B, NONE = 0xC21B7354, 0xC21B7674, 0x7FFFFFFF
RECIPE = WORK + 4
LENS, CLOCK, VIEW, HALF, MODE = 0xC237F588, 0xC18EB098, 0xC18292AC, 0xC237F680, 0xC237C7F9
BAND = 100
# 25 x 11 cells of 190 x 284, the first centred at (510, 450)
PITCH, ORIGIN = (190, 284), (510 - 95, 450 - 142)
CENTER = (12, 5)
AIM = (510 + 190 * 12, 450 + 284 * 5)
BOX = (1400, 1400)


class Scene:
    """Memory the payload reads. cells: {(cx, cy): defocus or (defocus, type)}."""

    def __init__(self, u):
        self.u, self.tick = u, 10000
        self.w32(G + 0x10, TABLE); self.w32(G + 0x14, RECIPE); self.w32(G + 0x24, PARAMS)
        self.w32(G + 0x18, WORK + 0x1EC); self.w32(G + 0x1C, WORK + 0x2B8)
        self.w32(G - 0x20, USED); self.w32(PARAMS + 0x28, BAND)
        self.w32(BLOCK + 8, TABLE)
        for grid in range(4):
            self.put(0xC21B7994 + 4 * grid, '<2H', *PITCH)
            self.put(0xC21B79A4 + 8 * grid, '<2h', *ORIGIN)
            self.put(0xC21B79E4 + 4 * grid, '<2H', 25, 11)
        self.w32(RECIPE + 8, 1); self.w32(RECIPE + 0x10, 4)
        self.w32(RECIPE + 0x1A8, 0); self.w32(RECIPE + 0x1AC, 0)
        self.w32(HALF, 1); self.put(MODE, 'B', 2); self.put(VIEW, 'B', 0)
        self.lens(100)
        self.subject()

    def put(self, at, fmt, *v): self.u.mem_write(at, struct.pack(fmt, *v))
    def w32(self, at, v): self.put(at, '<I', v & 0xFFFFFFFF)
    def r32(self, at): return struct.unpack('<I', self.u.mem_read(at, 4))[0]
    def lens(self, v): self.put(LENS, '<h', v)

    def subject(self, aim=AIM, parent=None, size=BOX, choice=1, eye=None):
        parent = parent or aim
        self.w32(RECIPE + 0x80, 1); self.w32(RECIPE + 0x88, 1)
        self.put(RECIPE + 0x94, '<4H', *parent, *size)
        self.put(MEAS + 0xA8, '<4H', *aim, *(eye or size))
        self.put(USED + 9, 'B', choice); self.put(USED + 0x3C, 'B', 4)

    def cells(self, cells, chosen, merged=None, second=()):
        self.order = list(cells)
        self.put(TABLE + 4, '<H', len(cells))
        for i, (xy, v) in enumerate(cells.items()):
            d, kind = v if isinstance(v, tuple) else (v, 0)
            self.put(TABLE + 0x1F8 + i * 0x260, '<2H', *xy)
            self.put(A + 16 * i, '<2HiII', *xy, d, kind, 3)
        self.put(TABLE + 0x76CC, '<H', len(second))
        for i, (xy, d) in enumerate(second):
            self.put(B + 16 * i, '<2HiII', *xy, d, 0, 3)
        index = self.order.index(chosen)
        value = cells[chosen]
        self.put(MEAS + 0x50, '<2Hi', *chosen, merged if merged is not None else value)
        self.put(MEAS + 0x60, '<H', index)
        self.w32(MEAS + 0x64, 1); self.w32(MEAS + 0xA4, A)

    def result(self):
        x, y, d = struct.unpack('<2Hi', self.u.mem_read(MEAS + 0x50, 8))
        return (x, y), d, struct.unpack('<H', self.u.mem_read(MEAS + 0x60, 2))[0]


def around(centre, side):
    """The nine cells round the subject centre: the centre's value and everyone else's."""
    x, y = CENTER
    return {(x + i, y + j): centre if not (i or j) else side for j in (-1, 0, 1) for i in (-1, 0, 1)}


def covered(k, near=900, far=10):
    """Something near over the centre and k - 1 cells beside it."""
    x, y = CENTER
    order = ((0, 0), (0, -1), (1, 0), (-1, 0), (0, 1), (1, 1), (-1, -1), (1, -1), (-1, 1))
    return {(x + i, y + j): near if o < k else far for o, (i, j) in enumerate(order)}


@unittest.skipIf(Uc is None, 'needs unicorn')
class PayloadTests(unittest.TestCase):
    def setUp(self):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for at, size in ((LOAD, 0x10000), (0x28000000, 0x10000), (0xC1800000, 0x100000), (0xC2100000, 0x100000),
                         (0xC2300000, 0x100000), (0xC2600000, 0x200000)):
            u.mem_map(at, size)
        u.mem_write(LOAD, bytes(CODE))
        self.s = Scene(u)
        self.s.w32(STATE, 1)

    def run_once(self, cells, chosen=CENTER, merged=None, second=(), ms=33):
        s = self.s
        s.tick += ms
        s.w32(CLOCK, s.tick)
        s.cells(cells, chosen, merged, second)
        for r, v in ((UC_ARM_REG_R0, BLOCK), (UC_ARM_REG_R1, MEAS), (UC_ARM_REG_R2, STATE),
                     (UC_ARM_REG_SP, STACK), (UC_ARM_REG_LR, RET | 1)):
            self.u.reg_write(r, v)
        before = bytes(self.u.mem_read(MEAS, 0x200))
        self.u.emu_start(LOAD | 1, RET, count=200000)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_PC) & ~1, RET)
        after = bytes(self.u.mem_read(MEAS, 0x200))
        self.assertTrue({i for i in range(0x200) if before[i] != after[i]} <= {*range(0x50, 0x58), 0x60, 0x61})
        (xy, d, index) = s.result()
        if xy != chosen or d != (merged if merged is not None else cells[chosen]):
            # Whatever it writes is one measured, good cell of the table, all three fields of it.
            self.assertEqual((s.order[index], cells[xy]), (xy, d))
        return xy, d

    def branch(self):
        """A near branch over the centre; the other cells still see the subject."""
        cells = around(900, 10)
        return cells

    def test_a_branch_over_the_centre_is_refused_and_stays_refused(self):
        self.run_once(around(10, 12))
        for _ in range(10):
            xy, d = self.run_once(self.branch())
            self.assertNotEqual(xy, CENTER)
            self.assertEqual(d, 10)

    def test_the_reference_is_not_renewed_by_corrections(self):
        self.run_once(around(10, 12))
        held = [self.run_once(self.branch())[1] == 10 for _ in range(70)]
        self.assertEqual(held, [True] * 60 + [False] * 10)       # 2 s at 33 ms while most cells see it
        self.setUp()
        self.run_once(around(10, 12))
        even = covered(4)
        even[(11, 4)] = (0, 3)                                    # four cells against four
        held = [self.run_once(even)[1] == 10 for _ in range(20)]
        self.assertEqual(held, [True] * 15 + [False] * 5)        # 500 ms

    def test_more_cells_on_the_new_plane_win(self):
        self.run_once(around(10, 12))
        self.assertEqual(self.run_once(covered(5)), (CENTER, 900))

    def test_a_correct_stock_choice_is_kept(self):
        """Stock (the median) stayed on the subject while the centre and a neighbour are covered."""
        for reference in (True, False):
            with self.subTest(reference=reference):
                self.setUp()
                if reference:
                    self.run_once(around(10, 12))
                self.assertEqual(self.run_once(covered(3), chosen=(12, 6)), ((12, 6), 10))

    def test_background_gap_with_an_unusable_centre(self):
        self.run_once(around(10, 12))
        cells = around((0, 3), 14)
        cells[(10, 5)] = -2000                                     # stock settled on the background
        self.assertEqual(self.run_once(cells, chosen=(10, 5))[1], 14)

    def test_without_a_reference_stock_stays(self):
        self.assertEqual(self.run_once(self.branch()), (CENTER, 900))

    def test_the_subject_really_moving_is_followed(self):
        self.run_once(around(10, 12))
        self.assertEqual(self.run_once(around(900, 905)), (CENTER, 900))
        self.assertEqual(self.run_once(around(910, 905)), (CENTER, 910))

    def test_stock_on_another_plane_returns_to_the_supported_centre(self):
        cells = around(10, 12)
        cells[(12, 4)] = 700
        self.assertEqual(self.run_once(cells, chosen=(12, 4)), (CENTER, 10))

    def test_a_merged_value_near_the_centre_is_left_alone(self):
        self.assertEqual(self.run_once(around(10, 60), merged=40), (CENTER, 40))

    def test_one_stray_neighbour_is_not_enough(self):
        self.run_once(around(10, 12))
        cells = {xy: (0, 3) for xy in around(0, 0)}
        cells[CENTER], cells[(11, 5)], cells[(13, 5)] = 900, 12, -800
        self.assertEqual(self.run_once(cells), (CENTER, 900))

    def test_the_second_table_can_veto(self):
        self.run_once(around(10, 12))
        self.assertEqual(self.run_once(self.branch(), second=[(CENTER, 905)]), (CENTER, 900))
        self.assertEqual(self.run_once(self.branch(), second=[(CENTER, 11)])[1], 10)

    def test_wide_b_uses_last_of_thirty_but_rejects_invalid_count(self):
        self.run_once(around(10, 12))
        extra = [((i % 5, i // 5), 99) for i in range(29)]
        self.assertEqual(self.run_once(self.branch(), second=extra + [(CENTER, 905)]), (CENTER, 900))
        self.assertEqual(self.run_once(self.branch(), second=extra + [(CENTER, 905)] * 2)[1], 10)

    def test_a_reference_ends_with_time_lens_or_subject(self):
        changes = dict(gap=dict(ms=200), lens=lambda: self.s.lens(120),
                       subject=lambda: self.s.subject(aim=(AIM[0] + 170, AIM[1]), size=(700, 700)),
                       eye=lambda: self.s.subject(choice=2), afs=lambda: self.s.put(MODE, 'B', 1))
        for name, change in changes.items():
            with self.subTest(name):
                self.setUp()
                self.run_once(around(10, 12))
                kw = change if isinstance(change, dict) else (change(), {})[1]
                self.assertEqual(self.run_once(self.branch(), **kw), (CENTER, 900))

    def test_cells_outside_the_box_do_not_count(self):
        self.s.subject(size=(300, 300))
        self.run_once(around(10, 12))
        self.assertEqual(self.run_once(self.branch()), (CENTER, 900))

    def test_defocus_extremes(self):
        low, high = -0x7FFFFFFF, 0x7FFFFFFE
        self.run_once(around(low, low))
        self.assertEqual(self.run_once(around(high, low))[1], low)

    def test_everything_else_is_left_to_stock(self):
        s = self.s
        cases = dict(
            movie=lambda: s.put(VIEW, 'B', 2), released=lambda: s.w32(HALF, 0), aff=lambda: s.put(MODE, 'B', 4),
            wide=lambda: s.w32(RECIPE + 0x10, 3), no_subject=lambda: s.w32(RECIPE + 0x80, 0),
            tracking=lambda: s.w32(RECIPE + 0x80, 2), other_selector=lambda: s.put(USED + 0x3C, 'B', 6),
            band=lambda: s.w32(PARAMS + 0x28, 0), no_table=lambda: s.w32(BLOCK + 8, 0),
            grid=lambda: s.w32(RECIPE + 0x1A8, 2), pitch=lambda: s.put(0xC21B7994, '<2H', 0, 0),
            box=lambda: s.put(RECIPE + 0x98, '<2H', 0, 0))
        cells = around(10, 12)
        cells[(12, 4)] = 700
        for name, change in cases.items():
            with self.subTest(name):
                self.setUp()
                s = self.s
                change()
                self.assertEqual(self.run_once(cells, chosen=(12, 4)), ((12, 4), 700))


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class HookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.plan, cls.report = build(cls.stock, ['subject-shield'], card=True, menu_tab=True, tail_base=TAIL,
                                     resident=dict(cjk_font_table=0x10001000))
        image = bytearray(cls.plan.image.data)
        for e in cls.plan.edits:
            image[e.offset:e.offset + len(e.replacement)] = e.replacement
        cls.image = bytes(image)

    def machine(self, image):
        from z30_extensions.platform.z30_120 import BASE
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE & ~0xFFFFF, (len(image) + 0x1FFFFF) & ~0xFFFFF)
        u.mem_write(BASE, image)
        u.mem_map(0xC1800000, 0x1000000)
        u.mem_write(0xC1800000, self.plan.image.read(0xC1800000, 0xF8258))   # stock initial data
        u.mem_map(0x28000000, 0x10000)
        u.mem_map(TAIL, (len(self.plan.tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(TAIL, bytes(self.plan.tail))
        s = Scene(u)
        s.w32(G - 0x80 + 0x68, USED + 0x1000); s.w32(G - 0x80 + 0x5C, USED + 0x2000)   # what it reports to
        return u, s

    def select(self, u, on=None):
        """The stock function's own entry, as 0x1012D632 calls it."""
        def fake_get(*_):
            u.reg_write(UC_ARM_REG_R0, 0 if on is None else STATE)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
        if on is not None:
            u.mem_write(STATE, struct.pack('<I', on))
        get = int(self.report['features']['subject_shield_control']['functions']['shield_get'], 16) & ~1
        hooks = [u.hook_add(UC_HOOK_CODE, fake_get, begin=get, end=get)]
        u.mem_write(BLOCK + 0x100, struct.pack('<3I', NONE, NONE, 0))     # no lens tracking data
        for r, v in ((UC_ARM_REG_R0, BLOCK), (UC_ARM_REG_R1, BLOCK + 0x100), (UC_ARM_REG_R2, MEAS),
                     (UC_ARM_REG_R4, 0x44444444), (UC_ARM_REG_SP, STACK), (UC_ARM_REG_LR, RET | 1)):
            u.reg_write(r, v)
        u.emu_start(hook.SITE | 1, RET, count=3000000)
        for h in hooks:
            u.hook_del(h)
        self.assertEqual(u.reg_read(UC_ARM_REG_PC) & ~1, RET)
        self.assertEqual((u.reg_read(UC_ARM_REG_SP), u.reg_read(UC_ARM_REG_R4)), (STACK, 0x44444444))
        return u.reg_read(UC_ARM_REG_R0)

    def raw(self, s, cells, ms=33):
        """Raw records only: the stock code fills the candidate tables and the measurement itself."""
        u = s.u
        u.mem_write(MEAS + 0x50, bytes(0x58))
        u.mem_write(TABLE, bytes(0xC000))
        s.tick += ms
        s.w32(CLOCK, s.tick)
        s.put(MEAS + 0x92, '<4h', 11, 4, 13, 6)                       # the search window, in cells
        s.put(MEAS + 0x7E, '<2h', *CENTER)
        s.w32(MEAS + 0x178, 100000); s.w32(MEAS + 0x17C, -100000)      # the lens's defocus range
        s.put(TABLE + 4, '<H', len(cells))
        for i, (xy, v) in enumerate(cells.items()):
            d, kind = v if isinstance(v, tuple) else (v, 0)
            at = TABLE + 0xC + i * 0x260
            s.put(at + 0x1EC, '<2H', *xy)
            s.w32(at + 4, d); s.w32(at + 8, kind)

    def test_registration(self):
        self.assertIn('subject-shield', PRESETS)
        self.assertNotIn('subject-shield', FULL_FEATURES)
        self.assertEqual(resolve_presets(['full', 'subject-shield'])[1], resolve_presets('full')[1])
        f = self.report['features']
        self.assertEqual(f['subject_shield_control']['default'], 'OFF')
        path = f['menu_framework']['menu_paths']['shield']
        self.assertEqual(path[-1]['opens'], ui.PAGE_INDEX)
        edits = [e for e in self.plan.edits if 'Subject shield' in e.name]
        self.assertEqual([len(e.replacement) for e in edits], [12])

    def test_only_caller_and_no_branch_into_the_window(self):
        read = self.plan.image.read
        hw1, hw2 = struct.unpack('<2H', read(hook.CALL_SITE, 4))
        self.assertEqual((hw1 & 0xF800, hw2 & 0xD000), (0xF000, 0xD000))
        self.assertEqual(read(hook.SITE, 12), hook.STOCK)

    def sequence(self, image, on, subject, k):
        """One clear cycle, then three with k cells covered, through the stock selector."""
        u, s = self.machine(image)
        seen = []
        for cells in (covered(0), covered(k), covered(k), covered(k)):
            s.subject(**subject)
            self.raw(s, cells)
            code = self.select(u, on)
            seen.append((code, s.result(), s.r32(USED + 0x3C), bytes(u.mem_read(0xC21A2000, 0x16000))))
        return seen

    def test_the_real_selector(self):
        subjects = dict(eye=dict(choice=2, eye=(200, 200)), wide_eye=dict(choice=3, eye=(400, 400)),
                        face={}, small_face=dict(size=(650, 900)))
        gained = {}
        for name, subject in subjects.items():
            for k in range(6):
                with self.subTest(name, covered=k):
                    stock = self.sequence(self.stock, None, subject, k)
                    self.assertEqual({(x[0], x[2]) for x in stock}, {(0, 4)})       # the subject selector ran
                    self.assertEqual(self.sequence(self.image, None, subject, k), stock)     # menu not there
                    self.assertEqual(self.sequence(self.image, 0, subject, k), stock)        # OFF
                    shielded = self.sequence(self.image, 1, subject, k)
                    for a, b in zip(stock, shielded):
                        if a[1][1] == 10:                        # never away from a subject stock kept
                            self.assertEqual(b[1], a[1])
                    if stock[-1][1][1] == 900 and all(x[1][1] == 10 for x in shielded):
                        gained.setdefault(name, []).append(k)
        self.assertEqual(gained, dict(eye=[1, 2, 3, 4], wide_eye=[1, 2, 3, 4], small_face=[3, 4]))

    def test_an_empty_table_returns_the_stock_error(self):
        for image, on in ((self.stock, None), (self.image, 1)):
            u, s = self.machine(image)
            self.raw(s, {})
            self.assertEqual(self.select(u, on), 0xFFFFFFFF)


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class MenuTests(unittest.TestCase):
    """The row, the picker and WL.CFG, with the menu code of a build running."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        cls.addClassCleanup(sys.path.pop, 0)
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.plan, cls.report = build(cls.stock, ['shutter-sound', 'photo-zebra', 'af-frame-colour', 'subject-shield'],
                                     card=True, menu_tab=True, tail_base=TAIL, resident=dict(cjk_font_table=0x10001000))
        features = cls.report['features']
        cls.menu, cls.control, cls.picker = (features[k] for k in (
            'menu_framework', 'subject_shield_control', 'choice_picker'))
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.menu['functions'].items()}
        image = bytearray(cls.plan.image.data)
        for e in cls.plan.edits:
            image[e.offset:e.offset + len(e.replacement)] = e.replacement
        cls.image = bytes(image)

    def boot(self, files):
        from verify_sound_settings import Fixture
        fx = Fixture(self.stock, self.image, self.report, files, initialize=False, properties={})
        u = fx.u
        u.mem_map(TAIL, (len(self.plan.tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(TAIL, bytes(self.plan.tail))
        fx.slots, fx.errors = {}, 0

        def text():
            pointer, = struct.unpack('<I', u.mem_read(u.reg_read(UC_ARM_REG_R0), 4))
            fx.slots[u.reg_read(UC_ARM_REG_R1)] = bytes(u.mem_read(pointer, 32)).split(b'\0')[0].decode('ascii', 'replace')
            fx.ret(0)

        def error():
            fx.errors += 1
            fx.ret(0)
        for at, action in ((self.fn['text'], text), (self.fn['show_error'], error),
                           (0x1045F732, lambda: fx.ret(0)), (0x1045D54C, lambda: fx.ret(0))):
            u.hook_add(UC_HOOK_CODE, lambda *_, action=action: action(), begin=at, end=at)
        fx.state = fx.call(self.fn['ensure'])
        return fx

    def choose(self, fx, row):
        path = self.menu['menu_paths']['shield'][-1]
        page = fx.state + self.menu['page_offsets'][str(path['page'])]
        fx.u.mem_write(page + 22, struct.pack('<2H', path['row'], 0))
        fx.call(self.fn['action'], (page,))
        picker = fx.state + self.picker['page_offset']
        self.assertEqual(fx.u.mem_read(picker + 4, 4), struct.pack('<I', page))       # back leads to the row
        fx.u.mem_write(picker + 22, struct.pack('<H', row))
        fx.call(int(self.picker['functions']['picker_action'], 16) & ~1, (picker,))

    def row(self, fx):
        fx.call(self.fn['shield_labels'])
        slots = self.control['text_slots']
        return fx.slots[slots['root']], fx.slots[slots['current']], fx.word(self.control['state_offset'])

    def test_off_by_default_and_remembered(self):
        files = {}
        fx = self.boot(files)
        self.assertEqual(self.row(fx), ('Subject shield', 'OFF', 0))
        self.choose(fx, 1)
        self.assertEqual((self.row(fx), fx.errors), (('Subject shield', 'ON', 1), 0))
        fx = self.boot(files)
        self.assertEqual(self.row(fx), ('Subject shield', 'ON', 1))
        self.choose(fx, 0)
        self.assertEqual(self.row(self.boot(files)), ('Subject shield', 'OFF', 0))


if __name__ == '__main__':
    unittest.main()
