# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline checks for issue 96. No camera or firmware image required."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import research_preview96 as r  # noqa: E402
import preview96_stress as stress  # noqa: E402


class PreviewSearchTest(unittest.TestCase):
    def setUp(self):
        self.table = r.np.tile([256., 0., 0., 0.], (32, 1))
        stock, pre = r.ev.samples(512, 596)
        self.frame = (stock, pre, r.srgb_to_lab(stock), r.np.tile(r.ev.U65, (3, 1)),
                      r.np.zeros(6), r.np.ones(5), 1.)

    def test_rounding_matches_thumb_for_signed_coefficients(self):
        s = self.table + [1, -3, 3, -1]
        for q in range(1, 5):
            rounded = (s * q + (4 - q) * self.table + 2) // 4
            r.np.testing.assert_allclose(r.error((*self.frame[:-1], q / 4), s),
                                         r.error(self.frame, rounded))

    def test_joint_search_reduces_error_and_preserves_input(self):
        table = self.table + [8, 4, 0, -2]
        before = table.copy()
        train = [(*self.frame[:-1], w) for w in r.ev.STRENGTHS]
        new = r.refine(train, table)
        r.np.testing.assert_array_equal(table, before)
        self.assertLess(sum(r.error(f, new).mean() for f in train),
                        sum(r.error(f, table).mean() for f in train))
        self.assertLessEqual(abs(new - before).max(), 15)

    def test_bad_candidate_rejected(self):
        self.assertIs(r.select([self.frame], self.table, self.table * 2), self.table)

    def test_no_improvement_keeps_original(self):
        tag, v2, tag3, v3 = stress.choose([self.frame], self.table, self.table, self.table)
        self.assertEqual((tag, tag3), ('original', 'original'))
        self.assertIs(v2, self.table)
        self.assertIs(v3, self.table)

    def test_separate_luma_and_chroma(self):
        full = self.table + [2, -4, 6, -8]
        choices = dict(stress.variants(self.table, full))
        r.np.testing.assert_array_equal(choices['chroma'][:, 2:], self.table[:, 2:])
        r.np.testing.assert_array_equal(choices['luma'][:, :2], self.table[:, :2])
        r.np.testing.assert_array_equal(choices['half'], self.table + [1, -2, 3, -4])

    def test_payload_blend_uses_signed_wide_intermediates(self):
        points = r.np.array([[201, 128, 128]], dtype='uint8')
        table = r.np.zeros((201 + 128 * 256 + 128 * 65536 + 1, 4), dtype='uint8')
        table[-1, :3] = [240, 128, 128]
        params = (self.frame[4], self.frame[3], self.frame[5], self.table)
        ys = dict(y2c=[[1024] * 5] * 3)
        frames = r.frames(None, params, ys, 0, 0, table, points)
        for frame, y in zip(frames, [240, 231, 221, 211], strict=True):
            target = r.srgb_to_lab(r.np.full((1, 3), y / 255))
            r.np.testing.assert_allclose(frame[2], target)
