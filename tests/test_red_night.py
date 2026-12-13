"""Unicorn verification of Astro Red Night Mode (red-night) LCD RGB output gamma LUT."""
import struct
import unittest
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP,
)

from z30_extensions.build import build
from z30_extensions.container import extract_eg
from z30_extensions.features.liveview.red_night_ui import (
    DISP_SET_RGB_GAMMA, LCD_MGR, LCD_OUT_TRG, LCD_TBLCTL, MENU_STACK,
    OVERLAY_BUSY0, OVERLAY_BUSY1, R_SCALES, STATE_APPLIED_LVL, STATE_APPLIES,
    STATE_HOOKS, STATE_LAST_BANK, STATE_LAST_RET, VIEW_KIND,
)
from z30_extensions.features.menu.layout import MAGIC, STATE_ANCHOR
from z30_extensions.platform.z30_120 import BASE

STOCK_BIN = Path('Z_30_0120.bin')
RETURN_SENTINEL = 0x10000010

# DISP RGB Output Gamma SRAM bases (for ctx->tbl_offset = 0x10000 in test)
TBL_OFF = 0x10000
BANK0_R, BANK0_G, BANK0_B = 0x24045000 + TBL_OFF, 0x24045080 + TBL_OFF, 0x24045100 + TBL_OFF
BANK1_R, BANK1_G, BANK1_B = 0x24045200 + TBL_OFF, 0x24045280 + TBL_OFF, 0x24045300 + TBL_OFF
# Stock 0x10281b4c reads 33 u32 entries from 0xC1D62F74, 0xC1D6307C, 0xC1D63184
STOCK_GAMMA_B = 0xC1D62F74
STOCK_GAMMA_G = 0xC1D6307C
STOCK_GAMMA_R = 0xC1D63184


def _make_uc(image, report):
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    rom_size = ((len(image) + 0xFFFF) & ~0xFFFF)
    uc.mem_map(BASE, rom_size)
    uc.mem_write(BASE, image)

    # DISP MMIO (0x20140000..0x2014FFFF) and DISP LUT SRAM (0x24040000..0x2406FFFF)
    uc.mem_map(0x20140000, 0x00010000)
    uc.mem_map(0x24040000, 0x00030000)
    # Scatter / BSS RAM covering LCD_MGR (0xC1808170), STATE_ANCHOR (0xC1832D24),
    # stock gamma tables (0xC1D62EF0..0xC1D63208), and OVERLAY_BUSY (0xC20168F8/6904)
    uc.mem_map(0xC1800000, 0x00900000)
    uc.mem_map(0xC3000000, 0x00100000)

    state_base = 0xC3010000
    stack_top = 0xC30F0000
    lcd_ctx = 0xC3020000

    uc.mem_write(STATE_ANCHOR + 16, struct.pack('<I', state_base))
    uc.mem_write(state_base + 56, struct.pack('<I', MAGIC))

    # Populate LCD ctx: +4 = 0x4000 (LCD DISP offset), +8 = TBL_OFF
    uc.mem_write(lcd_ctx, struct.pack('<3I', 0, 0x4000, TBL_OFF))
    uc.mem_write(LCD_MGR + 0x1C, struct.pack('<I', lcd_ctx))

    # Populate all 6 stock 33-entry LCD gamma/calibration tables used by 0x10281b4c:
    # input curves (R/G/B) at 0xC1D62EF0, 0xC1D62F74, 0xC1D62FF8 and
    # panel calibration curves (R/G/B) at 0xC1D6307C, 0xC1D63100, 0xC1D63184.
    lin = [min(i * 8, 255) for i in range(33)]
    for addr in (0xC1D62EF0, 0xC1D62F74, 0xC1D62FF8, 0xC1D6307C, 0xC1D63100, 0xC1D63184):
        uc.mem_write(addr, struct.pack('<33I', *lin))

    # LCD running, active bank = 0 (bit 16 = 0), TBLCTL = 0x00000202
    uc.mem_write(LCD_OUT_TRG, struct.pack('<I', 0x00000013))
    uc.mem_write(LCD_TBLCTL, struct.pack('<I', 0x00000202))

    ctrl = report['features']['red_night_control']
    rn_state = state_base + ctrl['state_offset']
    return uc, lcd_ctx, rn_state, stack_top


def _call(uc, addr, stack_top, r0=0, r1=0, r2=0, r3=0, arg4=None):
    sp = stack_top
    if arg4 is not None:
        sp -= 8
        uc.mem_write(sp, struct.pack('<I', arg4))
    uc.reg_write(UC_ARM_REG_SP, sp)
    uc.reg_write(UC_ARM_REG_LR, RETURN_SENTINEL | 1)
    uc.reg_write(UC_ARM_REG_R0, r0)
    uc.reg_write(UC_ARM_REG_R1, r1)
    uc.reg_write(UC_ARM_REG_R2, r2)
    uc.reg_write(UC_ARM_REG_R3, r3)
    uc.emu_start(addr | 1, RETURN_SENTINEL, timeout=2_000_000)
    return uc.reg_read(UC_ARM_REG_R0)


def _read_lut(uc, base_addr):
    words = struct.unpack('<17I', uc.mem_read(base_addr, 68))
    out = []
    for w in words[:16]:
        out.append(w & 0xFF)
        out.append((w >> 16) & 0xFF)
    out.append(words[16] & 0xFF)
    return out


@unittest.skipUnless(STOCK_BIN.exists(), 'Requires local stock Z_30_0120.bin')
class RedNightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eg = extract_eg(STOCK_BIN.read_bytes())
        cls.image, cls.report = build(cls.eg, ('red-night',))

    def test_apply_skips_when_lcd_inactive(self):
        uc, _, rn_state, sp = _make_uc(self.image, self.report)
        apply_fn = int(self.report['features']['red_night_control']['functions']['rednight_apply'], 16)
        uc.mem_write(LCD_OUT_TRG, struct.pack('<I', 0x00000012))
        self.assertEqual(_call(uc, apply_fn, sp, r0=1), 0)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_APPLIES, 4))[0], 0)

    def test_apply_writes_inactive_bank_and_flips_tblctl(self):
        uc, _, rn_state, sp = _make_uc(self.image, self.report)
        apply_fn = int(self.report['features']['red_night_control']['functions']['rednight_apply'], 16)

        # Active bank = 0 -> apply(2 = Dim red) must write Bank 1 and set bit 2 = 1 in TBLCTL!
        self.assertEqual(_call(uc, apply_fn, sp, r0=2), 1)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_LAST_BANK, 4))[0], 1)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_LAST_RET, 4))[0], 0)
        self.assertEqual(struct.unpack('<I', uc.mem_read(LCD_TBLCTL, 4))[0], 0x00000206)

        r1, g1, b1 = _read_lut(uc, BANK1_R), _read_lut(uc, BANK1_G), _read_lut(uc, BANK1_B)
        self.assertEqual(g1, [0] * 33)
        self.assertEqual(b1, [0] * 33)
        # R must be monotonically rising and scaled to ~55% (max ~139)
        self.assertEqual(r1[0], 0)
        self.assertGreater(r1[-1], 100)
        self.assertLess(r1[-1], 160)

        # Simulate hardware VSYNC switching active bank to 1 (bit 16 = 1), then apply(0 = OFF)
        uc.mem_write(LCD_TBLCTL, struct.pack('<I', 0x00010206))
        self.assertEqual(_call(uc, apply_fn, sp, r0=0), 1)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_LAST_BANK, 4))[0], 0)
        self.assertEqual(struct.unpack('<I', uc.mem_read(LCD_TBLCTL, 4))[0], 0x00010202)
        r0, g0, b0 = _read_lut(uc, BANK0_R), _read_lut(uc, BANK0_G), _read_lut(uc, BANK0_B)
        self.assertGreater(r0[-1], 200)
        self.assertGreater(g0[-1], 200)
        self.assertGreater(b0[-1], 200)

    def test_hook_intercepts_lcd_gamma_only_when_active(self):
        uc, lcd_ctx, rn_state, sp = _make_uc(self.image, self.report)
        r_src, g_src, b_src = 0xC3030000, 0xC3030100, 0xC3030200
        ramp = [min(i * 8, 255) for i in range(33)]
        for a in (r_src, g_src, b_src):
            uc.mem_write(a, struct.pack('<33H', *ramp))

        # Active mode = Ultra-dim (3): calling disp_set_output_rgb_gamma for LCD bank 1 must zero G/B and scale R!
        uc.mem_write(rn_state, struct.pack('<I', 3))
        ret = _call(uc, DISP_SET_RGB_GAMMA, sp, r0=lcd_ctx, r1=1, r2=r_src, r3=g_src, arg4=b_src)
        self.assertEqual(ret, 0)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_HOOKS, 4))[0], 1)
        self.assertEqual(_read_lut(uc, BANK1_G), [0] * 33)
        self.assertEqual(_read_lut(uc, BANK1_B), [0] * 33)
        self.assertEqual(_read_lut(uc, BANK1_R), [(v * R_SCALES[3]) >> 8 for v in ramp])

        # Mode = OFF (0): calling disp_set_output_rgb_gamma passes through stock ramp untouched!
        uc.mem_write(rn_state, struct.pack('<I', 0))
        ret = _call(uc, DISP_SET_RGB_GAMMA, sp, r0=lcd_ctx, r1=1, r2=r_src, r3=g_src, arg4=b_src)
        self.assertEqual(ret, 0)
        self.assertEqual(_read_lut(uc, BANK1_R), ramp)
        self.assertEqual(_read_lut(uc, BANK1_G), ramp)
        self.assertEqual(_read_lut(uc, BANK1_B), ramp)

    def test_mode2_tick_switches_red_in_menu_and_normal_in_liveview(self):
        uc, _, rn_state, sp = _make_uc(self.image, self.report)
        tick_fn = int(self.report['features']['red_night']['tick'], 16)

        # Select Mode 2: Menu dim (mode = 5 -> effective level 2 in menu, 0 in liveview/playback)
        uc.mem_write(rn_state, struct.pack('<I', 5))
        menu_hdr = 0xC3040000
        uc.mem_write(MENU_STACK, struct.pack('<I', menu_hdr))
        uc.mem_write(menu_hdr, struct.pack('<4I', 4, 40, 0, 0xC3041000))  # count = 0
        uc.mem_write(VIEW_KIND, b'\x00')
        uc.mem_write(OVERLAY_BUSY0, struct.pack('<I', 0))
        uc.mem_write(OVERLAY_BUSY1, struct.pack('<I', 0))

        # In LiveView (stack count=0, view_kind=0, busy=0): applied_lvl is already 0 -> no write!
        _call(uc, tick_fn, sp)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_APPLIES, 4))[0], 0)

        # Open full-screen menu (MENU_STACK->count = 2, even with OVERLAY_BUSY0/1 == 0!) -> Dim red!
        uc.mem_write(menu_hdr + 8, struct.pack('<I', 2))
        _call(uc, tick_fn, sp)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_APPLIES, 4))[0], 1)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_APPLIED_LVL, 4))[0], 2)
        self.assertEqual(_read_lut(uc, BANK1_G), [0] * 33)
        self.assertEqual(_read_lut(uc, BANK1_B), [0] * 33)

        # Next tick while still in menu -> no redundant write!
        _call(uc, tick_fn, sp)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_APPLIES, 4))[0], 1)

        # Exit menu to LiveView/Playback (MENU_STACK->count = 0), simulate hardware VSYNC active bank = 1
        uc.mem_write(LCD_TBLCTL, struct.pack('<I', 0x00010206))
        uc.mem_write(menu_hdr + 8, struct.pack('<I', 0))
        _call(uc, tick_fn, sp)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_APPLIES, 4))[0], 2)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_APPLIED_LVL, 4))[0], 0)
        self.assertGreater(_read_lut(uc, BANK0_G)[-1], 200)
        self.assertGreater(_read_lut(uc, BANK0_B)[-1], 200)

        # Open i-menu (VIEW_KIND = 3) -> also turns red!
        uc.mem_write(LCD_TBLCTL, struct.pack('<I', 0x00000202))
        uc.mem_write(VIEW_KIND, b'\x03')
        _call(uc, tick_fn, sp)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_APPLIES, 4))[0], 3)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_APPLIED_LVL, 4))[0], 2)
        self.assertEqual(_read_lut(uc, BANK1_G), [0] * 33)
        self.assertEqual(_read_lut(uc, BANK1_B), [0] * 33)


if __name__ == '__main__':
    unittest.main()
