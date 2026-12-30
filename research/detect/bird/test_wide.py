# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Regression tests for dual-view and joint ranking features (no USB or CUDA)."""

import unittest
import numpy as np
from wide_data import relative, wide
from wide_scene import features
from wide_pairs import pairs
from inject_bird import VARIANTS
from train_p2_local import Local


class WideTests(unittest.TestCase):
    def test_candidate_order_and_boundaries(self):
        props = np.zeros((1, 4, 5), dtype=int)
        props[0, :, 0] = [0, 40, 80, 300]
        props[0, :, 2] = [120, 119, 118, 117]
        rank = np.zeros((1, 4, 4), 'u1')
        rank[0, :, 0] = [255, 1, 20, 15]
        a = relative(props, rank)
        np.testing.assert_array_equal(a[0, :, 3], [64, 128, 64, 0])
        np.testing.assert_array_equal(a[0, :, 4], [128, 128, 128, 0])
        self.assertEqual(a[0, 0, 1], 255)
        self.assertEqual(a[0, 1, 1], 0)
        ix = [2, 0, 3, 1]
        np.testing.assert_array_equal(relative(props[:, ix], rank[:, ix]), a[:, ix])

    def test_border_views(self):
        rng = np.random.default_rng(654)
        image = rng.integers(0, 256, (1, 224, 320), dtype='u1')
        props = np.array([[[2, 2], [318, 222], [160, 112], [170, 60]]])
        out = pairs(image, props)
        for j, (x, y) in enumerate(props[0]):
            roi = np.pad(image[0], 32, mode='edge')[y : y + 64, x : x + 64]
            np.testing.assert_array_equal(out[0, j, 0], roi[16:48, 16:48])
            np.testing.assert_array_equal(out[0, j, 1], (roi.reshape(32, 2, 32, 2).sum((1, 3)) + 2) // 4)

    def test_pyramid_boundaries(self):
        buf = np.zeros((1, 46760), 'u1')
        buf[:, 17640:17660] = 11
        buf[:, 40040:40064] = 19
        props = np.zeros((1, 4, 5), int)
        a = wide(buf, props)
        self.assertEqual(a.shape, (1, 4, 256))
        np.testing.assert_array_equal(a[0, 0, :20], 11)
        np.testing.assert_array_equal(a[0, 0, 160:208], 19)
        np.testing.assert_array_equal(a[0, 0, 208:], 0)

    def test_scene_reductions(self):
        a = features(np.full((1, 46760), 255, 'u1'))[0]
        self.assertEqual(len(a), 228)
        np.testing.assert_array_equal(a[:48], 255)
        np.testing.assert_array_equal(a[48:72], 255**2 // 64)
        np.testing.assert_array_equal(a[72:120], 0)
        np.testing.assert_array_equal(a[120:], 255)

    def test_view_adapter_and_modes(self):
        self.assertNotIn('views', Local().layers)
        self.assertEqual(tuple(Local(2).layers['views'].conv.weight.shape), (4, 8, 1, 1))
        self.assertEqual(VARIANTS['wide'][0], 20)
        self.assertEqual(VARIANTS['real'][0], 19)
        self.assertNotEqual(VARIANTS['wide'][2], VARIANTS['real'][2])
