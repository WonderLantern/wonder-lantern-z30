# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The Live Photo settings row (features/research/live_photo_ui.py) in a card build.

The built menu code runs under Unicorn with the SD card, the text calls and lp_select / lp_status
modelled; those are covered by test_live_photo.py.
"""
import struct
import sys
import unittest
from pathlib import Path

from z30_extensions.features.menu.slots import SHARED_POOLS
from z30_extensions.features.research import live_photo as lp, live_photo_ui as ui

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
TAIL = 0x20000000
try:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1
except ImportError:  # pragma: no cover
    UC_HOOK_CODE = None

POOLED = {slot for pool in SHARED_POOLS.values() for slot in pool['slots']}


@unittest.skipUnless(UC_HOOK_CODE and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class LivePhotoMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        cls.addClassCleanup(sys.path.pop, 0)
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        from z30_extensions.features.research.live_photo_payload import PAYLOAD as compiled

        def make(**options):
            return build(cls.stock, ['shutter-sound', 'photo-zebra', 'bitrate-slowmo-uncap'], card=True,
                         tail_base=TAIL, resident=dict(cjk_font_table=0x10001000),   # only text code calls it
                         live_photo=lambda plan: lp.add(plan, compiled), **{'menu_tab': True, **options})
        cls.make = staticmethod(make)
        cls.plan, cls.report = make()
        cls.features = cls.report['features']
        cls.menu = cls.features['menu_framework']
        cls.control = cls.features['live_photo_control']
        cls.picker = cls.features['choice_picker']
        cls.picker_action = int(cls.picker['functions']['picker_action'], 16) & ~1
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.menu['functions'].items()}
        image = bytearray(cls.plan.image.data)
        for edit in cls.plan.edits:
            image[edit.offset:edit.offset + len(edit.replacement)] = edit.replacement
        cls.image = bytes(image)

    def boot(self, files, real=False):
        from verify_sound_settings import Fixture
        fx = Fixture(self.stock, self.image, self.report, files, initialize=False, properties={})
        u, controller = fx.u, self.features['live_photo']
        u.mem_map(TAIL, (len(self.plan.tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(TAIL, bytes(self.plan.tail))
        fx.selected, fx.slots, fx.status, fx.errors = [], {}, 0, 0
        fx.result = 1

        def hook(address, action):
            address &= ~1
            u.hook_add(UC_HOOK_CODE, lambda *_: action(), begin=address, end=address)

        def select():
            state, mode = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            self.assertEqual(state, controller['state'])
            fx.selected.append(mode)
            fx.ret(fx.result)

        def text():
            pointer, slot = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            fx.slots[slot] = self.string(u, pointer)
            fx.ret(0)

        def error():
            fx.errors += 1
            fx.ret(0)
        if not real:
            hook(controller['functions']['lp_select'], select)
        hook(controller['functions']['lp_status'], lambda: fx.ret(fx.status))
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
        """OK on the Live Photo row of the Photo category, through the real page action."""
        row = self.menu['menu_paths']['live'][-1]['row']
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
        fx.call(self.fn['live_tick'])

    def test_row_of_the_photo_category_beside_the_video_page(self):
        path = self.menu['menu_paths']['live']
        self.assertEqual((path[0]['page'], path[-1]['page'], path[-1]['opens']), (955, 970, ui.PAGE_INDEX))
        self.assertIn('bitrate', self.menu['menu_paths'])

    def test_choice_reaches_the_controller_and_the_card(self):
        for row, mode in ((1, 2), (0, 0)):               # lp_select: 0 off, 2 Live Photo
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

    def test_busy_retries_but_failed_task_does_not(self):
        fx = self.boot({})
        fx.result = 2
        self.choose(fx, 1)
        self.tick(fx)
        fx.result = 0
        self.tick(fx)
        self.tick(fx)
        self.assertEqual(fx.selected, [2, 2, 2])
        fx.result = 1
        self.choose(fx, 1)
        self.tick(fx)
        self.assertEqual(fx.selected, [2, 2, 2, 2])

    def test_task_install_is_exclusive(self):
        fx = self.boot({}, real=True)
        controller = self.features['live_photo']
        state = controller['state']
        select = controller['functions']['lp_select'] & ~1
        mode = state + 12 * 4 + 4  # configuration, magic
        fx.u.mem_write(mode, struct.pack('<2I', 2, 1))
        for request in (0, 2):
            self.assertEqual(fx.call(select, (state, request)), 2)
            self.assertEqual(fx.u.mem_read(mode, 8), struct.pack('<2I', 2, 1))
        fx.u.mem_write(mode, bytes(8))
        calls = []

        def build(*_):
            calls.append(1)
            fx.ret(1)  # RTOS failure

        fx.u.hook_add(UC_HOOK_CODE, build, begin=0x10219876, end=0x10219876)
        for _ in range(2):
            self.assertEqual(fx.call(select, (state, 2)), 0)
        self.assertEqual(calls, [1])
        self.assertEqual(fx.u.mem_read(mode, 8), struct.pack('<2I', 0, 3))

    def test_failed_save_is_reported_and_still_applied(self):
        fx = self.boot({})
        fx.short_write = True
        self.choose(fx, 1)
        self.assertEqual((fx.selected, fx.errors), ([2], 1))
        self.assertNotIn(970, fx.shown)                            # the popup stays up

    def test_out_of_range_row_is_ignored(self):
        fx = self.boot({})
        self.choose(fx, 2)
        self.assertEqual(fx.selected, [])

    def test_category_row_shows_the_choice_or_the_problem(self):
        fx = self.boot({})
        for row in (1, 0):
            self.choose(fx, row)
            for status in range(len(ui.STATUS) + 1):
                fx.status = status
                fx.call(self.fn['live_labels'])
                problem = ui.STATUS[status] if status < len(ui.STATUS) and (row or status == ui.FAULT) else None
                self.assertEqual(fx.slots[ui.PAGE.CURRENT_SLOT], problem or ui.LABELS[row], (row, status))
        self.assertEqual(fx.slots[ui.PAGE.ROOT_SLOT], 'Live Photo')

    def test_picker_highlight_is_the_row_ok_takes(self):
        fx = self.boot({})
        for current in (1, 0, 0, 1, 1, 0):
            self.choose(fx, current)
            self.assertEqual(fx.shown[-1], 970)                    # back on the category
            # Leftovers of an earlier visit must not survive the next open.
            fx.u.mem_write(fx.picker + 22, struct.pack('<2H', 7, 5))
            self.activate(fx)
            self.assertEqual(fx.shown[-1], self.picker['page_index'])
            self.assertEqual(self.highlight(fx), (current, 0, current, current))
            labels = [fx.slots[slot] for slot in self.picker['text_slots']['labels'][:2]]
            self.assertEqual(labels, list(ui.LABELS))
            # OK without moving: the highlighted row is what is stored and applied.
            fx.selected.clear()
            fx.call(self.picker_action, (fx.picker,))
            self.assertEqual(fx.word(self.control['state_offset']), current)
            self.assertEqual(fx.selected, [ui.MODES[current]])

    def test_global_refresh_keeps_off_the_pools(self):
        fx = self.boot({})
        fx.call(self.fn['labels'])
        self.assertFalse(set(fx.slots) & POOLED)

    def test_live_view_draw_calls_the_tick(self):
        self.assertIn(self.fn['live_tick'], self.plan.overlay_draw_extras)

    def test_icon_is_drawn_from_the_same_overlay(self):
        self.assertIn(self.features['live_photo_osd']['draw'], self.plan.overlay_draw_extras)

    def test_refused_combinations(self):
        for options in (dict(menu_tab=False), dict(ready_banner=False), dict(cmos_window=dict(ptp_fallback=0)),
                        dict(precapture_jpeg=lambda plan: None)):
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, '(Live Photo|Pre-capture) needs'):
                self.make(**options)


if __name__ == '__main__':
    unittest.main()
