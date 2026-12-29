# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Regression tests for i-menu LUT name display and boot/wake/i-menu freeze fixes."""
import struct
import unittest
from pathlib import Path

from z30_extensions.build import build
from z30_extensions.container import extract_eg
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

    def _make_imenu_uc(self, mode=0):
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
        # The whole image: since the language/font reclaim (4a959bd) features also live in
        # reclaimed space inside the EG, not only in the tail after it.
        image_end = (BASE + len(img) + 0x80000 + 0xFFF) & ~0xFFF
        u.mem_map(BASE, image_end - BASE)
        u.mem_write(BASE, img)

        for page in (0xC181F000, 0xC1829000, 0xC1832000, 0xC2019000, 0xC201A000):
            u.mem_map(page, 0x1000)

        STATE_RAM = 0x90000000
        u.mem_map(STATE_RAM, 0x80000)
        u.mem_write(fw_anchor, struct.pack('<I', STATE_RAM))
        u.mem_write(STATE_RAM + 56, struct.pack('<I', 0x5A33534E))
        u.mem_write(ip.UI_SERVICE_PHASE, bytes([1]))
        u.mem_write(ip.VIEW_KIND, bytes([3]))  # i-menu

        # Title widget + LCD/EVF strip containers in RAM
        WIDGET = 0x80004000
        CONT_LCD = 0x80004100
        CONT_EVF = 0x80004200
        u.mem_map(0x80000000, 0x8000)
        u.mem_write(ip.IMENU + 0x10, struct.pack('<3I', 0x1111, 0x2222, 0x3333))
        u.mem_write(ip.IMENU + 0x94, struct.pack('<I', 0))  # landscape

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
        for entry in (pl.ENTRY_PREVIEW, pl.ENTRY_NAME, pl.ENTRY_NEXT):
            u.mem_write(FAKE_CORE + entry, bytes.fromhex('7047'))  # bx lr

        # Stub stock functions with bx lr
        plut_save_fn = int(plut_ctrl['functions']['plut_save'], 16) & ~1
        plut_list_fn = int(plut_ctrl['functions']['plut_list'], 16) & ~1
        for addr in (
            ip.STRIP_ORIENT, ip.FIND_CONTROL, ip.STRIP_REFRESH_DIM,
            ip.STRIP_BIND, ip.STRIP_SET_TYPE, ip.STRIP_SET_CBS,
            ip.STRIP_SET_ITEMS_2ROW, ip.STRIP_REFRESH, ip.STRIP_CONSUME,
            ip.STRIP_DISP_SEL, ip.STRIP_CONT_GET, ip.STRIP_TITLE_PREP,
            ip.STRIP_TITLE_CREATE, ip.STRIP_DISP_MODE, ip.STRIP_LCD_ACTIVE,
            ip.STRIP_CONT_REPAINT, 0x1044E68C,
            ip.CURRENT, ip.GET, fw_fn['text_ascii'] & ~1, fw_fn['text_bind'] & ~1,
            plut_save_fn, plut_list_fn,
            fw_fn['ensure'] & ~1, ip.WIDGET_SET,
        ):
            u.mem_write(addr & ~1, bytes.fromhex('7047'))

        events = []
        disp_sel = [0]

        def ret(val):
            u.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        def hook(uc, addr, size, _):
            r0, r1, r2, r3 = (uc.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
            if addr == FAKE_CORE + pl.ENTRY_NAME:
                ret(name_ptrs.get(r0, name_ptrs[0]))
            elif addr == FAKE_CORE + pl.ENTRY_PREVIEW:
                events.append(('preview', r1, r2))
                ret(1)
            elif addr == (fw_fn['text_ascii'] & ~1):
                s = bytes(uc.mem_read(r0, 48)).split(b'\0')[0].decode('ascii')
                events.append(('text_ascii', s, r1))
                ret(0)
            elif addr == (fw_fn['text_bind'] & ~1):
                events.append(('text_bind', r0, r1))
                ret(0)
            elif addr == ip.WIDGET_SET:
                events.append(('clear_kind', r0, r1, r2))
                ret(0)
            elif addr == ip.STRIP_DISP_MODE:
                ret(1)  # LCD active
            elif addr == ip.STRIP_TITLE_PREP:
                ret(0)
            elif addr == ip.STRIP_DISP_SEL:
                disp_sel[0] = r0
                ret(0)
            elif addr == ip.STRIP_CONT_GET:
                ret(CONT_EVF if disp_sel[0] == 2 else CONT_LCD)
            elif addr == ip.STRIP_TITLE_CREATE:
                events.append(('title_create', disp_sel[0]))
                ret(0)
            elif addr == ip.STRIP_LCD_ACTIVE:
                ret(1)
            elif addr == ip.STRIP_CONT_REPAINT:
                events.append(('repaint', r0, r1))
                ret(0)
            elif addr == ip.FIND_CONTROL:
                events.append(('find_control', r0, r1))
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
            elif addr == ip.GET:
                ret(mode if r0 == 0x188C else 0)
            elif addr == (fw_fn['ensure'] & ~1):
                ret(STATE_RAM)
            elif addr == plut_save_fn:
                events.append(('plut_save',))
                ret(1)
            elif addr == plut_list_fn:
                # Simulate card with OFF + slots 1 and 5 installed (3 items)
                uc.mem_write(r0, bytes([0, 1, 5]))
                ret(3)
            elif addr == 0x1044E68C:
                ret(0)

        u.hook_add(UC_HOOK_CODE, hook)
        return u, imenu_fn, STATE_RAM, imenu_off, plut_off, CONT_LCD, events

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
        u, fn, ram, imenu_off, plut_off, cont_lcd, events = self._make_imenu_uc()
        # State 2 open with OFF + slots 1 and 5 in STRIP_VALS
        u.mem_write(ip.IMENU, bytes([2, 0]))
        u.mem_write(ram + imenu_off + ip.STRIP_EXT, struct.pack('<I', 0x52))
        u.mem_write(ram + imenu_off + ip.STRIP_CNT, struct.pack('<I', 3))
        u.mem_write(ram + imenu_off + ip.STRIP_VALS, bytes([0, 1, 5]))
        u.mem_write(ram + imenu_off + ip.STRIP_TW, struct.pack('<I', 0))
        u.mem_write(ram + imenu_off + ip.STRIP_DIRTY, struct.pack('<I', 0))
        u.mem_write(ram + plut_off, struct.pack('<I', 0))

        # Switch 0 -> idx 1 (slot 1) -> idx 2 (slot 5) -> idx 0 (OFF) via imenu_strip_cb0:
        # ZERO SD writes (no plut_save), instant RAM preview (flags=1), real strip container repainted,
        # and shrinking title ("LUT: OFF") space-padded to widest title drawn since open!
        for idx, slot, expected_text in (
            (1, 1, '01 Kodak Portra 400'),
            (2, 5, '05 Fuji Classic Chr'),
            (0, 0, '     LUT: OFF      '),
        ):
            events.clear()
            self._call(u, fn['imenu_strip_cb0'], idx, 0)
            self.assertEqual(struct.unpack('<I', u.mem_read(ram + plut_off, 4))[0], slot)
            self.assertIn(('preview', slot, 1), events)
            self.assertNotIn(('plut_save',), events)
            self.assertIn(('text_ascii', expected_text, ip.PLUT_TITLE_SLOT), events)
            self.assertIn(('find_control', 0x2222, cont_lcd), events)
            self.assertIn(('text_bind', 0x80004000, ip.PLUT_TITLE_SLOT), events)
            self.assertIn(('repaint', cont_lcd, ip.STRIP_REPAINT_CB), events)

        # Exiting State 2 flushes the deferred WL.CFG save ONCE and clears STRIP_EXT / STRIP_DIRTY.
        events.clear()
        u.reg_write(UC_ARM_REG_CPSR, 0x30)
        u.reg_write(UC_ARM_REG_SP, 0x80003800)
        u.reg_write(UC_ARM_REG_LR, 0x80001001)
        u.emu_start(fn['imenu_strip_exit'], ip.STRIP_EXIT[0] + 10, count=20000)
        self.assertIn(('plut_save',), events)
        self.assertEqual(struct.unpack('<I', u.mem_read(ram + imenu_off + ip.STRIP_DIRTY, 4))[0], 0)
        self.assertEqual(struct.unpack('<I', u.mem_read(ram + imenu_off + ip.STRIP_EXT, 4))[0], 0)

        # Highlight move (0x103DF0CA hook) maps r7 through STRIP_VALS[], updates the strip title
        # immediately before OK is pressed, and jumps to STRIP_MOVE_DONE (0x103DF1F0).
        u.mem_write(ram + imenu_off + ip.STRIP_EXT, struct.pack('<I', 0x52))
        u.mem_write(ram + imenu_off + ip.STRIP_TW, struct.pack('<I', 0))
        from unicorn.arm_const import UC_ARM_REG_R4, UC_ARM_REG_R7
        for idx, expected_text in ((2, '05 Fuji Classic Chr'), (1, '01 Kodak Portra 400'), (0, '     LUT: OFF      ')):
            events.clear()
            u.reg_write(UC_ARM_REG_CPSR, 0x30)
            u.reg_write(UC_ARM_REG_R4, 0x10)
            u.reg_write(UC_ARM_REG_R7, idx)
            u.reg_write(UC_ARM_REG_SP, 0x80003800)
            u.emu_start(fn['imenu_strip_move'], ip.STRIP_MOVE_DONE, count=20000)
            self.assertIn(('text_ascii', expected_text, ip.PLUT_TITLE_SLOT), events)
            self.assertIn(('repaint', cont_lcd, ip.STRIP_REPAINT_CB), events)
            self.assertNotIn(('plut_save',), events)

    def test_imenu_strip_dial_step_rejects_action_zero(self):
        u, fn, ram, imenu_off, plut_off, _, _ = self._make_imenu_uc()
        STEPS_OUT = 0x80003E00
        # Active LUT (slot = 1, 3 items in strip): action=0 (OK open) MUST return 0, *steps_out = 0!
        u.mem_write(ram + imenu_off + ip.STRIP_EXT, struct.pack('<I', 0x52))
        u.mem_write(ram + imenu_off + ip.STRIP_CNT, struct.pack('<I', 3))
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
        u, fn, ram, imenu_off, plut_off, cont_lcd, events = self._make_imenu_uc()
        # Page 1 override: cell 0 = 0x52 (Photo LUT), selected slot = 1 (in State 2)
        u.mem_write(ip.IMENU, bytes([2, 0]))
        u.mem_write(ram + imenu_off + ip.OVERRIDES, bytes([0x52]))
        u.mem_write(ram + plut_off, struct.pack('<I', 1))
        u.mem_write(ip.STRIP_TOP, bytes(20))  # zero before open

        # Run imenu_strip_dispatch up to STRIP_DISPATCH_DONE
        u.reg_write(UC_ARM_REG_CPSR, 0x30)
        u.reg_write(UC_ARM_REG_SP, 0x80003800)
        u.reg_write(UC_ARM_REG_LR, 0x80001001)
        u.emu_start(fn['imenu_strip_dispatch'], ip.STRIP_DISPATCH_DONE, count=20000)

        # Strip sized to installed LUTs only (3 items: OFF, 1, 5) with STRIP_TOP[0].count == 4!
        self.assertIn(('set_items_2row', 3, 4), events)
        # Stock State-2 title widgets created on both displays before binding our title!
        self.assertIn(('title_create', 0), events)
        self.assertIn(('title_create', 2), events)
        # LUT name was formatted into the strip title and repainted on LCD!
        self.assertIn(('text_ascii', '01 Kodak Portra 400', ip.PLUT_TITLE_SLOT), events)
        self.assertIn(('repaint', cont_lcd, ip.STRIP_REPAINT_CB), events)

    def test_imenu_strip_dispatch_skips_photo_override_in_movie_mode(self):
        u, fn, ram, imenu_off, _, _, events = self._make_imenu_uc(mode=1)
        # Photo i-menu is on page 2 with Photo LUT (0x52) in cell 0, while camera is in movie mode (0x188C = 1).
        u.mem_write(ip.IMENU, bytes([2, 0]))
        u.mem_write(ram + imenu_off + ip.PAGE, struct.pack('<I', 1))
        u.mem_write(ram + imenu_off + ip.CODES, bytes([0x52]))
        u.mem_write(ram + imenu_off + ip.STRIP_EXT, struct.pack('<I', 0))
        resume = ip.STRIP_DISPATCH[0] + len(ip.STRIP_DISPATCH[1])

        u.reg_write(UC_ARM_REG_CPSR, 0x30)
        u.reg_write(UC_ARM_REG_SP, 0x80003800)
        u.reg_write(UC_ARM_REG_LR, 0x80001001)
        u.emu_start(fn['imenu_strip_dispatch'], resume, count=5000)

        self.assertEqual(u.reg_read(UC_ARM_REG_PC), resume)
        self.assertEqual(u.reg_read(UC_ARM_REG_R0), 1)
        self.assertEqual(struct.unpack('<I', u.mem_read(ram + imenu_off + ip.STRIP_EXT, 4))[0], 0)
        self.assertNotIn(('set_items_2row', 3, 4), events)

    def test_card_full_build_succeeds(self):
        from z30_extensions.card import build_card, build_resident
        resident = build_resident(self.stock)
        patch, report = build_card(self.stock, 'full', resident, menu_tab=True, build_tag='test')
        self.assertGreater(len(patch.tail), 4096)
        self.assertIn('imenu_page2', report['features'])
        self.assertIn('photo_lut', report['features'])


if __name__ == '__main__':
    unittest.main()
