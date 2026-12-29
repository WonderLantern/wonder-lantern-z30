# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The 64 MiB LUT live-view fit (compile_grid65_to_rgb65_isp) keeps its best stage.

LM fits the curves, matrix and Y2C for fixed HS01 sectors; solve_hs re-fits the sectors by its
own linear criterion, which can raise the LM objective. Taking the last stage left built-ins
such as Velvia about 0.7 dE00 further from the photo than an earlier pair (tools/
eval_rgb65_preview.py, colours the fit never saw).
"""
import os
import sys
import unittest
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from z30_extensions.host import photo_lut as hl  # noqa: E402

ARCHIVE = Path(hl.__file__).parents[1] / 'builtin_luts.zip'


def _grid(name):
    with zipfile.ZipFile(ARCHIVE) as z:
        size, rows = hl.parse_cube_text(z.read(name).decode('utf-8-sig'))
    return hl.resample_to_65_u16(size, rows)


@unittest.skipUnless(ARCHIVE.exists(), 'needs builtin_luts.zip')
class Rgb65FitTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('OMP_NUM_THREADS', '1')
        cls.grid = _grid('fuji-velvia-50.cube')
        cls.cost, cls.out = {}, {}
        for keep in (False, True):
            debug = {}
            cls.out[keep] = hl.compile_grid65_to_rgb65_isp(cls.grid, fit=dict(keep_best=keep, debug=debug))
            cls.cost[keep] = debug['cost']

    def test_best_pair_never_costs_more(self):
        self.assertLessEqual(self.cost[True], self.cost[False])

    def test_preview_closer_to_the_photo(self):
        import eval_rgb65_preview as ev
        from eval_lut_preview import delta_e2000, srgb_to_lab
        stock, pre = ev.samples(2048, seed=7)
        photo = srgb_to_lab(hl.trilinear_cube_numpy(self.grid.astype(np.float64) / 65535.0, stock))
        err = {k: float(delta_e2000(photo, srgb_to_lab(ev.preview(pre, ev.unpack(*v), 1.0))).mean())
               for k, v in self.out.items()}
        self.assertLess(err[True], err[False] - 0.3, err)

    def test_hardware_limits_unchanged(self):
        mp, hs, rg = self.out[True]
        m = np.asarray(mp['cmat']).reshape(3, 3)
        self.assertTrue(all(sum(row) == 1024 for row in m))
        self.assertLessEqual(np.abs(m[~np.eye(3, dtype=bool)]).max(), round(0.30 * 1024) + 1)
        self.assertTrue(all(np.all(np.diff(rg[k]) >= 0) for k in ('rgb_r', 'rgb_g', 'rgb_b')))
        self.assertLessEqual(max(mp['y2c']), round(1.25 * 1024))


if __name__ == '__main__':
    unittest.main()
