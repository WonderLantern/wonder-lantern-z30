# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn verification of Astro Red Night Mode (red-night) LCD RGB output gamma LUT."""
import struct
import unittest
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP,
)

from z30_extensions.assembly import assemble, constant
from z30_extensions.build import build
from z30_extensions.features.liveview import red_night
from z30_extensions.container import extract_eg
from z30_extensions.features.liveview.red_night_ui import (
    DISP_SET_RGB_GAMMA, GR_Y2R_DIM, GR_Y2R_RED, GR_Y2R_STOCK, LCD_GR_RPGEN,
    LCD_GR_TRG, LCD_GR_Y2R0, LCD_MGR, LCD_OUT_TRG,
    LCD_TBLCTL, R_SCALES, STATE_APPLIED_LVL, STATE_APPLIES, STATE_HOOKS,
    STATE_LAST_BANK, STATE_LAST_RET,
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

    # LCD running, active bank = 0 (bit 16 = 0), TBLCTL = 0x00000202, GR0 running with stock BT.601 Y2R
    uc.mem_write(LCD_OUT_TRG, struct.pack('<I', 0x00000013))
    uc.mem_write(LCD_TBLCTL, struct.pack('<I', 0x00000202))
    uc.mem_write(LCD_GR_TRG, struct.pack('<I', 0x00000003))
    uc.mem_write(LCD_GR_Y2R0, struct.pack('<3I', *GR_Y2R_STOCK))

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


class RedNightCardBootTests(unittest.TestCase):
    def test_boot_result_and_apply_calls(self):
        boot, ensure, get, apply = (BASE + off for off in (0x100, 0x200, 0x300, 0x400))
        state = BASE + 0x1000
        code = assemble(red_night.boot_restore_source(ensure, get, apply), boot, red_night.BOOT_BYTES)
        for ready, found, mode, applied, expected in (
            (0, 1, 1, 1, 0), (1, 0, 1, 1, 0), (1, 1, 0, 0, 1),
            (1, 1, 1, 1, 1), (1, 1, 4, 1, 1), (1, 1, 5, 0, 0),
        ):
            with self.subTest(ready=ready, found=found, mode=mode, applied=applied):
                uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
                uc.mem_map(BASE, 0x3000)
                uc.mem_write(boot, code)
                uc.mem_write(state, struct.pack('<II', mode, 0xFFFFFFFF))
                for addr, result in ((ensure, ready), (get, state if found else 0)):
                    uc.mem_write(addr, assemble(constant('r0', result) + 'bx lr;', addr, 32))
                stub = constant('r1', state) + f'str r0,[r1,#4];movs r0,#{applied};bx lr;'
                uc.mem_write(apply, assemble(stub, apply, 32))
                self.assertEqual(_call(uc, boot, BASE + 0x3000), expected)
                seen, = struct.unpack('<I', uc.mem_read(state + 4, 4))
                self.assertEqual(seen, mode if ready and found and mode else 0xFFFFFFFF)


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

    def test_mode2_programs_hardware_osd_gry2r_and_keeps_image_normal(self):
        uc, _, rn_state, sp = _make_uc(self.image, self.report)
        apply_fn = int(self.report['features']['red_night_control']['functions']['rednight_apply'], 16)
        tick_fn = int(self.report['features']['red_night']['tick'], 16)

        # Select Mode 2: Menu/UI red (mode = 4) -> GR0 Y2R becomes pure red (0x40, 0, 0),
        # while LCD RGB Output Gamma LUT stays stock so LiveView/Playback image stays normal!
        uc.mem_write(rn_state, struct.pack('<I', 4))
        self.assertEqual(_call(uc, apply_fn, sp, r0=4), 1)
        self.assertEqual(struct.unpack('<3I', uc.mem_read(LCD_GR_Y2R0, 12)), (GR_Y2R_RED, 0, 0))
        self.assertEqual(struct.unpack('<I', uc.mem_read(LCD_GR_RPGEN, 4))[0], 1)
        self.assertEqual(struct.unpack('<I', uc.mem_read(rn_state + STATE_APPLIED_LVL, 4))[0], 0)
        self.assertGreater(_read_lut(uc, BANK1_G)[-1], 200)
        self.assertGreater(_read_lut(uc, BANK1_B)[-1], 200)

        # Select Mode 2: Menu/UI dim (mode = 5) -> GR0 Y2R becomes 55% red (0x23, 0, 0)
        uc.mem_write(rn_state, struct.pack('<I', 5))
        uc.mem_write(LCD_TBLCTL, struct.pack('<I', 0x00010206))
        self.assertEqual(_call(uc, apply_fn, sp, r0=5), 1)
        self.assertEqual(struct.unpack('<3I', uc.mem_read(LCD_GR_Y2R0, 12)), (GR_Y2R_DIM, 0, 0))

        # Simulate DISP reset on standby wake (GRY2R reset back to stock BT.601) -> tick restores dim red!
        uc.mem_write(LCD_GR_Y2R0, struct.pack('<3I', *GR_Y2R_STOCK))
        uc.mem_write(LCD_GR_RPGEN, struct.pack('<I', 0))
        _call(uc, tick_fn, sp)
        self.assertEqual(struct.unpack('<3I', uc.mem_read(LCD_GR_Y2R0, 12)), (GR_Y2R_DIM, 0, 0))
        self.assertEqual(struct.unpack('<I', uc.mem_read(LCD_GR_RPGEN, 4))[0], 1)

        # Turn OFF (mode = 0) -> restores stock BT.601 GRY2R!
        uc.mem_write(rn_state, struct.pack('<I', 0))
        self.assertEqual(_call(uc, apply_fn, sp, r0=0), 1)
        self.assertEqual(struct.unpack('<3I', uc.mem_read(LCD_GR_Y2R0, 12)), GR_Y2R_STOCK)


if __name__ == '__main__':
    unittest.main()
