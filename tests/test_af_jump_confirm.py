# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF jump confirm (docs/af-jump-confirm.md) in the real stock AF-C decision."""
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
                                   UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_R9,
                                   UC_ARM_REG_R10, UC_ARM_REG_R11, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC)
except ImportError:                                   # pragma: no cover
    Uc = None

from z30_extensions.build import FULL_FEATURES, PRESETS, resolve_presets
from z30_extensions.features.photo import af_jump_confirm as hook, af_jump_confirm_ui as ui

SAVED = 'R4 R5 R6 R7 R8 R9 R10 R11'
CTX, PAGE, OUT = 0xC2100000, 0xC2140000, 0xC2150000
TAIL, STACK, RET = 0x20000000, 0x28008000, 0x2800F000
DECISION, CLOCK, HALF, VIEW, MODE = 0xC18858B4, 0xC18EB098, 0xC237F680, 0xC18292AC, 0xC237C7F9
NONE, TIMER, FACTOR = 0x7FFFFFFF, 0x101DEBE8, 0x101DF260


DECIDE = 0x101B0E32             # the stock AF-C decision (ctx, input, out)
OFF, ON, COMPARE = range(3)
TARGET = 4                      # word of the decision's output: the lens position it asks for
FIELDS = 'mode fd unused tick steady waiting place pending verdict position band held confirmed returned passed agree other released left'.split()


class Decision:
    """The real stock decision on made-up samples, with the jump confirm in the image."""
    LENS_FACTOR = 65536             # one step per 1000 of defocus: a band of 130 steps
    box = 0xD0800000

    def __init__(self, stock):
        from z30_extensions.assembly import assemble, constant as c
        from z30_extensions.plan import Plan
        plan = self.plan = Plan(stock, tail_base=TAIL, card=True, resident=dict(cjk_font_table=0x10001000))
        self.answer = plan.alloc(bytes(4))
        plan.jumpcf_get = plan.alloc(bytes(16))
        plan.put(plan.jumpcf_get, assemble(f"{c('r0', self.answer)} ldr r0, [r0]; bx lr;", plan.jumpcf_get, 16))
        hook.add(plan)
        image = bytearray(stock)
        for e in plan.edits:
            assert image[e.offset:e.offset + len(e.expected)] == e.expected
            image[e.offset:e.offset + len(e.replacement)] = e.replacement
        self.stock, self.image, self.tail, self.mode = stock, bytes(image), bytes(plan.tail), OFF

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
        assert u.reg_read(UC_ARM_REG_PC) & ~1 == RET
        assert [u.reg_read(r) for r in saved] == [0x44440000 + i for i in range(len(saved))]
        assert u.reg_read(UC_ARM_REG_SP) == STACK
        return u.reg_read(UC_ARM_REG_R0)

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
            u.mem_map(self.box, 0x1000)
            if self.mode is not None:                      # None: no menu state yet
                u.mem_write(self.answer, struct.pack('<I', self.box))
                u.mem_write(self.box, struct.pack('<I', self.mode))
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
        seen, other, self.verdicts = [], CTX + 0x129C, []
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
            code = self.run_at(u, DECIDE, CTX, other, OUT)
            self.verdicts.append(struct.unpack('<I', u.mem_read(self.box + 32, 4))[0] if logged else None)
            seen.append((code, bytes(u.mem_read(OUT, 76)), bytes(u.mem_read(0xC1800000, 0x1800000 - 0x100))))
        return u, seen

    def go(self, mode, xs, step=33, **kw):
        """(machine, codes and outputs and memory, the targets), positions in lens steps."""
        self.mode = mode
        path = [(1000 + step * i, x) for i, x in enumerate(xs)]
        u, seen = self.decisions(mode != 'stock', path, **kw)
        return u, seen, [struct.unpack('<19I', out)[TARGET] for _, out, _ in seen]

    def box_of(self, u):
        return dict(zip(FIELDS, struct.unpack('<6I2iI2i5Ii2I', u.mem_read(self.box, ui.STATE_BYTES))))


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class HookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        cls.stock = bytes(extract_eg(SOURCE.read_bytes()))
        cls.d = Decision(cls.stock)

    BASE = [5000 + 2 * i for i in range(20)]

    def spike(self, at=10, by=400):
        return [x + by * (i == at) for i, x in enumerate(self.BASE)]

    def test_off_is_stock(self):
        for xs in (self.spike(), [None if i in (4, 5) else x for i, x in enumerate(self.BASE)]):
            stock = self.d.go('stock', xs)[1]
            for mode in (OFF, None, 7):
                self.assertTrue(self.d.go(mode, xs)[1] == stock, mode)

    def test_no_jump_is_stock(self):
        for xs in (self.BASE, [5000 + 40 * i for i in range(20)], [None if i in (4, 5) else x for i, x in enumerate(self.BASE)]):
            self.assertTrue(self.d.go(ON, xs)[1] == self.d.go('stock', xs)[1])

    def test_one_wrong_measurement_does_not_move_the_lens(self):
        stock = self.d.go('stock', self.spike())[2]
        u, seen, targets = self.d.go(ON, self.spike())
        self.assertGreater(max(stock), 5300)                      # stock goes there
        self.assertLess(max(targets), 5050)
        self.assertEqual({code for code, *_ in seen}, {0})
        box = self.d.box_of(u)
        self.assertEqual((box['held'], box['returned'], box['confirmed'], box['band']), (1, 1, 0, 130))

    def test_a_real_jump_costs_one_cycle(self):
        xs = [5000] * 10 + [5400] * 10
        stock, (u, _, targets) = self.d.go('stock', xs)[2], self.d.go(ON, xs)
        first = lambda v: next(i for i, x in enumerate(v) if x > 5300)
        self.assertEqual(first(targets) - first(stock), 1)
        self.assertEqual(targets[-1], stock[-1])
        self.assertEqual(self.d.box_of(u)['confirmed'], 1)

    def test_stock_waits_at_the_wrong_place_and_this_does_not(self):
        """The lock-on: after the jump stock refuses the way back. Seen on the camera, up to 462 ms."""
        waits = lambda seen: [i for i, (_, out, _) in enumerate(seen) if struct.unpack('<19I', out)[0] == 7]
        xs = [5000 + 200 * (i == 10) for i in range(20)]
        _, seen, targets = self.d.go('stock', xs, lock_on=True)
        self.assertEqual((waits(seen), targets[10:]), (list(range(11, 20)), [5200] * 10))
        u, seen, targets = self.d.go(ON, xs, lock_on=True)
        self.assertEqual((waits(seen), targets), ([10], [5000] * 20))       # the one held cycle
        self.assertEqual(self.d.box_of(u)['returned'], 1)
        u, seen, targets = self.d.go(ON, [5000] * 10 + [5200] * 10, lock_on=True)
        self.assertEqual((waits(seen), targets[11:], self.d.box_of(u)['confirmed']), ([10], [5200] * 9, 1))

    def test_three_agreeing_measurements_end_the_wait(self):
        waits = lambda seen: [i for i, (_, out, _) in enumerate(seen) if struct.unpack('<19I', out)[0] == 7]
        xs = [5000] * 10 + [5100] + [4850] * 15
        _, stock, _ = self.d.go('stock', xs, lock_on=True)
        self.assertGreater(len(waits(stock)), 5)
        u, seen, targets = self.d.go(ON, xs, lock_on=True)
        self.assertEqual((waits(seen), targets[13:]), ([11, 12], [4850] * 13))
        box = self.d.box_of(u)
        self.assertEqual((box['held'], box['released'], box['left']), (0, 1, 0))

    def test_measurements_that_disagree_do_not_end_the_wait(self):
        xs = [5000] * 10 + [5100] + [4850, 4600] * 7
        u, seen, targets = self.d.go(ON, xs, lock_on=True)
        self.assertEqual(self.d.box_of(u)['released'], 0)

    def test_compare_ends_every_other_wait(self):
        xs = [5000] * 10 + [5100] + [4850] * 30 + [4950] + [4700] * 30
        u, seen, _ = self.d.go(COMPARE, xs, lock_on=True)
        box = self.d.box_of(u)
        self.assertEqual((box['released'], box['left']), (1, 1))
        verdicts = self.d.verdicts
        self.assertEqual((verdicts.count(8), verdicts.count(9)), (1, 1))

    def test_never_two_cycles_in_a_row(self):
        xs = [5000] * 4 + [5000 + 400 * (i % 5) for i in range(1, 20)]
        for mode in (ON, COMPARE):
            self.d.go(mode, xs)
            verdicts = self.d.verdicts
            self.assertIn(2, verdicts)
            self.assertFalse(any(a == b == 2 for a, b in zip(verdicts, verdicts[1:])))

    def test_the_first_search_is_not_delayed(self):
        xs = [8000, 6500, 5600, 5200, 5040, 5010, 5000, 5000]
        self.assertTrue(self.d.go(ON, xs)[1] == self.d.go('stock', xs)[1])

    def test_compare_acts_on_every_other_jump(self):
        xs = [5000 + 400 * (i in (5, 12, 19, 26)) for i in range(32)]
        u, _, targets = self.d.go(COMPARE, xs)
        box = self.d.box_of(u)
        self.assertEqual((box['held'], box['returned'], box['passed']), (2, 2, 2))
        self.assertEqual([targets[i] > 5300 for i in (5, 12, 19, 26)], [False, True, False, True])

    def test_only_in_af_c_with_a_half_press_in_photo_view(self):
        for kw in (dict(mode_byte=1), dict(half=0), dict(view=1)):
            a = {('mode' if k == 'mode_byte' else k): v for k, v in kw.items()}
            run = lambda m: self.run_with(m, a)
            self.assertTrue(run(ON) == run('stock'), kw)

    def run_with(self, m, a):
        self.d.mode = m
        return self.d.decisions(m != 'stock', [(1000 + 33 * i, x) for i, x in enumerate(self.spike())], **a)[1]

    def test_a_gap_ends_the_reference(self):
        self.assertTrue(self.d.go(ON, self.spike(), step=300)[1] == self.d.go('stock', self.spike(), step=300)[1])

    def test_registration_and_window(self):
        self.assertIn('af-jump-confirm', PRESETS)
        self.assertIn('af-jump-confirm', FULL_FEATURES)
        self.assertIn('af-jump-confirm', resolve_presets(['full'])[1])
        edits = [e for e in self.d.plan.edits if e.offset == hook.SITE - 0x10020000]
        self.assertEqual([len(e.replacement) for e in edits], [14])


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class MenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        cls.addClassCleanup(sys.path.pop, 0)
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.plan, cls.report = build(cls.stock, ['shutter-sound', 'photo-zebra', 'af-frame-colour', 'af-jump-confirm'],
                                     card=True, menu_tab=True, tail_base=TAIL, resident=dict(cjk_font_table=0x10001000))
        features = cls.report['features']
        cls.menu, cls.control, cls.picker = (features[k] for k in ('menu_framework', 'af_jump_confirm_control', 'choice_picker'))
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
        path = self.menu['menu_paths']['jumpcf'][-1]
        page = fx.state + self.menu['page_offsets'][str(path['page'])]
        fx.u.mem_write(page + 22, struct.pack('<2H', path['row'], 0))
        fx.call(self.fn['action'], (page,))
        picker = fx.state + self.picker['page_offset']
        fx.u.mem_write(picker + 22, struct.pack('<H', row))
        fx.call(int(self.picker['functions']['picker_action'], 16) & ~1, (picker,))

    def row(self, fx):
        fx.call(self.fn['jumpcf_labels'])
        slots = self.control['text_slots']
        return fx.slots[slots['root']], fx.slots[slots['current']], fx.word(self.control['state_offset'])

    def test_off_by_default_and_remembered(self):
        files = {}
        fx = self.boot(files)
        self.assertEqual(self.row(fx), ('AF jump confirm', 'OFF', 0))
        for i, label in ((2, 'Compare'), (1, 'ON'), (0, 'OFF')):
            self.choose(fx, i)
            self.assertEqual((self.row(fx), fx.errors), (('AF jump confirm', label, i), 0))
            fx = self.boot(files)
            self.assertEqual(self.row(fx), ('AF jump confirm', label, i))


if __name__ == '__main__':
    unittest.main()
