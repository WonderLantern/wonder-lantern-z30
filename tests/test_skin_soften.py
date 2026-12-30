# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Skin softening of large faces: every face box finds a region, and the payload gives the host model's bytes."""
import random
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from z30_extensions.host import skin_soften as host

try:
    import bench_photo_fx as bench
except ImportError:
    bench = None


class SkinSoftenTest(unittest.TestCase):
    def test_no_face_is_too_large(self):
        for size in (40, 700, 1320, 2800, 3712):
            for x0 in (0, 928, 5568 - size):
                pick = host.f5_pick(5568, 3712, x0, x0 + size, 0, size, host.F5_MAX_PIXELS)
                self.assertIsNotNone(pick, (size, x0))
                self.assertEqual(pick['scale'] == 100, size <= 2800)
        self.assertIsNotNone(host.f5_pick(5568, 3712, 0, 3712, 0, 3712, host.F5_MAX_PIXELS))

    @unittest.skipUnless(bench, 'needs unicorn and capstone')
    def test_large_faces_match_the_model(self):
        rng = random.Random(6)
        code = bench.payload('skin_soften')
        # (width, rows, faces in 8-pixel cells): wide, tall, two that share the pixel budget and the scratch
        for width, rows, faces in ((2880, 48, [(180, 3, 350, 6)]), (96, 2880, [(6, 180, 10, 350)]),
                                   (2880, 96, [(90, 6, 170, 12), (265, 5, 180, 10)])):
            plane = bytes(100 + (x // 61 + y // 17) % 4 * 9 + rng.randrange(8) for y in range(rows) for x in range(width))
            want = bytearray(plane)
            done, changed = host.skin_soften_plane(want, width, rows, width, 3, width // 8, rows // 8, faces)
            self.assertEqual(done, len(faces))
            self.assertGreater(changed, 0)
            for pool in (1 << 30, 0x10000):         # both cores from a copy; no room for the copy
                with self.subTest(width=width, rows=rows, pool=pool), patch.object(bench, 'W', width):
                    got, _, result = bench.run(code, (3, 0, 0, 0), plane, rows, ('par',), faces=faces,
                                               pool_limit=pool, count=False)
                    self.assertEqual(result, 1)
                    self.assertEqual(got, bytes(want))


if __name__ == '__main__':
    unittest.main()
