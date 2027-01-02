# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""hyper-p: an On / Off row of the Photo category (Z30/WL.CFG tag WHP1) that gates the
two command-dial hooks. With the setting On, the dial dispatchers detour into hyper(), which
pins aperture (front dial) or shutter (rear dial) and resumes in the stock S/A/M branch; with
it Off, the detour reproduces the stock P-branch head it replaced and falls into the intact
program-shift code, so P behaves exactly as stock. The presets, slots, category row and config
tag are checked in plain Python; the On / Off routing of both dispatchers runs in Unicorn on
the patched image, jumping through the real hook sites with a controlled dial stack. The
persisted On / Off record runs through the real save / restore code against the fixture's SD
model: fresh defaults to On, a saved choice survives the next boot, and a corrupt or
out-of-range record restores On.
"""

import struct
import unittest
from pathlib import Path

from z30_extensions.build import EXPERIMENTAL_FEATURES, FULL_FEATURES, MENU_FEATURES, PRESETS, build, resolve_presets
from z30_extensions.features.photo import hyperp as hp
from z30_extensions.features.photo import hyperp_ui as hpu
from z30_extensions.host.config import CFG_CAMERA_PATH, pack_config, unpack_config
from z30_extensions.platform.z30_120 import BASE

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
        UC_ARM_REG_SP,
        UC_ARM_REG_PC,
        UC_ARM_REG_LR,
    )
except ImportError:  # pragma: no cover
    Uc = None


class PresetTest(unittest.TestCase):
    def test_in_presets_and_menu_features(self):
        self.assertIn('hyper-p', PRESETS)
        self.assertIn('hyper-p', MENU_FEATURES)
        self.assertEqual(resolve_presets('hyper-p')[1], ['hyper-p'])
        self.assertEqual(resolve_presets(['hyper-p', 'hyper-p'])[1], ['hyper-p'])

    def test_experimental_and_out_of_full(self):
        self.assertIn('hyper-p', EXPERIMENTAL_FEATURES)
        self.assertNotIn('hyper-p', FULL_FEATURES)
        self.assertNotIn('hyper-p', resolve_presets('full')[1])

    def test_slots_are_owned_and_free(self):
        from z30_extensions.features.menu.slots import BLOCKS, STOCK_SLOTS

        own = {BLOCKS['hyperp'][0], BLOCKS['hyperp'][0] + 1}
        self.assertEqual({hpu.PAGE.ROOT_SLOT, hpu.PAGE.CURRENT_SLOT}, own)
        self.assertFalse(STOCK_SLOTS & own)

    def test_photo_category_row(self):
        from z30_extensions.features.menu.framework import CATEGORIES

        self.assertIn('hyperp', dict((k, m) for k, _, m in CATEGORIES)['photo'])

    def test_config_tag_is_known(self):
        from z30_extensions.host.config import KNOWN_TAGS

        self.assertEqual(KNOWN_TAGS[hpu.MAGIC], 'hyper-p')
        self.assertEqual((hpu.ON, hpu.OFF, hpu.DEFAULT), (0, 1, 0))

    def test_page_index_is_free(self):
        # 1002 tone mode, 1003 mode-look memory; the next free index is this page.
        self.assertEqual(hpu.PAGE_INDEX, 1004)


STOP, STACK = 0x30000000, 0x20008000
# The resume points the detours jump to: the stock S/A/M branch (On), and the stock P-branch
# head targets (Off). Hooking them stops the run before any deeper dispatcher code executes.
RESUME = (hp.SAA, hp.EXIT_A, hp.PROG_A, hp.SAB, hp.EXIT_B)


class Machine:
    """A patched image with the dial callees stubbed, ready to run one dispatcher detour."""

    def __init__(self, image, choice, choice_addr):
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(BASE, (len(image) + 0xFFFF) & ~0xFFFF)
        uc.mem_write(BASE, image)
        uc.mem_map(0xC1800000, 0x900000)
        uc.mem_map(0x20000000, 0x10000)
        uc.mem_map(STOP, 0x1000)
        self.choice, self.settings, self.calls, self.stopped_at = choice, {}, [], None
        self.stubs = {
            hp.SWAP: 'swap',
            hp.GET: 'get',
            hp.SET: 'set',
            hp.PROGRAM_SHIFT: 'progshift',
            choice_addr & ~1: 'choice',
        }
        uc.hook_add(UC_HOOK_CODE, self.hook)

    def hook(self, uc, address, size, _):
        if address == STOP:
            uc.emu_stop()
            return
        if address in RESUME:
            self.stopped_at = address
            uc.emu_stop()
            return
        name = self.stubs.get(address)
        if name is None:
            return
        r0, r1 = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
        result = 0
        if name == 'swap':
            # hyper() swaps its private copy of the two deltas in place; a no-op keeps the
            # input order so the expected mode below is the plain front/rear mapping.
            self.calls.append(('swap',))
        elif name == 'get':
            self.calls.append(('get', r0))
            result = self.settings.get(r0, 0)
        elif name == 'set':
            self.calls.append(('set', r0, r1))
            self.settings[r0] = r1
        elif name == 'progshift':
            self.calls.append(('progshift', r0))
        elif name == 'choice':
            self.calls.append(('choice',))
            result = self.choice
        uc.reg_write(UC_ARM_REG_R0, result)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def run(self, site, deltas):
        """Jump through hook site `site` with the two dial deltas on the stack."""
        uc = self.uc
        uc.mem_write(STACK, struct.pack('<2I', *deltas))
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.reg_write(UC_ARM_REG_R6, hp.DIAL_SCALE)
        for reg, value in ((UC_ARM_REG_R4, 0x4444), (UC_ARM_REG_R5, 0x5555)):
            uc.reg_write(reg, value)
        uc.emu_start(site | 1, STOP, count=100000)
        if self.stopped_at not in RESUME:
            raise AssertionError(f'Detour from {hex(site)} reached no resume point')
        if tuple(uc.reg_read(r) for r in (UC_ARM_REG_R4, UC_ARM_REG_R5)) != (0x4444, 0x5555):
            raise AssertionError('Callee-saved registers changed')
        return self.stopped_at

    def kinds(self):
        return [c[0] for c in self.calls]


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class RoutingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg

        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['hyper-p'])
        feat = cls.report['features']['hyperp']
        cls.stub_a = int(feat['stub_a'], 16) & ~1
        cls.stub_b = int(feat['stub_b'], 16) & ~1
        cls.choice = int(cls.report['features']['hyperp_control']['functions']['hyperp_choice'], 16) & ~1

    def machine(self, on):
        return Machine(self.image, hpu.ON if on else hpu.OFF, self.choice)

    # -- the hook sites really are the jumps the report names ------------------------------
    def test_hook_sites_jump_to_the_stubs(self):
        # Dispatcher A: an 8-byte ldr-pc window whose literal is stub_a. Dispatcher B: the
        # 2-mod-4 trampoline whose literal is stub_b. Read the literals straight from the image.
        a_literal = struct.unpack('<I', self.image[hp.SITEA - BASE + 4 : hp.SITEA - BASE + 8])[0]
        self.assertEqual(a_literal, self.stub_a | 1)
        b_literal = struct.unpack('<I', self.image[hp.SITEB - BASE + 4 : hp.SITEB - BASE + 8])[0]
        self.assertEqual(b_literal, self.stub_b | 1)

    # -- dispatcher A (FUN_100842fc) -------------------------------------------------------
    # The stubbed swap keeps the input order, so hyper() pins mode 2 (A) when the second
    # delta [sp+4] moved and mode 1 (S) when only the first delta [sp] moved.
    def test_a_on_pins_the_mode_and_resumes_in_sm(self):
        m = self.machine(on=True)
        self.assertEqual(m.run(hp.SITEA, (0, 1)), hp.SAA)  # [sp+4] moved -> A
        self.assertIn('swap', m.kinds())
        self.assertIn(('set', 0, 2), m.calls)
        m = self.machine(on=True)
        self.assertEqual(m.run(hp.SITEA, (1, 0)), hp.SAA)  # [sp] moved -> S
        self.assertIn(('set', 0, 1), m.calls)

    def test_a_on_without_a_dial_move_pins_nothing(self):
        m = self.machine(on=True)
        self.assertEqual(m.run(hp.SITEA, (0, 0)), hp.SAA)
        self.assertIn('swap', m.kinds())  # hyper() ran ...
        self.assertNotIn('set', m.kinds())  # ... but wrote no mode

    def test_a_off_reproduces_the_stock_p_head(self):
        m = self.machine(on=False)
        self.assertEqual(m.run(hp.SITEA, (1, 0)), hp.PROG_A)  # dial moved -> program shift
        self.assertEqual(m.uc.reg_read(UC_ARM_REG_R0), hp.DIAL_SCALE)
        self.assertNotIn('swap', m.kinds())  # hyper() never ran
        m = self.machine(on=False)
        self.assertEqual(m.run(hp.SITEA, (0, 0)), hp.EXIT_A)  # no dial -> stock no-dial exit
        self.assertNotIn('swap', m.kinds())

    # -- dispatcher B (FUN_1008570c) -------------------------------------------------------
    def test_b_on_pins_the_mode_and_resumes_in_sm(self):
        m = self.machine(on=True)
        self.assertEqual(m.run(hp.SITEB, (0, 1)), hp.SAB)
        self.assertIn(('set', 0, 2), m.calls)
        m = self.machine(on=True)
        self.assertEqual(m.run(hp.SITEB, (1, 0)), hp.SAB)
        self.assertIn(('set', 0, 1), m.calls)

    def test_b_off_calls_the_stock_program_shift(self):
        # The stock P head is `ldr r0,[sp]; cbz r0,exit; bl FUN_1008427c`, so the shift runs
        # with r0 = the first delta and falls into the epilogue afterwards.
        m = self.machine(on=False)
        self.assertEqual(m.run(hp.SITEB, (1, 0)), hp.EXIT_B)
        self.assertIn(('progshift', 1), m.calls)
        self.assertNotIn('swap', m.kinds())
        m = self.machine(on=False)
        self.assertEqual(m.run(hp.SITEB, (0, 0)), hp.EXIT_B)  # no dial -> epilogue, no shift
        self.assertNotIn('progshift', m.kinds())

    def test_choice_is_read_on_both_paths(self):
        for on in (True, False):
            m = self.machine(on=on)
            m.run(hp.SITEA, (1, 0))
            self.assertIn('choice', m.kinds())


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class PersistenceTest(unittest.TestCase):
    """The On / Off choice persists in Z30/WL.CFG (tag WHP1). The real save / restore
    Thumb-2 code runs against the fixture's SD model: a fresh camera defaults to On, a saved
    choice survives the next power cycle, and a corrupt or out-of-range record restores On."""

    @classmethod
    def setUpClass(cls):
        import sys

        tools = str(ROOT / 'tools')
        if tools not in sys.path:
            sys.path.insert(0, tools)
        from z30_extensions.container import extract_eg
        from verify_sound_settings import Fixture

        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['hyper-p'])
        cls.Fixture = Fixture
        cls.ctrl = cls.report['features']['hyperp_control']
        cls.state_offset = cls.ctrl['state_offset']
        cls.save = int(cls.ctrl['functions']['hyperp_save'], 16)

    def fixture(self, files):
        return self.Fixture(self.stock, self.image, self.report, files)

    def test_fresh_state_defaults_to_on(self):
        self.assertEqual(self.fixture({}).word(self.state_offset), hpu.ON)

    def test_saved_choice_survives_the_next_power_cycle(self):
        files = {}
        fx = self.fixture(files)
        fx.set(self.state_offset, hpu.OFF)
        self.assertEqual(fx.call(self.save), 1)
        self.assertEqual(unpack_config(files[CFG_CAMERA_PATH])[hpu.MAGIC], (0, hpu.OFF, 0, 0))
        self.assertEqual(self.fixture(files).word(self.state_offset), hpu.OFF)

    def test_corrupt_or_out_of_range_record_restores_the_default(self):
        good = pack_config({hpu.MAGIC: (0, hpu.OFF, 0, 0)})
        corrupt = bytearray(good)
        corrupt[-1] ^= 0xFF  # break the record checksum
        for files in (
            {CFG_CAMERA_PATH: bytes(corrupt)},
            {CFG_CAMERA_PATH: pack_config({hpu.MAGIC: (0, 7, 0, 0)})},  # no such option
            {CFG_CAMERA_PATH: pack_config({0xDEADBEEF: (0, hpu.OFF, 0, 0)})},
        ):
            self.assertEqual(self.fixture(files).word(self.state_offset), hpu.ON)


if __name__ == '__main__':
    unittest.main()
