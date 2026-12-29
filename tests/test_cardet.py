# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Car detector kernel (research/detect/modules/cardet): the C code, scalar and NEON, in Unicorn
must match the integer reference in research/detect/cardet.py byte for byte."""
import shutil
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DETECT = ROOT / 'research' / 'detect'
W100 = DETECT / 'car' / 'runs' / 'car_w100' / 'car_int8.bin'
sys.path.insert(0, str(DETECT))

try:
    import numpy as np
    import cardet  # noqa: E402
    import torch  # noqa: F401  (reference convolutions)
    from unicorn import Uc  # noqa: F401
    HAVE = shutil.which('arm-none-eabi-gcc') is not None
except ImportError:  # pragma: no cover
    HAVE = False


def frame(seed, w, h, stride):
    """Smooth random scene with edges (rectangles on a gradient), stored with row padding."""
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w]
    img = (xx * rng.uniform(0, 0.5) + yy * rng.uniform(0, 0.5) + rng.uniform(0, 80)).astype(np.int64)
    for _ in range(12):
        x0, y0 = rng.integers(0, w - 8), rng.integers(0, h - 8)
        img[y0:y0 + rng.integers(4, h // 2), x0:x0 + rng.integers(4, w // 2)] = rng.integers(0, 256)
    img = np.clip(img + rng.integers(-12, 13, img.shape), 0, 255).astype(np.uint8)
    out = np.full((h, stride), 0xA5, np.uint8)
    out[:, :w] = img
    return img, out.tobytes()


@unittest.skipUnless(HAVE, 'needs arm-none-eabi-gcc, Unicorn and torch')
class CardetTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.builds = {v: cardet.build(Path(cls.tmp.name) / v, ['neon'] if v == 'neon' else [])
                      for v in ('scalar', 'neon')}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def check(self, variant, blob, img, raw, stride, max_det=8):
        h, w = img.shape
        emu = cardet.Emu(*self.builds[variant])
        boxes, head, prep, counts = emu.run(blob, raw, stride, w, h, max_det)
        np.testing.assert_array_equal(prep, cardet.prep_reference(img))
        np.testing.assert_array_equal(head, cardet.reference(blob, prep))
        self.assertEqual(boxes, cardet.decode_reference(blob, head, w, h, max_det))
        return boxes, counts

    def test_payloads(self):
        for v, (code, syms) in self.builds.items():
            self.assertLess(len(code), 8192, v)
            for name in ('cardet_work_size', 'cardet_prep', 'cardet_infer', 'cardet_decode', 'cardet_run'):
                self.assertIn(name, syms)

    def test_synthetic_model_matches_reference(self):
        blob = cardet.pack(cardet.synthetic_layers(1))
        cases = [('neon', 0, 320, 228, 384, 30), ('neon', 1, 288, 216, 384, 8),
                 ('neon', 2, 160, 112, 160, 8), ('scalar', 3, 320, 228, 384, 30)]
        for variant, seed, w, h, stride, max_det in cases:
            with self.subTest(variant=variant, seed=seed, region=(w, h)):
                img, raw = frame(seed, w, h, stride)
                boxes, _ = self.check(variant, blob, img, raw, stride, max_det)
                self.assertGreater(len(boxes), 1)                   # NMS and ordering exercised
                self.assertTrue(all(0 <= b[0] <= b[2] <= w and 0 <= b[1] <= b[3] <= h for b in boxes))

    def test_flat_frames(self):
        blob = cardet.pack(cardet.synthetic_layers(2, obj_bias=-3.0))
        for v in (0, 255):
            img = np.full((228, 320), v, np.uint8)
            self.check('neon', blob, img, img.tobytes(), 320)

    def test_rejects_bad_input(self):
        emu = cardet.Emu(*self.builds['neon'])
        emu.u.mem_write(emu.MODEL, b'XXXX' + bytes(60))
        self.assertEqual(emu.call('cardet_work_size', emu.MODEL)[0], 0)
        self.assertEqual(emu.call('cardet_infer', emu.MODEL, emu.WORK)[0], 0)
        blob = cardet.pack(cardet.synthetic_layers(1))
        emu.u.mem_write(emu.MODEL, blob)
        self.assertEqual(emu.call('cardet_prep', emu.MODEL, emu.IMG, 384, 100, 228, emu.WORK)[0], 1)  # too narrow
        self.assertEqual(emu.call('cardet_infer', emu.MODEL, emu.WORK + 4)[0], 0)                  # misaligned

    def test_pack_layout(self):
        blob = cardet.pack(cardet.synthetic_layers(1))
        self.assertEqual(blob[:4], b'CDT1')
        self.assertEqual(len(blob) % 8, 0)
        layers, rq, thr, sig, ex = cardet.unpack(blob)
        self.assertEqual(thr, cardet.score_thr_q8())
        self.assertEqual([(l['oc'], l['ic'], l['k'], l['stride'], int(l['groups'] > 1)) for l in layers],
                         cardet.V1_SHAPES)
        self.assertTrue(all(2 ** 28 <= np.max(np.abs(M)) < 2 ** 30 or s == 40 for s, M, _ in rq))
        self.assertEqual(struct.unpack_from('<I', blob, 4)[0], cardet.NLAYERS)

    @unittest.skipUnless(W100.exists(), 'needs the trained car_w100 export')
    def test_w100_on_camera_frame(self):
        blob = cardet.pack(cardet.read_z30d(W100))
        img, raw = frame(7, 320, 228, 384)
        _, counts = self.check('neon', blob, img, raw, 384)
        self.assertLess(counts['infer'], 16_000_000)


if __name__ == '__main__':
    unittest.main()
