# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Host checks for the hybrid Flow worker. Build with hybrid_replay.py --build first."""

import json
import os
import unittest
from pathlib import Path
import numpy as np

from hybrid_replay import DEFAULT, HERE, Replay, controls, measure
from hybrid_stress import sequence

OUT = Path(os.environ.get('HYBRID_HOST', DEFAULT))


@unittest.skipUnless((OUT / 'hybrid.dll').is_file(), 'requires the compiled hybrid replay and local test data')
class HybridTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = Replay(OUT)
        cls.pic = np.load(HERE / 'data/inject_p2_field/pictures.npy', mmap_mode='r')[8, 16:240, 32:352]

    def setUp(self):
        self.frames = np.repeat(self.pic[None], 24, axis=0)
        self.meta = controls(24, 24)

        for i in range(len(self.frames)):
            self.frames[i] = np.roll(self.pic, [0, 4, 0, -4][i % 4], axis=1)

    def test_static_texture_needs_explicit_af(self):
        self.frames[:] = self.pic
        self.assertFalse(self.runtime.run(self.frames, self.meta)[:, 0].any())
        self.meta[:, 1] = 0x80000000 | 112 << 16 | 160
        self.assertTrue(self.runtime.run(self.frames, self.meta)[2:, 0].all())

    def test_fast_step_keeps_the_confirmed_eye_and_releases_on_cut(self):
        # 20 pixels exceeds both half the head width and the ordinary
        # local search. Prediction alone must never survive a blank input.
        dx = [0, 4, 24, 44, 24, 4]
        images = np.stack([np.roll(self.pic, x, axis=1) for x in dx] + [np.full_like(self.pic, 119)] * 2)
        rows = self.runtime.run(images, controls(8, 8))
        self.assertEqual(rows[:, 0].tolist(), [0, 0, 1, 1, 1, 1, 0, 0])
        self.assertEqual(rows[:, 31].tolist(), [0, 1, 1, 1, 1, 1, 0, 0])
        np.testing.assert_allclose(rows[1:6, 35], 192 + np.array(dx[1:]), atol=1)
        np.testing.assert_allclose(rows[1:6, 36], 110, atol=1)
        self.assertTrue((rows[1:6, 37] > 0).all())
        self.assertFalse(rows[6:, 30].any())

    def test_fast_turn_retains_a_confirmed_eye_across_shifted_boxes(self):
        # The scan recovers the same eye within 1.5px. Allow one offset
        # without re-anchoring to the weaker box, then clear on the cut.
        shifts = (0, 4, 24, 44, 24, 4, 0, 4, 24)
        images = np.stack([np.roll(self.pic, x, axis=1) for x in shifts] + [np.full_like(self.pic, 119)])
        rows = self.runtime.run(images, controls(10, 10))
        self.assertTrue(rows[1:7, 31].all())
        self.assertTrue(rows[7, 3])
        self.assertTrue(rows[7, 30])
        self.assertFalse(rows[7, 27])
        self.assertTrue(rows[7:9, 31].all())
        np.testing.assert_allclose(rows[7:9, 35], [196, 216], atol=1)
        self.assertTrue((rows[7:9, 37] > 0).all())
        self.assertFalse(rows[-1, 31])
        self.assertFalse(rows[-1, 30])

    def test_fast_step_cannot_confirm_across_a_new_generation(self):
        images = np.stack([np.roll(self.pic, x, axis=1) for x in (0, 4, 24, 44)])
        meta = controls(4, 4)
        meta[2:, 0] += 1
        rows = self.runtime.run(images, meta)
        self.assertEqual(rows[1, 31], 1)
        self.assertFalse(rows[2, 0])
        self.assertFalse(rows[2, 31])

    def test_two_confirmations_and_sliced_reference(self):
        ref = self.runtime.run(self.frames, self.meta, False)
        w = self.runtime.run(self.frames, self.meta)
        self.assertEqual(w[:, 0].tolist(), [0, 0] + [1] * 22)
        self.assertTrue((w[:, 30] == 1).all())
        self.assertTrue((w[:, 47] == 1).all())
        ix = np.flatnonzero(w[:, 3])
        self.assertEqual(ix.tolist(), [7, 13, 19])
        np.testing.assert_array_equal(w[ix, 25], ref[ix - 5, 25])

    def test_cut_rejects_stale_detections_and_reacquires(self):
        for step in range(2, 8):
            with self.subTest(step=step):
                a = self.frames.copy()
                a[step : step + 4] = 119
                w = self.runtime.run(a, self.meta)
                self.assertFalse(w[step : step + 4, 30].any())
                self.assertFalse(w[step : step + 6, 0].any())
                self.assertTrue(w[step + 4, 30])
                # Full detection must return on the first visible frame.
                # The shifted crop can require one more independent agreement.
                self.assertTrue(w[step + 4 : step + 8, 30].all())
                self.assertTrue(w[step + 6 : step + 8, 0].any())

    def test_mode_af_epoch_and_scheduling_gaps_force_full_search(self):
        for field, value in [(0, 1), (1, 0x80000000 | 112 << 16 | 160), (2, 5), (3, 300000), (4, 1)]:
            with self.subTest(field=field):
                c = self.meta.copy()
                c[5:, field] += value
                w = self.runtime.run(self.frames, c)
                self.assertEqual(w[4, 0], 1)
                self.assertFalse(w[5:7, 0].any())
                self.assertEqual(w[5, 5], 0)
                if field == 4:
                    self.assertFalse(w[5:, 0].any())

    def test_distant_af_hint_never_starts_local_tracking(self):
        self.meta[:, 1] = 0x80000000 | 12 << 16 | 10
        self.assertFalse(self.runtime.run(self.frames, self.meta)[:, 0].any())

    def test_stride_miss_requires_confirmation_and_changes_refresh_phase(self):
        root = HERE / 'data/inject_p2_field'
        image = np.load(root / 'pictures.npy', mmap_mode='r')[19, 16:240, 32:352]
        truth = json.loads((root / 'truth.json').read_text())[19]
        labels = []
        for j in range(24):
            dx = [0, 4, 0, -4][j % 4]
            self.frames[j] = image[:, (np.arange(320) - dx).clip(0, 319)]
            labels.append(
                dict(truth, boxes=np.array(truth['boxes']) + [dx, 0, dx, 0], eyes=np.array(truth['eyes']) + [dx, 0, 0])
            )
        w = self.runtime.run(self.frames, self.meta)
        self.assertEqual(w[:3, 30].tolist(), [1, 0, 1])
        self.assertEqual(w[:, 0].tolist(), [0] * 3 + [1] * 21)
        self.assertEqual(measure(labels, w).sum(0).tolist(), [23, 23, 0, 0])
        # The next snapshot is deferred by one frame after the empty scan.
        ix = np.flatnonzero(w[:, 3])
        self.assertEqual(ix.tolist(), [8, 15, 21])
        ref = self.runtime.run(self.frames, self.meta, False)
        np.testing.assert_array_equal(w[ix, 25], ref[ix - 5, 25])
        for cut in (2, 9, 10):
            frames = self.frames.copy()
            frames[cut : cut + 3] = 119
            result = self.runtime.run(frames, self.meta)
            self.assertFalse(result[cut : cut + 3, 30].any())
            self.assertFalse(result[cut : cut + 5, 0].any())

    def test_background_candidate_after_zoom_does_not_extend_wrong_track(self):
        root = HERE / 'data/inject_tiny_eyes'
        images = np.load(root / 'pictures.npy', mmap_mode='r')
        truth = json.loads((root / 'truth.json').read_text())
        for i in (92, 203):
            with self.subTest(index=i):
                frames, labels = sequence(images[i, 16:240, 32:352], truth[i])
                meta = controls(len(frames), len(frames))
                baseline = measure(labels, self.runtime.run(frames, meta, False))
                trial = measure(labels, self.runtime.run(frames, meta))
                self.assertFalse((trial[:, 3] > baseline[:, 3]).any())
                self.assertFalse(trial[-2:, 2].any())

    def test_alternating_box_centers_keep_the_eye_across_all_phases(self):
        root = HERE / 'data/inject_p2_field'
        image = np.load(root / 'pictures.npy', mmap_mode='r')[66, 16:240, 32:352]
        t = json.loads((root / 'truth.json').read_text())[66]
        for phase in range(4):
            with self.subTest(phase=phase):
                frames, labels = [], []
                for j in range(60):
                    dx = (0, 4, 0, -4)[(j + phase) % 4]
                    frames.append(image[:, (np.arange(320) - dx).clip(0, 319)])
                    labels.append(
                        dict(t, boxes=np.array(t['boxes']) + [dx, 0, dx, 0], eyes=np.array(t['eyes']) + [dx, 0, 0])
                    )
                w = self.runtime.run(np.stack(frames), controls(60, 60))
                self.assertFalse(w[:2, 0].any())
                self.assertGreaterEqual(w[:, 0].sum(), 55)
                self.assertEqual(measure(labels, w).sum(0).tolist(), [60, 60, 0, 0])

    def test_offset_after_a_missed_detection_cannot_start_a_background_track(self):
        root = HERE / 'data/inject_bird'
        image = np.load(root / 'pictures.npy', mmap_mode='r')[233, 16:240, 32:352]
        frames, _ = sequence(image, dict(is_bird=False))
        meta = controls(len(frames), len(frames))
        full = self.runtime.run(frames, meta, False)
        trial = self.runtime.run(frames, meta)
        self.assertFalse(trial[:, 0].any())
        self.assertFalse(trial[:, 4].any())
        # Context verification may reject a previous false positive. A
        # retained detection must be the original one, never a new track.
        np.testing.assert_array_less(trial[:, 30], full[:, 30] + 1)
        keep = trial[:, 30] != 0
        np.testing.assert_array_equal(trial[keep, 40:43], full[keep, 40:43])
        self.assertFalse(trial[-2:, 30].any())

    def test_low_contrast_eye_survives_empty_screen(self):
        folder = HERE / 'data/inject_rank_holdout'
        image = np.load(folder / 'pictures.npy', mmap_mode='r')[98, 16:240, 32:352]
        label = json.loads((folder / 'truth.json').read_text())[98]
        rng = np.random.default_rng(840201 + 98)
        frames = np.repeat(image[None], 5, axis=0)
        frames[2:] = np.clip(image + rng.integers(-7, 8, (3, 224, 320), dtype='i2'), 0, 255)
        meta = controls(len(frames), len(frames))
        full = self.runtime.run(frames, meta, 2)
        trial = self.runtime.run(frames, meta)
        self.assertTrue(full[3, 12])
        self.assertEqual(measure([label], full[3:4]).tolist(), [[1, 1, 0, 0]])
        self.assertFalse(trial[3, 6])
        np.testing.assert_array_equal(trial[:, 30:48], full[:, 30:48])

    def test_tiny_turns_preserve_eye_hits_and_clear_on_cut(self):
        root = HERE / 'data/inject_tiny_eyes'
        images = np.load(root / 'pictures.npy', mmap_mode='r')
        truth = json.loads((root / 'truth.json').read_text())
        hits = np.zeros(4, dtype=int)
        for i in (2, 9, 36, 42, 46, 62, 69):
            frames, labels = sequence(images[i, 16:240, 32:352], truth[i])
            w = self.runtime.run(frames, controls(len(frames), len(frames)))
            hits += measure(labels, w).sum(0)
            self.assertFalse(w[-2:, 30].any())
        # With the previous scheduler these seven turns gave 105 boxes,
        # 52 eyes and five wrong-subject frames on identical host inputs.
        self.assertGreaterEqual(hits[0], 120)
        self.assertGreaterEqual(hits[1], 75)
        self.assertLessEqual(hits[3], 5)

    def test_motion_recovery_needs_a_fresh_peak_and_releases_on_cut(self):
        folder = HERE / 'data/inject_tiny_eyes'
        image = np.load(folder / 'pictures.npy', mmap_mode='r')[69, 16:240, 32:352]
        label = json.loads((folder / 'truth.json').read_text())[69]
        frames, labels = sequence(image, label)
        # Variable input spacing observed during reacquisition on the camera.
        ix = [0, 2, 5, 6, 7, 8, 9, 10, 11, 13, 14, 16, 17, 20, 21]
        meta = controls(len(frames), len(frames))[ix]
        w = self.runtime.run(frames[ix], meta)
        # The recovered eye is valid for this image only. Treating it as an
        # ordinary reference made the later turn lose an established track.
        self.assertFalse(w[:3, 0].any())
        self.assertFalse(w[1, 4])
        self.assertGreaterEqual(w[1, 10], 116)
        hits = measure([labels[j] for j in ix], w)
        self.assertTrue(hits[1, 1])
        self.assertTrue(w[6:13, 0].all())
        self.assertTrue(hits[4:13, 1].all())
        self.assertFalse(hits[:, 2:].any())
        for cut in (1, 2, 5):
            blank = frames[ix].copy()
            blank[cut:] = 119
            trial = self.runtime.run(blank, meta)
            self.assertFalse(trial[cut:, [0, 4, 30]].any())

    def test_panning_background_cannot_start_an_offset_track(self):
        path = HERE / 'runs_v2/p2_01'
        data = np.memmap(path / 'test.gray', dtype='u1', mode='r').reshape(-1, 224, 320)
        labels = json.loads((path / 'test.json').read_text())
        for i in (5797, 7969, 8567, 9770, 10256, 7576):
            with self.subTest(index=i):
                self.assertEqual(labels[i][0], 'neg')
                rng = np.random.default_rng(72029 + i)
                frames = [data[i]]
                for j in range(1, 12):
                    shift = (round(3 * np.sin(j * 0.43)), round(6 * np.sin(j * 0.37)))
                    noise = rng.integers(-2, 3, (224, 320), dtype='i2')
                    frames.append(np.clip(np.roll(data[i], shift, (0, 1)) + noise, 0, 255))
                w = self.runtime.run(np.array(frames, dtype='u1'), controls(12, 12))
                self.assertFalse(w[:, 0].any())
                self.assertFalse(w[:, 4].any())

    def test_weak_bird_is_not_screened_during_small_luma_changes(self):
        folder = HERE / 'data/inject_tiny_eyes'
        images = np.load(folder / 'pictures.npy', mmap_mode='r')
        labels = json.loads((folder / 'truth.json').read_text())
        for i in (136, 195, 208):
            with self.subTest(index=i):
                im = images[i, 16:240, 32:352]
                rng = np.random.default_rng(712428 + i)
                frames = np.repeat(im[None], 11, axis=0)
                for j, level in enumerate((2, 3, 4, 5, 6, 2, 4, 3, 6), start=2):
                    noise = rng.integers(-level, level + 1, im.shape, dtype='i2')
                    frames[j] = np.clip(im + noise, 0, 255)
                meta = controls(len(frames), len(frames))
                full = self.runtime.run(frames, meta, 2)
                trial = self.runtime.run(frames, meta)
                self.assertTrue(measure([labels[i]] * len(frames), full)[:, 0].any())
                np.testing.assert_array_equal(trial[:, 30:48], full[:, 30:48])

    def test_eye_location_on_pan_and_zoom(self):
        # These two unrelated source sets happen to share an image index.
        # A wide correction crop moved the pan's eye off target after a gap.
        for name in ('tiny_eyes', 'p2_field'):
            folder = HERE / 'data' / ('inject_' + name)
            image = np.load(folder / 'pictures.npy', mmap_mode='r')[9, 16:240, 32:352]
            t = json.loads((folder / 'truth.json').read_text())[9]
            if name == 'tiny_eyes':
                frames, labels = sequence(image, t)
                w = self.runtime.run(frames, controls(len(frames), len(frames)))
                hits = measure(labels, w)
                self.assertGreaterEqual(hits[:, 1].sum(), 5)
                self.assertFalse(w[-2:, 30].any())
                continue
            for phase in range(4):
                with self.subTest(phase=phase):
                    frames, labels = [], []
                    for j in range(64):
                        dx = (0, 4, 0, -4)[(j + phase) % 4]
                        frames.append(np.roll(image, dx, axis=1))
                        labels.append(
                            dict(
                                t,
                                boxes=(np.array(t['boxes']) + [dx, 0, dx, 0]).tolist(),
                                eyes=(np.array(t['eyes']) + [dx, 0, 0]).tolist(),
                            )
                        )
                    w = self.runtime.run(np.stack(frames), controls(len(frames), len(frames)))
                    hits = measure(labels, w)
                    self.assertGreaterEqual(hits[:, 1].sum(), 60)


if __name__ == '__main__':
    unittest.main()
