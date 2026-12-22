# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""NP3 and .cube bug fixes from #94: toned monochrome, explicit desaturation, legacy sliders,
and .cube values that would compile into a corrupt table."""
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_np3_and_direct_isp import _make_np3  # noqa: E402

from z30_extensions.host import np3, np3_basis, photo_lut as lut  # noqa: E402


class CubeParsingTest(unittest.TestCase):
    BODY = '0 0 0\n' * 8

    def test_rejects(self):
        cases = {
            'nan': 'LUT_3D_SIZE 2\n' + 'nan 0 0\n' + '0 0 0\n' * 7,
            'inf': 'LUT_3D_SIZE 2\n' + '0 inf 0\n' + '0 0 0\n' * 7,
            'duplicate domain': 'LUT_3D_SIZE 2\nDOMAIN_MIN 0 0 0\nDOMAIN_MIN 0 0 0\n' + self.BODY,
            'non-finite domain': 'LUT_3D_SIZE 2\nDOMAIN_MAX 1 nan 1\n' + self.BODY,
            'short domain': 'LUT_3D_SIZE 2\nDOMAIN_MAX 1 1\n' + self.BODY,
            '1D': 'LUT_1D_SIZE 2\nLUT_3D_SIZE 2\n' + self.BODY,
        }
        for name, text in cases.items():
            with self.subTest(name):
                with self.assertRaises(ValueError):
                    lut.parse_cube_text(text)

    def test_accepts_explicit_unit_domain(self):
        text = 'TITLE "x"\nLUT_3D_SIZE 2\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n' + self.BODY
        self.assertEqual(lut.parse_cube_text(text)[0], 2)


class MonoTest(unittest.TestCase):
    def test_toned_mono_keeps_its_chroma(self):
        axis = np.linspace(0, 1, 65)
        z, y, x = np.meshgrid(axis, axis, axis, indexing='ij')
        luma = 0.299 * x + 0.587 * y + 0.114 * z
        grey = np.repeat(luma[..., None], 3, axis=-1)
        sepia = np.clip(grey + 0.012 * np.sin(np.pi * luma)[..., None] * np.array([1, 0, -1]), 0, 1)
        to_u16 = lambda g: np.floor(g * 65535 + 0.5).astype(np.uint16)  # noqa: E731
        self.assertTrue(lut.is_pure_mono(to_u16(grey)))
        self.assertFalse(lut.is_pure_mono(to_u16(sepia)))
        # The old 17^3 sample summed to < 0.04 for this sepia and called it B&W.
        c = sepia[::4, ::4, ::4]
        self.assertLess(np.max(np.abs(c[..., 0] - c[..., 1]) + np.abs(c[..., 1] - c[..., 2])), 0.04)
        mp, _, _ = lut.compile_grid65_to_rgb65_isp(to_u16(sepia))
        self.assertFalse(mp['flags'] & lut.MIPU_FLAG_BW)
        self.assertTrue(any(mp['y2c']))


class Np3Test(unittest.TestCase):
    def test_flexible_with_legacy_sliders_uses_the_grid(self):
        rec = np3.parse_np3_bytes(_make_np3())
        self.assertTrue(np3_basis.can_compile_flexible_basis(rec))
        for key in np3_basis.LEGACY_SLIDERS:
            with self.subTest(key):
                r = dict(rec, params=dict(rec['params'], **{key: 2}))
                self.assertFalse(np3_basis.can_compile_flexible_basis(r))

    def test_explicit_desaturation_leaves_no_chroma(self):
        x = np.random.default_rng(5).uniform(0, 1, (2000, 3))
        flat = dict(grading_sh=(0, 0, 0), blender_red=(0, 0, 0))
        out = np3.evaluate_np3_rgb(x, np3.parse_np3_bytes(_make_np3(fc_saturation=-100, **flat)))
        self.assertLess(np.ptp(out, axis=1).max(), 1e-9)
        rec = np3.parse_np3_bytes(_make_np3(fc_saturation=0, **flat))
        rec = dict(rec, color_blender=[dict(hue=0, chroma=-100, brightness=0)] * 8)
        self.assertLess(np.ptp(np3.evaluate_np3_rgb(x, rec), axis=1).max(), 1e-9)
        # A partial desaturation still leaves colour.
        out = np3.evaluate_np3_rgb(x, np3.parse_np3_bytes(_make_np3(fc_saturation=-50, **flat)))
        self.assertGreater(np.ptp(out, axis=1).max(), 0.05)


if __name__ == '__main__':
    unittest.main()
