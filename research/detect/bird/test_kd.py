# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Check distillation gradient paths, scoring, and strict retention contracts on CPU."""

import unittest
import numpy as np
import torch
from kd_teacher import Teacher
from kd_analysis import cover
from verify_kd import retained, count
from kd_replay import verify


class TestDistillation(unittest.TestCase):
    def test_teacher_uses_image_and_pyramid(self):
        torch.manual_seed(11)
        torch.set_num_threads(2)
        im = torch.full((1, 224, 320), 100.0, requires_grad=True)
        p = torch.full((1, 28, 40, 24), 84.0, requires_grad=True)
        y = Teacher().eval()(im, p)
        self.assertEqual(tuple(y.shape), (1, 28, 40, 8))
        y[0, 10, 10, [0, 7]].sum().backward()
        for t in (im, p):
            self.assertTrue(torch.isfinite(t.grad).all())
            self.assertGreater(float(t.grad.abs().sum()), 0.0)

    def test_grid_and_size_boundaries(self):
        truth = [('wild', [[7, 7, 9, 9] + [0] * 10 + [1], [0, 0, 40, 40] + [0] * 10 + [1]])]
        self.assertEqual(cover(truth, np.ones((1, 40)), 8, 40)['targets'], 1)
        self.assertEqual(cover(truth, np.ones((1, 40)), 8, 40)['top40'], 0)
        raw = np.zeros((1, 128), '<u4')
        raw[0, 30] = 1
        raw[0, 40:42] = [8 * 16, 8 * 16]
        out = count([dict(is_bird=True, boxes=[[7, 7, 9, 9], [0, 0, 40, 40]])], raw)
        self.assertEqual(out['bins'], [[1, 1], [0, 1], [0, 0]])

    def test_retention_and_repeated_detections(self):
        a = np.zeros((1, 128), '<u4')
        a[0, 30] = 2
        a[0, 40:48] = [1056, 940, 500, 1023, 955, 131, 156, 1]
        a[0, 48:56] = [1670, 2048, 300, 0, 0, 123, 130, 0]
        b = a.copy()
        b[0, 51:53] = [1672, 2052]
        b[0, 55] = 1
        retained(a, b)
        with self.assertRaises(AssertionError):
            verify(a, b)
        for j in (25, 40, 43, 47, 48):
            b = a.copy()
            b[0, j] += 1
            with self.assertRaises(AssertionError):
                retained(a, b)
        b = a.copy()
        b[0, 30] = 1
        with self.assertRaises(AssertionError):
            retained(a, b)
        b = a.copy()
        b[0, 77] = 1
        with self.assertRaises(AssertionError):
            verify(a, b)


if __name__ == '__main__':
    unittest.main()
