# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: track recovery (docs/track-recover.md).

The real stock tracker (0x1019A114, 0x1019A3E2 through its call site, 0x1019AAFE) follows a drawn
subject. Only the coprocessor is replaced: a mean absolute difference against the subject's first
look, so its scores are not those of the camera.
"""
import random
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    import numpy as np
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R4,
                                   UC_ARM_REG_R5, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC,
                                   UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC)
except ImportError:                                   # pragma: no cover
    Uc = None

from z30_extensions.build import FULL_FEATURES, PRESETS, resolve_presets
from z30_extensions.features.photo import track_recover as hook, track_recover_ui as ui

EG, TAIL, RET, STACK = 0x10020000, 0x20000000, 0x2800F000, 0x2800C000
STATE, CONFIG, CALLBACK = 0x28003000, 0x28001000, 0x28002000
WORK, STATUS, INIT, WEAK, JOB = 0xC23A9FE8, 0xC18DCC88, 0xC18DCCD8, 0xC18DCD78, 0xC18DCC98
CENTRE, OUTPUT, VIEW, CLOCK = 0xC18DCCC8, 0xC18DCCF8, 0xC18292AC, 0xC18EB098
W, H, PLANES = 170, 110, (0x30800000, 0x30900000, 0x30A00000)
HOLDS = STATE + 60


class Tracker:
    def __init__(self, image, tail, get, on, at=(85, 55)):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(EG & ~0xFFFFF, (len(image) + 0x1FFFFF) & ~0xFFFFF)
        u.mem_write(EG, image)
        u.mem_map(0xC1800000, 0x1800000)
        u.mem_write(0xC1800000, image[0x11F81C94 - EG:0x11F81C94 - EG + 0xF8258])
        u.mem_map(0x28000000, 0x10000)
        u.mem_map(0x30000000, 0x1000000)
        u.mem_map(TAIL, (len(tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(TAIL, tail)
        u.reg_write(UC_ARM_REG_C1_C0_2, u.reg_read(UC_ARM_REG_C1_C0_2) | (0xF << 20))
        u.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        self.w(STATE, '<I', on or 0)
        if get:
            def fake_get(*_):
                u.reg_write(UC_ARM_REG_R0, 0 if on is None else STATE)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            u.hook_add(UC_HOOK_CODE, fake_get, begin=get, end=get)
        rnd = random.Random(3)
        self.back = np.array([[70 + rnd.randrange(12) for _ in range(W)] for _ in range(H)], np.uint8)
        self.look = np.array([[150 + (x * 37 + y * 61) % 90 for x in range(12)] for y in range(12)], np.uint8)
        self.ms = 1000
        self.w(CALLBACK, '<H', 0x4770)
        u.hook_add(UC_HOOK_CODE, self.match, begin=CALLBACK, end=CALLBACK)
        self.w(CONFIG, '<7I6HI', 0x30000000, 0x300000, 0x30400000, 0x400000, *PLANES, W, H, W, H, 0, 0, CALLBACK | 1)
        self.w(WORK, '<3I6H', *PLANES, W, H, W, H, 0, 0)
        self.w(WORK + 0x3C, '<2H4h', 10, 1, *(v - 5 for v in at * 2))
        self.w(WORK + 0x2A4, '<I', 0x1234)
        self.call(0x1019A088, CONFIG, WORK + 0x3C)

    def r(self, at, form='<I'):
        v = struct.unpack(form, self.u.mem_read(at, struct.calcsize(form)))
        return v[0] if len(v) == 1 else v

    def w(self, at, form, *v):
        self.u.mem_write(at, struct.pack(form, *v))

    def call(self, at, *args):
        u = self.u
        for r, v in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2), args):
            u.reg_write(r, v)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(at | 1, RET, count=20000000)
        assert u.reg_read(UC_ARM_REG_PC) & ~1 == RET
        return u.reg_read(UC_ARM_REG_R0)

    def match(self, u, *_):
        """The coprocessor: the score map and the five best places of each channel."""
        d, best = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        w, h = self.r(d + 1, '<2B')
        stride, first, scores, plane = self.r(d + 0x1C, '<H'), self.r(d + 0x30) - PLANES[0], self.r(d + 0x5C), self.r(d + 0x60)
        y0, x0 = divmod(first, W)
        f = np.pad(self.planes.astype(float), ((0, 0), (0, 130), (0, 130)))[:, y0:y0 + h + 12, x0:x0 + w + 12]
        seen = np.lib.stride_tricks.sliding_window_view(f, (12, 12), axis=(1, 2))[:, :h, :w]
        want = np.stack([self.look.astype(float), np.full((12, 12), 100.), np.full((12, 12), 190.)])
        s = np.abs(seen - want[:, None, None]).mean(axis=(0, 3, 4)) * 1024 / 60
        out = np.full((h, stride), 60000, np.uint16)
        out[:, :min(w, stride)] = s[:, :stride]
        data = out.tobytes()[:plane]
        u.mem_write(scores, data)
        u.mem_write(scores + plane, data)
        left, top = out[:h - 12, :w - 12].astype(int), []
        for _ in range(5):
            y, x = divmod(int(left.argmin()), left.shape[1])
            top.append((int(left[y, x]), x, y))
            left[max(0, y - 3):y + 4, max(0, x - 3):x + 4] = 60000
        v, x, y = zip(*top)
        u.mem_write(best, struct.pack('<120H', *v * 2, *[3000] * 30, *y * 8, *x * 8))

    def frame(self, at, cover=None, look=None, ms=33):
        self.ms += ms
        self.w(CLOCK, '<I', self.ms)
        p = self.planes = np.stack([self.back, np.full((H, W), 128, np.uint8), np.full((H, W), 128, np.uint8)])
        for box, colours in ((at and (*at, 12, 12), (self.look if look is None else look, 100, 190)), (cover, (35, 150, 110))):
            if box:
                x, y, w, h = box
                for plane, colour in zip(p, colours):
                    plane[max(0, y - h // 2):y + h // 2, max(0, x - w // 2):x + w // 2] = colour
        for address, plane in zip(PLANES, p):
            self.u.mem_write(address, plane.tobytes())
        self.call(0x1019A114, WORK, WORK + 0x3C)
        u = self.u                                    # the step 0x100AC7E8 from the hook to behind the call
        for r, v in ((UC_ARM_REG_R0, WORK + 0x30), (UC_ARM_REG_R1, WORK + 0x28), (UC_ARM_REG_R4, 0x44444444),
                     (UC_ARM_REG_R5, WORK), (UC_ARM_REG_SP, STACK)):
            u.reg_write(r, v)
        u.emu_start(hook.SITE | 1, hook.RESUME, count=20000000)
        assert [u.reg_read(r) for r in (UC_ARM_REG_PC, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_SP)] == [
            hook.RESUME, 0x44444444, WORK, STACK]
        self.w(WORK + 0x18, '<I', self.call(0x1019AAFE, WORK, WORK + 0x3C, WORK + 0x1C))
        job = self.r(JOB)
        self.w(job + 0x3C, '<I', self.r(job + 0x38))
        self.w(job + 0x50, '<I', 0)
        x, y = self.r(WORK + 0x44, '<2h')
        return x + 6, y + 6


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn, numpy and Z_30_0120.bin')
class TrackerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.plan, cls.report = build(cls.stock, ['shutter-sound', 'track-recover'], card=True, menu_tab=True,
                                     tail_base=TAIL, resident=dict(cjk_font_table=0x10001000))
        image = bytearray(cls.plan.image.data)
        for e in cls.plan.edits:
            image[e.offset:e.offset + len(e.replacement)] = e.replacement
        cls.image = bytes(image)
        control = cls.report['features']['track_recover_control']
        cls.get = int(control['functions']['trkrec_get'], 16) & ~1

    def tracker(self, on, **kw):
        """on: 'stock' firmware, None = no menu state, 0 = OFF, 1 = ON."""
        if on == 'stock':
            return Tracker(bytes(self.stock), b'\0', None, None, **kw)
        return Tracker(self.image, bytes(self.plan.tail), self.get, on, **kw)

    def covered(self, on, path=lambda i: (85, 55), first=8, last=26, count=32, cover=(85, 55, 40, 40)):
        t = self.tracker(on, at=path(0))
        return t, [t.frame(path(i), cover if first <= i < last else None) for i in range(count)]

    def test_registration(self):
        self.assertIn('track-recover', PRESETS)
        self.assertNotIn('track-recover', FULL_FEATURES)
        self.assertEqual(resolve_presets(['full', 'subject-shield', 'track-recover'])[1], resolve_presets('full')[1])
        self.assertIn('net-priority', resolve_presets(['track-recover', 'net-priority'])[1])
        f = self.report['features']
        self.assertEqual(f['track_recover_control']['default'], 'OFF')
        self.assertEqual(f['menu_framework']['menu_paths']['trkrec'][-1]['opens'], ui.PAGE_INDEX)
        self.assertEqual([len(e.replacement) for e in self.plan.edits if 'Track recovery' in e.name], [12])

    def test_no_branch_into_the_window(self):
        from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
        self.assertEqual(self.plan.image.read(hook.SITE, 12), hook.STOCK)
        start, targets = 0x100AC7E8, []
        for i in Cs(CS_ARCH_ARM, CS_MODE_THUMB).disasm(self.plan.image.read(start, 0x8C), start):
            if i.mnemonic.startswith(('b', 'cb')) and '#' in i.op_str:
                targets.append(int(i.op_str.split('#')[-1], 16))
        self.assertTrue(targets)
        self.assertFalse([hex(t) for t in targets if hook.SITE <= t < hook.SITE + 12])

    def test_off_is_stock(self):
        """With the row OFF or no menu yet, the tracker's memory is byte for byte that of stock."""
        def run(on):
            t, places = self.covered(on, first=5, last=20, count=23)
            return places, [bytes(t.u.mem_read(a, n)) for a, n in ((WORK, 0x2B0), (0xC18DCC80, 0x140), (0xC29FC000, 0xB00))]
        stock = run('stock')
        for on in (None, 0):
            with self.subTest(on=on):
                self.assertEqual(run(on), stock)

    def test_the_box_stays_while_the_subject_is_covered(self):
        stock = self.covered('stock')[1]
        self.assertGreater(max(max(abs(x - 85), abs(y - 55)) for x, y in stock[8:26]), 20)       # what this feature is for
        for last in (12, 26):                                    # before and after stock says lost
            with self.subTest(last=last):
                t, places = self.covered(1, last=last)
                self.assertEqual(set(places), {(85, 55)})
                self.assertEqual((t.r(HOLDS), t.r(HOLDS + 4), t.r(STATUS, 'B')), (1, 1, 0))

    def test_the_place_is_the_same_everywhere(self):
        t, _ = self.covered(1, last=99, count=12)
        self.assertEqual(t.r(CENTRE, '<2i'), (85, 55))
        self.assertEqual(t.r(0xC29FC93C, '<4i'), (79, 49, 12, 12))
        self.assertEqual(t.r(t.r(OUTPUT) + 0x204, '<2i'), (85, 55))
        self.assertEqual(t.r(t.r(JOB) + 8, '<2H'), (85, 55))     # where the coprocessor looks next

    def test_a_moving_subject_is_found_again(self):
        path = lambda i: (50 + i, 55)
        t, places = self.covered(1, path, cover=(72, 55, 50, 50))
        self.assertEqual(places[:8], [path(i) for i in range(8)])
        self.assertEqual(places[-3:], [path(i) for i in range(29, 32)])

    def test_uncovered_tracking_is_stock(self):
        path = lambda i: (30 + 4 * i, 40 + i)
        runs = [self.covered(on, path, first=99, count=25) for on in ('stock', 1)]
        self.assertEqual(runs[0][1], runs[1][1])
        self.assertEqual(runs[1][0].r(HOLDS), 0)

    def test_a_weak_but_steady_subject_is_followed(self):
        """It speeds up and changes its look at once: weak matches, but no jump. Stock's answer stays."""
        for step in (2, 5, 9):
            def run(on):
                t = self.tracker(on, at=(20, 55))
                look = (t.look * .3 + 80 * .7).astype(np.uint8)
                out = [t.frame((20, 55)) for _ in range(5)]
                return t, out + [t.frame((20 + step * i, 55), look=look) for i in range(1, 9)], t.r(WEAK, '<H')
            with self.subTest(step=step):
                stock, mine = run('stock'), run(1)
                self.assertGreater(stock[2], 0)
                self.assertEqual(mine[1:], stock[1:])
                self.assertEqual(mine[0].r(HOLDS), 0)

    def test_no_hold_in_movie_after_a_gap_or_in_a_new_session(self):
        cover = (85, 55, 40, 40)
        cases = dict(movie=lambda t: t.w(VIEW, '<B', 1), session=lambda t: t.w(WORK + 0x2A4, '<I', 0x9999),
                     none=lambda t: t.w(WORK + 0x2A4, '<I', 0), gap=None)
        for name, change in cases.items():
            with self.subTest(name):
                t = self.tracker(1)
                for _ in range(6):
                    t.frame((85, 55))
                if change:
                    change(t)
                place = t.frame((85, 55), cover, ms=33 if change else 400)
                self.assertNotEqual(place, (85, 55))
                self.assertEqual(t.r(HOLDS), 0)


class With3dTrackingTests(TrackerTests):
    """Recommended mode preserves 3D recovery. OFF and Custom honour the explicit setting."""
    @classmethod
    def setUpClass(cls):
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        from z30_extensions.features.tracking3d.tracking import RECOVER_OFFSET
        global HOLDS
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.plan, cls.report = build(cls.stock, 'full', card=True, menu_tab=True, tail_base=TAIL,
                                     resident=dict(cjk_font_table=0x10001000))
        image = bytearray(cls.plan.image.data)
        for e in cls.plan.edits:
            image[e.offset:e.offset + len(e.replacement)] = e.replacement
        cls.image = bytes(image)
        cls.get = int(cls.report['features']['tracking3d_control']['functions']['trk3d_get'], 16) & ~1
        cls.addClassCleanup(globals().__setitem__, 'HOLDS', HOLDS)
        HOLDS += RECOVER_OFFSET

    def tracker(self, on, **kw):
        t = super().tracker(on, **kw)
        if on != 'stock':
            # Model the separately allocated AF enhancement page, as for trk3d_get.
            address = int(self.report['features']['af_enhance_control']['functions']['aftrk_get'], 16) & ~1
            def af_state(*_):
                t.u.reg_write(UC_ARM_REG_R0, STATE + 0x800)
                t.u.reg_write(UC_ARM_REG_PC, t.u.reg_read(UC_ARM_REG_LR))
            t.u.hook_add(UC_HOOK_CODE, af_state, begin=address, end=address)
        return t

    def test_explicit_off_beats_the_3d_fallback(self):
        from z30_extensions.features.photo import af_enhance_ui as enhance
        for mode, recover in ((enhance.OFF, 0), (enhance.CUSTOM, 0), (enhance.CUSTOM, 1)):
            t = self.tracker(1)
            t.w(STATE + 0x800, '<I', mode)
            t.w(STATE + 0x800 + enhance.RECOVER, '<I', recover)
            places = [t.frame((85, 55), (85, 55, 40, 40) if 8 <= i < 26 else None) for i in range(32)]
            self.assertEqual(set(places) == {(85, 55)}, bool(recover))
            self.assertEqual(t.r(HOLDS), 0)

    def test_registration(self):
        f = self.report['features']
        self.assertNotIn('track_recover_control', f)
        self.assertEqual((f['track_recover']['row'], f['track_recover']['with_3d_tracking']), (True, True))


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class MenuTests(unittest.TestCase):
    """The row, the picker and WL.CFG next to the subject shield's."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        cls.addClassCleanup(sys.path.pop, 0)
        sys.path.insert(0, str(ROOT / 'tests'))
        cls.addClassCleanup(sys.path.remove, str(ROOT / 'tests'))
        import test_subject_shield as other
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.helper = other.MenuTests
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.plan, cls.report = build(cls.stock, ['shutter-sound', 'photo-zebra', 'af-frame-colour', 'subject-shield', 'track-recover'],
                                     card=True, menu_tab=True, tail_base=TAIL, resident=dict(cjk_font_table=0x10001000))
        f = cls.report['features']
        cls.menu, cls.control, cls.picker = (f[k] for k in ('menu_framework', 'track_recover_control', 'choice_picker'))
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.menu['functions'].items()}
        image = bytearray(cls.plan.image.data)
        for e in cls.plan.edits:
            image[e.offset:e.offset + len(e.replacement)] = e.replacement
        cls.image = bytes(image)

    def boot(self, files):
        return self.helper.boot(self, files)

    def choose(self, fx, row):
        path = self.menu['menu_paths']['trkrec'][-1]
        page = fx.state + self.menu['page_offsets'][str(path['page'])]
        fx.u.mem_write(page + 22, struct.pack('<2H', path['row'], 0))
        fx.call(self.fn['action'], (page,))
        picker = fx.state + self.picker['page_offset']
        fx.u.mem_write(picker + 22, struct.pack('<H', row))
        fx.call(int(self.picker['functions']['picker_action'], 16) & ~1, (picker,))

    def row(self, fx):
        shield = self.report['features']['subject_shield_control']
        fx.call(self.fn['shield_labels'])
        fx.call(self.fn['trkrec_labels'])
        slots = self.control['text_slots']
        self.assertEqual([fx.slots[shield['text_slots'][k]] for k in ('root', 'current')], ['Subject shield', 'OFF'])
        return fx.slots[slots['root']], fx.slots[slots['current']], fx.word(self.control['state_offset'])

    def test_off_by_default_and_remembered(self):
        files = {}
        fx = self.boot(files)
        self.assertEqual(self.row(fx), ('Track recovery', 'OFF', 0))
        self.choose(fx, 1)
        self.assertEqual((self.row(fx), fx.errors), (('Track recovery', 'ON', 1), 0))
        fx = self.boot(files)
        self.assertEqual(self.row(fx), ('Track recovery', 'ON', 1))
        self.choose(fx, 0)
        self.assertEqual(self.row(self.boot(files)), ('Track recovery', 'OFF', 0))


if __name__ == '__main__':
    unittest.main()
