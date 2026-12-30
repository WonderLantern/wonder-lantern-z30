# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end Unicorn tests for the shared choice picker subpage (menu/picker.py).

Verifies that every converted multi-option row opens the shared stock-style
choice list (page 990) with dynamic row count, '*' on the current option,
parent pointer set to the caller page, and returns to the caller after saving:
  - Soft focus: Style (3), Strength (3)
  - Film grain: Style (3), Strength (6, displayed 1..6), Write to NEF (2)
  - Date stamp: Color (4), Glow (2)
  - Gyro e-VR: Gyroflow data (2)
  - Custom DISP: Master ON/OFF (2), Level (3), Histogram (6), Detailed info (2)
"""
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1
except ImportError:  # pragma: no cover
    UC_HOOK_CODE = None

PAGE_OPEN = 0x1045F732
PAGE_FOCUS = 0x1045D54C


@unittest.skipUnless(UC_HOOK_CODE and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class ChoicePickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['full'], menu_tab=True)
        cls.features = cls.report['features']
        cls.menu = cls.features['menu_framework']
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.menu['functions'].items()}
        cls.picker = cls.features['choice_picker']
        cls.pfn = {k: int(v, 16) & ~1 for k, v in cls.picker['functions'].items()}

    def _fixture(self):
        from verify_sound_settings import Fixture
        fx = Fixture(self.stock, self.image, self.report, {}, properties={})
        u = fx.u
        fx.slots = {}
        fx.opened = []
        fx.focused = []

        def read_text_res(ptr):
            # TextResources entry: +0 ASCII ptr, +4 UTF-16 zh-Hans, +8 UTF-16 zh-Hant
            ascii_ptr = struct.unpack('<I', u.mem_read(ptr, 4))[0]
            return bytes(u.mem_read(ascii_ptr, 64)).split(b'\0')[0].decode('ascii', 'replace')

        def on_text():
            r0 = u.reg_read(UC_ARM_REG_R0)
            slot = u.reg_read(UC_ARM_REG_R1)
            fx.slots[slot] = read_text_res(r0)
            fx.ret(0)

        def on_open():
            fx.opened.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)))
            fx.ret(0)

        def on_focus():
            fx.focused.append((u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)))
            fx.ret(0)

        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: on_text(),
                   begin=self.fn['text'], end=self.fn['text'])
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: fx.ret(0),
                   begin=self.fn['text_bind'], end=self.fn['text_bind'])
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: on_open(),
                   begin=PAGE_OPEN, end=PAGE_OPEN)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: on_focus(),
                   begin=PAGE_FOCUS, end=PAGE_FOCUS)
        # Stub save functions to succeed (return 1) so tests focus on menu/state/picker logic.
        for feat_name in ('soft_focus_control', 'film_grain_control', 'date_stamp_control',
                          'gyro_evr_control', 'custom_disp_control', 'photo_zebra_control'):
            for k, v in self.features[feat_name]['functions'].items():
                if k.endswith('_save'):
                    addr = int(v, 16) & ~1
                    u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: fx.ret(1),
                               begin=addr, end=addr)
        # Map custom_disp HIST_MASKS and stock addresses read by global labels/diag_tick during render().
        from z30_extensions.features.liveview.custom_disp_ui import HIST_MASKS
        from z30_extensions.features.menu import diag
        fx.map(HIST_MASKS & ~0xFFF, 0x1000)
        fx.map(0xC2502000, 0x1000)
        for addr in (diag.BATTERY_MV, diag.FOCAL_TENTHS, diag.TEMP_SZ, diag.TEMP_MAIN, diag.TEMP_WIFI):
            fx.map(addr, 16)
        for addr, val in ((diag.IMAGE_POOL_INACTIVE, 1), (diag.IMAGE_POOL_AVAIL, 0), (0x102C89C4, 0xFFFFFFFF)):
            u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d, v=val: fx.ret(v), begin=addr, end=addr)
        if 'text_ascii' in self.fn:
            u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: fx.ret(0),
                       begin=self.fn['text_ascii'], end=self.fn['text_ascii'])

        # Fixture's stock malloc stub always returns self.alloc without bumping;
        # bump it here so subsequent allocations inside labels() don't alias fx.state.
        bump = [fx.alloc + ((self.menu['persistent_state_size'] + 0xFFF) & ~0xFFF)]
        def on_malloc():
            size = u.reg_read(UC_ARM_REG_R0)
            ptr = bump[0]
            bump[0] += (size + 63) & ~63
            fx.ret(ptr)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: on_malloc(), begin=0x10211f4c, end=0x10211f4c)

        # Ensure state block is created (Fixture.__init__ already called ensure() once).
        state = fx.call(self.fn['ensure'])
        self.assertNotEqual(state, 0)
        fx.state = state
        return fx

    def _picker_page(self, fx):
        return fx.state + self.picker['page_offset']

    def _activate_row(self, fx, action_fn, page_addr, row, top=0):
        fx.opened.clear()
        fx.focused.clear()
        fx.u.mem_write(page_addr + 22, struct.pack('<HH', row - top, top))
        fx.call(action_fn, (page_addr,))

    def _assert_picker_open(self, fx, parent_page, expected_title, expected_options, expected_current):
        picker_page = self._picker_page(fx)
        count = len(expected_options)
        # Picker page was opened and focused on expected_current.
        self.assertEqual(fx.opened[-1], (2, self.picker['page_index']))
        self.assertEqual(fx.focused[-1], (picker_page, self.picker['controls'][expected_current]))
        # Parent pointer and dynamic meta/geometry row count match.
        parent = struct.unpack('<I', fx.u.mem_read(picker_page + 4, 4))[0]
        self.assertEqual(parent, parent_page)
        meta_ptr = struct.unpack('<I', fx.u.mem_read(picker_page + 40, 4))[0]
        geom_ptr, count_word = struct.unpack('<I12xI', fx.u.mem_read(meta_ptr + 4, 20))
        self.assertEqual(count_word, (count << 16) | count)
        geom_vis = struct.unpack('<I', fx.u.mem_read(geom_ptr, 4))[0]
        self.assertEqual(geom_vis, count)
        # Slots hold title, options, and '*' on expected_current.
        ts = self.picker['text_slots']
        self.assertEqual(fx.slots[ts['title']], expected_title)
        for i, opt in enumerate(expected_options):
            self.assertEqual(fx.slots[ts['labels'][i]], opt)
            self.assertEqual(fx.slots[ts['marks'][i]], '*' if i == expected_current else '')

    def _pick_and_expect_return(self, fx, parent_page_index, chosen_row):
        picker_page = self._picker_page(fx)
        self._activate_row(fx, self.pfn['picker_action'], picker_page, chosen_row)
        self.assertEqual(fx.opened[-1], (2, parent_page_index))

    def test_photo_zebra_picker(self):
        fx = self._fixture()
        zebra = self.features['photo_zebra_control']
        page, st = fx.state + zebra['page_offset'], fx.state + zebra['state_offset']
        act = int(zebra['functions']['zebra_action'], 16) & ~1
        slots = self.menu['text_slots'][str(zebra['page_index'])]
        word = lambda off: struct.unpack('<I', fx.u.mem_read(st + off, 4))[0]

        def shown():
            fx.call(self.fn['render'], (page,))
            return [(fx.slots[slots['label'] + i], fx.slots[slots['value'] + i]) for i in range(3)]
        self.assertEqual(shown(), [('Photo zebra', 'OFF'), ('Pattern', 'Pattern 1'), ('Threshold', '248')])
        self._activate_row(fx, act, page, 0)
        self._assert_picker_open(fx, page, 'Photo zebra', ['OFF', 'ON'], 0)
        self._pick_and_expect_return(fx, zebra['page_index'], 1)
        self._activate_row(fx, act, page, 1)
        self._assert_picker_open(fx, page, 'Pattern', ['Pattern 1', 'Pattern 2'], 0)
        self._pick_and_expect_return(fx, zebra['page_index'], 1)
        current = 1
        for choice in (*range(8), 7):
            self._activate_row(fx, act, page, 2)
            self._assert_picker_open(fx, page, 'Threshold', zebra['thresholds'], current)
            self._pick_and_expect_return(fx, zebra['page_index'], choice)
            self.assertEqual((word(0), word(8), word(12) ^ 1), (1, 1, choice))
            self.assertEqual(shown(), [('Photo zebra', 'ON'), ('Pattern', 'Pattern 2'),
                                       ('Threshold', zebra['thresholds'][choice])])
            current = choice

    def test_soft_focus_picker(self):
        fx = self._fixture()
        soft = self.features['soft_focus_control']
        page = fx.state + soft['page_offset']
        st = fx.state + soft['state_offset']
        act = int(soft['functions']['soft_action'], 16) & ~1

        # Open Style (row 0, default 0 = OFF), choose 2 = Black Mist.
        self._activate_row(fx, act, page, 0)
        self._assert_picker_open(fx, page, 'Style', ['OFF', 'White Mist', 'Black Mist'], 0)
        self._pick_and_expect_return(fx, soft['page_index'], 2)
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(st, 4))[0], 2)

        # Open Strength (row 1, default 0 -> Low; set to 1 -> Mid first), choose 2 = Strong.
        fx.u.mem_write(st + 8, struct.pack('<I', 1))
        self._activate_row(fx, act, page, 1)
        self._assert_picker_open(fx, page, 'Strength', ['Low', 'Mid', 'Strong'], 1)
        self._pick_and_expect_return(fx, soft['page_index'], 2)
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(st + 8, 4))[0], 2)

        # Rendering soft page after returning refreshes its shared choice2 slots cleanly.
        fx.call(self.fn['render'], (page,))
        self.assertEqual(fx.slots[soft['text_slots']['marks'][0]], 'Black Mist')
        self.assertEqual(fx.slots[soft['text_slots']['marks'][1]], 'Strong')

    def test_film_grain_picker(self):
        fx = self._fixture()
        grain = self.features['film_grain_control']
        page = fx.state + grain['page_offset']
        st = fx.state + grain['state_offset']
        act = int(grain['functions']['grain_action'], 16) & ~1

        # Style (row 0): OFF / FUJI400 / HP5 -> pick HP5 (2).
        self._activate_row(fx, act, page, 0)
        self._assert_picker_open(fx, page, 'Style', ['OFF', 'FUJI400', 'HP5'], 0)
        self._pick_and_expect_return(fx, grain['page_index'], 2)
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(st, 4))[0], 2)

        # Strength (row 1): code 0 = strength '3' (display row 2). Pick display row 0 ('1') -> code 4.
        self._activate_row(fx, act, page, 1)
        self._assert_picker_open(fx, page, 'Strength', ['1', '2', '3', '4', '5', '6'], 2)
        self._pick_and_expect_return(fx, grain['page_index'], 0)
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(st + 8, 4))[0], 4)

        # Re-open Strength: code 4 should highlight row 0 ('1'); pick row 5 ('6') -> code 3.
        self._activate_row(fx, act, page, 1)
        self._assert_picker_open(fx, page, 'Strength', ['1', '2', '3', '4', '5', '6'], 0)
        self._pick_and_expect_return(fx, grain['page_index'], 5)
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(st + 8, 4))[0], 3)

        # Write to NEF (row 2): OFF / ON -> pick ON (1).
        self._activate_row(fx, act, page, 2)
        self._assert_picker_open(fx, page, 'Write to NEF', ['OFF', 'ON'], 0)
        self._pick_and_expect_return(fx, grain['page_index'], 1)
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(st + 64, 4))[0], 1)

    def test_date_stamp_picker(self):
        fx = self._fixture()
        stamp = self.features['date_stamp_control']
        page = fx.state + stamp['page_offset']
        st = fx.state + stamp['state_offset']
        act = int(stamp['functions']['stamp_action'], 16) & ~1

        # Scroll down one row so Glow shares the offscreen OFF row's text slots.
        fx.set(stamp['state_offset'], 6)
        fx.u.mem_write(page + 24, struct.pack('<H', 1))
        fx.call(int(stamp['functions']['stamp_page_labels'], 16) & ~1)
        slots = stamp['text_slots']
        self.assertEqual(fx.slots[slots['labels'][6]], 'YYYY-MM-DD')
        self.assertEqual(fx.slots[slots['marks'][6]], '*')
        self.assertEqual(fx.slots[slots['labels'][stamp['glow_row']]], 'Glow')
        self._activate_row(fx, act, page, stamp['glow_row'], top=1)
        self._assert_picker_open(fx, page, 'Glow', ['OFF', 'ON'], 0)
        self._pick_and_expect_return(fx, stamp['page_index'], 1)
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(st + 8, 4))[0], 4)

        # Pick Yellow (2), keeping Glow bit 4 -> 6.
        self._activate_row(fx, act, page, stamp['color_row'], top=1)
        self._assert_picker_open(fx, page, 'Color', ['Orange', 'Red', 'Yellow', 'White'], 0)
        self._pick_and_expect_return(fx, stamp['page_index'], 2)
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(st + 8, 4))[0], 6)

        # Re-open Glow: should highlight ON (1); pick OFF (0) -> preserves Color 2.
        self._activate_row(fx, act, page, stamp['glow_row'], top=1)
        self._assert_picker_open(fx, page, 'Glow', ['OFF', 'ON'], 1)
        self._pick_and_expect_return(fx, stamp['page_index'], 0)
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(st + 8, 4))[0], 2)

    def test_gyroflow_picker(self):
        fx = self._fixture()
        gyro = self.features['gyro_evr_control']
        page = fx.state + gyro['page_offset']
        st = fx.state + gyro['state_offset']
        act = int(gyro['functions']['gyro_action'], 16) & ~1

        # Gyroflow data (row 4): OFF / ON -> pick ON (1).
        self._activate_row(fx, act, page, 4)
        self._assert_picker_open(fx, page, 'Gyroflow data', ['OFF', 'ON'], 0)
        self._pick_and_expect_return(fx, gyro['page_index'], 1)
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(st + 8, 4))[0], 1)

    def test_custom_disp_picker(self):
        fx = self._fixture()
        cdisp = self.features['custom_disp_control']
        root_page = fx.state + cdisp['root_offset']
        detail_page = fx.state + cdisp['detail_offset']
        st = fx.state + cdisp['state_offset']
        root_act = int(cdisp['functions']['cdisp_action'], 16) & ~1
        detail_act = int(cdisp['functions']['cdispd_action'], 16) & ~1

        # Master switch (row 0 on root): default ON (1) -> pick OFF (0).
        self._activate_row(fx, root_act, root_page, 0)
        self._assert_picker_open(fx, root_page, 'Custom DISP', ['OFF', 'ON'], 1)
        self._pick_and_expect_return(fx, cdisp['root_index'], 0)
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(st, 4))[0], 0)

        # Render root page after returning from picker (both share choice6!): root slots must recover.
        fx.call(self.fn['render'], (root_page,))
        self.assertEqual(fx.slots[cdisp['text_slots']['title']], 'Custom DISP')
        self.assertEqual(fx.slots[cdisp['text_slots']['root_values'][0]], 'OFF')

        # Open DISP 0 detail (row 1 on root): default byte 0x08 (Level=0, Hist=0, Detail=1).
        self._activate_row(fx, root_act, root_page, 1)
        self.assertEqual(fx.opened[-1], (2, cdisp['detail_index']))

        # Detail row 0 (Level): OFF / Stock / Type A -> pick Type A (2).
        self._activate_row(fx, detail_act, detail_page, 0)
        self._assert_picker_open(fx, detail_page, 'Level', ['OFF', 'Stock', 'Type A'], 0)
        self._pick_and_expect_return(fx, cdisp['detail_index'], 2)
        self.assertEqual(fx.u.mem_read(st + 4, 1)[0], 0x0A)

        # Detail row 1 (Histogram): 6 options -> pick RGB Parade (3 -> bit 2 + (2 << 4) = 0x24).
        self._activate_row(fx, detail_act, detail_page, 1)
        hist_opts = ['OFF', 'Stock', 'Luma Wave', 'RGB Parade', 'RGB Wave', 'RGB Hist']
        self._assert_picker_open(fx, detail_page, 'Histogram', hist_opts, 0)
        # Re-rendering ancestor pages (cdisp root / cdispd detail) while picker is open
        # must never overwrite any of picker's 6 labels or marks (regression: slots 271 & 277).
        fx.call(self.fn['render'], (root_page,))
        fx.call(self.fn['render'], (detail_page,))
        ts = self.picker['text_slots']
        self.assertEqual(fx.slots[ts['title']], 'Histogram')
        for i, opt in enumerate(hist_opts):
            self.assertEqual(fx.slots[ts['labels'][i]], opt)
            self.assertEqual(fx.slots[ts['marks'][i]], '*' if i == 0 else '')
        self._pick_and_expect_return(fx, cdisp['detail_index'], 3)
        self.assertEqual(fx.u.mem_read(st + 4, 1)[0], 0x2E)

        # Verify Custom DISP root, detail, and choice picker text slots are pairwise disjoint.
        # Custom DISP opens it with at most six choices; slots of choices 7 and 8 stay unwritten.
        picker_slots = {ts['title'], *ts['labels'][:6], *ts['marks'][:6]}
        cts = cdisp['text_slots']
        root_slots = {cts['title'], *cts['root_labels'], *cts['root_values']}
        detail_slots = {cts['detail_labels'][0] - 2, *cts['detail_labels'], *cts['detail_values']}
        self.assertTrue(root_slots.isdisjoint(picker_slots))
        self.assertTrue(detail_slots.isdisjoint(picker_slots))
        self.assertTrue(root_slots.isdisjoint(detail_slots))

        # Detail row 2 (Detailed info): currently ON (1) -> pick OFF (0 -> clears bit 3 -> 0x26).
        self._activate_row(fx, detail_act, detail_page, 2)
        self._assert_picker_open(fx, detail_page, 'Detailed info', ['OFF', 'ON'], 1)
        self._pick_and_expect_return(fx, cdisp['detail_index'], 0)
        self.assertEqual(fx.u.mem_read(st + 4, 1)[0], 0x26)

        # Render detail page after returning from picker: detail slots must reflect new values.
        fx.call(self.fn['render'], (detail_page,))
        self.assertEqual(fx.slots[cdisp['text_slots']['detail_values'][0]], 'Type A')
        self.assertEqual(fx.slots[cdisp['text_slots']['detail_values'][1]], 'RGB Parade')
        self.assertEqual(fx.slots[cdisp['text_slots']['detail_values'][2]], 'OFF')


if __name__ == '__main__':
    unittest.main()
