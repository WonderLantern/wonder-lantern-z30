# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Menu text slots are owned per page (menu/slots.py SHARED_POOLS, check_refresh).

The global refresh (menu `labels`) runs on every extension page draw. Before O4 it also
wrote the Status page's three info rows into slots 266..271, the row labels of Focus limit
and skin softening, so those pages showed "Host", "Copyright", ... after drawing. Here the
built routines run under Unicorn with the text calls recorded: the refresh never writes a
shared pool slot, the Status info rows are written only when the Status page draws, and
every page that uses a pool keeps its text through any other page and a refresh.
"""
import struct
import sys
import unittest
from pathlib import Path

from z30_extensions.features.menu import slots as menu_slots
from z30_extensions.features.menu.slots import SHARED_POOLS, check_refresh, shared

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1
except ImportError:  # pragma: no cover
    UC_HOOK_CODE = None

POOLED = {slot for pool in SHARED_POOLS.values() for slot in pool['slots']}
from z30_extensions.features.menu.layout import EMPTY_SLOT as EMPTY  # noqa: E402
PAGE_OPEN = 0x1045F732          # stock: show a page (modelled: nothing)
PAGE_FOCUS = 0x1045D54C         # stock: set list focus row (modelled: nothing)
FILE_OPEN = 0x102C89C4          # stock file call of the lens / LUT readers (modelled: no file)
LENS_RAM = 0xC2502000           # stock lens state block (distance / serial, read by Focus limit)


class PoolTests(unittest.TestCase):
    def test_pools_sit_in_their_owners_blocks(self):
        for name, block, owner in (('choice2', 'aftrk', 'aftrk'),
                                   ('choice6', 'flock', 'flock'),
                                   ('plut_rows', 'plut_rows', 'plut')):
            base, size = menu_slots.BLOCKS[block]
            self.assertTrue(set(SHARED_POOLS[name]['slots']) <= set(range(base, base + size)), name)
            self.assertEqual(SHARED_POOLS[name]['pages'][0], owner)

    def test_only_declared_pages_take_a_pool(self):
        self.assertEqual(shared('choice6', 'status'), SHARED_POOLS['choice6']['slots'])
        with self.assertRaises(ValueError):
            shared('choice6', 'zebra')
        with self.assertRaises(ValueError):
            menu_slots.shared_choice('skin')

    def test_refresh_check(self):
        check_refresh({'zebra': [118, 119], 'stamp': [126]})
        with self.assertRaisesRegex(ValueError, 'shared pool choice6'):
            check_refresh({'status': [211, 266]})
        with self.assertRaisesRegex(ValueError, 'both zebra and stamp'):
            check_refresh({'zebra': [118], 'stamp': [118]})

    def test_the_status_info_rows_take_pool_slots(self):
        from z30_extensions.features.menu.framework import (STATUS_LABEL_SLOTS, STATUS_VALUE_SLOTS,
                                                           STATUS_SHARED_ROWS, STATUS_ROWS)
        for row in STATUS_ROWS:
            pooled = {STATUS_LABEL_SLOTS[row], STATUS_VALUE_SLOTS[row]} <= POOLED
            self.assertEqual(pooled, row in STATUS_SHARED_ROWS, row)


@unittest.skipUnless(UC_HOOK_CODE and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class PageTextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['full', 'imenu-page2', 'photo-lut', 'starlight'], menu_tab=True)
        features = cls.report['features']
        menu = features['menu_framework']
        cls.fn = {k: int(v, 16) & ~1 for k, v in menu['functions'].items()}
        cls.status_index = 974
        functions = {k: int(v, 16) & ~1 for feature in features.values()
                     if isinstance(feature, dict) and isinstance(feature.get('functions'), dict)
                     for k, v in feature['functions'].items() if k.endswith('_open')}
        # Every page that takes a pool: its open routine (the Status page: its draw's info rows).
        cls.pages = {page: functions[f'{page}_open'] for pool in SHARED_POOLS.values()
                     for page in pool['pages'] if f'{page}_open' in functions}
        cls.pages['status'] = cls.fn['status_info']

    def fixture(self):
        from verify_sound_settings import Fixture
        fx = Fixture(self.stock, self.image, self.report, {}, properties={})
        u = fx.u
        fx.slots, fx.log = {}, []

        def text(name):
            r0, slot = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            if name == 'text_ascii':      # a string built on the stack: keep its bytes
                r0 = bytes(u.mem_read(r0, 64)).split(b'\0')[0]
            fx.slots[slot] = (name, r0)
            fx.log.append(slot)
            fx.ret(0)
        for name in [k for k in self.fn if k.startswith('text') and k != 'text_bind']:
            u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d, name=name: text(name), begin=self.fn[name], end=self.fn[name])
        fx.map(LENS_RAM, 0x1000)
        from z30_extensions.features.menu import diag
        for addr in (diag.BATTERY_MV, diag.FOCAL_TENTHS, diag.TEMP_SZ, diag.TEMP_MAIN, diag.TEMP_WIFI):
            fx.map(addr, 16)
        for address, value in ((self.fn['text_bind'], 0), (PAGE_OPEN, 0), (PAGE_FOCUS, 0), (FILE_OPEN, 0xFFFFFFFF),
                               (diag.IMAGE_POOL_INACTIVE, 1), (diag.IMAGE_POOL_AVAIL, 0)):
            u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d, value=value: fx.ret(value), begin=address, end=address)
        return fx

    def run_logged(self, fx, address, args=()):
        fx.log = []
        fx.call(address, args)
        return set(fx.log)

    def test_the_refresh_writes_no_pool_slot(self):
        fx = self.fixture()
        written = self.run_logged(fx, self.fn['labels'])
        self.assertGreater(len(written), 100)
        self.assertFalse(written & POOLED, sorted(written & POOLED))

    def test_each_page_refresh_writes_only_its_declared_slots(self):
        # O6: every page's _labels (run by the global refresh) stays inside its refresh_slots,
        # so the build-time check_refresh sees everything the refresh writes.
        declared = self.report['features']['menu_framework']['refresh_slots']
        self.assertGreater(len(declared), 15)
        undeclared = {}
        for key, entry in declared.items():
            fx = self.fixture()
            extra = self.run_logged(fx, int(entry['labels'], 16) & ~1) - {EMPTY} - set(entry['slots'])
            if extra:
                undeclared[key] = sorted(extra)
        self.maxDiff = None
        self.assertEqual(undeclared, {})

    def test_only_the_status_page_draw_writes_its_info_rows(self):
        from z30_extensions.features.menu.framework import STATUS_LABEL_SLOTS, STATUS_VALUE_SLOTS, STATUS_SHARED_ROWS
        info = {slot for row in STATUS_SHARED_ROWS for slot in (STATUS_LABEL_SLOTS[row], STATUS_VALUE_SLOTS[row])}
        fx = self.fixture()
        page = 0x50070000                        # a page object without rows (+36 = 0)
        fx.map(page, 64)
        paths = self.report['features']['menu_framework']['menu_paths']
        self.assertEqual(paths['status'][-1]['opens'], self.status_index)
        for index, expected in ((self.status_index, info), (paths['flock'][-1]['opens'], set()),
                                (paths['skin'][-1]['opens'], set())):
            fx.u.mem_write(page, bytes(64))
            fx.u.mem_write(page + 2, struct.pack('<H', index))
            written = self.run_logged(fx, self.fn['render'], (page,))
            self.assertEqual(written & POOLED, expected, index)

    def test_each_page_keeps_its_text_after_the_others_and_a_refresh(self):
        # Strength is only accessible while a Photo LUT is selected.
        lut_slot = self.report['features']['photo_lut_control']['state_offset']
        fresh = {}
        for page, address in self.pages.items():
            fx = self.fixture()
            fx.set(lut_slot, 1)
            written = self.run_logged(fx, address)
            fresh[page] = {slot: fx.slots[slot] for slot in written & POOLED}
            self.assertTrue(fresh[page], page)
        self.assertEqual(set(fresh), {'aftrk', 'cdisp', 'rednight', 'star', 'isodbl', 'soft', 'flock', 'skin', 'status', 'plut', 'plutst', 'np3'})
        fx = self.fixture()
        fx.set(lut_slot, 1)
        order = list(self.pages)
        for page in order + order[::-1]:
            fx.call(self.pages[page])
            fx.call(self.fn['labels'])           # every extension page draw runs the refresh
            now = {slot: fx.slots[slot] for slot in fresh[page]}
            self.assertEqual(now, fresh[page], page)


if __name__ == '__main__':
    unittest.main()
