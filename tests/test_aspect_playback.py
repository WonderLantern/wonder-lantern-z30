# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the Z30 preview selector and dimension check with simulated file I/O."""

import struct
import sys
import unittest
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0

from z30_extensions.build import build
from z30_extensions.container import extract_eg

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
sys.path.insert(0, str(ROOT / 'tools'))
from verify_aspect_raw_playback import DESC, INFO, OBJ, OUT, REGS, Fixture


class GridFixture(Fixture):
    def __init__(self, stock, image):
        super().__init__(stock, image)
        self.u.hook_add(UC_HOOK_CODE, self.read_preview, begin=0x103A1FDE, end=0x103A1FDE)

    def read_preview(self, u, address, size, data):
        # Supply the stream size independently of the prepared descriptor.
        kind, file_type, buf = (u.reg_read(reg) for reg in REGS[:3])
        assert (kind, file_type) == (4, 0)
        u.mem_write(buf + 12, struct.pack('<3I', 1024, *self.preview[kind]))
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def check_read(self):
        self.u.mem_write(OBJ + 0x3C, struct.pack('<I', INFO))
        self.u.mem_write(OBJ + 14, b'\0')
        self.u.mem_write(OUT + 4, struct.pack('<HH', 1, 3))  # small preview, JPEG decoder
        self.call(0x1034080A, (OBJ, OUT))
        return self.u.mem_read(OBJ + 14, 1)[0]  # native read error

    def select(self, row):
        self.u.mem_write(0xC18CA684, b'\0')  # reset the native stream preference cursor
        if self.call(0x103AE88A, (row, OUT, INFO, DESC)) != 1:
            raise AssertionError(f'No preview selected for row {row}')
        return self.u.mem_read(OUT, 1)[0]


@unittest.skipUnless(SOURCE.exists(), 'needs Z_30_0120.bin')
class AspectPlaybackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stock = extract_eg(SOURCE.read_bytes())
        image, report = build(stock, preset='aspect-profiles')
        cls.profiles = report['features']['aspect_profiles']['profiles']
        cls.current = GridFixture(stock, image)
        cls.stock = GridFixture(stock, stock)

    def test_jpeg_grid_reads_actual_preview(self):
        for profile in self.profiles:
            for wh in profile['jpeg_wh']:
                for flags in (0, 1 << 4, 1 << 11):
                    with self.subTest(wh=wh, flags=flags):
                        fx = self.current
                        fx.prepare(wh, 0, flags)
                        fx.preview = dict(zip((4, 5), profile['preview_wh']))
                        fx.call(0x103472DE, (OBJ,))
                        self.assertEqual([q[0] for q in fx.queries].count(4), 1)
                        for row in (5, 6):
                            self.assertEqual(fx.select(row), 1)
                            self.assertEqual(fx.check_read(), 0)
                        # Smaller cells can still choose the fixed thumbnail.
                        self.assertEqual(fx.select(7), 4)
                        self.assertEqual(fx.u.mem_read(DESC, 24), self._stock_thumbnail(wh, flags))

    def _stock_thumbnail(self, wh, flags):
        self.stock.prepare(wh, 0, flags)
        self.stock.call(0x103472DE, (OBJ,))
        return self.stock.u.mem_read(DESC, 24)

    def test_xpan_mismatch_and_query_fallback(self):
        for fx, failed, preview, expected_error in (
            (self.stock, False, (640, 236), 1),
            (self.current, False, (640, 236), 0),
            (self.current, False, (640, 360), 0),  # legacy file
            (self.current, True, (640, 236), 1),
            (self.current, False, (641, 236), 1),
        ):
            with self.subTest(failed=failed, preview=preview):
                fx.prepare((5568, 2056), 0)
                fx.preview = {4: preview, 5: (1920, 708)}
                fx.failure = failed
                fx.u.mem_write(OBJ + 6, struct.pack('<H', 1))
                fx.call(0x10340C84, (OBJ,))
                self.assertEqual(fx.check_read(), expected_error)
                if expected_error:
                    self.assertEqual(struct.unpack('<2H', fx.u.mem_read(INFO + 0x39C, 4)), (640, 360))
                fx.failure = False
