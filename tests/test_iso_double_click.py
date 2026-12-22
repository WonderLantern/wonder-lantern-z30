# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""iso-double-click (v100): a double press of the ISO button toggles Auto ISO (photo 0x509,
movie 0xC08). Presets, slots, and the shooting task's switch dequeue run in Unicorn on the
patched image: the wrapped 0x102F1412 must hand back the same entry as stock, and the
gesture must toggle only for two short presses on the shooting screen.
"""
import re
import struct
import unittest
from pathlib import Path

from z30_extensions.build import build, resolve_presets, FULL_FEATURES
from z30_extensions.features.photo import iso_double_click as idc
from z30_extensions.features.photo import iso_double_click_ui as idu
from z30_extensions.platform.z30_120 import BASE, SCATTER

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6,
                                   UC_ARM_REG_R7, UC_ARM_REG_R8, UC_ARM_REG_SP, UC_ARM_REG_PC, UC_ARM_REG_LR,
                                   UC_ARM_REG_CPSR)
except ImportError:  # pragma: no cover
    Uc = None


class PresetTest(unittest.TestCase):
    def test_in_full_and_not_in_card_builds(self):
        self.assertIn('iso-double-click', FULL_FEATURES)
        self.assertIn('iso-double-click', resolve_presets('full')[1])

    def test_slots_are_owned_and_free(self):
        from z30_extensions.features.menu.slots import BLOCKS, HIGH_BLOCKS, STOCK_SLOTS, shared_choice
        from z30_extensions.features.photo import af_tracker_ui as aft, level_ui as lvl
        # own: root label and current value; shared with Enhanced AF-C: title, labels, marks
        own = {BLOCKS['isodbl_root'][0], BLOCKS['isodbl_value'][0]}
        self.assertEqual({idu.ROOT_SLOT, idu.CURRENT_SLOT}, own)
        self.assertEqual((idu.TITLE_SLOT, idu.LABEL_SLOT, idu.MARK_SLOT), shared_choice('isodbl'))
        self.assertEqual((aft.TITLE_SLOT, aft.LABEL_SLOT, aft.MARK_SLOT), shared_choice('aftrk'))
        self.assertEqual((lvl.TITLE_SLOT, lvl.LABEL_SLOT, lvl.MARK_SLOT), shared_choice('level'))
        roots = {aft.ROOT_SLOT, aft.CURRENT_SLOT, lvl.ROOT_SLOT, lvl.CURRENT_SLOT}
        self.assertFalse(own & roots)
        shared = {idu.TITLE_SLOT, *range(idu.LABEL_SLOT, idu.LABEL_SLOT + 2), *range(idu.MARK_SLOT, idu.MARK_SLOT + 2)}
        self.assertFalse(shared & (own | roots))
        self.assertFalse(STOCK_SLOTS & own)

    def test_shared_pages_write_their_labels_when_opened(self):
        import inspect
        from z30_extensions.features.photo import af_tracker_ui as aft, level_ui as lvl
        for mod, key in ((idu, 'isodbl'), (aft, 'aftrk'), (lvl, 'level')):
            src = inspect.getsource(mod.prepare)
            # Opening the page ensures the state block exists, then writes the shared title / labels / marks ...
            open_src = re.search(rf"codes\['{key}_open'\] = f'''(.*?)'''", src, re.S).group(1)
            self.assertLess(open_src.index("{call('ensure')}"), open_src.index(f"{{call('{key}_page_labels')}}"), key)
            self.assertLess(open_src.index(f"{{call('{key}_page_labels')}}"), open_src.index('0x1045f732'), key)
            # ... and the framework refresh (every page's {key}_labels) leaves them alone (v106: the
            # level page showed ISO x2's choices because the refresh ended with isodbl_labels).
            refresh = re.search(rf"codes\['{key}_labels'\] = f'''(.*?)'''", src, re.S).group(1)
            for slot in ('TITLE_SLOT', 'LABEL_SLOT', 'MARK_SLOT'):
                self.assertNotIn(slot, refresh, (key, slot))

    def test_photo_category_row(self):
        from z30_extensions.features.menu.framework import CATEGORIES
        self.assertIn('isodbl', dict((k, m) for k, _, m in CATEGORIES)['photo'])


STOP, STACK, CELL = 0x30000000, 0x2000F000, 0x20004000
RING, READ_INDEX = 0xC2008EA0, 0xC182004D
LOCK_CALLS = (0x1021CD56, 0x1021CD38, 0x1021CE24)


class Machine:
    def __init__(self, image, get=None, choice=None):
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(BASE, (len(image) + 0xFFFF) & ~0xFFFF)
        uc.mem_write(BASE, image)
        uc.mem_map(0xC1800000, 0x900000)
        source, destination, size, _ = SCATTER
        uc.mem_write(destination, image[source - BASE:source - BASE + size])
        uc.mem_map(0x20000000, 0x10000)
        uc.mem_map(STOP, 0x1000)
        self.stubs = {idc.GET: 'get', idc.SET: 'set', idc.LOCKED: 'locked',
                      **{a: 'lock' for a in LOCK_CALLS}}
        if get:
            self.stubs.update({get: 'isodbl_get', choice: 'isodbl_choice'})
        self.settings, self.calls, self.cell, self.locked = {}, [], CELL, 0
        uc.hook_add(UC_HOOK_CODE, self.hook)

    def hook(self, uc, address, size, _):
        if address == STOP:
            uc.emu_stop()
            return
        name = self.stubs.get(address)
        if name is None:
            return
        r0, r1 = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
        result = 0
        if name == 'get':
            result = self.settings.get(r0, 0)
        elif name == 'set':
            self.settings[r0] = r1
            self.calls.append(('set', r0, r1))
        elif name == 'locked':
            self.calls.append(('locked', r0, r1))
            result = self.locked
        elif name == 'lock':
            result = 1
        elif name == 'isodbl_get':
            result = self.cell
        elif name == 'isodbl_choice':
            self.calls.append(('choice',))
            self.cell = CELL
        uc.reg_write(UC_ARM_REG_R0, result)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def screen(self, ui=0, movie=0, ms=0):
        self.uc.mem_write(idc.UI_STATE, bytes([ui]))
        self.uc.mem_write(idc.SHOOT_STATE + 0x44, bytes([movie]))
        self.uc.mem_write(idc.MS_CLOCK, struct.pack('<I', ms))

    def message(self, ms, iso=None, changed=None, dial=0, mode=0, kind=0):
        """Queue one switch message and take it with 0x102F1412(mode); returns the entry."""
        uc = self.uc
        index = uc.mem_read(READ_INDEX, 1)[0] & 0xF
        entry = RING + index * 0x190
        body = bytearray(0x190)
        struct.pack_into('<I', body, 0, kind)
        if iso is not None:
            struct.pack_into('<I', body, idc.DOWN, idc.ISO_MASK if iso else 0)
            struct.pack_into('<I', body, idc.CHANGED, idc.ISO_MASK if changed is None or changed else 0)
        struct.pack_into('<I', body, 0x54, dial)
        uc.mem_write(entry, bytes(body))
        uc.mem_write(idc.MS_CLOCK, struct.pack('<I', ms))
        uc.reg_write(UC_ARM_REG_CPSR, 0x30)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        for reg, value in ((UC_ARM_REG_R4, 0x4444), (UC_ARM_REG_R5, 0x5555), (UC_ARM_REG_R6, 0x6666),
                           (UC_ARM_REG_R7, 0x7777), (UC_ARM_REG_R8, 0x8888)):
            uc.reg_write(reg, value)
        uc.reg_write(UC_ARM_REG_R0, mode)
        uc.emu_start(idc.DEQUEUE | 1, STOP, count=20000)
        if uc.reg_read(UC_ARM_REG_PC) != STOP or uc.reg_read(UC_ARM_REG_SP) != STACK:
            raise AssertionError('Dequeue did not return with a balanced stack')
        if tuple(uc.reg_read(r) for r in (UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8)) \
                != (0x4444, 0x5555, 0x6666, 0x7777, 0x8888):
            raise AssertionError('Callee-saved registers changed')
        return uc.reg_read(UC_ARM_REG_R0), entry

    def tap(self, at, length=100):
        self.message(at, iso=1)
        self.message(at + length, iso=0)

    def sets(self):
        return [c for c in self.calls if c[0] == 'set']


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class GestureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['iso-double-click'])
        functions = cls.report['features']['iso_double_click_control']['functions']
        cls.get = int(functions['isodbl_get'], 16) & ~1
        cls.choice = int(functions['isodbl_choice'], 16) & ~1

    def machine(self, row=0, photo_auto=0, movie_auto=0):
        m = Machine(self.image, self.get, self.choice)
        m.uc.mem_write(CELL, struct.pack('<8I', row, 0, 0, 0, 0, 0, 0, 0))
        m.settings = {idc.PHOTO_AUTO_ISO: photo_auto, idc.MOVIE_AUTO_ISO: movie_auto}
        m.screen()
        return m

    def test_report(self):
        feature = self.report['features']['iso_double_click']
        self.assertEqual(feature['dequeue_hook'], '0x102f1412')
        self.assertEqual(feature['setting_ids'], {'photo': '0x509', 'movie_m': '0xc08'})

    def test_dequeue_returns_the_stock_entry(self):
        stock, patched = Machine(self.stock), self.machine()
        for m in (stock, patched):
            m.screen()
        for mode in (0, 0, 0, 1, 2, 3, 0):
            a, b = stock.message(10, iso=1, mode=mode), patched.message(10, iso=1, mode=mode)
            self.assertEqual(a, b)
        self.assertEqual(stock.uc.mem_read(READ_INDEX - 1, 2), patched.uc.mem_read(READ_INDEX - 1, 2))

    def test_double_press_toggles_photo_auto_iso(self):
        m = self.machine(photo_auto=0)
        m.tap(1000)
        self.assertEqual(m.sets(), [])
        m.message(1250, iso=1)
        self.assertEqual(m.sets(), [('set', 0x509, 1)])
        self.assertIn(('locked', idc.AUTO_ISO_ITEM, 0), m.calls)
        m.message(1350, iso=0)
        m.tap(3000)
        m.message(3200, iso=1)
        self.assertEqual(m.sets(), [('set', 0x509, 1), ('set', 0x509, 0)])

    def test_movie_toggles_movie_auto_iso(self):
        m = self.machine(movie_auto=1)
        m.screen(movie=1)
        m.tap(1000)
        m.message(1300, iso=1)
        self.assertEqual(m.sets(), [('set', 0xC08, 0)])
        self.assertFalse([c for c in m.calls if c[0] == 'locked'])

    def test_press_only_messages_also_pair(self):
        m = self.machine()
        m.message(1000, iso=1)
        m.message(1200, iso=1, changed=1)
        self.assertEqual(m.sets(), [('set', 0x509, 1)])

    def test_slow_held_dial_disabled_locked_or_off_screen_do_nothing(self):
        cases = []
        m = self.machine(); m.tap(1000); m.message(1000 + 100 + idc.PAIR_MS, iso=1); cases.append(m)
        m = self.machine(); m.tap(1000, length=idc.TAP_MS + 50); m.message(1000 + idc.TAP_MS + 100, iso=1); cases.append(m)
        m = self.machine(); m.tap(1000); m.message(1150, dial=1); m.message(1200, iso=1); cases.append(m)
        m = self.machine(row=idu.DISABLE); m.tap(1000); m.message(1200, iso=1); cases.append(m)
        m = self.machine(); m.locked = 1; m.tap(1000); m.message(1200, iso=1); cases.append(m)
        m = self.machine(); m.screen(ui=3); m.tap(1000); m.message(1200, iso=1, ); cases.append(m)
        m = self.machine(); m.message(1000, iso=1, mode=1); m.message(1100, iso=0, mode=1); m.message(1200, iso=1); cases.append(m)
        m = self.machine(); m.tap(1000); m.message(1200, iso=1, kind=1); cases.append(m)
        for i, m in enumerate(cases):
            self.assertEqual(m.sets(), [], i)

    def test_third_press_starts_a_new_pair(self):
        m = self.machine()
        m.tap(1000); m.tap(1200); m.tap(1400)
        self.assertEqual(len(m.sets()), 1)
        m.message(1600, iso=1)
        self.assertEqual(len(m.sets()), 2)

    def test_no_state_block_asks_ensure_once(self):
        m = self.machine()
        m.cell = 0
        m.message(1000, iso=1)                       # still booting: never creates the menu block
        self.assertNotIn(('choice',), m.calls)
        m.message(idc.CREATE_AFTER_MS + 100, iso=1)  # UI_SERVICE_PHASE still 0: still deferred
        self.assertNotIn(('choice',), m.calls)
        m.uc.mem_write(idc.UI_SERVICE_PHASE, bytes([1]))
        m.message(idc.CREATE_AFTER_MS + 200, iso=1)
        self.assertIn(('choice',), m.calls)


if __name__ == '__main__':
    unittest.main()
