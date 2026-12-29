# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""research/detect/face/screen_test.py: slides seen through a crooked, noisy camera are recognised, the
marked faces land where they are seen, and the counts are the ones that were put in."""
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FACE = ROOT / 'research' / 'detect' / 'face'
try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
except ImportError:                                   # pragma: no cover
    np = None

CORNERS = [(46, 47), (338, 39), (341, 206), (44, 212)]          # of the screen in the camera's frame


@unittest.skipUnless(np, 'needs numpy and Pillow')
class ScreenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(FACE))
        cls.addClassCleanup(lambda: [sys.path.remove(p) for p in (str(FACE), str(FACE.parent)) if p in sys.path])
        import screen_test
        cls.st = screen_test
        cls.map = screen_test.homography([(0, 0), (screen_test.SW, 0), (screen_test.SW, screen_test.SH), (0, screen_test.SH)], CORNERS)
        cls.rng = np.random.default_rng(5)

    def seen(self, page):
        """PAGE on the screen, as a 384 x 256 camera frame with blur, a tone curve and noise."""
        back = np.linalg.inv(self.map)
        img = page.convert('L').resize((960, 540), Image.Resampling.BOX)
        m = (back / back[2, 2]) * np.array([[0.5], [0.5], [1]])
        img = img.transform((384, 256), Image.Transform.PERSPECTIVE, m.ravel()[:8].tolist(), Image.Resampling.BICUBIC, fillcolor=12)
        x = np.asarray(img.filter(ImageFilter.GaussianBlur(0.7)), float) / 255
        return np.clip(235 * x ** 0.8 + 14 + self.rng.normal(0, 4, x.shape), 0, 255).astype(np.uint8)

    @staticmethod
    def slot(frame, t, items, cmd=0x9100):
        window = frame[14:242, 32:352].tobytes()
        head = struct.pack('<24I', t, t, cmd, 0x8B000000, 320, 228, 384, len(items), *[0] * 16)
        listed = struct.pack('<I', len(items)) + b''.join(
            struct.pack('<9h', *item[:3], 0, 0, 0, item[3], 0, 0).ljust(0x38, b'\0') for item in items)
        return head + window.ljust(320 * 256, b'\0') + struct.pack('<8I', 1, t, t, 0, 0, 1, 0x205, 0) + listed.ljust(0x544, b'\0')

    def test_slide_numbers(self):
        st = self.st
        m = st.find_screen(self.seen(st.calibration()))
        self.assertIsNotNone(m)
        self.assertLess(np.abs(st.carry(m, [(0, 0), (st.SW, 0), (st.SW, st.SH), (0, st.SH)]) - CORNERS).max(), 1.0)
        photo = Image.fromarray(self.rng.integers(0, 256, (94, 180), np.uint8)).resize((1800, 940)).convert('RGB')
        pages = {n: self.seen(st.slide(photo, (60, 40), n)) for n in (0, 1, 170, 341, 682, 1023)}
        for n, frame in pages.items():
            self.assertIsNone(st.find_screen(frame))
            self.assertEqual(st.number_of(frame, m, (32, 14), (320, 228)), n)
        between = ((pages[0].astype(int) + pages[1023]) // 2).astype(np.uint8)
        self.assertIsNone(st.number_of(between, m, (32, 14), (320, 228)))
        self.assertIsNone(st.number_of(pages[1], m, (32, 14), (320, 150)))       # cells outside the window

    def test_counts_are_the_ones_put_in(self):
        st, count = self.st, 12
        with tempfile.TemporaryDirectory() as tmp:
            folder, t, k = Path(tmp), 0, 0

            def save(frame, items, cmd=0x9100):
                nonlocal t, k
                (folder / f'{k:06d}.slot').write_bytes(self.slot(frame, t, items, cmd))
                t, k = t + 500_000, k + 1
            save(self.rng.integers(0, 255, (256, 384), np.uint8), [])
            for _ in range(2):
                save(self.seen(st.calibration()), [])
            truth, spots = [], []
            for n in range(count):
                page = Image.new('RGB', (1800, 940), (90,) * 3)
                box = [300 + 80 * n, 200 + 20 * n, 300 + 80 * n + 240, 200 + 20 * n + 330]
                ImageDraw.Draw(page).ellipse(box, fill=(210,) * 3)
                box = [box[0] + 60, box[1] + 40, box[2] + 60, box[3] + 40]
                truth.append(dict(image='x', boxes=[box + [0], [100, 60, 130, 90, 0]]))         # and one too small to ask for
                frame = self.seen(st.slide(page, (60, 40), n))
                x, y = st.carry(self.map, [((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)])[0]
                spots.append((x, y))
                self.assertGreater(frame[int(y), int(x)], 180)
                items = [(round(x), round(y), 36, 800)] if n % 3 else []                         # misses 4 of 12
                items += [(round(x) + (90 if n < 6 else -90), round(y), 36, 700)] if n in (2, 7) else []       # 2 false alarms
                save(frame, [], 0x92C0)                                                          # not a person frame
                save(frame, items)
            seen, usable, cals = st.match(st.read_frames(folder), count)
            self.assertEqual((sorted(seen), usable, cals), (list(range(count)), count + 3, 2))
            frames, dets, truths = st.read_frames(folder), [], []
            for n in range(count):
                i, m = seen[n]
                rows = []
                for x1, y1, x2, y2, bad in truth[n]['boxes']:
                    p = st.carry(m, [(x1, y1), (x2, y2)])
                    rows.append([*p[0], *p[1], bad])
                rows = np.array(rows)
                self.assertLess(np.abs((rows[0, :2] + rows[0, 2:4]) / 2 - spots[n]).max(), 1.5)
                truths.append(rows)
                dets.append([(d['cx'], d['cy'], d['size'], float(d['score'])) for d in frames[i]['publish']['items']])
        rows, ratio = st.tally(dets, truths)
        false, got, of, parts = st.numbers(rows, -np.inf)
        self.assertEqual((false, got, of), (2, 8, 12))
        self.assertAlmostEqual(ratio, 36 / np.sqrt(36.5 * 51), delta=0.08)
        self.assertEqual(st.level_for(rows, 0), 700.0)
        self.assertEqual(st.numbers(rows, 700.0)[:2], (0, 8))

    def test_slides_of_the_show(self):
        names = self.st.plan(5)
        self.assertEqual([n for n in names if n[0] != 'c'], [f'{i:04d}.jpg' for i in range(5)])
        self.assertEqual(names[:3] + names[-3:], ['calibration.png'] * 6)


if __name__ == '__main__':
    unittest.main()
