# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Check dual-pupil supervision, feature order and optional integer weights."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import numpy as np
import torch

import flow_headers
from hybrid_front_motion import score
from hybrid_peak_audit import compare
from hybrid_peak_data import head, span
from train_hybrid_peak import distances
from train_hybrid_route import project


class PeakTest(unittest.TestCase):
    def test_confirmation_counts_only_adjacent_hits_on_one_pupil(self):
        item = dict(is_bird=True, boxes=[[1, 1, 100, 100]], eyes=[[20, 40, 1], [60, 40, 1]], scale=80)
        rows = np.zeros((6, 128), 'u4')
        rows[:, 31:38] = [1, 40, 40, 80, 20, 40, 12]
        rows[2, 35] = 60
        rows[3, 37] = 0
        targets = [item] * 5 + [dict(is_bird=False)]
        self.assertEqual(score(rows, targets), [5, 4, 1, 1, 1, 1, 0, 5, 1])

    def test_audit_separates_recovery_and_point_correction(self):
        labels = np.tile([32, 16, 132, 116, 72, 56, 40, 0, 60, 56, 1, 84, 56, 1], (3, 1))
        before = np.zeros((3, 128), 'u4')
        before[:, 79] = 1
        before[:, 84:86] = [640, 640]
        before[0, 30] = before[0, 47] = 1
        before[0, 40:45] = np.array([72, 56, 40, 72, 56]) * 16
        after = before.copy()
        after[:2, 30] = after[:2, 47] = 1
        after[:2, 40:45] = np.array([72, 56, 40, 60, 56]) * 16
        metrics = compare(before, after, labels)
        self.assertEqual(metrics['paired_eye'], [0, 1])
        self.assertEqual(metrics['eye_added_on_new_body'], 1)
        self.assertEqual(metrics['eye_added_on_existing_body'], 1)
        self.assertEqual(metrics['missed_near_first'], 1)

    def test_distinct_pupils_and_visibility(self):
        eyes = torch.tensor([[[0.25, 0.5, 1.0], [0.75, 0.5, 1.0]]])
        query = torch.tensor([[[3.0, 6.0], [6.0, 6.0], [9.0, 6.0]]])
        d2, _ = distances(eyes, query, 12)
        self.assertEqual(d2.tolist(), [[0, 9, 0]])
        eyes[0, 0, 2] = 0
        d2, offset = distances(eyes, query, 12)
        self.assertEqual(d2.tolist(), [[36, 9, 0]])
        self.assertEqual(offset[0, 0].tolist(), [6, 0])
        eyes[0, 1, 2] = 0
        self.assertTrue((distances(eyes, query, 12)[0] >= 1000).all())

    def test_selected_and_rejected_heads_use_the_same_origin(self):
        row = np.zeros(128, dtype='u4')
        row[84:87] = [400, 240, 824]
        self.assertEqual(head(row), (400, 240, 824))
        row[30] = 1
        row[40:43] = [912, 496, 824]
        self.assertEqual(head(row), (400, 240, 824))
        self.assertEqual(span(head(row)[2]), 1236)

    def test_be24_order_and_unsigned_sum(self):
        x = np.zeros((1, 6, 6, 80), 'u1')
        x[0, 2:4, 4:6, 79] = 255
        v = project(x)
        self.assertEqual(v.shape, (1, 720))
        self.assertEqual(int(v.sum()), 1020)
        self.assertEqual(int(v[0, (1 * 3 + 2) * 80 + 79]), 1020)

    def test_default_build_removes_cached_peak_definitions(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / 'peak_weights.h'
            path.write_text('#define BIRD_PEAK 1\n#define BIRD_PEAK_HINT 1\n')
            flow_headers.peak_header(path, None)
            self.assertNotIn('BIRD_PEAK', path.read_text())

    def test_hint_rejects_invalid_shape_and_accumulator_overflow(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'peak_weights.h'
            for w, b, v in [
                (np.zeros((16, 415)), 0, 0),
                (np.ones((16, 416)), 2**31 - 1, 0),
                (np.full((16, 416), 1000), 0, 32767),
            ]:
                np.savez(root / 'hint.npz', w=w, b=np.full(16, b), v=np.full(16, v), base=0, limit=1)
                with self.assertRaises(ValueError):
                    flow_headers.hint_header(path, root)
                self.assertFalse(path.exists())
