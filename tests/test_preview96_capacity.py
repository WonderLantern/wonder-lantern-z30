# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline regression checks for the ISP capacity experiment."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
try:
    import preview96_capacity as cap
except ModuleNotFoundError as error:
    if error.name != 'scipy':
        raise
    cap = None


@unittest.skipIf(cap is None, 'capacity study needs SciPy')
class CapacityTest(unittest.TestCase):
    def setUp(self):
        np = cap.np
        stock, pre = cap.ev.samples(384, 233)
        self.sectors = np.tile([256, 0, 0, 0], (32, 1)) + np.random.default_rng(41).integers(-12, 13, (32, 4))
        self.frames = [(stock, pre, cap.ev.srgb_to_lab(stock), np.tile(cap.ev.U65, (3, 1)),
                        np.zeros(6), np.ones(5), w) for w in cap.ev.STRENGTHS]

    def test_layouts_match_baseline_before_fit(self):
        for frame in self.frames:
            expected = cap.r.error(frame, self.sectors)
            for mode in cap.MODES:
                p = cap.initial(frame, self.sectors, mode)
                cap.np.testing.assert_allclose(cap.Model(frame).error(p), expected, atol=1e-8)

    def test_shared_layout_and_monotone_curves(self):
        models = [cap.Model(frame) for frame in self.frames]
        start = cap.initial(self.frames[0], self.sectors, 'hs_rgb_y5')
        table = cap.fit(models, start, 'hs_rgb_y5', iterations=1)
        self.assertEqual(len(table), 11)
        for idx, model in enumerate(models):
            p = cap.blended(table, idx)
            self.assertTrue(cap.np.all(cap.np.diff(p[4:7]) >= 0))
            self.assertTrue(cap.np.isfinite(model.error(p)).all())

    def test_guard_rejects_stress_regression_without_seeing_test(self):
        row = dict(validate=[2., 1., 1.5], validate_post=[2., 2.1, 1.9], photo=[2., .1, 3.])
        self.assertEqual(cap.select_mode(row, [1]), 0)
        self.assertEqual(cap.select_mode(row, [1, 2]), 2)
