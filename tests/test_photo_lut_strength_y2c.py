# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Live-view Y2C below 100 % comes from the YS01 row fitted for the strength, when there is one.

The camera blends the other preview parameters linearly with the strength; chroma scales with the
curve slope times Y2C, so the host fits Y2C per strength against the blended photo (YS01, after
RG01). A header without YS01 keeps the linear blend, and 100 % never reads YS01.
"""
import struct
import sys
import unittest
from pathlib import Path

from z30_extensions.features.photo import photo_lut as pl
from z30_extensions.host import photo_lut as hl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_photo_lut_direct_isp as base  # noqa: E402

STOCK = 6000                                   # the VM's stock Y2C table (every entry)
ROWS = [[800, 850, 900, 950, 1000], [500, 520, 540, 560, 580], [300, 310, 320, 330, 340]]


def _payload(bw=False, ys=True):
    flags = hl.MIPU_FLAG_VALID | hl.MIPU_FLAG_DIRECT_ISP | hl.MIPU_FLAG_RGB65 | (hl.MIPU_FLAG_BW if bw else 0)
    mp = base._make_mipu_payload(direct_isp=True, rgb65=True)
    mp = mp[:4] + struct.pack('<I', flags) + mp[8:]
    ys01 = hl.pack_ys01_block(dict(flags=hl.YS01_FLAG_VALID, y2c=ROWS)) if ys else bytes(hl.YS01_BLOCK_BYTES)
    return mp[:hl.MIPU_TOTAL_BYTES + hl.RGB65_BLOCK_BYTES] + ys01


def _gain(q10):
    return (q10 * STOCK + 512) >> 10


@unittest.skipIf(base.Uc is None, 'needs unicorn')
class StrengthY2cTest(unittest.TestCase):
    _setup_mipu_vm = base.DirectIspMipuTest._setup_mipu_vm
    _run_mipu = base.DirectIspMipuTest._run_mipu

    def _y2c(self, strength, **kw):
        uc, writes = self._setup_mipu_vm()
        uc.mem_write(base.MIPU_BUF, _payload(**kw))
        uc.mem_write(base.STATE, struct.pack('<I', 1))
        uc.mem_write(base.STATE + pl.ST_STRENGTH, struct.pack('<I', strength))
        uc.mem_write(base.STOCK_SNAP, bytes(2 * pl.STOCK_SNAP_BYTES))
        uc.mem_write(base.STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 1))
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        return writes['y2c'][(0, 1)]

    def test_partial_strength_takes_its_row(self):
        for strength, row in ((1, ROWS[0]), (2, ROWS[1]), (3, ROWS[2])):
            got = self._y2c(strength)
            self.assertEqual(got[0], _gain(row[0]), strength)
            self.assertEqual(got[128], _gain(row[2]), strength)
            self.assertEqual(got[256], _gain(row[4]), strength)

    def test_full_strength_ignores_ys01(self):
        got = self._y2c(0)
        self.assertEqual(got[128], _gain(1536))      # MP01 anchor 2 as it is

    def test_without_ys01_blends_linearly(self):
        got = self._y2c(1, ys=False)                 # 75 %: (3 * 1536 + 1024 + 2) >> 2
        self.assertEqual(got[128], _gain((3 * 1536 + 1024 + 2) >> 2))

    def test_bw_partial_strength_takes_its_row(self):
        got = self._y2c(2, bw=True)
        self.assertEqual(got[128], _gain(ROWS[1][2]))

    def test_bw_without_ys01_scales_stock(self):
        self.assertEqual(self._y2c(2, bw=True, ys=False)[128], (STOCK * 2 + 2) >> 2)
        self.assertEqual(self._y2c(0, bw=True)[128], 0)


class Ys01PackTest(unittest.TestCase):
    def test_layout(self):
        blob = hl.pack_ys01_block(dict(flags=hl.YS01_FLAG_VALID, y2c=ROWS))
        self.assertEqual(len(blob), hl.YS01_BLOCK_BYTES)
        magic, flags, *vals = struct.unpack('<2I15HH', blob)
        self.assertEqual((magic, flags), (hl.YS01_MAGIC, hl.YS01_FLAG_VALID))
        self.assertEqual(vals[:15], [v for r in ROWS for v in r])
        self.assertEqual(hl.YS01_FILE_OFFSET + hl.YS01_BLOCK_BYTES, hl.YF4_HEADER_BYTES + hl.RGB65_EXT_BYTES)
        self.assertLessEqual(hl.YF4_HEADER_BYTES + hl.RGB65_EXT_BYTES, hl.RGB65_FILE_BYTES)
        self.assertEqual(pl.YS01_OFF, hl.MIPU_EXT_TOTAL_BYTES - hl.YS01_BLOCK_BYTES)

    def test_invalid_is_zero(self):
        self.assertEqual(hl.pack_ys01_block(None), bytes(hl.YS01_BLOCK_BYTES))


if __name__ == '__main__':
    unittest.main()
