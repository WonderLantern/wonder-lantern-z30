# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Tests for language pruning, duplicate font reclamation, and Plan ROM pools."""
import binascii
import struct
import unittest
from pathlib import Path

from z30_extensions.build import build
from z30_extensions.card import build_resident
from z30_extensions.container import extract_eg
from z30_extensions.features.menu import languages
from z30_extensions.platform.fonts import FONT_COUNT, FONT_TABLE, FONT_TABLE_LITERAL
from z30_extensions.platform.z30_120 import BASE, STOCK_SIZE, StockImage

SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'


@unittest.skipUnless(SOURCE.is_file(), 'Stock Z_30_0120.bin is required')
class LanguagePruningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.img = StockImage(cls.stock)
        cls.resident = build_resident(cls.stock)

    def _word(self, image, address):
        return struct.unpack_from('<I', image, address - BASE)[0]

    def test_resident_reclaims_space_with_zero_tail_growth(self):
        self.assertEqual(len(self.resident.image), STOCK_SIZE)
        self.assertEqual(self.resident.report['append_length'], 0)
        self.assertEqual(binascii.crc_hqx(self.resident.image, 0), 0)
        reclaimed = self.resident.report['reclaimed']
        # 3,837,437 B (26 languages + 3 dup fonts) + 798,433 B (stock CJK fonts 0..3) = 4,635,870 B
        self.assertEqual(reclaimed['total_capacity'], 4_635_870)
        self.assertGreater(reclaimed['total_used'], 3_000_000)
        self.assertGreater(reclaimed['total_unused'], 1_000_000)
        self.assertEqual(self.resident.report['features']['cjk_fonts']['glyph_count'], 8980)

    def test_direct_m900_build_fits_in_reclaimed_space_with_zero_tail_growth(self):
        out, rep = build(self.stock, 'm900')
        self.assertEqual(len(out), STOCK_SIZE)
        self.assertEqual(rep['append_length'], 0)
        self.assertEqual(binascii.crc_hqx(out, 0), 0)
        self.assertIn('languages_pruned', rep['features'])
        self.assertEqual(rep['reclaimed']['total_capacity'], 3_837_437)
        self.assertGreater(rep['reclaimed']['total_used'], 0)

    def test_kept_ten_languages_are_byte_for_byte_preserved(self):
        ptrs = self.img.words(languages.STRING_OFFSET_TABLE, languages.SLOT_COUNT)
        for slot in languages.KEPT_SLOTS:
            start = ptrs[slot] - BASE
            end = (ptrs[slot + 1] if slot + 1 < languages.SLOT_COUNT else languages.STRING_OFFSET_TABLE) - BASE
            self.assertEqual(self.resident.image[start:end], self.stock[start:end],
                             f'Kept language slot {slot} was modified')

    def test_removed_languages_redirect_to_english_and_clear_rtl(self):
        img = self.resident.image
        for table in (languages.STRING_OFFSET_TABLE, languages.STRING_DATA_TABLE, languages.STRING_EXTRA_TABLE):
            english_ptr = self.img.words(table + languages.FALLBACK_SLOT * 4, 1)[0]
            for slot in range(languages.SLOT_COUNT):
                actual = self._word(img, table + slot * 4)
                expected = self.img.words(table + slot * 4, 1)[0] if slot in languages.KEPT_SLOTS else english_ptr
                self.assertEqual(actual, expected, f'Table {table:#x} slot {slot}')

        rtl = img[languages.RTL_FLAGS - BASE:languages.RTL_FLAGS - BASE + languages.SLOT_COUNT]
        self.assertEqual(rtl, bytes(languages.SLOT_COUNT))

        kept_ids = set(languages.KEPT_LANG_IDS)
        for i in range(languages.SLOT_COUNT):
            lid = self._word(img, languages.LANG_ID_MAP + i * 8)
            slot = self._word(img, languages.LANG_ID_MAP + i * 8 + 4)
            if lid in kept_ids:
                self.assertIn(slot, languages.KEPT_SLOTS)
            else:
                self.assertEqual(slot, languages.FALLBACK_SLOT)

    def test_duplicate_fonts_redirected_in_both_stock_and_rebuilt_tables(self):
        img = self.resident.image
        stock_ptrs = self.img.words(FONT_TABLE, FONT_COUNT)
        rebuilt_table = self._word(img, FONT_TABLE_LITERAL)
        for dup, canonical in languages.DUPLICATE_FONTS:
            self.assertEqual(self._word(img, FONT_TABLE + dup * 4), stock_ptrs[canonical])
            self.assertEqual(self._word(img, rebuilt_table + dup * 4), stock_ptrs[canonical])

    def test_region_unlock_exposes_all_ten_languages(self):
        img = self.resident.image
        self.assertEqual(img[languages.REGION_UNLOCK_SITE - BASE:languages.REGION_UNLOCK_SITE - BASE + 2],
                         languages.REGION_UNLOCK_REPLACEMENT)
        self.assertEqual(img[languages.REGION_COUNT_SITE - BASE:languages.REGION_COUNT_SITE - BASE + 2],
                         languages.REGION_COUNT_REPLACEMENT)
        actual = [self._word(img, languages.REGION_LIST_ADDR + i * 4)
                  for i in range(languages.REGION_LIST_COUNT)]
        self.assertEqual(actual[:len(languages.KEPT_LANG_IDS)], list(languages.KEPT_LANG_IDS))
        self.assertEqual(actual[len(languages.KEPT_LANG_IDS):], [0] * (languages.REGION_LIST_COUNT - len(languages.KEPT_LANG_IDS)))
        self.assertTrue(self.resident.report['features']['languages_pruned']['region_unlocked'])

    def test_unused_reclaimed_ranges_are_zeroed(self):
        for z in self.resident.report['zeroed_ranges']:
            off, sz = int(z['offset'], 16), z['size']
            self.assertEqual(self.resident.image[off:off + sz], bytes(sz), z['name'])

    def test_direct_build_can_opt_out_of_pruning(self):
        out, rep = build(self.stock, 'm900', prune_languages=False)
        self.assertNotIn('languages_pruned', rep['features'])
        self.assertNotIn('reclaimed', rep)
        self.assertGreater(rep['append_length'], 0)
        self.assertEqual(binascii.crc_hqx(out, 0), 0)


if __name__ == '__main__':
    unittest.main()
