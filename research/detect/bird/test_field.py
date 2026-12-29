# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Regression checks independent of the camera and the training corpus."""

import unittest
import numpy as np
from PIL import Image
from field_data import extract
from field_audit import outcome
from inject_bird import VARIANTS


class FieldTests(unittest.TestCase):
    def test_visible_and_missing(self):
        im = Image.new('L', (320, 224), 87)
        g = [150, 100, 170, 120, 0, 0, 0, 0, 160, 110, 1, 0, 0, 0, 1]
        [(sample, label)] = extract(im, g, np.random.default_rng(1), 1)
        self.assertEqual(sample.shape, (32, 32))
        self.assertTrue(np.all(sample == 87))
        self.assertEqual(label[3], 1)
        self.assertEqual(label[-1], 20)
        g[10] = 0
        [(_, label)] = extract(im, g, np.random.default_rng(1), 1)
        self.assertEqual(label[1:4], [0, 0, 0])

    def test_small_offscreen(self):
        im = Image.new('L', (320, 224))
        for box in [[0, 0, 10, 10], [100, 100, 103, 103]]:
            self.assertEqual(list(extract(im, box + [0] * 11, np.random.default_rng(1), 1)), [])

    def test_rank_trace(self):
        truth = {'boxes': [[130, 98, 140, 103]]}
        row = np.zeros(128, dtype=np.uint32)
        self.assertEqual(outcome(truth, row), 'no_rank_winner')
        row[73] = 118
        self.assertEqual(outcome(truth, row), 'rank_winner_outside')
        row[72] = (10 * 40 + 12) * 4 + 3
        self.assertEqual(outcome(truth, row), 'precheck_reject')
        row[78] = 131
        self.assertEqual(outcome(truth, row), 'local_reject')
        row[30] = 1
        self.assertEqual(outcome(truth, row), 'other_detection')
        row[40:42] = [134 * 16, 102 * 16]
        self.assertEqual(outcome(truth, row), 'hit')

    def test_versions(self):
        self.assertEqual(VARIANTS['real'][0], 19)
        self.assertEqual(VARIANTS['guard'][0], 18)
        self.assertNotEqual(VARIANTS['real'][2], VARIANTS['guard'][2])
