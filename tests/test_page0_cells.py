# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The page-0 menu record 0xC1832D24 holds the RAM cells of several features.

+0x10 / +0x14 belong to the menu framework (its block anchor and its open lock,
features/menu/ui.py 'get' / 'ensure'). Until v82 focus-lock kept its own block at
+0x10 (the framework then replaced it on the first menu open and focus-lock wrote its
lens table into the framework's block), and the research trkui_hook used +0x14 as a
callback pointer. These checks keep every cell off the framework's two words and the
product cells apart from each other.

v97 (review of PR 50): the card loader keeps its status word at +0x0C (0xC1832D30), which
afwin_hook (research) uses as a callback pointer; a full card build installed afwin_hook
and called the status word. The product's af-tracker no longer installs afwin_hook or
afsel_hook (its stock tracker never steers), and these checks include the card loader's
and the ready banner's cells and a real full build.
"""
import unittest
from pathlib import Path
from z30_extensions.features.menu.layout import STATE_ANCHOR
from z30_extensions.features.photo import focus_lock
from z30_extensions.features.research import trkui_hook
from z30_extensions.features.modules import imu_hook, evr_hook, face_hook
from z30_extensions.features.gyro import builtin
from z30_extensions.features.research import afwin_hook, afzone_hook
from z30_extensions.features.card import loader as card_loader, ready_banner

FRAMEWORK = {STATE_ANCHOR + 16, STATE_ANCHOR + 20}


class PageZeroCellsTest(unittest.TestCase):
    def test_no_cell_on_the_framework_words(self):
        cells = dict(focus_lock=focus_lock.STATE_CELL, trkui=trkui_hook.UI_CELL, imu=imu_hook.IMU_CELL,
                     trk=imu_hook.TRK_CELL, evr=evr_hook.HOOK_CELL, face=face_hook.FACE_CELL,
                     auto=builtin.AUTO_CELL, win=afwin_hook.WIN_CELL, zone=afzone_hook.ZONE_CELL,
                     card_loader=card_loader.CELL, banner_test=ready_banner.QEMU_TEST_STATE)
        for name, cell in cells.items():
            self.assertNotIn(cell, FRAMEWORK, name)
            self.assertTrue(STATE_ANCHOR <= cell < STATE_ANCHOR + 44, name)

    def test_product_cells_distinct(self):
        # full (flash and card): af-tracker (TRK, the frame switch), gyro-evr (e-VR, IMU, auto), focus-lock,
        # the card loader's status word and the ready banner's QEMU test state
        product = [imu_hook.TRK_CELL, trkui_hook.UI_CELL, evr_hook.HOOK_CELL, imu_hook.IMU_CELL, builtin.AUTO_CELL,
                   focus_lock.STATE_CELL, card_loader.CELL, ready_banner.QEMU_TEST_STATE]
        self.assertEqual(len(set(product)), len(product))

    def test_product_af_tracker_leaves_the_window_and_pick_cells_alone(self):
        # the research hooks on 0xC1832D30 / 0xC1832D40 are not installed, and the stock-tracker module
        # never writes those cells (af_tracker.c: only the template tracker, STOCK_TRACK=0, arms them)
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        src = (root / 'src' / 'z30_extensions' / 'features' / 'photo' / 'af_tracker.py').read_text()
        self.assertNotIn('afwin_hook.add', src); self.assertNotIn('afsel_hook.add', src)
        c = (root / 'modules' / 'af_tracker' / 'af_tracker.c').read_text()
        run = c[c.index('static uint32_t module_run'):]
        arm = run[run.index('#if !STOCK_TRACK'):run.index('#else')]
        self.assertIn('*WIN_CELL', arm); self.assertIn('*SEL_CELL', arm)
        self.assertNotIn('*WIN_CELL =', run[run.index('#else'):run.index('#endif')])

    @unittest.skipUnless((Path(__file__).resolve().parents[1] / 'Z_30_0120.bin').exists(), 'needs Z_30_0120.bin')
    def test_full_build_installs_no_window_or_pick_hook(self):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import build
        stock = extract_eg((Path(__file__).resolve().parents[1] / 'Z_30_0120.bin').read_bytes())
        report = build(stock, 'full')[1]
        for name in ('afwin_hook', 'afsel_hook', 'afzone_hook'):
            self.assertNotIn(name, report['features'])
        self.assertIn('trkui_hook', report['features'])
        sites = {int(e['offset'], 16) for e in report['edits']}
        from z30_extensions.platform.z30_120 import BASE
        for site in (afwin_hook.SITE, 0x101AAD4A):              # the window builder, the pick call
            self.assertNotIn(site - BASE, sites)

    def test_focus_lock_payload_source_matches(self):
        # the payload addresses the cell as base 0xC1832000 + offset; tests/test_focus_lock.py runs it
        # against STATE_CELL, so here the C source and the Python constant must agree
        from pathlib import Path
        src = (Path(__file__).resolve().parents[1] / 'modules' / 'focus_lock' / 'focus_lock.c').read_text()
        self.assertIn(f'#define STATE_CELL ((volatile uint32_t *){focus_lock.STATE_CELL:#X}u)'.replace('0X', '0x'), src)

if __name__ == '__main__':
    unittest.main()
