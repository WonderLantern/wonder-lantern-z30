# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline checks for protected corrections, flight rechecks and exact crop reuse."""

import os
from pathlib import Path
import tempfile
import unittest

import numpy as np

from hybrid_front_motion import sequence
from hybrid_pan import sequence as pan
from hybrid_replay import DEFAULT, Replay, controls
from hybrid_reuse_audit import paired_changes
from train_hybrid_stem import examples


class RescueLabelsTest(unittest.TestCase):
    def test_equal_error_totals_do_not_hide_a_new_background_hit(self):
        first = np.array([[False, True, False]])
        later = np.array([[False, False, True]])
        self.assertEqual(paired_changes({'wrong': later}, {'wrong': first}), {'wrong_added': 1, 'wrong_lost': 1})

    def test_pose_at_the_boundary_can_still_correct_an_eye(self):
        maps = np.zeros((3, 144, 8), dtype='u1')
        maps[:, 0, 0] = 119
        maps[:, 1, 0] = 113
        maps[:, 0, 4] = 120
        maps[:, :, 3] = 144
        maps[:, :, 7] = np.array([128, 127, 110])[:, None]
        with tempfile.TemporaryDirectory() as d:
            name = Path(d) / 'labels.npz'
            np.savez(name, heat=maps, inputs=np.zeros((3, 360), 'u1'))
            x, targets = examples(name)
        self.assertEqual(x.shape, (3, 360))
        np.testing.assert_array_equal(targets[:, 1], [0, -1, -18])
        self.assertLess(targets[2, 0], 0)


class GuardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = Path(os.environ.get('HYBRID_HOST', DEFAULT))
        header = out / 'peak_weights.h'
        refs = DEFAULT.parent / 'refs'
        if not header.exists() or not (refs / 'official7.npy').exists() or not (refs / 'official.npz').exists():
            raise unittest.SkipTest('Requires a compiled worker and the local pose replay')
        cls.flags = header.read_text()
        cls.net = Replay(out)
        cls.x = np.load(refs / 'official7.npy', mmap_mode='r')
        with np.load(refs / 'official.npz') as labels:
            cls.g = labels['g']

    def require(self, *flags):
        for name in flags:
            if f'#define BIRD_{name} 1' not in self.flags:
                self.skipTest(f'Requires {name}')

    def replay(self, data):
        return self.net.run(data, controls(len(data), len(data)))

    def moving(self, i):
        g = self.g[i]
        item = dict(is_bird=True, boxes=[g[:4]], eyes=g[8:14].reshape(2, 3), scale=g[6])
        return sequence(self.x[i], item)[0]

    def test_correction_keeps_the_next_four_anchors(self):
        self.require('PEAK_STEM')
        r = self.replay(self.moving(1278)[:7])
        self.assertEqual(int(r[3, 74]), 0)
        self.assertEqual(int(r[3, 14]), 1)
        np.testing.assert_array_equal(r[3:7, 35:37], [[160, 103], [164, 102], [167, 101], [165, 99]])

    def test_rescue_survives_one_missing_frame(self):
        self.require('PEAK_STEM')
        r = self.replay(pan(self.x[71], self.g[71], 71, True)[0][:4])
        np.testing.assert_array_equal(r[:3, 14], [2, 0, 2])
        self.assertEqual(int(r[2, 31]), 1)
        self.assertEqual(int(r[2, 74]), 0)

    def test_veto_never_blocks_consecutive_attempts(self):
        self.require('PEAK_STEM')
        frames = np.repeat(self.x[13:14], 6, axis=0)
        r = self.replay(frames)
        self.assertEqual(int(r[0, 74]), 1)
        self.assertFalse((r[1:, 74] * r[:-1, 74]).any())
        self.assertEqual(int(r[1, 13]), 2)
        self.assertFalse(r[:, 31].any())
        np.testing.assert_array_equal(self.net.run(frames, controls(6, 1))[:, 74], 1)

    def test_short_background_step_cannot_start_a_bridge(self):
        self.require('PREDICT', 'GLIDE')
        r = self.replay(self.moving(847)[:12])
        self.assertEqual(int(r[10, 30]), 1)
        np.testing.assert_array_equal(r[11, [23, 30, 31, 72]], 0)

    def test_second_observation_is_single_use_and_expires_on_discontinuities(self):
        self.require('PREDICT', 'GLIDE')
        path = DEFAULT.parent / 'jump-data/fly1.npy'
        if not path.exists():
            self.skipTest('Requires local synthetic flight replay')
        frames = np.load(path, mmap_mode='r')[45, :8]
        r = self.replay(frames)
        np.testing.assert_array_equal(r[4:8, 23], [0, 1, 1, 0])
        np.testing.assert_array_equal(r[4:8, 72], [0, 0, 2, 0])
        np.testing.assert_array_equal(r[4:8, 31], [0, 1, 1, 0])
        for col, change in enumerate((1, 1, 1, 200000)):
            meta = controls(7, 7)
            meta[6, col] += change
            np.testing.assert_array_equal(self.net.run(frames[:7], meta)[6, [20, 23, 30, 31, 72]], 0)
        cut = frames.copy()
        cut[6].fill(119)
        np.testing.assert_array_equal(self.replay(cut)[6:, [23, 31, 72]], 0)

    def test_memo_requires_equal_inputs_and_expires_on_full_refresh(self):
        self.require('MEMO', 'DELTA')
        image = self.x[128]
        frames = np.stack([image] * 7 + [np.full_like(image, 119)] + [image] * 2)
        r = self.replay(frames)
        np.testing.assert_array_equal(r[:, 73], [0, 15, 15, 15, 0, 15, 15, 0, 0, 15])
        np.testing.assert_array_equal(r[:, 31], [0, 1, 1, 1, 1, 1, 1, 0, 0, 1])
        np.testing.assert_array_equal(r[1, 32:38], r[4, 32:38])
        np.testing.assert_array_equal(r[1, 32:38], r[9, 32:38])
        for col, change in enumerate((1, 1, 1, 200000)):
            meta = controls(2, 2)
            meta[1, col] += change
            self.assertEqual(int(self.net.run(frames[:2], meta)[1, 73]), 0)

    def test_strong_frontal_zoom_preserves_first_frame_privacy(self):
        self.require('BINO', 'ZOOM', 'MEMO', 'DELTA')
        for idx in (295, 416, 907, 924, 893, 1006):
            rows = self.replay(np.repeat(self.x[idx : idx + 1], 3, axis=0))
            np.testing.assert_array_equal(rows[:, 75], int(idx not in (893, 1006)))
            np.testing.assert_array_equal(rows[:, 30], 1)
            np.testing.assert_array_equal(rows[:, 31], [0, 1, 1])
            np.testing.assert_array_equal(rows[:, 73], [0, 15, 15])
            np.testing.assert_array_equal(rows[1, 32:38], rows[2, 32:38])

    def test_noisy_region_is_never_another_key_frame(self):
        self.require('DENOISE', 'HALO', 'DELTA')
        for name, idx in [('new8', 27), ('fresh9', 24)]:
            path = DEFAULT.parent / 'jump-data' / (name + '.npy')
            if not path.exists():
                self.skipTest('Requires the local noisy motion replay')
            images = np.load(path, mmap_mode='r')[idx, :7]
            r = self.replay(images)
            self.assertGreater(int(r[5, 21]), 0)
            np.testing.assert_array_equal(r[5:7, 29], [1, 0])
            np.testing.assert_array_equal(r[6, [21, 22, 73]], 0)
            for col, change in enumerate((1, 1, 1, 200000)):
                meta = controls(6, 6)
                meta[5, col] += change
                self.assertEqual(int(self.net.run(images[:6], meta)[5, 29]), 0)

    def test_wide_changes_match_fresh_features(self):
        self.require('STRIPE', 'DELTA')
        frames = np.stack([self.x[271]] * 2)
        frames[1, 44:180, 80:216] = np.random.default_rng(45322).integers(256, size=(136, 136), dtype='u1')
        warm = self.net.run(frames, controls(2, 2), 2)
        cold = self.net.run(frames, controls(2, 1), 2)
        self.assertGreater(int(warm[1, 21]), 0)
        self.assertEqual(int(cold[1, 21]), 0)
        np.testing.assert_array_equal(warm[:, 25], cold[:, 25])
        np.testing.assert_array_equal(warm[:, 79:], cold[:, 79:])


if __name__ == '__main__':
    unittest.main()
