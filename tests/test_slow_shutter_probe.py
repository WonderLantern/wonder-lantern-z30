# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Movie slow-shutter P0 probe (tools/slow_shutter_probe.py): decoding and the native timing model."""
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

import slow_shutter_probe as p  # noqa: E402

SOURCE = ROOT / 'Z_30_0120.bin'
TV_UNIT = 192


def tv_of(seconds):
    """Tv pair as the native code stores it: 192 per EV, 2^(-tv/192) seconds."""
    from math import log2
    return round(-log2(seconds) * TV_UNIT)


class Decode(unittest.TestCase):
    def test_message_fields(self):
        raw = bytearray(p.MESSAGE_BYTES)
        struct.pack_into('<H', raw, 8, 192)
        struct.pack_into('<i', raw, 0xC, 891)
        raw[0x24], raw[0x38] = 5, 0
        self.assertEqual(p.decode_message(bytes(raw)), dict(tv_unit=192, tv=891, setting=5, policy=0))

    def test_request_fields_and_period(self):
        raw = bytearray(p.REQUEST_BYTES)
        raw[0] = 7
        struct.pack_into('<H', raw, 0x10, 192)
        struct.pack_into('<i', raw, 0x14, -96)
        raw[0x5F], raw[0x60] = 5, 0
        struct.pack_into('<I', raw, 0xA0, 1500)
        struct.pack_into('<H', raw, 0xA8, 1920)
        state = p.decode_request(bytes(raw))
        self.assertEqual((state['type'], state['tv_unit'], state['tv'], state['setting'], state['policy']),
                         (7, 192, -96, 5, 0))
        self.assertEqual(state['period_us'], 1500 * 1920 // 72)

    def test_period_keeps_the_native_32_bit_product(self):
        self.assertEqual(p.measured_period_us(0x10000, 0x10000), 0)

    def test_follow_ignores_frame_length_dither(self):
        def state(period, tv=1134):
            return dict(message=dict(tv=tv), request=dict(type=9, tv=tv, line_count=period, period_us=period))
        self.assertTrue(p.changed(state(33360), None))
        self.assertFalse(p.changed(state(33374), state(33360)))
        self.assertTrue(p.changed(state(66733), state(33360)))
        self.assertTrue(p.changed(state(33360, tv=891), state(33360)))

    def test_exposure(self):
        self.assertAlmostEqual(p.exposure_seconds(192, 384), 0.25)
        self.assertAlmostEqual(p.exposure_seconds(24, 48), 0.25)
        self.assertIsNone(p.exposure_seconds(0, 384))


class NativeModel(unittest.TestCase):
    """0x1013EE1E as modelled; the bands are those Z7II measured (slow_period())."""

    def period(self, seconds, setting=5, drive_type=7, policy=0):
        return p.native_period_us(p.native_milli_fps(drive_type, setting, policy, TV_UNIT, tv_of(seconds)))

    def test_stock_rate_at_or_faster_than_the_frame(self):
        self.assertEqual(self.period(1 / 25), 40000)
        self.assertEqual(self.period(1 / 100), 40000)
        self.assertEqual(self.period(1 / 30, setting=4, drive_type=6), 33366)

    def test_slow_bands_match_z7ii_measurements(self):
        bands = {1 / 20: (66500, 67000), 1 / 15: (66500, 67000), 1 / 10: (133200, 134000),
                 1 / 8: (133200, 134000), 1 / 5: (266500, 267500), 1 / 4: (266500, 267500),
                 2 ** (-320 / 192): (316700, 317400), 0.5: (500200, 501000), 1.0: (1000500, 1001500)}
        for seconds, (low, high) in bands.items():
            for drive_type, setting in ((7, 5), (7, 6), (6, 4), (6, 5), (6, 6)):
                with self.subTest(seconds=seconds, drive_type=drive_type, setting=setting):
                    self.assertTrue(low <= self.period(seconds, setting, drive_type) <= high)

    def test_fixed_policies(self):
        self.assertEqual(p.native_milli_fps(7, 5, 1, TV_UNIT, 891), 14985)
        self.assertEqual(p.native_milli_fps(7, 5, 2, TV_UNIT, 891), 7493)
        self.assertEqual(p.native_milli_fps(7, 5, 3, TV_UNIT, 891), 3746)
        self.assertEqual(p.native_milli_fps(7, 5, 5, TV_UNIT, 891), 14985)

    def test_not_modelled_outside_movie_types(self):
        self.assertIsNone(p.native_milli_fps(9, 4, 0, TV_UNIT, 384))
        self.assertIsNone(p.native_milli_fps(6, 2, 0, TV_UNIT, 384))

    def test_describe_formats_a_state(self):
        raw = bytearray(p.REQUEST_BYTES)
        raw[0], raw[0x5F] = 7, 5
        struct.pack_into('<H', raw, 0x10, 192)
        struct.pack_into('<i', raw, 0x14, 384)
        text = p.describe(dict(message=p.decode_message(bytes(p.MESSAGE_BYTES)),
                               request=p.decode_request(bytes(raw)), predicted_period_us=266933))
        self.assertIn('1/4.0', text)
        self.assertIn('1080p', text)


@unittest.skipUnless(SOURCE.exists(), 'needs the stock container')
class Anchors(unittest.TestCase):
    def test_static_anchors(self):
        self.assertTrue(p.selfcheck(SOURCE))


if __name__ == '__main__':
    unittest.main()
