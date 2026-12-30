# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn verification of Z30 native live-view crop & black-bar Photo Aspect (Z5 B18 port)."""
import struct
import unittest
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
from unicorn.arm_const import (
    UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP,
)

from z30_extensions.build import build
from z30_extensions.container import extract_eg
from z30_extensions.features.aspect import native_lv as nlv

SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'


class AspectNativeLvTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SOURCE.exists():
            raise unittest.SkipTest('Z_30_0120.bin not available')
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, preset='full')

    def _make_uc(self):
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        rom_base = 0x10020000
        rom_size = (len(self.image) + 0xFFF) & ~0xFFF
        u.mem_map(rom_base, rom_size)
        u.mem_write(rom_base, self.image)

        u.mem_map(0xC1800000, 0x00100000)
        u.mem_map(0xC2370000, 0x00010000)
        u.mem_map(0x80000000, 0x00010000)

        aspect = self.report['features']['aspect_profiles']
        fn = {k: int(v, 16) & ~1 for k, v in aspect['functions'].items()}
        state = 0x80002000
        area_val = [2]

        # Stub aspect_get and GET (0x10465984) and the stock orig continuations.
        for addr in (
            fn['aspect_get'], nlv.GET,
            fn['aspect_lv_elby_orig'], fn['aspect_lv_crop_orig'],
            fn['aspect_lv_fit_orig'], nlv.LV_MSG[0] + 8,
        ):
            u.mem_write(addr & ~1, bytes.fromhex('7047'))

        def ret(val=0):
            u.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
            u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        def hook(uc, addr, size, _):
            if addr == fn['aspect_get']:
                ret(state)
            elif addr == nlv.GET:
                ret(area_val[0])
            elif addr == fn['aspect_lv_elby_orig']:
                desc = uc.reg_read(UC_ARM_REG_R0)
                # Simulate stock Area 2 still-LV output
                uc.mem_write(desc + 0x1E, struct.pack('<2H', 1390, 780))
                uc.mem_write(desc + 0x2C, struct.pack('<I', 0xD0000000))
                uc.mem_write(desc + 0x30, struct.pack('<I', 0xD0008000))
                ret(0)
            elif addr == fn['aspect_lv_crop_orig']:
                out_sz = uc.reg_read(UC_ARM_REG_R1)
                uc.mem_write(out_sz, struct.pack('<2H', 1390, 780))
                ret(0)
            elif addr == fn['aspect_lv_fit_orig']:
                # Simulate stock 16:9 fit rects on LCD (720x480 -> (0,36,720,444)) and HDMI (1920x1080)
                for a, rect in (
                    (nlv.FIT_RECTS[0], (0, 36, 720, 444)),
                    (nlv.FIT_RECTS[1], (0, 36, 720, 444)),
                    (nlv.FIT_RECTS[2], (0, 0, 1920, 1080)),
                    (nlv.FIT_RECTS[3], (0, 0, 1920, 1080)),
                ):
                    uc.mem_write(a, struct.pack('<4h', *rect))
                ret(0)

        u.hook_add(UC_HOOK_CODE, hook)
        return u, fn, state, area_val

    def _call(self, u, addr, *args):
        STOP = 0x80000100
        u.reg_write(UC_ARM_REG_CPSR, 0x30)
        for reg, val in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
            u.reg_write(reg, val & 0xFFFFFFFF)
        u.reg_write(UC_ARM_REG_SP, 0x80008000)
        u.reg_write(UC_ARM_REG_LR, STOP | 1)
        u.emu_start(addr | 1, STOP, count=20000)
        return u.reg_read(UC_ARM_REG_R0)

    def test_default_full_build_uses_native_lv_without_soft_mask(self):
        ap = self.report['features']['aspect_profiles']
        self.assertIsNotNone(ap['native_liveview_mask'])
        self.assertNotIn('soft_mask', ap)
        self.assertEqual(ap['liveview_native_output_profiles'], [])

    def test_elby_crop_elbr_fit_for_all_profiles(self):
        u, fn, state, area_val = self._make_uc()
        desc = 0xC1810000
        info = 0xC1810400
        out_sz = 0x80003000
        out_rect = 0x80003010

        u.mem_write(info, bytes(0x500))
        u.mem_write(info + 0x4D4, bytes([2]))  # Area 2

        for idx, row in enumerate(nlv.lv_geometries(), 1):
            u.mem_write(state, struct.pack('<I', idx))
            area_val[0] = 2

            # 1. ELBY_FILL (kind=0x1b updates plane_uv +0x30; kind=0x2b keeps +0x30)
            self._call(u, fn['aspect_lv_elby'], desc, info, 0x1B)
            st = (row['w'] + 15) & ~15
            self.assertEqual(struct.unpack('<2H', u.mem_read(desc + 0x1A, 4)), (st, st))
            self.assertEqual(struct.unpack('<2H', u.mem_read(desc + 0x1E, 4)), (row['w'], row['h']))
            self.assertEqual(struct.unpack('<2H', u.mem_read(desc + 0x26, 4)), (row['x0'], row['y0']))
            self.assertEqual(struct.unpack('<4H', u.mem_read(desc + 0x38, 8)),
                             (row['ix'], row['iy'], row['iw'], row['ih']))
            self.assertEqual(struct.unpack('<2H', u.mem_read(desc + 0x44, 4)), (row['ow'], row['oh']))
            self.assertEqual(struct.unpack('<I', u.mem_read(desc + 0x30, 4))[0],
                             (0xD0000000 + st * row['h'] + 15) & ~15)

            self._call(u, fn['aspect_lv_elby'], desc, info, 0x2B)
            self.assertEqual(struct.unpack('<I', u.mem_read(desc + 0x30, 4))[0], 0xD0008000)

            # 2. LV_CROP_TBL
            self._call(u, fn['aspect_lv_crop'], info, out_sz, out_rect)
            self.assertEqual(struct.unpack('<2H', u.mem_read(out_sz, 4)), (row['w'], row['h']))
            x1 = row['x0'] + row['ix']
            y1 = row['y0'] + row['iy']
            self.assertEqual(struct.unpack('<4H', u.mem_read(out_rect, 8)),
                             (x1, y1, x1 + row['iw'], y1 + row['ih']))

            # 3. ELBR (area 2, r1=2)
            ptr = self._call(u, fn['aspect_lv_elbr'], 2, 2)
            self.assertEqual(struct.unpack('<2H', u.mem_read(ptr, 4)), (row['ew'], row['eh']))

            # 4. FIT_WRAP
            self._call(u, fn['aspect_lv_fit'], 0x80004000, 0x15)
            lcd = struct.unpack('<4h', u.mem_read(nlv.FIT_RECTS[0], 8))
            if row['fit_q16'] == 0:
                self.assertEqual(lcd, (0, 36, 720, 444))  # 4:3 / 5:4 untouched (native branches)
            else:
                nh = ((720 * row['fit_q16']) >> 16) & ~1
                y0 = (240 - (nh >> 1)) & ~3
                self.assertEqual(lcd, (0, y0, 720, y0 + nh))
                self.assertEqual(lcd[1] % 4, 0)  # 4-pixel YUV 4:2:0 alignment

    def test_lv_msg_injects_once_when_active(self):
        u, fn, state, area_val = self._make_uc()
        ctx, msg = 0x80005000, 0x80005100
        blk = msg + 0x160
        u.mem_write(ctx + 4, bytes([1]))  # manager active
        u.mem_write(msg, bytes(0x1A0))
        u.mem_write(state + nlv.LV_INJECT_OFFSET, struct.pack('<I', 1))
        area_val[0] = 2

        u.reg_write(UC_ARM_REG_CPSR, 0x30)
        u.reg_write(UC_ARM_REG_R0, ctx)
        u.reg_write(UC_ARM_REG_R1, msg)
        u.reg_write(UC_ARM_REG_R2, blk)
        u.reg_write(UC_ARM_REG_SP, 0x80008000)
        u.emu_start(fn['aspect_lv_msg'] | 1, nlv.LV_MSG[0] + 8, count=20000)

        self.assertEqual(struct.unpack('<I', u.mem_read(msg + 0x64, 4))[0], 1)
        self.assertEqual(u.mem_read(msg + 0x68, 1)[0], 2)
        self.assertEqual(struct.unpack('<I', u.mem_read(state + nlv.LV_INJECT_OFFSET, 4))[0], 0)


if __name__ == '__main__':
    unittest.main()
