# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train and replay checks for the optional bird shortlist and temporal cache."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np

import flow_headers
from hybrid_replay import DEFAULT, Replay, controls
from hybrid_reuse_audit import runs, score
from train_hybrid_shortlist import pairs


class ShortlistTest(unittest.TestCase):
    def test_pairs_only_compare_clear_winners_within_each_image(self):
        group = np.array([8, 2, 8, 9, 2, 8, 8])
        quality = np.array([0.5, 0.1, 0.9, 0.4, 0.7, 0.75, 0.9])
        top, low = pairs(group, quality).T
        np.testing.assert_array_equal(group[top], group[low])
        np.testing.assert_array_equal(low, [0, 1])
        np.testing.assert_array_equal(quality[top], [0.9, 0.7])

    def test_shortlist_has_distinct_symbols_and_checks_shape(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'peak_weights.h'
            for width in (415, 416):
                np.savez(
                    root / 'shortlist.npz', w=np.zeros((16, width)), b=np.zeros(16), v=np.zeros(16), base=0, limit=-123
                )
                if width == 415:
                    with self.assertRaises(ValueError):
                        flow_headers.hint_header(path, root, 'shortlist')
                    self.assertFalse(path.exists())
                else:
                    flow_headers.hint_header(path, root, 'shortlist')
            header = path.read_text()
            self.assertIn('BIRD_PEAK_SHORTLIST 1', header)
            self.assertIn('SHORTLIST_LIMIT (-123)', header)
            self.assertNotIn('hint_w', header)
            flow_headers.peak_header(path, None)
            self.assertNotIn('SHORTLIST', path.read_text())


class ContinuityTest(unittest.TestCase):
    def test_runs_stop_at_cuts_and_pupil_changes(self):
        side = np.array([[0, 0, -1, 0, 1, 1], [1, 1, 1, -1, -1, 0]])
        np.testing.assert_array_equal(runs(side), [[1, 2, 0, 1, 1, 2], [1, 2, 3, 0, 0, 1]])

    def test_background_only_clip_keeps_false_positives(self):
        rows = np.zeros((1, 2, 128), '<u4')
        rows[0, 1, 31] = 1
        report, _, longest = score(rows, [[dict(is_bird=False)] * 2])
        self.assertEqual(report['empty_fp'], 1)
        self.assertEqual(report['body'], 0)
        self.assertEqual(int(longest[0]), 0)

    def test_gap_cannot_count_as_continuous_lock(self):
        bird = dict(is_bird=True, boxes=[[1, 1, 100, 100]], eyes=[[20, 40, 1], [60, 40, 1]], scale=80)
        rows = np.zeros((1, 5, 128), '<u4')
        rows[0, :, 31:38] = [1, 40, 40, 80, 20, 40, 12]
        rows[0, -1, 35] = 60
        report, _, longest = score(rows, [[bird, bird, dict(is_bird=False), bird, bird]])
        self.assertEqual(report['eye'], 4)
        self.assertEqual(report['same_pairs'], 1)
        self.assertEqual(report['empty_fp'], 1)
        self.assertEqual(report['switches'], 1)
        self.assertEqual(int(longest[0]), 2)


class ReuseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out = Path(os.environ.get('HYBRID_HOST', DEFAULT))
        header = out / 'peak_weights.h'
        if not header.exists() or '#define BIRD_REUSE 1' not in header.read_text():
            raise unittest.SkipTest('Requires the optional temporal worker')
        cls.replay = Replay(out)
        cls.data = DEFAULT.parent
        cls.shortlist = '#define BIRD_PEAK_SHORTLIST 1' in header.read_text()
        cls.glide = '#define BIRD_GLIDE 1' in header.read_text() and '#define BIRD_PREDICT 1' in header.read_text()

    def test_second_candidate_needs_confirmation_and_cache_expires(self):
        path = self.data / 'refs/official7.npy'
        if not self.shortlist or not path.exists():
            self.skipTest('Requires the shortlist and local pose replay')
        x = np.load(path, mmap_mode='r')
        images = np.repeat(x[271:272], 7, axis=0)
        images[-1].fill(119)
        rows = self.replay.run(images, controls(len(images), len(images)))
        self.assertEqual(int(rows[0, 18]), 2)
        np.testing.assert_array_equal(rows[:, 22], [0, 1, 1, 1, 0, 1, 0])
        np.testing.assert_array_equal(rows[:, 31], [0, 1, 1, 1, 1, 1, 0])
        self.assertEqual(int(rows[-1, 30]), 0)
        for col in (0, 1, 2, 3):
            meta = controls(3, 3)
            meta[2, col] += [1, 1, 1, 200000][col]
            rows = self.replay.run(images[:3], meta)
            self.assertEqual(int(rows[2, 22]), 0)

    def test_flight_recheck_cannot_seed_itself_or_cross_epoch(self):
        path = self.data / 'jump-data/fly1.npy'
        if not path.exists():
            self.skipTest('Requires local motion clips')
        images = np.load(path, mmap_mode='r')[1, :13]
        rows = self.replay.run(images, controls(13, 13))
        self.assertEqual(int(rows[5, 20]), 1)
        np.testing.assert_array_equal(np.flatnonzero(rows[:, 23]), [8, 10, 12] if self.glide else [10, 12])
        if self.glide:
            np.testing.assert_array_equal(np.flatnonzero(rows[:, 72]), [8])
            self.assertEqual(int(rows[8, 72]), 1)
            self.assertEqual(int(rows[8, 31]), 1)
        np.testing.assert_array_equal(rows[[5, 10, 12], 31], 1)
        rows = self.replay.run(images, controls(13, 10))
        np.testing.assert_array_equal(rows[10, [20, 22, 23, 30, 31]], 0)


if __name__ == '__main__':
    unittest.main()
