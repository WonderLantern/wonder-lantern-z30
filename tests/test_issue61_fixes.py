# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
"""Regression tests for Issue #61 fixes and custom portrait UI elements."""
import struct
import unittest
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_R2, UC_ARM_REG_SP,
)

from z30_extensions.build import FULL_FEATURES, build
from z30_extensions.container import extract_eg
from z30_extensions.features.photo import photo_lut as pl
from z30_extensions.features.portrait import layout as pu
from z30_extensions.platform.z30_120 import BASE, StockImage

STOCK_PATH = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'


class PortraitLayoutFixesTest(unittest.TestCase):
    def test_zoom_bar_and_focus_distance_uniform_shift(self):
        # Narrow, medium, wide zoom bar fills + frame + W/T icons must all get (-120, +187)
        boxes = [
            (251, 406, 4, 14),
            (251, 406, 20, 14),
            (251, 406, 90, 14),
            (251, 406, 220, 14),
            (246, 402, 228, 22),
            (231, 402, 258, 22),
            (234, 372, 30, 30),   # W icon
            (456, 372, 30, 30),   # T icon
            # Focus distance readout runs across 289..433, y=360..386
            (289, 360, 144, 26),
            (292, 362, 6, 2),
            (425, 380, 6, 2),
        ]
        for x, y, w, h in boxes:
            status, px, py, pw, ph = pu.locate(x, y, w, h)
            self.assertEqual((status, px, py, pw, ph), (1, x - 120, y + 187, w, h),
                             f'Unexpected mapping for {(x, y, w, h)}')

    def test_imenu_page_badge_stays_on_screen(self):
        status, px, py, pw, ph = pu.locate_menu(644, 234, 64, 32)
        self.assertEqual((status, px, py, pw, ph), (1, 408, 384, 64, 32))
        self.assertLessEqual(px + pw, 480)

    def test_photo_lut_hud_toast_below_top_rows(self):
        status, px, py, pw, ph = pu.locate(168, 58, 384, 32)
        self.assertEqual((status, px, py, pw, ph), (1, 48, 102, 384, 32))


class FullBuildAndEmulationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not STOCK_PATH.exists():
            raise unittest.SkipTest('Z_30_0120.bin not present')
        cls.stock = extract_eg(STOCK_PATH.read_bytes())
        cls.image, cls.report = build(cls.stock, FULL_FEATURES, menu_tab=True)

    def test_full_build_includes_all_fixed_features(self):
        feats = self.report['features']
        for name in ('portrait_ui', 'photo_lut', 'tracking3d', 'focus_lock', 'imenu_page2'):
            self.assertIn(name, feats)

    def test_portrait_focus_rejects_low_battery_and_accepts_af_frame(self):
        # Verify portrait_focus assembly directly in Unicorn
        pf_addr = int(self.report['features']['portrait_ui']['functions']['portrait_focus'], 16)
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        code_base = pf_addr & ~0xFFF
        u.mem_map(code_base, 0x4000)
        u.mem_write(code_base, self.image[code_base - BASE:code_base - BASE + 0x4000])
        u.mem_map(0xC1829000, 0x1000)
        u.mem_map(0x80000000, 0x2000)

        def call_focus(rgba, x, y, w, h, view_kind=0):
            u.mem_write(pu.VIEW_KIND, bytes([view_kind]))
            u.mem_write(0x80000000, struct.pack('<4i', x, y, w, h))
            u.reg_write(UC_ARM_REG_R0, rgba)
            u.reg_write(UC_ARM_REG_R1, 0x80000000)
            u.reg_write(UC_ARM_REG_SP, 0x80001F00)
            u.reg_write(UC_ARM_REG_LR, 0x80001001)
            u.emu_start(pf_addr, 0x80001000, count=200)
            return u.reg_read(UC_ARM_REG_R0)

        # Low-battery red icon at (2, 396, 60, 32): MUST return 0 (rotate with UI!)
        self.assertEqual(call_focus(0xE62E2EFF, 2, 396, 60, 32, view_kind=0), 0)
        # Red AF frame inside picture area: MUST return 1 (stay in picture coords!)
        self.assertEqual(call_focus(0xFF2020FF, 200, 200, 40, 40, view_kind=0), 1)
        # Green AF frame inside picture area: MUST return 1
        self.assertEqual(call_focus(0x00FF00FF, 300, 220, 40, 40, view_kind=0), 1)
        # Red inside i-menu: MUST return 0
        self.assertEqual(call_focus(0xFF2020FF, 200, 200, 40, 40, view_kind=pu.MENU_VIEW), 0)

    def test_popup_portrait_blit_and_clear(self):
        # Assemble _popup_asm standalone and verify ori=2 (90 deg) and ori=1 (270 deg) blit & clear
        from z30_extensions.assembly import assemble
        from z30_extensions.features.photo import photo_lut_popup as popup_art

        CODE = 0x10500000
        DATA = 0x10510000
        VRAM = 0xCE000000
        MMIO = 0x20146000
        CLOCK_PAGE = 0xC18EB000
        STUB_PAGE = 0x1021B000
        CACHE_PAGE = 0x10204000

        sprite = popup_art.sprite_bytes()
        palette = popup_art.palette_bytes()
        bitmap_addr = DATA
        palette_addr = DATA + 0x5000
        banks_addr = DATA + 0x6000
        popup_state = DATA + 0x6040
        menu_state = DATA + 0x6100
        get_stub = CODE + 0x1800

        asm = pl._popup_asm(bitmap_addr, palette_addr, banks_addr, popup_state,
                            get=get_stub, portrait_offset=0)
        code = assemble(asm, CODE, 0x1000)

        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(CODE, 0x2000)
        u.mem_map(DATA, 0x8000)
        u.mem_map(VRAM, 0x200000)
        u.mem_map(MMIO, 0x1000)
        u.mem_map(CLOCK_PAGE, 0x1000)
        u.mem_map(STUB_PAGE, 0x1000)
        u.mem_map(CACHE_PAGE, 0x1000)
        u.mem_map(0x80000000, 0x4000)

        u.mem_write(CODE, code)
        u.mem_write(bitmap_addr, sprite)
        u.mem_write(palette_addr, palette)
        # get_stub returns menu_state; menu_state[0] = 1 (Portrait UI ON)
        u.mem_write(get_stub, assemble(f'movw r0,#{menu_state & 0xFFFF};movt r0,#{menu_state >> 16};bx lr;', get_stub, 16))
        u.mem_write(menu_state, struct.pack('<I', 1))
        # CACHE_CLEAN stub: bx lr
        u.mem_write(pl.CACHE_CLEAN, bytes.fromhex('7047'))

        color_vram = VRAM
        alpha_vram = VRAM + 0x100000
        u.mem_write(pl.LCD_OVERLAY_EN, struct.pack('<I', 1))
        u.mem_write(pl.LCD_COLOR_STRIDE, struct.pack('<I', 0x5A0))
        u.mem_write(pl.LCD_ALPHA_STRIDE, struct.pack('<I', 0x2D0))
        u.mem_write(pl.LCD_COLOR_ADDR, struct.pack('<I', color_vram))
        u.mem_write(pl.LCD_ALPHA_ADDR, struct.pack('<I', alpha_vram))
        u.mem_write(pl.MS_CLOCK, struct.pack('<I', 12345))

        for ori in (2, 1):
            # Stub PORTRAIT_ORIENTATION to return `ori`
            u.mem_write(pl.PORTRAIT_ORIENTATION, assemble(f'movs r0,#{ori};bx lr;', pl.PORTRAIT_ORIENTATION, 8))
            u.mem_write(alpha_vram, bytes(720 * 480))
            u.mem_write(popup_state, bytes(12))
            u.mem_write(banks_addr, bytes(8))

            # Paint
            u.reg_write(UC_ARM_REG_R0, pl.POP_PAINT)
            u.reg_write(UC_ARM_REG_SP, 0x80003F00)
            u.reg_write(UC_ARM_REG_LR, 0x80001001)
            u.emu_start(CODE | 1, 0x80001000)

            shown, ts, shape = struct.unpack('<3I', u.mem_read(popup_state, 12))
            self.assertEqual((shown, ts, shape), (1, 12345, 2))

            alpha = bytes(u.mem_read(alpha_vram, 720 * 480))
            # Inside portrait box (316..404, 48..432): must have painted pixels
            inside = sum(
                1 for y in range(48, 432) for x in range(316, 404)
                if alpha[y * 720 + x] != 0
            )
            self.assertGreater(inside, 20000, f'Portrait popup ori={ori} did not paint inside (316,48,88,384)')
            # Outside portrait box: must be completely untouched
            total_nz = sum(1 for b in alpha if b != 0)
            self.assertEqual(total_nz, inside, f'Portrait popup ori={ori} leaked pixels outside (316,48,88,384)')

            # Clear
            u.reg_write(UC_ARM_REG_R0, pl.POP_CLEAR)
            u.reg_write(UC_ARM_REG_SP, 0x80003F00)
            u.reg_write(UC_ARM_REG_LR, 0x80001001)
            u.emu_start(CODE | 1, 0x80001000)
            alpha_after = bytes(u.mem_read(alpha_vram, 720 * 480))
            self.assertEqual(sum(1 for b in alpha_after if b != 0), 0,
                             f'Portrait popup ori={ori} left alpha pixels after POP_CLEAR')


if __name__ == '__main__':
    unittest.main()
