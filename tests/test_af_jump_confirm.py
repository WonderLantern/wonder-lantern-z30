# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the AF jump confirm (docs/af-jump-confirm.md) in the real stock AF-C decision."""
import shutil
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'tests')]
import test_af_shadow_log as t
import test_subject_shield as shield
from z30_extensions.build import FULL_FEATURES, PRESETS, resolve_presets
from z30_extensions.features.photo import af_jump_confirm as hook, af_jump_confirm_ui as ui

OFF, ON, COMPARE = range(3)
TARGET = 4                      # word of the decision's output: the lens position it asks for
FIELDS = 'mode fd unused tick steady waiting place pending verdict position band held confirmed returned passed agree other released left'.split()


def load_tests(loader, tests, pattern):
    """Decision is a tool of the tests here: the tests it inherits run in test_af_shadow_log."""
    return unittest.TestSuite(loader.loadTestsFromTestCase(v) for v in globals().values()
                              if isinstance(v, type) and v.__module__ == __name__ and issubclass(v, unittest.TestCase)
                              and v is not Decision)


class Decision(t.LogTests):
    """The scenes of the log tests, on an image with the jump confirm."""
    runTest = None
    LENS_FACTOR = 65536             # one step per 1000 of defocus: a band of 130 steps
    box = 0xD0800000

    def __init__(self, stock, log=None):
        if log is None:                 # the test loader, before load_tests drops it
            return super().__init__(stock)
        from z30_extensions.features.research import af_shadow_log
        from z30_extensions.plan import Plan
        from z30_extensions.assembly import assemble, constant as c
        super().__init__('machine')
        plan = self.plan = Plan(stock, tail_base=t.TAIL, card=True, resident=dict(cjk_font_table=0x10001000))
        self.answer = plan.alloc(bytes(4))
        plan.jumpcf_get = plan.alloc(bytes(16))
        plan.put(plan.jumpcf_get, assemble(f"{c('r0', self.answer)} ldr r0, [r0]; bx lr;", plan.jumpcf_get, 16))
        hook.add(plan)
        self.log = log
        if log:
            af_shadow_log.add(plan, af_shadow_log.compile_code(ROOT))
            self.info = plan.features['af_shadow_log']
        image = bytearray(stock)
        for e in plan.edits:
            assert image[e.offset:e.offset + len(e.expected)] == e.expected
            image[e.offset:e.offset + len(e.replacement)] = e.replacement
        self.stock, self.image, self.tail, self.mode = stock, bytes(image), bytes(plan.tail), OFF

    def attach(self, u, **kw):
        if self.log:
            super().attach(u, **kw)
        u.mem_map(self.box, 0x1000)
        if self.mode is not None:                      # None: no menu state yet
            u.mem_write(self.answer, struct.pack('<I', self.box))
            u.mem_write(self.box, struct.pack('<I', self.mode))

    def go(self, mode, xs, step=33, **kw):
        """(machine, codes and outputs and memory, the targets), positions in lens steps."""
        self.mode = mode
        path = [(1000 + step * i, x) for i, x in enumerate(xs)]
        u, seen = self.decisions(mode != 'stock', path, **kw)
        return u, seen, [struct.unpack('<19I', out)[TARGET] for _, out, _ in seen]

    def box_of(self, u):
        return dict(zip(FIELDS + ['edge'], struct.unpack('<6I2iI2i5Ii3I', u.mem_read(self.box, ui.STATE_BYTES))))


@unittest.skipUnless(t.Uc and t.SOURCE.exists() and shutil.which('arm-none-eabi-gcc'), 'needs unicorn, the compiler and Z_30_0120.bin')
class HookTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        cls.stock = bytes(extract_eg(t.SOURCE.read_bytes()))
        cls.d, cls.logged = Decision(cls.stock, False), Decision(cls.stock, True)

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
        u, seen, _ = self.logged.go(COMPARE, xs, lock_on=True)
        box = self.logged.box_of(u)
        self.assertEqual((box['released'], box['left']), (1, 1))
        verdicts = [r[169] for r in self.logged.records(u)[0]]
        self.assertEqual((verdicts.count(8), verdicts.count(9)), (1, 1))

    def test_a_cycle_without_a_verdict_logs_none(self):
        xs = [None if i in (12, 13) else x for i, x in enumerate(self.BASE)]
        u, _, _ = self.logged.go(ON, xs)
        self.assertEqual([r[169] for r in self.logged.records(u)[0]][11:15], [1, 0, 0, 1])

    def test_never_two_cycles_in_a_row(self):
        xs = [5000] * 4 + [5000 + 400 * (i % 5) for i in range(1, 20)]
        for mode in (ON, COMPARE):
            u, seen, _ = self.logged.go(mode, xs)
            verdicts = [r[169] for r in self.logged.records(u)[0]]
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

    def test_repress_or_missing_sample_cancels_pending_jump(self):
        from z30_extensions.features.sound import half_press as sw
        for reason in ('repress', 'missing', 'invalid'):
            u = self.d.go(ON, self.spike()[:11])[0]
            self.assertEqual(self.d.box_of(u)['waiting'], 1)
            payload = int(self.d.plan.features['af_jump_confirm']['payload'], 16)
            same = self.d.box + 128
            if reason == 'repress':
                for current in (0, 1 << 31):
                    u.mem_write(sw.RAW_SW0, struct.pack('<I', current))
                    u.mem_write(sw.KEY_LITERAL - 0x74, struct.pack('<I', current ^ (1 << 31)))
                    u.reg_write(t.UC_ARM_REG_SP, t.STACK)
                    u.emu_start(sw.SITE | 1, sw.SITE + len(sw.STOCK), count=100)
                    self.assertEqual(self.d.box_of(u)['edge'], 1)
            else:
                sample, = struct.unpack('<I', u.mem_read(hook.DECISION + 24, 4))
                at = sample + (4 if reason == 'missing' else 40)
                old = bytes(u.mem_read(at, 4))
                u.mem_write(at, struct.pack('<I', t.NONE if reason == 'missing' else 3))
                self.d.run_at(u, payload, same, self.d.box)
                u.mem_write(at, old)
            # Stock refuses the next position, only 33 ms after the jump.
            u.mem_write(t.CLOCK, struct.pack('<I', 1363))
            self.d.run_at(u, payload, same, self.d.box)
            self.assertEqual(u.mem_read(same, 4), bytes(4))
            box = self.d.box_of(u)
            self.assertEqual([box[k] for k in ('waiting', 'steady', 'agree', 'place', 'pending', 'edge')], [0]*6)
            self.assertEqual(box['held'], 1)

    def test_the_log_has_the_verdicts(self):
        import af_shadow_log as reader
        u, seen, targets = self.logged.go(ON, self.spike())
        rows = self.logged.records(u)[0]
        self.assertEqual(len(rows), 20)
        self.assertEqual([r[reader.SAMPLE + 5] for r in rows], [10 * x for x in self.spike()])
        self.assertEqual({(r[reader.SAMPLE], r[reader.SAMPLE + 1]) for r in rows}, {(0, 0)})
        self.assertEqual([r[168] for r in rows], [ON] * 20)
        self.assertEqual([r[169] for r in rows], [1] * 10 + [2, 4] + [1] * 8)
        self.assertEqual([r[170] for r in rows], self.spike())
        self.assertTrue(seen == self.d.go(ON, self.spike())[1])         # the log changes nothing

    def test_registration_and_window(self):
        self.assertIn('af-jump-confirm', PRESETS)
        self.assertIn('af-jump-confirm', FULL_FEATURES)
        self.assertIn('af-jump-confirm', resolve_presets(['full'])[1])
        for d in (self.d, self.logged):
            edits = [e for e in d.plan.edits if e.offset == hook.SITE - 0x10020000]
            self.assertEqual([len(e.replacement) for e in edits], [14])


@unittest.skipUnless(t.Uc and t.SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class MenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(t.SOURCE.read_bytes())
        cls.plan, cls.report = build(cls.stock, ['shutter-sound', 'photo-zebra', 'af-frame-colour', 'subject-shield', 'af-jump-confirm'],
                                     card=True, menu_tab=True, tail_base=t.TAIL, resident=dict(cjk_font_table=0x10001000))
        features = cls.report['features']
        cls.menu, cls.control, cls.picker = (features[k] for k in ('menu_framework', 'af_jump_confirm_control', 'choice_picker'))
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.menu['functions'].items()}
        image = bytearray(cls.plan.image.data)
        for e in cls.plan.edits:
            image[e.offset:e.offset + len(e.replacement)] = e.replacement
        cls.image = bytes(image)

    boot = shield.MenuTests.boot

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
