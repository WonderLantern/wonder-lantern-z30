# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Highlights roll off smoothly into overexposure in both RGB65 compilers.

Above the stock highlight shoulder (RG01 input 0.875) the target LUT says almost nothing, so the
compiler floors the curve there. It used to floor it at the identity, which for looks whose top
stops short of white (a faded top, many 0310 Flexible Color recipes) put a cliff of up to a third
of the range into RG01 at 0.875: on the camera, bright areas going into overexposure jumped
towards white, then back, with a hue shift. The floor now continues the curve's own slope.
"""
import unittest

import numpy as np

from z30_extensions.host import photo_lut
from z30_extensions.host.cloud_np3 import compiler as cloud

COMPILERS = {'Photo LUT': photo_lut.compile_grid65_to_rgb65_isp,
             'Cloud Color': cloud.compile_grid65_to_rgb65_isp}


def _scaled_grid(top, size=17):
    u = np.linspace(0.0, 1.0, size)
    b, g, r = np.meshgrid(u, u, u, indexing='ij')
    rows = (np.stack((r, g, b), axis=-1) * top).reshape(-1, 3)
    return cloud.resample_to_65_u16(size, rows.tolist())


def _curves(rg):
    return np.array([rg['rgb_r'], rg['rgb_g'], rg['rgb_b']], dtype=np.int64)


class HighlightRolloffTest(unittest.TestCase):
    def test_faded_top_has_no_cliff(self):
        grid = _scaled_grid(0.80)
        for name, compile_ in COMPILERS.items():
            with self.subTest(name):
                curves = _curves(compile_(grid)[2])
                steps = np.diff(curves, axis=1)
                below = steps[:, 40:56].max()
                above = steps[:, 56:].max()
                self.assertLessEqual(above, 2 * below, f'{name}: RG01 step {above} above 0.875 vs {below} below')
                # and the top stays near the look's own white, not the camera's
                self.assertLess(curves[:, -1].max(), 0.80 * 4095 * 1.10)

    def test_full_range_look_still_reaches_white(self):
        grid = _scaled_grid(1.0)
        for name, compile_ in COMPILERS.items():
            with self.subTest(name):
                curves = _curves(compile_(grid)[2])
                self.assertGreaterEqual(curves[:, -1].min(), 4000)
                self.assertTrue((np.diff(curves, axis=1) >= 0).all())


if __name__ == '__main__':
    unittest.main()
