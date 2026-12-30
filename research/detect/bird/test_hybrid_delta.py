# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Check ordered eye training, exact prefix updates and isolated publication."""

import os
from pathlib import Path
import unittest

import numpy as np
import torch

from hybrid_replay import Replay, controls, DEFAULT
from train_hybrid_pair import samples, targets


class TrainingTest(unittest.TestCase):
    def test_no_test_mining(self):
        with self.assertRaises(ValueError):
            samples(DEFAULT, 'test')

    def test_mirror_also_swaps_slots(self):
        y = torch.tensor([[1.0, 1.0, 0.0, 0.6, -0.25, 0.1, 0.125, -0.2]]).repeat(2, 1)
        xy = targets(y, torch.tensor([False, True]))
        torch.testing.assert_close(xy[0], torch.tensor([[-0.25, 0.1], [0.125, -0.2]]))
        torch.testing.assert_close(xy[1], torch.tensor([[-0.125, -0.2], [0.25, 0.1]]))
        torch.testing.assert_close(y[0], y[1])


class IncrementalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = Path(os.environ.get('HYBRID_HOST', DEFAULT))
        file = out / 'peak_weights.h'
        if not file.exists() or '#define BIRD_DELTA 1' not in file.read_text():
            raise unittest.SkipTest('Requires the spatial update experiment')
        cls.net = Replay(out)
        cls.data = DEFAULT.parent
        cls.pair = '#define BIRD_PAIR 1' in (out / 'pair_weights.h').read_text()
        cls.predict = '#define BIRD_PREDICT 1' in file.read_text()
        cls.glide = '#define BIRD_GLIDE 1' in file.read_text()

    def test_edges_and_odd_coordinates_match_independent_cold_starts(self):
        rng = np.random.default_rng(3301)
        frames = [rng.integers(0, 256, (224, 320), dtype='u1')]
        for y, x, n in [(0, 0, 1), (223, 319, 1), (0, 317, 3), (221, 0, 3), (27, 31, 29), (8, 8, 1), (51, 177, 67)]:
            img = frames[-1].copy()
            img[y : y + n, x : x + n] ^= 255
            frames.append(img)
        images = np.stack(frames)
        warm = self.net.run(images, controls(len(images), len(images)), 2)
        cold = self.net.run(images, controls(len(images), 1), 2)
        self.assertTrue((warm[1:, 21] > 0).all())
        self.assertFalse(cold[:, 21].any())
        np.testing.assert_array_equal(warm[:, 25], cold[:, 25])
        np.testing.assert_array_equal(warm[:, 79:], cold[:, 79:])

    def test_reset_and_global_change_invalidate_the_prefix(self):
        rng = np.random.default_rng(9830)
        frames = rng.integers(0, 256, (3, 224, 320), dtype='u1')
        frames[1] = frames[0]
        frames[1, 37, 97] ^= 128
        normal = self.net.run(frames, controls(3, 3), 2)
        self.assertGreater(int(normal[1, 21]), 0)
        self.assertEqual(int(normal[2, 21]), 0)
        for field, amount in enumerate((1, 1, 1, 150000)):
            meta = controls(3, 3)
            meta[1, field] += amount
            self.assertEqual(int(self.net.run(frames, meta, 2)[1, 21]), 0)

    def test_first_ordered_pair_is_private_until_confirmed(self):
        path = self.data / 'refs/official7.npy'
        if not self.pair or not path.exists():
            self.skipTest('Requires the ordered verifier and local pose inputs')
        image = np.load(path, mmap_mode='r')[264]
        seq = np.stack([image, image, np.full_like(image, 119), image, image])
        rows = self.net.run(seq, controls(len(seq), len(seq)))
        np.testing.assert_array_equal(rows[:, 31], [0, 1, 0, 0, 1])
        self.assertTrue((rows[[0, 1, 3, 4], 24] & 4).all())
        np.testing.assert_array_equal(rows[1, 32:38], rows[4, 32:38])
        rows = self.net.run(seq[:2], controls(2, 1))
        np.testing.assert_array_equal(rows[:, 31], 0)

    def test_prediction_cannot_cross_generation_or_extend_without_recheck(self):
        path = self.data / 'jump-data/fly1.npy'
        if not self.predict or not path.exists():
            self.skipTest('Requires motion prediction and local replay')
        seq = np.load(path, mmap_mode='r')[175, :16]
        rows = self.net.run(seq, controls(len(seq), len(seq)))
        self.assertTrue(rows[10, 23] and rows[10, 31])
        self.assertTrue(rows[15, 20] and rows[15, 31])
        consecutive = np.flatnonzero(rows[1:, 23] * rows[:-1, 23]) + 1
        if self.glide:
            np.testing.assert_array_equal(consecutive, [11])
            np.testing.assert_array_equal(np.flatnonzero(rows[:, 72] == 2), consecutive)
            self.assertFalse(rows[12, 23])
        else:
            self.assertEqual(len(consecutive), 0)
        rows = self.net.run(seq, controls(len(seq), 10))
        self.assertFalse(rows[10, 23] or rows[10, 31])


if __name__ == '__main__':
    unittest.main()
