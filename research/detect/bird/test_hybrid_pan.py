# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Check noisy registration, its invalidation rules and the ordered 48px rescue."""

import os
from pathlib import Path
import unittest

import numpy as np
import torch

from hybrid_pan import sequence
from hybrid_replay import DEFAULT, Replay, controls
from train_hybrid_pair import augment


class TrainingGeometryTest(unittest.TestCase):
    def test_transformed_positions_match_both_image_pupils(self):
        col = (torch.arange(48) - 23.5) / 48
        y, x = torch.meshgrid(col, col, indexing='ij')
        eyes = torch.tensor([[[-0.18, 0.04], [0.17, -0.03]]]).repeat(16, 1, 1)
        dots = sum(torch.exp(-1100 * ((x - u) ** 2 + (y - v) ** 2)) for u, v in eyes[0])
        with torch.random.fork_rng(devices=[]):
            torch.random.default_generator.manual_seed(4567)
            frames, labels = augment(dots.repeat(len(eyes), 1, 1), eyes)
        self.assertTrue((labels != eyes).any())
        for index, mask in enumerate([x < 0, x >= 0]):
            half = frames * mask
            for axis, grid in enumerate([x, y]):
                pos = (half * grid).sum((1, 2)) / half.sum((1, 2))
                torch.testing.assert_close(pos, labels[:, index, axis], atol=0.0025, rtol=0)

    def test_noise_does_not_shift_the_reference_labels(self):
        g = np.arange(14, dtype='f4')
        im = np.full((224, 320), 80, 'u1')
        frames, truth = sequence(im, g, 21, True)
        self.assertLessEqual(np.abs(frames[:12].astype('i4') - 80).max(), 4)
        np.testing.assert_array_equal(truth[1]['boxes'][0], g[:4] + [2, 1, 2, 1])
        np.testing.assert_array_equal(truth[1]['eyes'], g[8:14].reshape(2, 3) + [2, 1, 0])
        self.assertFalse(any(t['is_bird'] for t in truth[12:]))


class AlignedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = Path(os.environ.get('HYBRID_HOST', DEFAULT))
        cls.data = DEFAULT.parent / 'refs'
        header = out / 'peak_weights.h'
        if not header.exists() or '#define BIRD_REUSE 1' not in header.read_text():
            raise unittest.SkipTest('Requires the optional temporal worker')
        cls.alignment = '#define BIRD_ALIGN 1' in header.read_text()
        cls.screen = '#define BIRD_REJECT 1' in header.read_text()
        if not all((cls.data / s).exists() for s in ['official7.npy', 'official.npz']):
            raise unittest.SkipTest('Requires local pose images')
        cls.net = Replay(out)
        cls.images = np.load(cls.data / 'official7.npy', mmap_mode='r')
        with np.load(cls.data / 'official.npz') as z:
            cls.g = z['g']
        specialty = out / 'stereo_weights.h'
        cls.stereo = specialty.exists() and '#define BIRD_STEREO 1' in specialty.read_text()

    def clip(self, i, pan=False, *, registration=True):
        if registration and not self.alignment:
            self.skipTest('Requires background registration')
        return sequence(self.images[i], self.g[i], i, pan)[0]

    def test_map_expiry_and_cut(self):
        x = self.clip(311)
        r = self.net.run(x, controls(len(x), len(x)))
        np.testing.assert_array_equal(r[:6, 28], [0, 0, 1, 1, 1, 0])
        np.testing.assert_array_equal(r[:, 38:40], 0)
        np.testing.assert_array_equal(r[12:, [28, 30, 31]], 0)
        self.assertTrue((r[1:12, 31] > 0).all())

    def test_translation_is_relative_to_full_key_and_not_incremental(self):
        x = self.clip(1277, True)
        r = self.net.run(x, controls(len(x), len(x)))
        last = 0
        delta = np.array([[round(6 * np.sin(j * 0.41)), round(3 * np.sin(j * 0.33))] for j in range(12)])
        self.assertTrue((r[:12, 38:40] != 0).any())
        for j in range(12):
            if r[j, 28]:
                self.assertEqual(r[j, 22], 1)
                self.assertLessEqual(j - last, 3)
                np.testing.assert_array_equal(r[j, 38:40].view('<i4'), delta[j] - delta[last])
            elif not r[j, 0] and not r[j, 6] and not r[j, 22]:
                last = j
        np.testing.assert_array_equal(r[12:, [28, 30, 31]], 0)

    def test_changed_tile_and_discontinuity_cancel_reuse(self):
        x = self.clip(311)[:3]
        for field, amount in enumerate([1, 1, 1, 150000]):
            meta = controls(3, 3)
            meta[2, field] += amount
            np.testing.assert_array_equal(self.net.run(x, meta)[2, [22, 28]], 0)
        for y, u in [(0, 0), (223, 319), (111, 160)]:
            changed = x.copy()
            changed[2, y, u] ^= 128
            np.testing.assert_array_equal(self.net.run(changed, controls(3, 3))[2, [22, 28]], 0)

    def test_registration_cannot_seed_the_first_moving_lock(self):
        x = self.clip(1464, True)
        r = self.net.run(x, controls(len(x), len(x)))
        self.assertTrue(r[2, 4])
        np.testing.assert_array_equal(r[2, [22, 28]], 0)
        self.assertTrue(r[3, 0])

    def test_weak_rank_cannot_interrupt_a_confirmed_pair(self):
        if not self.screen or not self.stereo:
            self.skipTest('Requires the optional 48px verifier and early rejection')
        x = self.clip(913, True, registration=False)
        r = self.net.run(x, controls(len(x), len(x)))
        np.testing.assert_array_equal(r[9:13, 31], [0, 1, 1, 0])
        np.testing.assert_array_equal(r[9:12, 24] & 4, 4)
        np.testing.assert_array_equal(r[11, 35:37], [190, 101])

    def test_specialist_must_be_confirmed_before_publication(self):
        if not self.stereo:
            self.skipTest('Requires the optional 48px ordered verifier')
        image = self.images[128]
        x = np.stack([image, image, np.full_like(image, 119), image, image])
        r = self.net.run(x, controls(5, 5))
        np.testing.assert_array_equal(r[:, 31], [0, 1, 0, 0, 1])
        np.testing.assert_array_equal(r[:, 24] & 32, [32, 32, 0, 32, 32])
        r = self.net.run(x[:2], controls(2, 1))
        np.testing.assert_array_equal(r[:, 31], 0)


if __name__ == '__main__':
    unittest.main()
