# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end Unicorn test of the Z7 II-style waveform WL.PATCH on Z30 C 1.20.

Boots the real resident loader with the real waveform WL.PATCH, verifies S=01,
feeds a 720x480 horizontal gradient Y frame through the LCD controller
(0x20144000), enters the patched HISTOGRAM_DRAW site (0x103245FE), and checks:
  1. When object+0x28 != 0 (visible): invalidates Y plane, draws background
     (0x2f4), 5 IRE graticules (0x2da), borders (0x2d9), RLE waveform bars
     (0x2d9/0x2d7/1), calls commit (0x10455E1A), and returns 1 cleanly.
  2. When object+0x28 == 0 (hidden): replays the displaced prologue and resumes
     at 0x10324608 with sb == 0x1073F830 and r6 == object.
"""
import struct
import unittest
from pathlib import Path

try:
    from unicorn import Uc, UC_HOOK_CODE  # noqa: F401
    from unicorn.arm_const import (
        UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
        UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R6, UC_ARM_REG_R9, UC_ARM_REG_SP,
    )
    import keystone  # noqa: F401
except ImportError:
    Uc = None

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'

LCD_BASE = 0x20144000
Y_PLANE = 0x8B000000
UV_PLANE = 0x8B080000
Y_PITCH = 768
UV_PITCH = 768
HIST_OBJ = 0xC5100000
GEOM_TABLE = 0xC5101000
RET_STOP = 0xD0DFD000

RANGE_SERVICE = 0x10035AAC
DRAW_RECT = 0x1032B86C
DRAW_COMMIT = 0x10455E1A


def _has_toolchain():
    try:
        from z30_extensions.features.research import waveform
        waveform._find_toolchain()
        return True
    except Exception:
        return False


@unittest.skipUnless(Uc and SOURCE.exists() and _has_toolchain(),
                     'needs unicorn, keystone, arm-none-eabi-gcc and Z_30_0120.bin')
class WaveformCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions import card
        from z30_extensions.container import extract_eg
        from z30_extensions.features.research import waveform
        cls.eg = extract_eg(SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.eg)
        cls.functions = {
            k: int(v, 16)
            for k, v in cls.resident.report['features']['card_loader']['functions'].items()
        }
        cls.patch, cls.features = waveform.build_patch(cls.eg, cls.resident)
        cls.blob = card.pack(cls.patch)

    def _boot(self):
        from z30_extensions.features.card import loader as cl
        from tests.test_card_loader import Camera

        files = {'A:\\Z30\\WL.PATCH': self.blob}
        cam = Camera(self.resident.image, self.functions, files)
        cam.uc.mem_map(LCD_BASE, 0x1000)
        cam.uc.mem_map(Y_PLANE, 0x100000)

        # Horizontal gradient Y plane (0 on left -> 255 on right).
        row_bytes = bytearray(Y_PITCH)
        for x in range(720):
            row_bytes[x] = (x * 255) // 719
        cam.uc.mem_write(Y_PLANE, bytes(row_bytes) * 480)

        # Neutral gray UV plane (Cb=128, Cr=128) so R == G == B across the gradient.
        cam.uc.mem_write(UV_PLANE, bytes([128]) * (UV_PITCH * 240))

        # LCD controller registers (slot 1 active).
        cam.uc.mem_write(LCD_BASE + 0x204, struct.pack('<I', (480 << 16) | 720))
        cam.uc.mem_write(LCD_BASE + 0x260, struct.pack('<I', 1 << 8))
        cam.uc.mem_write(LCD_BASE + 0x214, struct.pack('<I', Y_PLANE))
        cam.uc.mem_write(LCD_BASE + 0x224, struct.pack('<I', UV_PLANE))
        cam.uc.mem_write(LCD_BASE + 0x240, struct.pack('<I', Y_PITCH))
        cam.uc.mem_write(LCD_BASE + 0x250, struct.pack('<I', UV_PITCH))

        # Stock histogram box geometry table (ctx=0 -> (475, 273, 675, 370)).
        hist_desc = struct.unpack('<I', bytes(cam.uc.mem_read(0x1073F8AC, 4)))[0]
        cam.uc.mem_write(hist_desc + 0x30, struct.pack('<I', GEOM_TABLE))
        cam.uc.mem_write(GEOM_TABLE + 0x0A, struct.pack('<4h', 475, 273, 675, 370))
        cam.uc.mem_write(0xC1821E29, b'\x00')

        self.range_calls = []
        self.rects = []
        self.commits = []

        def svc_range():
            self.range_calls.append((
                cam.r(UC_ARM_REG_R0), cam.r(UC_ARM_REG_R1),
                cam.r(UC_ARM_REG_R2), cam.r(UC_ARM_REG_R3),
            ))
            return 1

        def svc_rect():
            ptr = cam.r(UC_ARM_REG_R0)
            box = struct.unpack('<4h', bytes(cam.uc.mem_read(ptr, 8)))
            self.rects.append((box, cam.r(UC_ARM_REG_R1), cam.r(UC_ARM_REG_R2)))
            return 0

        def svc_commit():
            self.commits.append(cam.r(UC_ARM_REG_R0))
            return 0

        for addr, fn in (
            (RANGE_SERVICE, svc_range),
            (DRAW_RECT, svc_rect),
            (DRAW_COMMIT, svc_commit),
        ):
            cam.services[addr] = fn
            cam.uc.hook_add(UC_HOOK_CODE, cam._service, begin=addr, end=addr)

        for _ in range(cl.START):
            self.assertTrue(cam.tick())

        self.assertIn('S=01', files['A:\\Z30\\WL.LOG'].decode())
        return cam

    def test_visible_draws_waveform_and_hidden_falls_back(self):
        from z30_extensions.features.card import loader as cl
        from z30_extensions.features.research import waveform

        cam = self._boot()
        sp_base = 0xE0010000 - 0x200

        # 1. Visible histogram (object+0x28 = 1) -> draws waveform and returns 1.
        cam.uc.mem_write(HIST_OBJ + 0x28, struct.pack('<I', 1))
        cam.uc.reg_write(UC_ARM_REG_SP, sp_base)
        cam.uc.reg_write(UC_ARM_REG_R0, HIST_OBJ)
        cam.uc.reg_write(UC_ARM_REG_LR, RET_STOP | 1)
        cam.uc.emu_start((waveform.SITE + cl.ALIAS) | 1, RET_STOP, count=2_000_000)

        self.assertEqual(cam.r(UC_ARM_REG_PC), RET_STOP)
        self.assertEqual(cam.r(UC_ARM_REG_R0), 1)
        self.assertEqual(cam.r(UC_ARM_REG_SP), sp_base)
        self.assertEqual(len(self.range_calls), 2)
        self.assertEqual(self.range_calls[0][2], 2)  # D-cache invalidate on Y plane
        self.assertEqual(self.range_calls[1][2], 2)  # D-cache invalidate on UV plane
        self.assertEqual(self.commits, [0])

        # First rect is the full box background (0x2f4).
        self.assertEqual(self.rects[0], ((475, 273, 675, 370), 0x2F4, 0))
        # Next 5 rects are horizontal IRE graticules (0x2da).
        self.assertTrue(all(r[1] == 0x2DA for r in self.rects[1:6]))
        # Next 4 rects are outer borders (0x2d9) + 2 vertical R|G|B dividers (0x2da).
        self.assertEqual([r[1] for r in self.rects[6:10]], [0x2D9, 0x2DA, 0x2DA, 0x2D9])
        # Remaining rects contain R, G, and B parade trace bars.
        trace_colors = {r[1] for r in self.rects[10:]}
        self.assertIn(0x28D, trace_colors)  # Red high
        self.assertIn(0x1DA, trace_colors)  # Green high
        self.assertIn(0x05D, trace_colors)  # Blue high

        # 2. Hidden histogram (object+0x28 = 0) -> falls back cleanly to 0x10324608.
        self.rects.clear()
        self.commits.clear()
        cam.uc.mem_write(HIST_OBJ + 0x28, struct.pack('<I', 0))
        cam.uc.reg_write(UC_ARM_REG_SP, sp_base)
        cam.uc.reg_write(UC_ARM_REG_R0, HIST_OBJ)
        cam.uc.reg_write(UC_ARM_REG_LR, RET_STOP | 1)
        cam.uc.emu_start((waveform.SITE + cl.ALIAS) | 1, waveform.CONTINUE, count=100_000)

        self.assertEqual(cam.r(UC_ARM_REG_PC), waveform.CONTINUE)
        self.assertEqual(cam.r(UC_ARM_REG_R9), waveform.SB_CONST)
        self.assertEqual(cam.r(UC_ARM_REG_R6), HIST_OBJ)
        self.assertEqual(self.rects, [])
        self.assertEqual(self.commits, [])

    def test_portrait_all_four_modes(self):
        cam = self._boot()
        sp_base = 0xE0010000 - 0x200
        # Ensure live-view steady guards pass (UI_SERVICE_PHASE=2, VIEW_KIND=0, OVERLAY_BUSY=0).
        cam.uc.mem_write(0xC181F6FC, b'\x02')
        cam.uc.mem_write(0xC18292AC, b'\x00')
        cam.uc.mem_write(0xC2016904, struct.pack('<I', 0))
        cam.uc.mem_write(0xC20168F8, struct.pack('<I', 0))

        # Map the prebuilt PIC waveform_blob.PAYLOAD directly and invoke wf_paint(0, mode, ori, raw_rect).
        from z30_extensions.features.liveview import waveform_blob
        wf_addr = 0xD0DF0000
        cam.uc.mem_map(wf_addr, 0x4000)
        cam.uc.mem_write(wf_addr, waveform_blob.PAYLOAD)

        # Intercept raw_rect(desc8) at a mapped Thumb address inside the same page.
        raw_rect_addr = wf_addr + 0x3F00
        cam.uc.mem_write(raw_rect_addr, b'\x70\x47')  # bx lr
        raw_rects = []

        def svc_raw_rect():
            ptr = cam.r(UC_ARM_REG_R0)
            desc = struct.unpack('<8I', bytes(cam.uc.mem_read(ptr, 32)))
            raw_rects.append(desc)
            return 0

        cam.services[raw_rect_addr] = svc_raw_rect
        cam.uc.hook_add(UC_HOOK_CODE, cam._service, begin=raw_rect_addr, end=raw_rect_addr)

        for ori, exp_box in ((2, (550, 288, 72, 192)), (1, (98, 0, 72, 192))):
            for mode in (1, 2, 3, 4):
                self.rects.clear()
                self.commits.clear()
                self.range_calls.clear()
                raw_rects.clear()

                cam.uc.reg_write(UC_ARM_REG_SP, sp_base)
                cam.uc.reg_write(UC_ARM_REG_R0, 0)
                cam.uc.reg_write(UC_ARM_REG_R1, mode)
                cam.uc.reg_write(UC_ARM_REG_R2, ori)
                cam.uc.reg_write(UC_ARM_REG_R3, raw_rect_addr | 1)
                cam.uc.reg_write(UC_ARM_REG_LR, RET_STOP | 1)
                cam.uc.emu_start(wf_addr | 1, RET_STOP, count=2_000_000)

                self.assertEqual(cam.r(UC_ARM_REG_PC), RET_STOP)
                self.assertEqual(cam.r(UC_ARM_REG_R0), 1)
                self.assertEqual(cam.r(UC_ARM_REG_SP), sp_base)
                self.assertEqual(self.rects, [], f'DRAW_RECT called in portrait mode={mode} ori={ori}')
                self.assertEqual(self.commits, [], f'DRAW_COMMIT called in portrait mode={mode} ori={ori}')
                self.assertEqual(len(self.range_calls), 1 if mode == 1 else 2)
                self.assertGreater(len(raw_rects), 10, f'mode={mode} ori={ori}')

                # First rect is the rotated portrait box background (0x00000080).
                self.assertEqual(raw_rects[0][:5], (*exp_box, 0x00000080), f'mode={mode} ori={ori}')
                # Every drawn rect must stay inside the rotated portrait box.
                bx, by, bw, bh = exp_box
                for d in raw_rects:
                    rx, ry, rw, rh, rgba = d[:5]
                    self.assertGreater(rw, 0)
                    self.assertGreater(rh, 0)
                    self.assertGreaterEqual(rx, bx)
                    self.assertGreaterEqual(ry, by)
                    self.assertLessEqual(rx + rw, bx + bw)
                    self.assertLessEqual(ry + rh, by + bh)
                    self.assertEqual(d[5:], (0, 0, 0))

    def test_movie_frame_height(self):
        """The movie live view scans out fewer rows than 480: all modes draw, and only from those rows."""
        from z30_extensions.features.liveview import waveform_blob
        cam = self._boot()
        sp_base = 0xE0010000 - 0x200
        wf_addr = 0xD0DF0000
        cam.uc.mem_map(wf_addr, 0x4000)
        cam.uc.mem_write(wf_addr, waveform_blob.PAYLOAD)
        cam.uc.mem_write(0xC181F6FC, b'\x02')
        cam.uc.mem_write(HIST_OBJ + 0x28, struct.pack('<I', 1))

        def paint(mode, width, height):
            self.rects.clear()
            self.commits.clear()
            self.range_calls.clear()
            cam.uc.mem_write(LCD_BASE + 0x204, struct.pack('<I', (height << 16) | width))
            for reg, value in ((UC_ARM_REG_SP, sp_base), (UC_ARM_REG_R0, HIST_OBJ), (UC_ARM_REG_R1, mode),
                               (UC_ARM_REG_R2, 0), (UC_ARM_REG_R3, 0), (UC_ARM_REG_LR, RET_STOP | 1)):
                cam.uc.reg_write(reg, value)
            cam.uc.emu_start(wf_addr | 1, RET_STOP, count=2_000_000)
            self.assertEqual(cam.r(UC_ARM_REG_PC), RET_STOP)
            return cam.r(UC_ARM_REG_R0)

        for height in (400, 404, 408, 480):
            # Black picture; white in the rows below it, which must not be sampled.
            cam.uc.mem_write(Y_PLANE, bytes([16]) * (Y_PITCH * height) + bytes([235]) * (Y_PITCH * (482 - height)))
            for mode in (1, 2, 3, 4):
                with self.subTest(height=height, mode=mode):
                    self.assertEqual(paint(mode, 720, height), 1)
                    self.assertEqual(self.commits, [0])
                    self.assertEqual(self.range_calls[0][:2], (Y_PLANE, Y_PITCH * height))
                    if mode == 1:
                        # Trace rects follow the background, 5 graticules and 2 borders.
                        self.assertTrue(self.rects[8:])
                        self.assertTrue(all(box[1] > 360 for box, _, _ in self.rects[8:]))

        for width, height in ((720, 0), (720, 481), (640, 480), (0, 0)):
            with self.subTest(width=width, height=height):
                self.assertEqual(paint(1, width, height), 0)  # stock histogram instead
                self.assertEqual((self.rects, self.commits), ([], []))


if __name__ == '__main__':
    unittest.main()
