"""Regression tests for i-menu LUT name display and boot/wake/i-menu freeze fixes."""
import struct
import unittest
from pathlib import Path

from z30_extensions.build import build
from z30_extensions.container import extract_eg
from z30_extensions.features.menu import config_store as cs
from z30_extensions.features.photo import imenu_page2 as ip, photo_lut as pl
from z30_extensions.platform.z30_120 import BASE

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (
        UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC,
        UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP,
    )
except ImportError:  # pragma: no cover
    Uc = None

STOCK_PATH = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'


@unittest.skipUnless(Uc and STOCK_PATH.exists(), 'needs unicorn and Z_30_0120.bin')
class ImenuLutNameAndFreezesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = extract_eg(STOCK_PATH.read_bytes())
        cls.img, cls.rep = build(
            cls.stock,
            ['shutter-sound', 'imenu-page2', 'photo-lut', 'film-grain', 'soft-focus', 'skin-soften', 'aspect-profiles'],
            menu_tab=True,
            ready_banner='qemu-test',
        )

    def _make_imenu_uc(self):
        img, rep = self.img, self.rep
        imenu_fn = {k: int(v, 16) for k, v in rep['features']['imenu_page2']['functions'].items()}
        fw = rep['features']['menu_framework']
        fw_fn = {k: int(v, 16) for k, v in fw['functions'].items()}
        fw_anchor = int(fw['state_anchor'], 16)
        imenu_off = rep['features']['imenu_page2_state']['state_offset']
        plut_ctrl = rep['features']['photo_lut_control']
        plut_off = plut_ctrl['state_offset']
        core_cell = int(plut_ctrl['core_cell'], 16)

        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        tail_base = BASE + len(self.stock) - 2
        tail_map = tail_base & ~0xFFF
        tail_end = (BASE + len(img) + 0xFFF) & ~0xFFF
        u.mem_map(tail_map, max(0x80000, tail_end - tail_map))
        u.mem_write(tail_map, img[tail_map - BASE:])

        for page in (
            0x10199000, 0x10219000, 0x103DD000, 0x103DF000, 0x103E0000, 0x103E4000,
            0x1042B000, 0x1042E000, 0x10454000, 0x10465000, 0x104C0000, 0x104C1000,
            0xC181F000, 0xC1829000, 0xC1832000, 0xC2019000, 0xC201A000,
        ):
            u.mem_map(page, 0x1000)

        STATE_RAM = 0x90000000
        u.mem_map(STATE_RAM, 0x80000)
        u.mem_write(fw_anchor, struct.pack('<I', STATE_RAM))
        u.mem_write(STATE_RAM + 56, struct.pack('<I', 0x5A33534E))
        u.mem_write(ip.UI_SERVICE_PHASE, bytes([1]))
        u.mem_write(ip.VIEW_KIND, bytes([3]))  # i-menu

        # Title widget + parent widget in RAM
        WIDGET = 0x80004000
        PARENT = 0x80004100
        u.mem_map(0x80000000, 0x8000)
        u.mem_write(WIDGET + 0x48, struct.pack('<I', PARENT))
        u.mem_write(ip.IMENU + 0x10, struct.pack('<3I', 0x1111, 0x2222, 0x3333))

        # Put fake LUT names in RAM
        NAMES_BASE = 0x80005000
        names = {
            0: b'OFF\0',
            1: b'Kodak Portra 400\0',
            5: b'Fuji Classic Chrome\0',
        }
        name_ptrs = {}
        off = 0
        for k, v in names.items():
            u.mem_write(NAMES_BASE + off, v)
            name_ptrs[k] = NAMES_BASE + off
            off += 32

        # Point core_cell to a fake core jump table at 0x80006000
        FAKE_CORE = 0x80006000
        u.mem_write(core_cell, struct.pack('<I', FAKE_CORE))
        for entry in (pl.ENTRY_PREVIEW, pl.ENTRY_NAME):
            u.mem_write(FAKE_CORE + entry, bytes.fromhex('7047'))  # bx lr

        # Stub stock functions with bx lr
        for addr in (
            ip.STRIP_ORIENT, ip.FIND_CONTROL, ip.STRIP_REFRESH_DIM,
            ip.STRIP_BIND, ip.STRIP_SET_TYPE, ip.STRIP_SET_CBS,
            ip.STRIP_SET_ITEMS_2ROW, ip.STRIP_REFRESH, ip.STRIP_CONSUME,
            ip.CURRENT, ip.GET, fw_fn['text_ascii'] & ~1, fw_fn['text_bind'] & ~1,
            int(plut_ctrl['functions']['plut_select'], 16) & ~1,
            fw_fn['ensure'] & ~1,
        ):
            u.mem_write(addr & ~1, bytes.fromhex('7047'))

        events = []

        def ret(val):
            u.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        def hook(uc, addr, size, _):
            r0, r1, r2, r3 = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
            if addr == FAKE_CORE + pl.ENTRY_NAME:
                ret(name_ptrs.get(r0, name_ptrs[0]))
            elif addr == FAKE_CORE + pl.ENTRY_PREVIEW:
                events.append(('preview', r1))
                ret(1)
            elif addr == (fw_fn['text_ascii'] & ~1):
                s = bytes(uc.mem_read(r0, 48)).split(b'\0')[0].decode('ascii')
                events.append(('text_ascii', s, r1))
                ret(0)
            elif addr == (fw_fn['text_bind'] & ~1):
                events.append(('text_bind', r0, r1))
                ret(0)
            elif addr == ip.STRIP_ORIENT:
                ret(0)
            elif addr == ip.FIND_CONTROL:
                ret(WIDGET)
            elif addr == ip.STRIP_REFRESH_DIM:
                events.append(('refresh_dim',))
                ret(0)
            elif addr == ip.STRIP_SET_ITEMS_2ROW:
                # Verify STRIP_TOP[0] is ALREADY initialized before STRIP_SET_ITEMS_2ROW runs!
                top0 = struct.unpack('<I', uc.mem_read(ip.STRIP_TOP, 4))[0]
                events.append(('set_items_2row', r0, top0))
                ret(0)
            elif addr == ip.STRIP_REFRESH:
                events.append(('strip_refresh',))
                ret(0)
            elif addr == ip.STRIP_CONSUME:
                events.append(('strip_consume', r0))
                ret(0)
            elif addr == ip.CURRENT:
                ret(0)  # cell 0
            elif addr == (fw_fn['ensure'] & ~1):
                ret(STATE_RAM)
            elif addr == (int(plut_ctrl['functions']['plut_select'], 16) & ~1):
                uc.mem_write(STATE_RAM + plut_off, struct.pack('<I', r0))
                events.append(('plut_select', r0))
                ret(1)

        u.hook_add(UC_HOOK_CODE, hook)
        return u, imenu_fn, STATE_RAM, imenu_off, plut_off, PARENT, events

    def _call(self, u, addr, *args, stack_args=()):
        STOP = 0x80001000
        sp = 0x80003800 - 4 * len(stack_args)
        for i, val in enumerate(stack_args):
            u.mem_write(sp + 4 * i, struct.pack('<I', val & 0xFFFFFFFF))
        u.reg_write(UC_ARM_REG_CPSR, 0x30)
        for reg, val in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
            u.reg_write(reg, val & 0xFFFFFFFF)
        u.reg_write(UC_ARM_REG_SP, sp)
        u.reg_write(UC_ARM_REG_LR, STOP | 1)
        u.emu_start(addr | 1, STOP, count=20000)
        return u.reg_read(UC_ARM_REG_R0)

    def test_imenu_plut_title_shows_lut_name_and_marks_parent_dirty(self):
        u, fn, ram, imenu_off, plut_off, parent, events = self._make_imenu_uc()
        # Set STRIP_EXT = 0x52 (Photo LUT)
        u.mem_write(ram + imenu_off + ip.STRIP_EXT, struct.pack('<I', 0x52))
        u.mem_write(ram + plut_off, struct.pack('<I', 0))

        # Switch 0 -> 1 -> 5 -> 0 via imenu_strip_cb0
        for slot, expected_text in ((1, '01 Kodak Portra 400'), (5, '05 Fuji Classic Chrome'), (0, 'LUT: OFF')):
            events.clear()
            u.mem_write(parent + 0x44, struct.pack('<I', 0))
            self._call(u, fn['imenu_strip_cb0'], slot, 0)
            self.assertIn(('plut_select', slot), events)
            self.assertIn(('text_ascii', expected_text, ip.PLUT_TITLE_SLOT), events)
            self.assertIn(('text_bind', 0x80004000, ip.PLUT_TITLE_SLOT), events)
            self.assertEqual(struct.unpack('<I', u.mem_read(parent + 0x44, 4))[0], 1)

    def test_imenu_strip_dial_step_rejects_action_zero(self):
        u, fn, ram, imenu_off, plut_off, _, _ = self._make_imenu_uc()
        STEPS_OUT = 0x80003E00
        # Active LUT (slot = 1): action=0 (OK open) MUST return 0, *steps_out = 0!
        u.mem_write(ram + imenu_off + ip.STRIP_EXT, struct.pack('<I', 0x52))
        u.mem_write(ram + plut_off, struct.pack('<I', 1))
        rc = self._call(u, fn['imenu_strip_dial_step'], 0x35, 0, 1, 0, stack_args=(STEPS_OUT,))
        self.assertEqual(rc, 0)
        self.assertEqual(struct.unpack('<I', u.mem_read(STEPS_OUT, 4))[0], 0)
        # Valid rear dial actions 0x45/0x46 and front dial 0x47/0x48 (when slot != 0): return 1.
        for act in (0x45, 0x46, 0x47, 0x48):
            rc = self._call(u, fn['imenu_strip_dial_step'], 0x35, act, 1, 0, stack_args=(STEPS_OUT,))
            self.assertEqual(rc, 1, hex(act))
            self.assertEqual(struct.unpack('<I', u.mem_read(STEPS_OUT, 4))[0], 1, hex(act))
        # When slot == 0 (OFF): front dial 0x47/0x48 rejected, rear dial 0x45/0x46 allowed.
        u.mem_write(ram + plut_off, struct.pack('<I', 0))
        self.assertEqual(self._call(u, fn['imenu_strip_dial_step'], 0x35, 0x47, 1, 0, stack_args=(STEPS_OUT,)), 0)
        self.assertEqual(self._call(u, fn['imenu_strip_dial_step'], 0x35, 0x45, 1, 0, stack_args=(STEPS_OUT,)), 1)

    def test_imenu_strip_dispatch_inits_strip_top_before_set_items_and_sets_lut_title(self):
        u, fn, ram, imenu_off, plut_off, _, events = self._make_imenu_uc()
        # Page 1 override: cell 0 = 0x52 (Photo LUT), selected slot = 1
        u.mem_write(ram + imenu_off + ip.OVERRIDES, bytes([0x52]))
        u.mem_write(ram + plut_off, struct.pack('<I', 1))
        u.mem_write(ip.STRIP_TOP, bytes(20))  # zero before open

        # Run imenu_strip_dispatch up to STRIP_DISPATCH_DONE
        u.reg_write(UC_ARM_REG_CPSR, 0x30)
        u.reg_write(UC_ARM_REG_SP, 0x80003800)
        u.reg_write(UC_ARM_REG_LR, 0x80001001)
        u.emu_start(fn['imenu_strip_dispatch'], ip.STRIP_DISPATCH_DONE, count=20000)

        # STRIP_TOP[0].count == 4 was already written BEFORE STRIP_SET_ITEMS_2ROW ran!
        self.assertIn(('set_items_2row', 17, 4), events)
        # LUT name was formatted into the strip title on open!
        self.assertIn(('text_ascii', '01 Kodak Portra 400', ip.PLUT_TITLE_SLOT), events)

    def test_card_full_build_succeeds(self):
        from z30_extensions.card import build_card, build_resident
        resident = build_resident(self.stock)
        patch, report = build_card(self.stock, 'full', resident, menu_tab=True, build_tag='test')
        self.assertGreater(len(patch.tail), 4096)
        self.assertIn('imenu_page2', report['features'])
        self.assertIn('photo_lut', report['features'])


if __name__ == '__main__':
    unittest.main()
