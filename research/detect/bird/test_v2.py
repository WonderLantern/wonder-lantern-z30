# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import tempfile
from pathlib import Path
from unittest.mock import patch
import unittest
import numpy as np
import torch
import net_bird as nb
import v2_candidates as c
import v2_data as data
import v2_loss as loss
from train_bird_v2 import Samples, collate


class BirdTests(unittest.TestCase):
    def test_compact_replay_scores_eyes_without_counting_a_bird_twice(self):
        from eval_compact import metrics

        truth = [dict(is_bird=True, boxes=[[20, 20, 50, 50]], eyes=[[36, 34, 1]], scale=10)]
        raw = np.zeros((1, 128), '<u4')
        raw[0, 30] = 2
        raw[0, 40:48] = [480, 480, 384, 480, 480, 144, 138, 1]
        raw[0, 48:56] = [560, 560, 384, 576, 544, 140, 132, 1]
        scored = metrics('field', truth, raw)
        self.assertEqual(scored['hits'], [1, 1])
        self.assertEqual(scored['eye10'], 1)
        raw[0, 55] = 0
        self.assertEqual(metrics('field', truth, raw)['eye10'], 0)

    def test_compact_students_and_distillation(self):
        from train_compact import detector_loss, eye_loss, objective

        image = torch.zeros(2, 224, 320)
        x = nb.to_input_bird(image)
        gt = torch.full((2, 1, 15), -1.0)
        gt[0, 0, :4] = torch.tensor([10, 20, 36, 50])
        gt[0, 0, 14] = 1
        teacher = nb.BirdNet('b7m', size=(320, 224))
        distill = objective(teacher, detector_loss)
        for name in ('fast', 'mid'):
            student = nb.BirdNet(name, size=(320, 224))
            self.assertLess(student.cost()[0], teacher.cost()[0])
            outputs = student(x)
            self.assertEqual([o.shape[-2:] for o in outputs], [(28, 40), (14, 20), (7, 10)])
            loss_value = distill(x, outputs, gt)
            self.assertTrue(torch.isfinite(loss_value))
            loss_value.backward()
            self.assertTrue(all(p.grad is None for p in teacher.parameters()))
            self.assertTrue(any(p.grad is not None for p in student.parameters()))

        x = nb.to_input_beye(torch.zeros(2, 48, 48))
        student = nb.BirdEyeNet('swift')
        teacher = nb.BirdEyeNet('be24')
        labels = torch.zeros(2, 11)
        labels[0, [2, 9, 10]] = 1
        result = objective(teacher, eye_loss)(x, student(x), labels)
        self.assertTrue(torch.isfinite(result))
        result.backward()
        self.assertTrue(all(p.grad is None for p in teacher.parameters()))

    def test_matching_and_masks(self):
        grid = torch.tensor([[4.0 + i * 8, 4.0] for i in range(10)])
        boxes = torch.cat([grid - 4, grid + 4], 1)[None]
        gt = torch.zeros(1, 3, 15)
        gt[0, :, :4] = torch.tensor([[0, 0, 10, 10], [1, 0, 11, 10], [32, 0, 48, 12]])
        gt[0, :2, 14] = 1
        owner, ignore = loss.assign(boxes, torch.ones(1, 10), grid, torch.full((10,), 8.0), gt)
        self.assertEqual(set(owner[0].tolist()), {-1, 0, 1})
        self.assertTrue(ignore[0, 4] and owner[0, 4] < 0)
        outs = [torch.zeros(1, 12, 224 // s, 320 // s, requires_grad=True) for s in nb.STRIDES]
        gt[:, :, 7] = gt[:, :, 10] = gt[:, :, 13] = -1
        x = loss.detection(outs, gt)
        x.backward()
        self.assertTrue(torch.isfinite(x))
        self.assertTrue(all(o.grad[:, 5:].abs().sum() == 0 for o in outs))
        self.assertTrue(torch.isfinite(loss.detection(outs, gt[:, :0])))

    def test_geometry(self):
        v = np.full((1470, 12), 128, dtype=np.uint8)
        v[:, 0] = 0
        v[0, 0] = v[-1, 0] = 160
        result = c.decode(v)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0][1:3], (65, 65))
        im = np.arange(48 * 48, dtype=np.uint8).reshape(48, 48)
        np.testing.assert_array_equal(c.crop(im, 384, 384, 768), im)
        self.assertEqual(c.crop(im, -512, -512, 128).max(), 0)
        self.assertEqual(nb.BirdNet().input_shape, (16, 64, 96))
        with self.assertRaises(ValueError):
            nb.BirdNet(size=(224, 224))

    def test_candidates(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            cache = data.Cache(root, data.build(root, True))

            def replay(model, cache, split, *args):
                for src in ('fine', 'neg', 'wild'):
                    r = cache.groups[split, src][0]
                    im, g = cache.frame(r)
                    yield r, im, g, [(160, 90 * 16, 80 * 16, 800, 640, 80 * 16, 60 * 16, 51 * 16, 150)]

            pred = np.zeros((3, 8), np.float32)
            pred[:, 6] = [6, -6, 6]
            pred[:, 2] = 5
            pred[0, 0] = -5 / 51
            with patch.object(c, 'replay', replay), patch.object(nb, 'int_forward_bird_eye', return_value=pred):
                pools, _ = c.collect(None, cache, 'mine')
                self.assertEqual([len(a) for a in pools.values()], [1, 1])
                metrics = c.calibrate(None, None, cache, False)
                self.assertEqual(metrics['eyes'], [1, 1])
                self.assertEqual(metrics['fp'], [0, 1])
                self.assertEqual(metrics['hits'], [2, 2])
                ds = Samples(cache, 128, pools)
                x, t = collate([ds[i] for i in range(len(ds))])
                self.assertEqual(x.shape, (128, 48, 48))
                self.assertTrue((t[:, 9] > t[:, 10]).any())
                self.assertTrue(torch.isfinite(loss.refinement(torch.zeros(128, 8), t, True)))
            cache.pix._mmap.close()


if __name__ == '__main__':
    unittest.main()
