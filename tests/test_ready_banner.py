# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The live-view ready banner of card builds (features/card/ready_banner.py)."""
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    import keystone  # noqa: F401
except ImportError:  # optional build dependency
    keystone = None


@unittest.skipUnless(keystone and SOURCE.exists(), 'needs keystone and Z_30_0120.bin')
class ReadyBannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.plan import Plan
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image = Plan(cls.stock).image

    def test_badge_is_one_aligned_image(self):
        from z30_extensions.features.card import ready_banner as rb
        width, height, pixels = rb.badge()
        self.assertEqual((width % 16, height % 8), (0, 0))
        self.assertLessEqual(width, 720)
        self.assertEqual(len(pixels), width * height * 4)
        # A line-art mark: nothing in the corners, no plate behind the check.
        for x, y in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1), (2, height // 2)):
            self.assertEqual(pixels[(y * width + x) * 4 + 3], 0, f'({x}, {y}) should be clear')
        # A white check over a dark outline, the same picture for every language.
        white = dark = 0
        for index in range(width * height):
            r, g, b, a = pixels[index * 4:index * 4 + 4]
            if a > 200 and min(r, g, b) > 240:
                white += 1
            elif a > 60 and r + g + b < 120:
                dark += 1
        self.assertGreater(white, 25)
        self.assertGreater(dark, 25)

    def test_descriptor_matches_the_stock_icon_layout(self):
        from z30_extensions.features.card import ready_banner as rb
        d = rb.descriptor(0x12345678, 480, 48, 120, 64)
        self.assertEqual(len(d), 0x5C)
        self.assertEqual(struct.unpack_from('<3I', d, 0), (1, 0, 0x12345678))
        self.assertEqual(struct.unpack_from('<4h', d, 0x10), (0, 0, 480, 48))
        self.assertEqual(struct.unpack_from('<4h', d, 0x18), (120, 64, 600, 112))
        self.assertEqual((d[0x20], struct.unpack_from('<h', d, 0x40)[0]), (0xFF, 360))
        self.assertEqual(struct.unpack_from('<2I', d, 0x4C), (480, 48))
        self.assertEqual(struct.unpack_from('<I', d, 0x2C)[0], 0)   # not the SRC / banded-clear path

    def test_only_card_builds_have_it(self):
        from z30_extensions.build import build
        report = build(self.stock, 'photo-zebra')[1]
        self.assertNotIn('ready_banner', report['features'])
        self.assertNotIn('Ready banner on the live view', [e['name'] for e in report['edits']])
        test = build(self.stock, 'photo-zebra', ready_banner='qemu-test')[1]['features']['ready_banner']
        self.assertEqual(test['features'], 1)
        self.assertEqual(test['size'], [48, 48])
        self.assertIn('check', test['badge'])

    def test_pixels_are_aligned_in_card_builds(self):
        # The camera's GPU drew nothing from pixels at 8, 28 or 40 mod 64 (2026-11-25).
        from z30_extensions import card
        from z30_extensions.features.card import ready_banner as rb
        resident = card.build_resident(self.stock)
        for base in (card.LINK_BASE,) + card.CHECK_BASES:
            from z30_extensions.build import build
            plan, report = build(self.stock, 'full', card=True, tail_base=base, resident=resident.symbols)
            pixels = report['features']['ready_banner']['pixels']
            self.assertEqual(int(pixels, 16) % rb.PIXEL_ALIGN, 0)

    def test_battery_percent_keeps_single_owner_without_card_dispatch(self):
        from z30_extensions.build import build
        with self.assertRaises(ValueError):
            build(self.stock, ['battery-percent'], ready_banner='qemu-test')
        with self.assertRaisesRegex(ValueError, 'focus-lock and battery-percent'):
            build(self.stock, ['focus-lock', 'battery-percent'], card=True,
                  tail_base=0x20000000, ready_banner=False)

    def test_full_card_with_battery_uses_one_dispatcher(self):
        from z30_extensions import card
        from z30_extensions.build import build, FULL_FEATURES
        from z30_extensions.features.card import ready_banner as rb
        from z30_extensions.platform.z30_120 import BASE
        resident = card.build_resident(self.stock)
        plan, report = build(self.stock, ['full', 'battery-percent'], card=True,
                             tail_base=card.LINK_BASE, resident=resident.symbols, menu_tab=True)
        self.assertEqual(set(report['enabled_features']), set(FULL_FEATURES) | {'battery-percent'})
        f = report['features']
        for key in ('jpeg_controller', 'live_photo', 'open_gate', 'level_type_a', 'ready_banner'):
            self.assertIn(key, f)
        self.assertTrue(f['focus_lock']['level_type'])
        self.assertTrue(f['battery_percent']['shared_overlay'])
        self.assertEqual(len(plan.overlay_pre_images), 2)
        self.assertEqual(plan.overlay_pre_images[1] | 1, int(f['battery_percent']['entry'], 16))
        sites = [BASE + edit.offset for edit in plan.edits]
        self.assertEqual(sites.count(rb.ENTRY), 1)
        self.assertNotIn(rb.SITE, sites)
        self.assertEqual(int(f['ready_banner']['pixels'], 16) % rb.PIXEL_ALIGN, 0)


if __name__ == '__main__':
    unittest.main()
