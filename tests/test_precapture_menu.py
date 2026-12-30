# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The Pre-capture settings page (features/research/precapture_ui.py) in a card build.

The built menu code runs under Unicorn with the SD card, the text calls and the controller's
pc_select / pc_status modelled; the controller itself is covered by test_precapture_queue.py.
"""
import struct
import sys
import unittest
from pathlib import Path

from z30_extensions.features.menu.slots import SHARED_POOLS
from z30_extensions.features.research import precapture_ui as ui

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
TAIL = 0x20000000
try:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3
except ImportError:  # pragma: no cover
    UC_HOOK_CODE = None

OK, BUSY, INVALID = 0, 1, 2
POOLED = {slot for pool in SHARED_POOLS.values() for slot in pool['slots']}


@unittest.skipUnless(UC_HOOK_CODE and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class PrecaptureMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        cls.addClassCleanup(sys.path.pop, 0)
        import precapture_queue_lab as lab
        from build_precapture_card import STATE_SIZE
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        try:
            queue = lab.compile_queue()
        except FileNotFoundError as error:
            raise unittest.SkipTest(str(error)) from error

        def install(plan):
            state = plan.alloc(bytes(STATE_SIZE))
            plan.features['jpeg_controller'] = dict(
                state=state, media=state + 16392, functions=lab.add_hooks(plan, queue, state))

        def make(**options):
            return build(cls.stock, ['shutter-sound', 'photo-zebra', 'bitrate-slowmo-uncap'], card=True,
                         tail_base=TAIL, resident=dict(cjk_font_table=0x10001000),   # only text code calls it
                         precapture_jpeg=install, **{'menu_tab': True, **options})
        cls.make = staticmethod(make)
        cls.plan, cls.report = make()
        cls.features = cls.report['features']
        cls.menu = cls.features['menu_framework']
        cls.control = cls.features['precapture_control']
        cls.picker = cls.features['choice_picker']
        cls.picker_action = int(cls.picker['functions']['picker_action'], 16) & ~1
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.menu['functions'].items()}
        image = bytearray(cls.plan.image.data)
        for edit in cls.plan.edits:
            image[edit.offset:edit.offset + len(edit.replacement)] = edit.replacement
        cls.image = bytes(image)

    def boot(self, files):
        from verify_sound_settings import Fixture
        fx = Fixture(self.stock, self.image, self.report, files, initialize=False, properties={})
        u, controller = fx.u, self.features['jpeg_controller']
        u.mem_map(TAIL, (len(self.plan.tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(TAIL, bytes(self.plan.tail))
        fx.selected, fx.slots, fx.result, fx.status, fx.errors = [], {}, OK, 0, 0

        def hook(address, action):
            address &= ~1
            u.hook_add(UC_HOOK_CODE, lambda *_: action(), begin=address, end=address)

        def select():
            q, mode, media, callback = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
            self.assertEqual((q, media, callback), (controller['state'], controller['media'],
                                                    self.features['jpeg_callback']))
            fx.selected.append(mode)
            fx.ret(fx.result)

        def text():
            pointer, slot = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            fx.slots[slot] = self.string(u, pointer)
            fx.ret(0)

        def error():
            fx.errors += 1
            fx.ret(0)
        hook(controller['functions']['pc_select'], select)
        hook(controller['functions']['pc_status'], lambda: fx.ret(fx.status))
        hook(self.fn['text'], text)
        hook(self.fn['show_error'], error)
        fx.shown, fx.focused = [], []
        hook(0x1045F732, lambda: (fx.shown.append(u.reg_read(UC_ARM_REG_R1)), fx.ret(0)))
        hook(0x1045D54C, lambda: (fx.focused.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1))), fx.ret(0)))
        fx.map(ui.UI_SERVICE_PHASE, 4)
        fx.state = fx.call(self.fn['ensure'])
        fx.category = fx.state + self.menu['page_offsets']['970']
        fx.picker = fx.state + self.picker['page_offset']
        return fx

    @staticmethod
    def string(u, pointer):
        pointer, = struct.unpack('<I', u.mem_read(pointer, 4))      # text resource: ASCII string first
        return bytes(u.mem_read(pointer, 32)).split(b'\0')[0].decode('ascii', 'replace')

    def activate(self, fx):
        """OK on the Pre-capture row of the Photo category, through the real page action."""
        row = self.menu['menu_paths']['precap'][-1]['row']
        fx.u.mem_write(fx.category + 22, struct.pack('<2H', row, 0))
        fx.call(self.fn['action'], (fx.category,))

    def highlight(self, fx):
        """(cursor, first visible row, focused control's row, marked row) of the open picker."""
        cursor, top = struct.unpack('<2H', fx.u.mem_read(fx.picker + 22, 4))
        page, control = fx.focused[-1]
        self.assertEqual(page, fx.picker)
        marks = [fx.slots[slot] for slot in self.picker['text_slots']['marks'][:len(ui.LABELS)]]
        self.assertEqual(marks.count('*'), 1)
        return cursor, top, self.picker['controls'].index(control), marks.index('*')

    def choose(self, fx, row):
        self.activate(fx)
        fx.u.mem_write(fx.picker + 22, struct.pack('<H', row))      # stock up / down
        fx.call(self.picker_action, (fx.picker,))

    def tick(self, fx, phase=1):
        fx.u.mem_write(ui.UI_SERVICE_PHASE, bytes([phase]))
        fx.call(self.fn['precap_tick'])

    def test_row_of_the_photo_category_beside_the_video_page(self):
        path = self.menu['menu_paths']['precap']
        self.assertEqual((path[0]['page'], path[-1]['page'], path[-1]['opens']), (955, 970, ui.PAGE_INDEX))
        self.assertIn('bitrate', self.menu['menu_paths'])

    def test_choice_reaches_the_controller_and_the_card(self):
        for row, mode in ((1, 3), (2, 2), (0, 0)):       # pc_select: 0 off, 2 five frames, 3 three frames
            with self.subTest(row=row):
                files = {}
                fx = self.boot(files)
                self.choose(fx, row)
                self.assertEqual((fx.selected, fx.errors), ([mode], 0))
                self.tick(fx)
                self.assertEqual(fx.selected, [mode])     # applied once
                fresh = self.boot(files)                  # power off and on
                self.assertEqual(fresh.word(self.control['state_offset']), row)
                self.assertEqual(fresh.selected, [])      # not from the load task
                self.tick(fresh, phase=4)                 # and not outside the shooting screen
                self.assertEqual(fresh.selected, [])
                self.tick(fresh)
                self.tick(fresh)
                self.assertEqual(fresh.selected, [mode])

    def test_busy_controller_gets_the_choice_later(self):
        fx = self.boot({})
        fx.result = BUSY
        self.choose(fx, 2)
        self.tick(fx)
        self.assertEqual(fx.selected, [2, 2])
        fx.result = OK
        self.tick(fx)
        self.tick(fx)
        self.assertEqual(fx.selected, [2, 2, 2])

    def test_a_fault_is_not_retried_on_every_draw(self):
        fx = self.boot({})
        fx.result = INVALID
        self.choose(fx, 2)
        self.tick(fx)
        self.assertEqual(fx.selected, [2])

    def test_failed_save_is_reported_and_still_applied(self):
        fx = self.boot({})
        fx.short_write = True
        self.choose(fx, 1)
        self.assertEqual((fx.selected, fx.errors), ([3], 1))
        self.assertNotIn(970, fx.shown)                            # the popup stays up

    def test_out_of_range_row_is_ignored(self):
        fx = self.boot({})
        self.choose(fx, 3)
        self.assertEqual(fx.selected, [])

    def test_category_row_shows_the_choice_or_the_problem(self):
        fx = self.boot({})
        self.choose(fx, 2)
        for status in range(12):
            fx.status = status
            fx.call(self.fn['precap_labels'])
            self.assertEqual(fx.slots[ui.PAGE.CURRENT_SLOT], ui.PROBLEMS.get(status, '5 frames'), status)
        self.assertEqual(fx.slots[ui.PAGE.ROOT_SLOT], 'Pre-capture')

    def test_picker_highlight_is_the_row_ok_takes(self):
        fx = self.boot({})
        controller_modes = {0: 0, 1: 3, 2: 2}
        for current in (2, 0, 1, 2, 1, 0):
            self.choose(fx, current)
            self.assertEqual(fx.shown[-1], 970)                    # back on the category
            # Leftovers of an earlier visit must not survive the next open.
            fx.u.mem_write(fx.picker + 22, struct.pack('<2H', 7, 5))
            self.activate(fx)
            self.assertEqual(fx.shown[-1], self.picker['page_index'])
            self.assertEqual(self.highlight(fx), (current, 0, current, current))
            labels = [fx.slots[slot] for slot in self.picker['text_slots']['labels'][:3]]
            self.assertEqual(labels, list(ui.LABELS))
            # OK without moving: the highlighted row is what is stored and applied.
            fx.selected.clear()
            fx.call(self.picker_action, (fx.picker,))
            self.assertEqual(fx.word(self.control['state_offset']), current)
            self.assertEqual(fx.selected, [controller_modes[current]])

    def test_global_refresh_keeps_off_the_pools(self):
        fx = self.boot({})
        fx.call(self.fn['labels'])
        self.assertFalse(set(fx.slots) & POOLED)

    def test_live_view_draw_calls_the_tick(self):
        self.assertIn(self.fn['precap_tick'], self.plan.overlay_draw_extras)

    def test_refused_combinations(self):
        for options in (dict(menu_tab=False), dict(ready_banner=False), dict(cmos_window=dict(ptp_fallback=0))):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, 'Pre-capture needs'):
                self.make(**options)


if __name__ == '__main__':
    unittest.main()
