# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Regression tests for Issue #61 fixes and custom portrait UI elements."""
import struct
import unittest
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_R2, UC_ARM_REG_SP,
)

from z30_extensions.build import CARD_FEATURES, FULL_FEATURES, build
from z30_extensions.container import extract_eg
from z30_extensions.features.photo import photo_lut as pl
from z30_extensions.features.portrait import layout as pu
from z30_extensions.platform.z30_120 import BASE

STOCK_PATH = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'


class PortraitLayoutFixesTest(unittest.TestCase):
    def test_zoom_bar_and_focus_distance_uniform_shift(self):
        # #161: the widest clears must fit too, or they erase a live histogram.
        boxes = [
            (195, 372, 328, 48),  # whole hint row clear
            (306, 372, 106, 48),  # OK hint
            (374, 368, 151, 56),  # right-hand hint clear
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
        _, bx, _, bw, _ = pu.locate(2, 396, 60, 32)  # low battery
        _, ex, _, _, _ = pu.locate(680, 238, 38, 188)  # exposure scale
        for x, y, w, h in boxes:
            status, px, py, pw, ph = pu.locate(x, y, w, h)
            self.assertLessEqual(py + ph, pu.HIST_Y, (x, y, w, h))
            self.assertGreaterEqual(px, bx + bw)
            self.assertLessEqual(px + pw, ex)
            self.assertEqual((status, px, py, pw, ph), (1, x - 120, y + 120, w, h),
                             f'Unexpected mapping for {(x, y, w, h)}')

    def test_hint_touch_follows_the_row_above_the_histogram(self):
        x, y, w, h = dict(pu.LIVE_CONTROLS)['hint_button']
        _, px, py, _, _ = pu.locate(x, y, w, h)
        for ori in (1, 2):
            for dx, dy in ((0, 0), (w // 2, h // 2), (w - 1, h - 1)):
                u, v = px + dx, py + dy
                panel = (720 - v, u) if ori == 1 else (v, 480 - u)
                action, ox, oy = pu.touch_press(ori, *panel)
                self.assertEqual((action, u + ox, v + oy), (pu.T_MAPPED, x + dx, y + dy))

    def test_imenu_page_badge_stays_on_screen(self):
        status, px, py, pw, ph = pu.locate_menu(644, 234, 64, 32)
        self.assertEqual((status, px, py, pw, ph), (1, 408, 384, 64, 32))
        self.assertLessEqual(px + pw, 480)

    def test_portrait_flash_mode_clear_of_the_top_row(self):
        """The flash mode icon must not share space with the packed top rows or the LUT toast."""
        def box(x, y, w, h):
            _, px, py, pw, ph = pu.locate(x, y, w, h)
            return px, py, px + pw, py + ph

        flash = box(102, 2, 86, 36)
        self.assertEqual(flash, (230, 46, 316, 82))
        for other in ((0, 0, 40, 40), (198, 2, 68, 36), (283, 2, 50, 36), (352, 2, 50, 36), (420, 2, 68, 36),
                      (506, 2, 68, 36), (592, 2, 68, 36), (660, 2, 36, 36), (678, 2, 40, 36), (580, 44, 48, 36),
                      (614, 44, 68, 36), (682, 44, 36, 36), (168, 58, 384, 32), (0, 232, 48, 32), (48, 232, 48, 32)):
            x0, y0, x1, y1 = box(*other)
            self.assertFalse(flash[0] < x1 and x0 < flash[2] and flash[1] < y1 and y0 < flash[3], other)

    def test_portrait_top_row_has_room_for_the_user_mode_mark(self):
        """Mode letter, U1 / U2 / U3 mark, release, AF mode, AF area, next icon, image quality: in order, no overlap."""
        row = [pu.locate(x, y, w, 36) for x, y, w in ((0, 2, 40), (40, 2, 32), (198, 2, 68), (283, 2, 50), (352, 2, 50),
                                                      (420, 2, 68), (614, 44, 68), (682, 44, 36))]
        right = 0
        for _, x, y, w, _ in row:
            self.assertGreaterEqual(x, right)
            self.assertLess(y, 10)
            right = x + w
        self.assertLessEqual(right, 480)

    def test_photo_lut_hud_toast_below_top_rows(self):
        status, px, py, pw, ph = pu.locate(168, 58, 384, 32)
        self.assertEqual((status, px, py, pw, ph), (1, 48, 102, 384, 32))


class FullBuildAndEmulationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not STOCK_PATH.exists():
            raise unittest.SkipTest('Z_30_0120.bin not present')
        cls.stock = extract_eg(STOCK_PATH.read_bytes())
        cls.image, cls.report = build(cls.stock, [f for f in FULL_FEATURES if f not in CARD_FEATURES], menu_tab=True)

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
        u.mem_map(pl.VG_UI_PHASE & ~0xFFF, 0x1000)
        u.mem_write(pl.VG_UI_PHASE, bytes([1]))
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

    def test_popup_keep_skips_blit_while_shown(self):
        # POP_KEEP: throttled, and a paint over an intact dialog skips the blit (sampled alpha
        # rows); a dialog the overlay lost, all of it or a part, is painted again.
        from z30_extensions.assembly import assemble
        from z30_extensions.features.photo import photo_lut_popup as popup_art

        CODE, DATA, VRAM = 0x10500000, 0x10510000, 0xCE000000
        sprite, palette = popup_art.sprite_bytes(), popup_art.palette_bytes()
        check = popup_art.check_table(sprite, palette)
        self.assertIsNotNone(check)
        banks_addr, popup_state, check_addr = DATA + 0x6000, DATA + 0x6040, DATA + 0x8000
        code = assemble(pl._popup_asm(DATA, DATA + 0x5000, banks_addr, popup_state, check=check_addr), CODE, 0x1000)

        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base, size in ((CODE, 0x2000), (DATA, 0x10000), (VRAM, 0x200000), (0x20146000, 0x1000),
                           (0xC18EB000, 0x1000), (pl.VG_UI_PHASE & ~0xFFF, 0x1000), (0x10204000, 0x1000),
                           (0x80000000, 0x4000)):
            u.mem_map(base, size)
        u.mem_write(pl.VG_UI_PHASE, bytes([1]))
        u.mem_write(CODE, code)
        u.mem_write(DATA, sprite)
        u.mem_write(DATA + 0x5000, palette)
        u.mem_write(check_addr, check)
        u.mem_write(pl.CACHE_CLEAN, bytes.fromhex('7047'))
        u.mem_write(pl.CACHE_CLEAN_INVALIDATE, bytes.fromhex('7047'))
        alpha_vram = VRAM + 0x100000
        for reg, val in ((pl.LCD_OVERLAY_EN, 1), (pl.LCD_COLOR_STRIDE, 0x5A0), (pl.LCD_ALPHA_STRIDE, 0x2D0),
                         (pl.LCD_COLOR_ADDR, VRAM), (pl.LCD_ALPHA_ADDR, alpha_vram)):
            u.mem_write(reg, struct.pack('<I', val))
        def call(mode, ms):
            u.mem_write(pl.MS_CLOCK, struct.pack('<I', ms))
            before = bytes(u.mem_read(VRAM + pl.POP_Y * 0x5A0, pl.POP_H * 0x5A0))
            u.mem_write(VRAM + pl.POP_Y * 0x5A0, bytes(pl.POP_H * 0x5A0))   # see what this call writes
            u.reg_write(UC_ARM_REG_R0, mode)
            u.reg_write(UC_ARM_REG_SP, 0x80003F00)
            u.reg_write(UC_ARM_REG_LR, 0x80001001)
            u.emu_start(CODE | 1, 0x80001000)
            wrote = any(u.mem_read(VRAM + pl.POP_Y * 0x5A0, pl.POP_H * 0x5A0))
            u.mem_write(VRAM + pl.POP_Y * 0x5A0, before)
            return wrote

        u.mem_write(popup_state, bytes(pl.POPUP_STATE_BYTES))
        self.assertFalse(call(pl.POP_KEEP, 1000))        # not shown: keep does nothing
        self.assertTrue(call(pl.POP_PAINT, 1000))        # first paint blits
        self.assertFalse(call(pl.POP_PAINT, 1010))       # intact: no blit
        self.assertFalse(call(pl.POP_KEEP, 1020))        # intact
        u.mem_write(alpha_vram + pl.POP_Y * 0x2D0, bytes(pl.POP_H * 0x2D0))  # the overlay lost it
        self.assertFalse(call(pl.POP_KEEP, 1030))        # within POPUP_CHECK_MS of the last check
        self.assertTrue(call(pl.POP_KEEP, 1020 + pl.POPUP_CHECK_MS))   # checked: painted again
        self.assertFalse(call(pl.POP_KEEP, 1020 + 2 * pl.POPUP_CHECK_MS))
        # Part of it lost: a 40x12 patch in the box (an overlay icon) clears its alpha.
        for y in range(pl.POP_Y + 30, pl.POP_Y + 42):
            u.mem_write(alpha_vram + y * 0x2D0 + pl.POP_X + 300, bytes(40))
        self.assertTrue(call(pl.POP_KEEP, 1020 + 3 * pl.POPUP_CHECK_MS))
        self.assertFalse(call(pl.POP_KEEP, 1020 + 4 * pl.POPUP_CHECK_MS))
        self.assertEqual(struct.unpack_from('<I', u.mem_read(popup_state, 16), 12)[0], 1)  # working

    def test_imenu_badge_portrait_erase_exact_box(self):
        from unicorn import UC_HOOK_CODE
        from z30_extensions.features.photo import imenu_page2 as ip

        img, rep = build(self.stock, ['shutter-sound', 'imenu-page2', 'portrait-ui'],
                         menu_tab=True, ready_banner='qemu-test')
        imenu_fn = {k: int(v, 16) for k, v in rep['features']['imenu_page2']['functions'].items()}
        p_off = rep['features']['portrait_ui_control']['state_offset']
        fw_anchor = int(rep['features']['menu_framework']['state_anchor'], 16)

        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        # The whole image: features also live in space reclaimed inside the EG (4a959bd).
        u.mem_map(BASE, (BASE + len(img) + 0x80000 + 0xFFF & ~0xFFF) - BASE)
        u.mem_write(BASE, img)
        for page in (0xC1808000, 0xC181F000, 0xC1829000, 0xC182D000, 0xC1832000, 0xC18EB000):
            u.mem_map(page, 0x1000)
        u.mem_write(ip.UI_SERVICE_PHASE, bytes([1]))
        u.mem_map(0x80000000, 0x4000)
        u.mem_map(0x90000000, 0x80000)
        u.mem_write(fw_anchor, struct.pack('<I', 0x90000000))
        u.mem_write(0x90000000 + 56, struct.pack('<I', 0x5A33534E))

        u.mem_write(0x10199BDC, bytes.fromhex('1eff2fe1'))  # ARM bx lr
        for addr in (pl.VG_IMAGE, pl.VG_RECT, pl.VG_GETI, pl.VG_SETI):
            u.mem_write(addr, bytes.fromhex('7047'))         # Thumb bx lr

        def copy_hook(uc, a, s, d):
            dst, src, n = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
            u.mem_write(dst, bytes(u.mem_read(src, n)))
            u.reg_write(UC_ARM_REG_R0, dst)

        ori_box = [None]
        rects = []

        def image_hook(uc, a, s, d):
            desc = u.reg_read(UC_ARM_REG_R0)
            if ori_box[0] is not None:
                u.mem_write(desc + 0x18, struct.pack('<4h', *ori_box[0]))
            u.reg_write(UC_ARM_REG_R0, 0)

        def rect_hook(uc, a, s, d):
            ptr = u.reg_read(UC_ARM_REG_R0)
            byp = struct.unpack('<I', u.mem_read(0x90000000 + p_off + pu.R_BYPASS, 4))[0]
            rects.append((struct.unpack('<4i', u.mem_read(ptr, 16)), byp))
            u.reg_write(UC_ARM_REG_R0, 0)

        u.hook_add(UC_HOOK_CODE, copy_hook, begin=0x10199BDC, end=0x10199BDC)
        u.hook_add(UC_HOOK_CODE, image_hook, begin=pl.VG_IMAGE, end=pl.VG_IMAGE)
        u.hook_add(UC_HOOK_CODE, rect_hook, begin=pl.VG_RECT, end=pl.VG_RECT)
        for addr in (pl.VG_GETI, pl.VG_SETI):
            u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: u.reg_write(UC_ARM_REG_R0, 0), begin=addr, end=addr)

        clock = [0]

        def call_badge(view=3, state=0, substate=0, nav=0):
            clock[0] += 500
            u.mem_write(0xC18EB098, struct.pack('<I', clock[0]))
            u.mem_write(ip.TARGET, bytes([2]))
            u.mem_write(ip.VIEW_KIND, bytes([view]))
            u.mem_write(ip.IMENU, bytes([state, substate]))
            u.mem_write(ip.NAV_STATE, bytes([nav]))
            u.reg_write(UC_ARM_REG_SP, 0x80003800)
            u.reg_write(UC_ARM_REG_LR, 0x80001001)
            u.emu_start(imenu_fn['imenu_badge'], 0x80001000, count=5000)

        # Portrait ori=2: portrait_image rewrites (644,234,708,266) -> (384, 8, 416, 72)
        ori_box[0] = (384, 8, 416, 72)
        call_badge(view=3, state=0)
        self.assertEqual(rects, [])
        # Exit to live view (VIEW_KIND=0): MUST erase physical (384, 408, 32, 64) with R_BYPASS=1
        call_badge(view=0, state=3)
        self.assertEqual(rects, [((384, 408, 32, 64), 1)])
        self.assertEqual(struct.unpack('<I', u.mem_read(0x90000000 + p_off + pu.R_BYPASS, 4))[0], 0)

        # Portrait ori=1: portrait_image rewrites -> (304, 408, 336, 472)
        rects.clear()
        ori_box[0] = (304, 408, 336, 472)
        call_badge(view=3, state=0)
        # Rotate to ori=2 while still on i-menu grid: old ori=1 box (304, 8, 32, 64) erased immediately
        ori_box[0] = (384, 8, 416, 72)
        call_badge(view=3, state=0)
        self.assertEqual(rects, [((304, 8, 32, 64), 1)])
        # Enter State-2 dial strip: current ori=2 box (384, 408, 32, 64) erased immediately
        rects.clear()
        call_badge(view=3, state=2)
        self.assertEqual(rects, [((384, 408, 32, 64), 1)])
        self.assertEqual(struct.unpack('<I', u.mem_read(0x90000000 + p_off + pu.R_BYPASS, 4))[0], 0)


if __name__ == '__main__':
    unittest.main()
