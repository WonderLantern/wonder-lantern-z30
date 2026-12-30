# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import unittest

from z30_extensions.features.photo import date_stamp_ui, zebra_ui
from z30_extensions.features.menu import slots as menu_slots, layout as sound_layout
from z30_extensions.features.modules import host as module_host
from z30_extensions.features.portrait import menu as portrait_menu
from z30_extensions.features.menu.slots import BLOCKS, SHARED_POOLS, STOCK_SLOTS, page_slots


class MenuSlotTests(unittest.TestCase):
    def test_blocks_avoid_each_other_and_stock_text(self):
        owned = [slot for base, size in BLOCKS.values() for slot in range(base, base + size)]
        self.assertEqual(len(owned), len(set(owned)))
        self.assertFalse(STOCK_SLOTS.intersection(owned))

    def test_blocks_fit_the_eight_bit_immediates_of_owned_code(self):
        low = {k: v for k, v in BLOCKS.items() if k not in menu_slots.HIGH_BLOCKS}
        self.assertLess(max(base + size for base, size in low.values()), menu_slots.SLOT_COUNT + 1)
        self.assertLessEqual(menu_slots.SLOT_COUNT, 256)

    def test_high_blocks_stay_in_the_stock_table_and_load_with_movw(self):
        # PR 50 (2026-12-04): the stock table has 300 slots; pages above 255 never use 8-bit immediates
        for name, (base, size) in menu_slots.HIGH_BLOCKS.items():
            self.assertGreaterEqual(base, 256, name)
            self.assertLessEqual(base + size, menu_slots.HIGH_SLOT_COUNT, name)
        import re
        from pathlib import Path
        root = Path(__file__).resolve().parents[1] / 'src' / 'z30_extensions' / 'features'
        for path in ('photo/af_tracker_ui.py', 'photo/focus_lock_ui.py', 'connect/net_priority_ui.py'):
            text = (root / path).read_text()
            self.assertIsNone(re.search(r'movs r\d,#\{[A-Z_]*SLOT', text), path)

    def test_page_layout_is_title_root_labels_marks_current(self):
        self.assertEqual(page_slots('video', 3), (224, 225, 226, 229, 232))

    def test_a_page_cannot_outgrow_its_block(self):
        with self.assertRaises(ValueError):
            page_slots('zebra', 1)

    def test_a_settings_page_owns_two_slots_and_shares_the_ring(self):
        ring = SHARED_POOLS['page_rows']['slots']
        for name, page in (('stamp', date_stamp_ui.PAGE), ('zebra', zebra_ui.PAGE), ('portrait', portrait_menu.PAGE)):
            base, size = BLOCKS[name]
            self.assertEqual((size, page.ROOT_SLOT, page.CURRENT_SLOT), (2, base, base + 1), name)
            self.assertLessEqual({page.TITLE_SLOT, *page.LABEL_SLOTS, *page.MARK_SLOTS}, set(ring), name)

    def test_other_slots_stay_inside_their_blocks(self):
        base, size = BLOCKS['modules']
        self.assertLess(module_host.STATUS_SLOT, base + size)
        base, size = BLOCKS['sound']
        self.assertLess(sound_layout.POPUP_OK_SLOT, base + size)


if __name__ == '__main__':
    unittest.main()
