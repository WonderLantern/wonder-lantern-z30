# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Face detector training code (research/detect/face): what is trained is what the camera computes."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FACE = ROOT / 'research' / 'detect' / 'face'
try:
    import numpy as np
    import torch
    import PIL  # noqa: F401
except ImportError:                                   # pragma: no cover
    torch = None


@unittest.skipUnless(torch, 'needs torch, numpy and Pillow')
class FaceNetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path[:0] = [str(FACE), str(FACE.parent)]
        cls.addClassCleanup(lambda: [sys.path.remove(str(p)) for p in (FACE, FACE.parent)])
        cls.addClassCleanup(lambda: [sys.modules.pop(m, None) for m in ('net', 'data', 'train')])
        import net, data, train, qnn                  # noqa: E401
        cls.net, cls.data, cls.train, cls.qnn = net, data, train, qnn

    def fused(self, config):
        """A network with BatchNorm statistics from random input, fused."""
        torch.manual_seed(3)
        model = self.net.FaceNet(config)
        with torch.no_grad():
            for h in ('head3', 'head4'):              # spread over the output range
                model.layers[h].conv.weight.mul_(20)
        for _ in range(12):
            w, h = model.size
            model(torch.randint(0, 256, (4, model.inputs, h // 2, w // 2)) * self.net.STEP)
        return model.eval().fuse()

    def test_quantized_network_is_the_integer_one(self):
        for config in (k for k in self.net.CONFIGS if k[0] == 's'):
            model = self.fused(config).double()
            w, h = model.size
            x = torch.randint(0, 256, (2, model.inputs, h // 2, w // 2)).double() * self.net.STEP
            with torch.no_grad():
                ours = model(x)
            reference = self.train.quantized_run(model, x)
            lo, hi = (torch.tensor(v, dtype=torch.float64).view(1, 8, 1, 1) for v in (self.net.LO, self.net.HI))
            for a, b in zip(ours, reference):
                a, b = ((torch.round((v - lo) / (hi - lo) * 255)) for v in (a, b))
                self.assertGreater(len(a.unique()), 20, config)
                self.assertLessEqual(float((a - b).abs().max()), 2, config)          # rounding of exact halves
                self.assertLess(float((a != b).double().mean()), 0.01, config)

    def test_gains_beyond_the_kernel_are_limited(self):
        for fused in (False, True):
            model = self.fused('s144') if fused else self.net.FaceNet('s144').eval()
            dw, pw = model.layers['s1_1_dw'], model.layers['s1_1_pw']
            with torch.no_grad():
                (dw.conv if fused else dw.bn).weight.mul_(1000)
                before = dw.conv.weight[0].abs().max() * pw.conv.weight[:, 0].abs().max()
                model.limit(move=fused)
                if fused:                             # what one layer loses the next one gains
                    after = dw.conv.weight[0].abs().max() * pw.conv.weight[:, 0].abs().max()
                    self.assertAlmostEqual(float(after / before), 1, places=4)
            model.fuse()
            for name, layer in model.layers.items():
                self.assertLess(float(layer.scale().max().detach()), 0.125, name)
            model.qnn_net()                           # raises when a scale does not fit

    @unittest.skipUnless(shutil.which('arm-none-eabi-gcc'), 'needs arm-none-eabi-gcc')
    def test_exported_file_runs_in_the_camera_kernel(self):
        try:
            import unicorn  # noqa: F401
        except ImportError:                           # pragma: no cover
            self.skipTest('needs Unicorn')
        qnn = self.qnn
        with tempfile.TemporaryDirectory() as tmp:
            code, syms = qnn.build(tmp)
            for config in (k for k in self.net.CONFIGS if k[0] == 's'):
                model = self.fused(config)
                path = Path(tmp) / 'face.qnn'
                self.train.export(model, path)
                blob, (w, h) = path.read_bytes(), model.size
                x = np.random.default_rng(0).integers(0, 256, (h // 2, w // 2, model.inputs)).astype(np.uint8)
                emu = qnn.Emu(code, syms)
                head = np.frombuffer(blob[:64], '<u4')
                self.assertLess(int(head[3]), 0x40000)
                emu.u.mem_write(emu.MODEL, blob)
                emu.u.mem_write(emu.ARENA + int(head[4]), x.tobytes())
                emu.call('qnn_run', emu.MODEL, emu.ARENA, 0, int(head[2]))
                self.assertEqual(emu.call('qnn_hash', emu.MODEL, emu.ARENA)[0], int(head[14]), config)

    def test_input_is_the_cameras(self):
        frame = self.qnn.test_frame()
        x = self.net.to_input(torch.tensor(frame.astype(np.float32))[None], self.net.FaceNet('s144'))[0]
        want = self.qnn.prep_frame(frame)
        np.testing.assert_array_equal(torch.round(x / self.net.STEP).permute(1, 2, 0).long().numpy(), want)

    def test_boxes_follow_the_picture(self):
        """A bright square stays under its box through every crop, turn and flip."""
        set_ = self.data.Wider.__new__(self.data.Wider)
        set_.turn = 0.4
        img = np.zeros((500, 700), np.uint8)
        img[200:260, 300:350] = 255
        face = np.array([[300, 200, 50, 60, 0]], np.float32)
        for frame, b in [set_.crop(img, face) for _ in range(80)] + [set_.fit(img, face)]:
            self.assertEqual(frame.shape, (256, 384))
            for x1, y1, x2, y2, flag in b:
                if flag or x2 - x1 < 12 or y2 - y1 < 12:
                    continue
                inner = frame[int(y1 + 3):int(y2 - 3), int(x1 + 3):int(x2 - 3)]
                self.assertGreater(inner.mean(), 250)
                around = frame[max(int(y1 - 4), 0):int(y2 + 4), max(int(x1 - 4), 0):int(x2 + 4)]
                self.assertLess(around.mean(), inner.mean())

    def test_perfect_output_scores_one_and_has_low_loss(self):
        gts = torch.full((1, 3, 5), -1.0)
        gts[0, 0] = torch.tensor([20.0, 20, 44, 48, 0])
        gts[0, 1] = torch.tensor([70.0, 10, 130, 80, 0])
        outs = []
        for stride, shape in ((8, (12, 18)), (16, (6, 9))):
            index, _ = self.train.assign(gts, shape, stride)
            o = torch.zeros(1, 8, *shape)
            o[:, 0] = -8
            for n, y, x in (index >= 0).nonzero():
                b = gts[n, index[n, y, x], :4]
                mid = (b[:2] + b[2:]) / 2
                o[n, 0, y, x] = 8
                o[n, 1:3, y, x] = (mid - (torch.tensor([x, y]) + 0.5) * stride) / stride
                o[n, 3:5, y, x] = torch.log((b[2:] - b[:2]) / stride)
            outs.append(o)
        self.assertLess(float(self.train.loss_of(outs, gts)), 0.05)
        frame_gts = gts[0].numpy().copy()
        frame_gts[:, :4] *= 384 / 144
        result = self.train.score_detections(self.net.detect(outs, (144, 96)), [frame_gts])
        self.assertEqual((result['faces'], round(result['ap50'], 6), result['recall']), (2, 1.0, 1.0))


if __name__ == '__main__':
    unittest.main()
