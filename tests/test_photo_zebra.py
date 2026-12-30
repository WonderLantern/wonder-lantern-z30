# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Photo zebra: its own pattern and threshold through the native derivation callback and
request builder (Unicorn), without the movie highlight setting; the movie pair stays stock.
The full input sweep is tools/verify_photo_zebra.py; the page is in test_choice_picker."""
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
STATE = 0xC1840000
LEVELS = (255, 248, 235, 224, 213, 202, 191, 180)
try:
    import unicorn
except ImportError:  # pragma: no cover
    unicorn = None


@unittest.skipUnless(unicorn and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class PhotoZebraTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        from verify_photo_zebra import Context
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        from z30_extensions.features.menu.layout import MAGIC, STATE_ANCHOR
        image, report = build(extract_eg(SOURCE.read_bytes()), 'photo-zebra')
        cls.control = report['features']['photo_zebra_control']
        cls.context = Context(image)
        cls.context.u.mem_write(STATE_ANCHOR + 16, struct.pack('<I', STATE))
        cls.context.u.mem_write(STATE + 56, struct.pack('<I', MAGIC))

    def settings(self, enabled, pattern=0, threshold=0):
        self.context.u.mem_write(STATE + self.control['state_offset'],
                                 struct.pack('<4I', enabled, 0, pattern, threshold))

    def derive(self, movie, movie_pattern, scene=29, current=0):
        fields = [0] * 34
        fields[1:6], fields[16] = [movie_pattern, current, movie, 3, scene], movie
        (key, value), = self.context.run(fields)['properties']
        self.assertEqual(key, 0x189A)
        return value

    def request(self, value, movie_threshold):
        payload = bytes.fromhex(self.context.request(value, movie_threshold, 1)[0]['payload'])
        return payload[0], payload[32], struct.unpack_from('<H', payload, 8)[0]

    def test_photo_uses_its_own_settings_even_with_the_movie_display_off(self):
        for movie_pattern in range(3):
            for pattern in range(2):
                for stored in range(8):
                    self.settings(1, pattern, stored)
                    value = self.derive(0, movie_pattern)
                    self.assertEqual(self.request(value, 4), (1, pattern, LEVELS[stored ^ 1]))

    def test_the_default_is_the_stock_default_threshold(self):
        self.settings(1)
        self.assertEqual(self.request(self.derive(0, 0), 7), (1, 0, 248))

    def test_off_and_native_scene_limits_still_clear_the_pattern(self):
        self.settings(0, 1, 5)
        self.assertEqual(self.derive(0, 2), 0)
        self.settings(1, 1, 5)
        self.assertEqual(self.derive(0, 2, scene=0), 0)

    def test_movie_keeps_the_stock_settings(self):
        self.settings(1, 1, 5)
        for pattern in range(3):
            for threshold in range(8):
                value = self.derive(1, pattern, current=0x602)
                self.assertEqual(value, pattern)
                enabled, _, level = self.request(value, threshold)
                self.assertEqual((enabled, level), (int(pattern > 0), LEVELS[threshold]))


if __name__ == '__main__':
    unittest.main()
