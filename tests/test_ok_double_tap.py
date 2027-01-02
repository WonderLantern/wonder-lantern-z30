# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""ok-double-tap: a double press of the OK button returns the camera to P while Hyper P
is armed. The presets, the Hyper P / ISO-double-click exclusivity, the slots, the category row
and the config tag are checked in plain Python; the gesture runs in Unicorn on the patched
image: the wrapped 0x102F1412 must hand back the same entry as stock, and the reset to P must
fire only for two short presses on the shooting screen with Hyper P armed. The persisted
Off / On record runs through the real save / restore code against the fixture's SD model: a
fresh camera defaults to Off, a saved choice survives the next boot, and a corrupt or
out-of-range record restores Off.
"""

import struct
import unittest
from pathlib import Path

from z30_extensions.build import EXPERIMENTAL_FEATURES, FULL_FEATURES, MENU_FEATURES, PRESETS, build, resolve_presets
from z30_extensions.features.photo import ok_double_tap as odt
from z30_extensions.features.photo import ok_double_tap_ui as odu
from z30_extensions.host.config import CFG_CAMERA_PATH, KNOWN_TAGS, pack_config, unpack_config
from z30_extensions.platform.z30_120 import BASE, SCATTER

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R4,
        UC_ARM_REG_R5,
        UC_ARM_REG_R6,
        UC_ARM_REG_R7,
        UC_ARM_REG_R8,
        UC_ARM_REG_SP,
        UC_ARM_REG_PC,
        UC_ARM_REG_LR,
        UC_ARM_REG_CPSR,
    )
except ImportError:  # pragma: no cover
    Uc = None


class PresetTest(unittest.TestCase):
    def test_in_presets_and_menu_features(self):
        self.assertIn('ok-double-tap', PRESETS)
        self.assertIn('ok-double-tap', MENU_FEATURES)
        self.assertEqual(resolve_presets(['hyper-p', 'ok-double-tap'])[1], ['hyper-p', 'ok-double-tap'])
        self.assertEqual(resolve_presets(['ok-double-tap', 'ok-double-tap'])[1], ['ok-double-tap'])

    def test_experimental_and_out_of_full(self):
        self.assertIn('ok-double-tap', EXPERIMENTAL_FEATURES)
        self.assertNotIn('ok-double-tap', FULL_FEATURES)
        self.assertNotIn('ok-double-tap', resolve_presets('full')[1])

    def test_needs_hyper_p(self):
        with self.assertRaises(ValueError):
            build(_stock(), ['ok-double-tap'])

    def test_exclusive_with_iso_double_click(self):
        with self.assertRaises(ValueError):
            build(_stock(), ['hyper-p', 'ok-double-tap', 'iso-double-click'])

    def test_slots_are_owned_and_free(self):
        from z30_extensions.features.menu.slots import BLOCKS, SHARED_POOLS, STOCK_SLOTS
        from z30_extensions.features.photo import hyperp_ui as hpu

        own = {BLOCKS['okdt'][0], BLOCKS['okdt'][0] + 1}
        self.assertEqual({odu.PAGE.ROOT_SLOT, odu.PAGE.CURRENT_SLOT}, own)
        self.assertFalse(STOCK_SLOTS & own)
        self.assertFalse(own & {hpu.PAGE.ROOT_SLOT, hpu.PAGE.CURRENT_SLOT})
        shared = {odu.PAGE.TITLE_SLOT, *odu.PAGE.LABEL_SLOTS, *odu.PAGE.MARK_SLOTS}
        self.assertLessEqual(shared, set(SHARED_POOLS['page_rows']['slots']))

    def test_photo_category_row(self):
        from z30_extensions.features.menu.framework import CATEGORIES

        self.assertIn('okdt', dict((k, m) for k, _, m in CATEGORIES)['photo'])

    def test_config_tag_is_known(self):
        self.assertEqual(KNOWN_TAGS[odu.MAGIC], 'ok-double-tap')
        self.assertEqual((odu.OFF, odu.ON, odu.DEFAULT), (0, 1, 0))

    def test_page_index_is_free(self):
        # 1004 Hyper P; the next free index is this page.
        self.assertEqual(odu.PAGE_INDEX, 1005)


STOP, STACK, CELL = 0x30000000, 0x2000F000, 0x20004000
RING, READ_INDEX = 0xC2008EA0, 0xC182004D
LOCK_CALLS = (0x1021CD56, 0x1021CD38, 0x1021CE24)


def _stock():
    from z30_extensions.container import extract_eg

    return extract_eg(SOURCE.read_bytes())


class Machine:
    def __init__(self, image, get=None, choice=None, hyperp_choice=None):
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(BASE, (len(image) + 0xFFFF) & ~0xFFFF)
        uc.mem_write(BASE, image)
        uc.mem_map(0xC1800000, 0x900000)
        source, destination, size, _ = SCATTER
        uc.mem_write(destination, image[source - BASE : source - BASE + size])
        uc.mem_map(0x20000000, 0x10000)
        uc.mem_map(STOP, 0x1000)
        self.stubs = {odt.GET: 'get', odt.SET: 'set', **{a: 'lock' for a in LOCK_CALLS}}
        if get:
            self.stubs.update({get: 'okdt_get', choice: 'okdt_choice', hyperp_choice: 'hyperp_choice'})
        self.settings, self.calls, self.cell, self.hyperp = {}, [], CELL, 0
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
        elif name == 'lock':
            result = 1
        elif name == 'okdt_get':
            result = self.cell
        elif name == 'okdt_choice':
            self.calls.append(('choice',))
            self.cell = CELL
        elif name == 'hyperp_choice':
            self.calls.append(('hyperp_choice',))
            result = self.hyperp
        uc.reg_write(UC_ARM_REG_R0, result)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def screen(self, ui=0, movie=0, ms=0):
        self.uc.mem_write(odt.UI_STATE, bytes([ui]))
        self.uc.mem_write(odt.SHOOT_STATE + 0x44, bytes([movie]))
        self.uc.mem_write(odt.MS_CLOCK, struct.pack('<I', ms))

    def message(self, ms, ok=None, changed=None, dial=0, mode=0, kind=0):
        """Queue one switch message and take it with 0x102F1412(mode); returns the entry."""
        uc = self.uc
        index = uc.mem_read(READ_INDEX, 1)[0] & 0xF
        entry = RING + index * 0x190
        body = bytearray(0x190)
        struct.pack_into('<I', body, 0, kind)
        if ok is not None:
            struct.pack_into('<I', body, odt.DOWN, odt.OK_MASK if ok else 0)
            struct.pack_into('<I', body, odt.CHANGED, odt.OK_MASK if changed is None or changed else 0)
        struct.pack_into('<I', body, 0x54, dial)
        uc.mem_write(entry, bytes(body))
        uc.mem_write(odt.MS_CLOCK, struct.pack('<I', ms))
        uc.reg_write(UC_ARM_REG_CPSR, 0x30)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        for reg, value in (
            (UC_ARM_REG_R4, 0x4444),
            (UC_ARM_REG_R5, 0x5555),
            (UC_ARM_REG_R6, 0x6666),
            (UC_ARM_REG_R7, 0x7777),
            (UC_ARM_REG_R8, 0x8888),
        ):
            uc.reg_write(reg, value)
        uc.reg_write(UC_ARM_REG_R0, mode)
        uc.emu_start(odt.DEQUEUE | 1, STOP, count=20000)
        if uc.reg_read(UC_ARM_REG_PC) != STOP or uc.reg_read(UC_ARM_REG_SP) != STACK:
            raise AssertionError('Dequeue did not return with a balanced stack')
        if tuple(
            uc.reg_read(r) for r in (UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8)
        ) != (0x4444, 0x5555, 0x6666, 0x7777, 0x8888):
            raise AssertionError('Callee-saved registers changed')
        return uc.reg_read(UC_ARM_REG_R0), entry

    def tap(self, at, length=100):
        self.message(at, ok=1)
        self.message(at + length, ok=0)

    def sets(self):
        return [c for c in self.calls if c[0] == 'set']


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class GestureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = _stock()
        cls.image, cls.report = build(cls.stock, ['hyper-p', 'ok-double-tap'])
        functions = cls.report['features']['ok_double_tap_control']['functions']
        cls.get = int(functions['okdt_get'], 16) & ~1
        cls.choice = int(functions['okdt_choice'], 16) & ~1
        cls.hyperp_choice = int(cls.report['features']['hyperp_control']['functions']['hyperp_choice'], 16) & ~1

    def machine(self, row=odu.ON, ui_mode=odt.UI_MODE_P, ae_mode=2, hyperp=0):
        m = Machine(self.image, self.get, self.choice, self.hyperp_choice)
        m.uc.mem_write(CELL, struct.pack('<8I', row, 0, 0, 0, 0, 0, 0, 0))
        m.settings = {odt.UI_MODE: ui_mode, odt.AE_MODE: ae_mode}
        m.hyperp = hyperp
        m.screen()
        return m

    def test_report(self):
        feature = self.report['features']['ok_double_tap']
        self.assertEqual(feature['dequeue_hook'], '0x102f1412')
        self.assertEqual(feature['action'], 'setting 0 := P (0)')
        self.assertEqual((feature['tap_ms'], feature['pair_ms']), (300, 350))

    def test_dequeue_returns_the_stock_entry(self):
        stock, patched = Machine(self.stock), self.machine()
        for m in (stock, patched):
            m.screen()
        for mode in (0, 0, 0, 1, 2, 3, 0):
            a, b = stock.message(10, ok=1, mode=mode), patched.message(10, ok=1, mode=mode)
            self.assertEqual(a, b)
        self.assertEqual(stock.uc.mem_read(READ_INDEX - 1, 2), patched.uc.mem_read(READ_INDEX - 1, 2))

    def test_double_press_returns_to_p(self):
        m = self.machine(ae_mode=2)  # Hyper P pinned the mode to A
        m.tap(1000)
        self.assertEqual(m.sets(), [])
        m.message(1200, ok=1)  # second press 200 ms after the first
        self.assertEqual(m.sets(), [('set', 0, 0)])

    def test_pair_window_boundaries(self):
        # delta <= PAIR_MS pairs; 351 ms does not.
        for delta, pairs in ((349, True), (350, True), (351, False)):
            m = self.machine()
            m.message(1000, ok=1)
            m.message(1000 + delta, ok=1)
            self.assertEqual(len(m.sets()), 1 if pairs else 0, delta)

    def test_slow_held_dial_or_off_screen_do_nothing(self):
        cases = []
        m = self.machine()
        m.tap(1000)
        m.message(1000 + 100 + odt.PAIR_MS, ok=1)
        cases.append(m)  # too slow
        m = self.machine()
        m.tap(1000, length=odt.TAP_MS + 50)
        m.message(1000 + odt.TAP_MS + 100, ok=1)
        cases.append(m)  # held
        m = self.machine()
        m.tap(1000)
        m.message(1150, dial=1)
        m.message(1200, ok=1)
        cases.append(m)  # dial cancels
        m = self.machine(row=odu.OFF)
        m.tap(1000)
        m.message(1200, ok=1)
        cases.append(m)  # row Off
        m = self.machine()
        m.screen(ui=3)
        m.tap(1000)
        m.message(1200, ok=1)
        cases.append(m)  # not shooting
        m = self.machine()
        m.screen(movie=1)
        m.tap(1000)
        m.message(1200, ok=1)
        cases.append(m)  # movie
        m = self.machine(hyperp=1)
        m.tap(1000)
        m.message(1200, ok=1)
        cases.append(m)  # Hyper P off
        m = self.machine(ui_mode=0x1E)
        m.tap(1000)
        m.message(1200, ok=1)
        cases.append(m)  # mode dial not P
        m = self.machine(ae_mode=0)
        m.tap(1000)
        m.message(1200, ok=1)
        cases.append(m)  # already P
        m = self.machine(ae_mode=3)
        m.tap(1000)
        m.message(1200, ok=1)
        cases.append(m)  # M, not pinned
        m = self.machine()
        m.message(1000, ok=1, mode=1)
        m.message(1100, ok=0, mode=1)
        m.message(1200, ok=1)
        cases.append(m)  # dequeue mode 1
        m = self.machine()
        m.tap(1000)
        m.message(1200, ok=1, kind=1)
        cases.append(m)  # other message kind
        for i, m in enumerate(cases):
            self.assertEqual(m.sets(), [], i)

    def test_a_new_pair_fires_after_hyperp_re_pins(self):
        # The reset is idempotent and gated on the AE mode being S or A, so once the mode is
        # back at P a further double press does nothing; a dial turn that pins S again (Hyper P)
        # lets the next pair fire. This also pins that the phase resets after each pair.
        m = self.machine(ae_mode=2)
        m.tap(1000)
        m.message(1200, ok=1)  # first pair -> reset to P
        self.assertEqual(m.sets(), [('set', 0, 0)])
        m.message(1300, ok=0)  # release of the second press
        m.settings[odt.AE_MODE] = 1  # a dial turn pins S again
        m.tap(1500)
        m.message(1700, ok=1)  # second pair -> reset to P again
        self.assertEqual(len(m.sets()), 2)

    def test_no_state_block_asks_ensure_once(self):
        m = self.machine()
        m.cell = 0
        m.message(1000, ok=1)  # still booting: never creates the menu block
        self.assertNotIn(('choice',), m.calls)
        m.message(odt.CREATE_AFTER_MS + 100, ok=1)  # UI_SERVICE_PHASE still 0: still deferred
        self.assertNotIn(('choice',), m.calls)
        m.uc.mem_write(odt.UI_SERVICE_PHASE, bytes([1]))
        m.message(odt.CREATE_AFTER_MS + 200, ok=1)
        self.assertIn(('choice',), m.calls)


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class PersistenceTest(unittest.TestCase):
    """The Off / On choice persists in Z30/WL.CFG (tag OKT1). The real save / restore
    Thumb-2 code runs against the fixture's SD model: a fresh camera defaults to Off, a saved
    choice survives the next power cycle, and a corrupt or out-of-range record restores Off."""

    @classmethod
    def setUpClass(cls):
        import sys

        tools = str(ROOT / 'tools')
        if tools not in sys.path:
            sys.path.insert(0, tools)
        cls.stock = _stock()
        cls.image, cls.report = build(cls.stock, ['hyper-p', 'ok-double-tap'])
        from verify_sound_settings import Fixture

        cls.Fixture = Fixture
        cls.ctrl = cls.report['features']['ok_double_tap_control']
        cls.state_offset = cls.ctrl['state_offset']
        cls.save = int(cls.ctrl['functions']['okdt_save'], 16)

    def fixture(self, files):
        return self.Fixture(self.stock, self.image, self.report, files)

    def test_fresh_state_defaults_to_off(self):
        self.assertEqual(self.fixture({}).word(self.state_offset), odu.OFF)

    def test_saved_choice_survives_the_next_power_cycle(self):
        files = {}
        fx = self.fixture(files)
        fx.set(self.state_offset, odu.ON)
        self.assertEqual(fx.call(self.save), 1)
        self.assertEqual(unpack_config(files[CFG_CAMERA_PATH])[odu.MAGIC], (0, odu.ON, 0, 0))
        self.assertEqual(self.fixture(files).word(self.state_offset), odu.ON)

    def test_corrupt_or_out_of_range_record_restores_the_default(self):
        good = pack_config({odu.MAGIC: (0, odu.ON, 0, 0)})
        corrupt = bytearray(good)
        corrupt[-1] ^= 0xFF  # break the record checksum
        for files in (
            {CFG_CAMERA_PATH: bytes(corrupt)},
            {CFG_CAMERA_PATH: pack_config({odu.MAGIC: (0, 7, 0, 0)})},  # no such option
            {CFG_CAMERA_PATH: pack_config({0xDEADBEEF: (0, odu.ON, 0, 0)})},
        ):
            self.assertEqual(self.fixture(files).word(self.state_offset), odu.OFF)


if __name__ == '__main__':
    unittest.main()
