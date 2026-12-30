# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fast regression checks for rank packing and border arithmetic. No camera or checkpoints required."""

import unittest
import numpy as np
from body_data import crop
from rank_data import proposals
from train_rank import inputs


class RankTest(unittest.TestCase):
    def test_spacing_and_stable_ties(self):
        idx = np.arange(40)[None]
        heat = np.full((1, 40, 4), 120, np.uint8)
        order, props = proposals(idx, np.full((1, 40), 118), heat)
        np.testing.assert_array_equal(order, [[0, 2, 4, 6]])
        np.testing.assert_array_equal(props[0, :, 0], [2, 18, 34, 50])
        heat[0, 1, 3] = 121
        _, props = proposals(idx, np.full((1, 40), 118), heat)
        np.testing.assert_array_equal(props[0, 0], [14, 6, 121, 118, 7])

    def test_input_saturation(self):
        f = dict(feat=np.zeros((1, 4, 240), 'u1'), heat=np.tile(np.array([0, 110, 120, 255], 'u1'), (1, 4, 1)))
        z = inputs(f)
        self.assertEqual(z.shape, (1, 4, 244))
        np.testing.assert_array_equal(z[0, 0, -4:], [0, 128, 168, 255])

    def test_native_crop_matches_q4(self):
        frame = np.random.default_rng(49).integers(0, 256, (224, 320), dtype=np.uint8)
        padded = np.pad(frame, 16, mode='edge')
        for x, y in [(2, 2), (318, 2), (2, 222), (318, 222), (166, 114)]:
            np.testing.assert_array_equal(padded[y : y + 32, x : x + 32], crop(frame, x * 16, y * 16, 512))


if __name__ == '__main__':
    unittest.main()
