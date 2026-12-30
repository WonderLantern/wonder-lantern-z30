# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Gyro e-VR: the AF / subject frames follow the stabilizer's extra crop (features/gyro/frames.py)."""
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / 'Z_30_0120.bin'
try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R9,
                                   UC_ARM_REG_SP, UC_ARM_REG_LR)
except ImportError:  # pragma: no cover
    Uc = None

BLOCK, STACK = 0xC6000000, 0x20008000
RECT = 0x20004000


@unittest.skipUnless(FIRMWARE.exists() and Uc, 'needs Z_30_0120.bin and Unicorn')
class GyroFramesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import build
        cls.image, cls.report = build(extract_eg(FIRMWARE.read_bytes()), ['gyro-evr'])

    def run_entry(self, zoom, output=1, photo=0, rect=(0, 60, 720, 420), auto=BLOCK):
        from z30_extensions.features.gyro import frames
        from z30_extensions.features.gyro.builtin import AUTO_CELL, layout
        from z30_extensions.features.gyro.payload import SIZE
        from z30_extensions.platform.z30_120 import BASE
        ctx = BLOCK + layout(SIZE)['ctx']
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(self.image) + 0xFFFF) & ~0xFFFF)
        u.mem_write(BASE, self.image)
        for a, n in ((0xC1832000, 0x1000), (0xC2370000, 0x10000), (0x20000000, 0x10000), (BLOCK, 0x10000)):
            u.mem_map(a, n)
        u.mem_write(AUTO_CELL, struct.pack('<I', auto))
        u.mem_write(ctx + frames.ZOOM_OFFSET, struct.pack('<II', round(zoom * 65536) if zoom else 0, BLOCK + 0x8000))
        u.mem_write(frames.PHOTO_KEY, bytes([photo]))
        u.mem_write(RECT, struct.pack('<4h', *rect))
        sp = STACK - 0x40
        u.mem_write(sp, struct.pack('<I', RECT))          # the caller's stack argument
        regs = {UC_ARM_REG_R0: 0x20001000, UC_ARM_REG_R1: output, UC_ARM_REG_R2: 0x20002000, UC_ARM_REG_R3: 0x20003000}
        for r, v in regs.items():
            u.reg_write(r, v)
        u.reg_write(UC_ARM_REG_SP, sp); u.reg_write(UC_ARM_REG_LR, 0x10000001)
        seen = {}
        def stop(uc, addr, size, _):
            # inside the stock body after the displaced prologue: read its view of the arguments
            s = uc.reg_read(UC_ARM_REG_SP)
            seen['args'] = tuple(uc.reg_read(r) for r in regs)
            seen['r9'] = uc.reg_read(UC_ARM_REG_R9)
            seen['sp'] = s
            ptr = struct.unpack('<I', uc.mem_read(s + 0x48, 4))[0]
            seen['rect'] = struct.unpack('<4h', uc.mem_read(ptr, 8))
            uc.emu_stop()
        u.hook_add(UC_HOOK_CODE, stop, begin=frames.RETURN, end=frames.RETURN + 1)
        u.emu_start(frames.SITE | 1, 0, count=400)
        self.assertEqual(seen['args'], tuple(regs.values()))        # arguments and prologue as stock
        self.assertEqual(seen['r9'], 0x20002000)
        self.assertEqual(seen['sp'], sp - 36 - 0x24)
        self.assertEqual(struct.unpack('<4h', u.mem_read(RECT, 8)), rect)   # the caller's rect is never written
        return seen['rect']

    def test_hooked(self):
        self.assertIn('gyro_evr_frames', self.report['features'])

    def test_stock_rect_without_zoom(self):
        r = (0, 60, 720, 420)
        self.assertEqual(self.run_entry(0), r)                   # idle / OFF
        self.assertEqual(self.run_entry(1.0), r)                 # Native crop
        self.assertEqual(self.run_entry(0.93, photo=1), r)       # photo mode
        self.assertEqual(self.run_entry(0.93, auto=1), r)        # stabilizer requested, not running
        self.assertEqual(self.run_entry(0.93, output=3), r)      # unknown output

    def test_rect_enlarged_by_the_zoom_about_its_centre(self):
        for zoom, out in ((0.93, 1), (0.916, 2), (0.93, 4)):
            x0, y0, x1, y1 = self.run_entry(zoom, output=out)
            self.assertAlmostEqual((x0 + x1) / 2, 360, delta=1)
            self.assertAlmostEqual((y0 + y1) / 2, 240, delta=1)
            self.assertAlmostEqual(x1 - x0, 720 / zoom, delta=1)
            self.assertAlmostEqual(y1 - y0, 360 / zoom, delta=1)
        # a subject 300 px right of the centre in the stock mapping is drawn 300 / 0.93 px right
        x0, _, x1, _ = self.run_entry(0.93)
        self.assertAlmostEqual(x0 + (660 - 0) * (x1 - x0) / 720 - 360, 300 / 0.93, delta=1.5)


if __name__ == '__main__':
    unittest.main()
