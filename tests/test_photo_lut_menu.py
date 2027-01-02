# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The extension menu's Photo LUT page as a scrolling choice list (photo/photo_lut_ui.py).

Unicorn, optional: the real page code, framework state block and settings file; the LUT core
(card scan, next LUT, names, preview) and the stock menu services are modelled.
"""
import struct
import sys
import unittest
from pathlib import Path

from z30_extensions.features.menu.scroll import ROWS_BUILD
from z30_extensions.build import build
from z30_extensions.features.photo import photo_lut_ui as pl

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP
    from unicorn import arm_const
    SAVED = [getattr(arm_const, f'UC_ARM_REG_R{i}') for i in range(4, 12)]
except ImportError:  # pragma: no cover
    UC_HOOK_CODE = None

ON_CARD = (1, 2, 5, 7, 9, 10, 11, 12, 14, 16)   # slots with a LUT file: 11 rows with OFF
NAMES = {slot: f'FILM {slot}' for slot in ON_CARD}
PAGE_OBJECT = 0x50007000


@unittest.skipUnless(UC_HOOK_CODE and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class LutMenuTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['shutter-sound', 'photo-lut'], menu_tab=True)
        cls.control = cls.report['features']['photo_lut_control']
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.control['functions'].items()}
        cls.framework = {k: int(v, 16) & ~1 for k, v in cls.report['features']['menu_framework']['functions'].items()}

    def fixture(self, files=None):
        from verify_sound_settings import Fixture
        fx = Fixture(self.stock, self.image, self.report, {} if files is None else files, properties={})
        u = fx.u
        core = struct.unpack('<I', u.mem_read(int(self.control['core_cell'], 16), 4))[0]
        fx.texts, fx.log = {}, []
        names = 0x50006000
        fx.map(names, 0x1000)
        fx.map(PAGE_OBJECT, 0x100)
        for slot, name in NAMES.items():
            u.mem_write(names + slot * 64, name.encode() + b'\0')

        def hook(address, action):
            u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: action(), begin=address, end=address)

        def next_slot():
            cur, delta = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            later = [s for s in ON_CARD if s > cur]
            fx.ret(later[0] if delta == 1 and later else 0)
        hook(core + 12, lambda: fx.ret(len(ON_CARD)))                         # scan
        hook(core + 16, lambda: (fx.log.append(('preview', u.reg_read(UC_ARM_REG_R1))), fx.ret(1)))
        hook(core + 20, lambda: fx.ret(names + u.reg_read(UC_ARM_REG_R0) * 64))
        hook(core + 24, next_slot)

        def text_ascii():
            fx.texts[u.reg_read(UC_ARM_REG_R1)] = bytes(u.mem_read(u.reg_read(UC_ARM_REG_R0), 48)).split(b'\0')[0].decode()
            fx.ret(0)
        hook(self.framework['text_ascii'], text_ascii)
        hook(self.framework['text'], lambda: (fx.texts.__setitem__(u.reg_read(UC_ARM_REG_R1), 'text'), fx.ret(0)))
        hook(0x1045F732, lambda: fx.ret(0))

        def rows_built():
            # The stock row rebuild past the replayed entry: log it and return to its caller.
            sp = u.reg_read(UC_ARM_REG_SP)
            fx.log.append(('build', u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)))
            saved = struct.unpack('<11I', u.mem_read(sp, 44))       # r0, r1, r4..r11, lr
            for reg, value in zip(SAVED, saved[2:10]):
                u.reg_write(reg, value)
            u.reg_write(UC_ARM_REG_SP, sp + 44)
            u.reg_write(UC_ARM_REG_PC, struct.unpack('<I', u.mem_read(sp + 40, 4))[0])
        hook(ROWS_BUILD + 10, rows_built)
        hook(0x1045D54C, lambda: (fx.log.append(('focus', u.reg_read(UC_ARM_REG_R1))), fx.ret(0)))
        hook(0x10453FAC, lambda: (fx.log.append('redraw'), fx.ret(0)))
        hook(self.framework['page_return'], lambda: (fx.log.append('return'), fx.ret(0)))
        return fx

    def page(self, fx):
        return fx.state + self.control['page_offset']

    def window(self, fx):
        cursor, first = struct.unpack('<2H', fx.u.mem_read(self.page(fx) + 22, 4))
        return cursor, first

    def rows(self, fx):
        """The eight rows on screen: (label, mark) from the slots of rows first..first+7."""
        first = self.window(fx)[1]
        return [(fx.texts[pl.ROW_SLOTS[r][0]], fx.texts[pl.ROW_SLOTS[r][1]]) for r in range(first, first + 8)]

    def slot(self, fx):
        return fx.word(self.control['state_offset'])

    def act(self, fx, row):
        first = min(self.window(fx)[1], row)
        fx.u.mem_write(self.page(fx) + 22, struct.pack('<2H', row - first, first))
        fx.log = []
        return fx.call(self.fn['plut_action'], (self.page(fx),))

    def test_slots_on_screen_differ(self):
        for first in range(len(pl.ROW_SLOTS) - 7):
            shown = [slot for row in pl.ROW_SLOTS[first:first + 8] for slot in row]
            self.assertEqual(len(set(shown)), 16)
        self.assertNotIn(287, [slot for row in pl.ROW_SLOTS for slot in row])   # the i menu's LUT title

    def test_list_sized_to_the_card_and_scrolls(self):
        fx = self.fixture()
        fx.call(self.fn['plut_open'])
        page, header = self.page(fx), fx.state + self.control['state_offset'] + pl.HEADER
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(page + 40, 4))[0], header)
        self.assertEqual(struct.unpack('<2H', fx.u.mem_read(header + 20, 4)), (11, 8))   # 11 rows, 8 a screen
        self.assertEqual(self.window(fx), (0, 0))
        self.assertEqual(self.rows(fx), [('OFF', '*'), ('01 FILM 1', ''), ('02 FILM 2', ''), ('05 FILM 5', ''),
                                         ('07 FILM 7', ''), ('09 FILM 9', ''), ('10 FILM 10', ''), ('11 FILM 11', '')])
        # The stock list paged down (first visible row 8): its row rebuild writes the rows.
        fx.u.mem_write(page + 22, struct.pack('<2H', 0, 8))
        fx.log = []
        fx.call(ROWS_BUILD, (page, 0))
        self.assertEqual(fx.log, [('build', page, 0)])
        self.assertEqual(self.rows(fx)[:3], [('12 FILM 12', ''), ('14 FILM 14', ''), ('16 FILM 16', '')])
        self.assertEqual(self.rows(fx)[3:], [('', '')] * 5)
        # Hiding rows, or another page, leaves the slots alone.
        fx.u.mem_write(page + 22, struct.pack('<2H', 0, 0))
        fx.call(ROWS_BUILD, (page, 1))
        self.assertEqual(self.rows(fx)[0], ('12 FILM 12', ''))
        other = PAGE_OBJECT
        fx.u.mem_write(other, bytes(0x30))
        fx.call(ROWS_BUILD, (other, 0))
        self.assertEqual(self.rows(fx)[0], ('12 FILM 12', ''))
        # Back up to the first screen.
        fx.call(ROWS_BUILD, (page, 0))
        self.assertEqual(self.rows(fx)[0], ('OFF', '*'))

    def test_color_record_roundtrip_and_legacy_conflict(self):
        from z30_extensions.features.photo import color_mode as cm, cloud_np3_ui as cloud
        from z30_extensions.host.config import CFG_CAMERA_PATH, pack_config, unpack_config
        files = {CFG_CAMERA_PATH: pack_config({pl.MAGIC: (2, 5, 0, 0), cloud.MAGIC: (0, 3, 0, 0)})}
        fx = self.fixture(files)
        np = self.report['features']['cloud_np3_control']
        lc, nc = self.control['state_offset'], np['state_offset']
        self.assertEqual((fx.word(lc), fx.word(nc), fx.word(nc + cm.LAST_CLOUD)), (5, 0, 3))
        self.assertEqual(fx.call(self.fn['plut_select'], (3,)), 0)  # unavailable
        self.assertEqual(fx.word(lc), 5)
        fx.set(nc, 4)
        self.assertEqual(fx.call(int(np['functions']['np3_save'], 16) & ~1), 1)
        self.assertEqual((fx.word(lc), fx.word(nc)), (0, 4))
        record = unpack_config(files[CFG_CAMERA_PATH])[cm.TAG]
        self.assertEqual(record[:3], (cm.CLOUD, 5, 4))
        self.assertEqual(record[3] & 255, 2)
        fx = self.fixture(files)
        self.assertEqual((fx.word(lc), fx.word(nc), fx.word(nc + cm.PC)), (0, 4, 1))
        self.assertEqual(fx.call(self.fn['plut_set_strength'], (3,)), 0)
        self.assertEqual(fx.word(lc + pl.STRENGTH), 2)
        fx.call(self.fn['plut_open'])
        self.assertEqual(self.window(fx), (3, 0))
        self.assertEqual(self.rows(fx)[0], ('OFF', '*'))
        self.act(fx, 2)
        fx = self.fixture(files)
        self.assertEqual((fx.word(lc), fx.word(nc), fx.word(nc + cm.LAST_CLOUD)), (2, 0, 4))
        self.assertEqual(fx.call(self.fn['plut_select'], (0,)), 1)
        fx = self.fixture(files)
        self.assertEqual((fx.word(lc), fx.word(nc), fx.word(lc + pl.LAST_LUT)), (0, 0, 2))

    def test_failed_lut_load_restores_cloud_after_reboot(self):
        from z30_extensions.features.photo import color_mode as cm
        fx = self.fixture()
        np = self.report['features']['cloud_np3_control']
        nc = np['state_offset']
        lc = self.control['state_offset']
        fx.set(nc, 4)
        self.assertEqual(fx.call(int(np['functions']['np3_save'], 16) & ~1), 1)
        self.assertEqual(fx.call(self.fn['plut_select'], (5,)), 1)
        fx = self.fixture(fx.files)
        self.assertEqual((fx.word(lc), fx.word(nc), fx.word(nc + cm.PREVIOUS)), (5, 0, 20))
        core = struct.unpack('<I', fx.u.mem_read(int(np['core_cell'], 16), 4))[0]
        for entry, result in ((12, 4), (4, 1)):
            fx.u.hook_add(UC_HOOK_CODE, lambda uc, a, size, d, v=result: fx.ret(v),
                          begin=core + entry, end=core + entry)
        fx.set(lc + pl.FAILED_SLOT, 5)
        fx.call(int(self.report['features']['cloud_np3']['recovery'], 16) & ~1)
        self.assertEqual((fx.word(lc), fx.word(nc)), (0, 4))
        fx = self.fixture(fx.files)
        self.assertEqual((fx.word(lc), fx.word(nc), fx.word(nc + cm.PREVIOUS)), (0, 4, 0))

    def test_idle_recovery_ignores_stale_failure(self):
        fx = self.fixture({})
        for slot in (5, 7):
            self.assertEqual(fx.call(self.fn['plut_select'], (slot,)), 1)
        recovery = int(self.report['features']['cloud_np3']['recovery'], 16) & ~1
        failed = self.control['state_offset'] + pl.FAILED_SLOT
        fx.set(failed, 5)
        fx.call(recovery)
        self.assertEqual(self.slot(fx), 7)
        fx.set(failed, 7)
        fx.call(recovery)
        self.assertEqual(self.slot(fx), 5)
        self.assertEqual(self.slot(self.fixture(fx.files)), 5)

    def test_strength_row_follows_lut_and_blocks_open_when_off(self):
        from z30_extensions.features.photo import photo_lut_strength_ui as strength
        fx = self.fixture()
        u = fx.u
        page, header, row = PAGE_OBJECT, PAGE_OBJECT + 64, PAGE_OBJECT + 96
        u.mem_write(page + 36, struct.pack('<II', 1, header))
        u.mem_write(header + 12, struct.pack('<3I', row, 0, 1))
        u.mem_write(row, struct.pack('<6I', strength.PAGE.ROOT_SLOT, 0, 0, 0, 0, strength.PAGE.CURRENT_SLOT))
        enabled = []
        for addr, value in ((self.framework['labels'], 0), (self.framework['text_bind'], 0),
                            (0x1045745E, 11), (0x104574A8, 12), (0x10454210, 0)):
            u.hook_add(UC_HOOK_CODE, lambda uc, a, size, d, value=value: fx.ret(value), begin=addr, end=addr)

        def record(uc, addr, size, data):
            enabled.append((uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)))
            fx.ret(0)
        u.hook_add(UC_HOOK_CODE, record, begin=0x1045469E, end=0x1045469E)
        control = self.report['features']['photo_lut_strength_control']
        open_strength = int(control['functions']['plutst_open'], 16) & ~1
        for slot in (0, 5, 0):
            fx.set(self.control['state_offset'], slot)
            enabled.clear()
            fx.call(self.framework['render'], (page,))
            self.assertEqual(enabled, [(11, int(bool(slot))), (12, int(bool(slot)))])
            fx.log.clear()
            fx.call(open_strength)
            self.assertEqual(bool(fx.log), bool(slot))

    def test_stock_navigation_kept(self):
        self.assertNotIn('plut_up', self.fn)
        self.assertNotIn('plut_down', self.fn)

    def test_choose_and_reopen(self):
        files = {}
        fx = self.fixture(files)
        fx.call(self.fn['plut_open'])
        self.act(fx, 10)                                # 16 FILM 16
        self.assertEqual((self.slot(fx), fx.log), (16, [('preview', 16), 'return']))
        self.assertTrue(files)
        self.act(fx, 11)                                # past the list: nothing chosen
        self.assertEqual(self.slot(fx), 16)
        # Reopened: on the 8-row screen holding LUT 16 (first=8, cursor=2), focused and marked.
        fx.log = []
        fx.call(self.fn['plut_open'])
        self.assertEqual(self.window(fx), (2, 8))
        self.assertEqual(self.rows(fx)[:3], [('12 FILM 12', ''), ('14 FILM 14', ''), ('16 FILM 16', '*')])
        self.assertEqual(self.rows(fx)[3:], [('', '')] * 5)
        self.assertEqual(fx.log[-1][0], 'focus')
        self.act(fx, 0)                                 # back to OFF
        self.assertEqual((self.slot(fx), fx.log), (0, [('preview', 0), 'return']))

    def test_fast_lut_is_global_and_only_published_after_save(self):
        from z30_extensions.features.menu.layout import RESULT

        files = {}
        fx = self.fixture(files)
        control = self.report['features']['fast_lut_control']
        offset = control['state_offset']
        action = int(control['functions']['fastlut_action'], 16) & ~1
        self.assertEqual(fx.word(offset), 0)
        fx.u.mem_write(PAGE_OBJECT + 22, struct.pack('<2H', 1, 0))
        fx.call(action, (PAGE_OBJECT,))
        self.assertEqual((fx.word(offset), self.slot(fx)), (1, 0))
        fx.call(self.fn['plut_select'], (5,))
        fx.call(self.fn['plut_set_strength'], (2,))
        fx = self.fixture(files)
        self.assertEqual((fx.word(offset), self.slot(fx), fx.word(self.control['state_offset'] + pl.STRENGTH)),
                         (1, 5, 2))

        during = []

        def saving(uc, addr, size, data):
            during.append(fx.word(offset))
            if len(during) == 1:
                fx.ret(0)
        addr = self.framework['cfg_write']
        fx.u.hook_add(UC_HOOK_CODE, saving, begin=addr, end=addr)
        addr = self.framework['show_error']
        fx.u.hook_add(UC_HOOK_CODE, lambda *_: fx.ret(0), begin=addr, end=addr)
        fx.u.mem_write(PAGE_OBJECT + 22, bytes(4))
        fx.call(action, (PAGE_OBJECT,))
        self.assertEqual((fx.word(offset), self.fixture(files).word(offset)), (1, 1))
        self.assertEqual(fx.word(RESULT), 8)
        fx.call(action, (PAGE_OBJECT,))
        self.assertEqual(during, [1, 1])
        self.assertEqual(fx.word(RESULT), 0)
        self.assertEqual((fx.word(offset), self.fixture(files).word(offset)), (0, 0))

    def test_strength_only_visible_after_successful_save(self):
        files = {}
        fx = self.fixture(files)
        state = self.control['state_offset']
        fx.set(state, 1)
        pending = []

        def saving(uc, addr, size, data):
            pending.append((fx.word(state + pl.STRENGTH), fx.word(state + pl.PENDING)))
            if len(pending) == 1:
                fx.ret(0)

        addr = self.fn['plut_save']
        fx.u.hook_add(UC_HOOK_CODE, saving, begin=addr, end=addr)
        self.assertEqual(fx.call(self.fn['plut_set_strength'], (3,)), 0)
        self.assertEqual(fx.word(state + pl.STRENGTH), 0)
        self.assertEqual(fx.word(state + pl.PENDING), 0)
        self.assertEqual(fx.log, [])
        control = self.report['features']['photo_lut_strength_control']
        fx.u.mem_write(PAGE_OBJECT + 22, struct.pack('<2H', 2, 0))
        fx.call(int(control['functions']['plutst_action'], 16) & ~1, (PAGE_OBJECT,))
        self.assertEqual(pending, [(0, 4 << 8), (0, 3 << 8)])
        self.assertEqual(fx.log, [('preview', 1), 'return'])
        self.assertEqual(fx.word(state + pl.PENDING), 0)
        self.assertEqual(fx.word(state + pl.STRENGTH), 2)
        self.assertEqual(self.fixture(files).word(state + pl.STRENGTH), 2)

    def test_failed_save_keeps_the_previous_lut(self):
        """#93: the slot stayed changed with no preview, so captures used another LUT than shown."""
        fx = self.fixture({})
        failing = []

        def save():
            if failing:
                fx.log.append('save failed')
                fx.ret(0)
        # Hooks go in before the first run: Unicorn does not hook blocks already translated.
        fx.u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: save(), begin=self.fn['plut_save'], end=self.fn['plut_save'])
        fx.u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.log.append('error'), fx.ret(0)),
                      begin=self.framework['show_error'], end=self.framework['show_error'])
        fx.call(self.fn['plut_open'])
        self.act(fx, 1)                                 # 01 FILM 1, saved
        self.assertEqual((self.slot(fx), fx.log), (1, [('preview', 1), 'return']))
        failing.append(1)
        self.act(fx, 10)                                # 16 FILM 16, the save fails
        self.assertEqual((self.slot(fx), fx.log), (1, ['save failed', 'error']))


if __name__ == '__main__':
    unittest.main()
