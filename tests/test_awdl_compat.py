# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Static radio identity tests. Set WL_ZFC_EG to a local C 1.81 EG for the direct comparison."""

import os
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import awdl_compat as compat

SOURCE = ROOT / 'Z_30_0120.bin'
ZFC = os.environ.get('WL_ZFC_EG')


class InputTests(unittest.TestCase):
    def test_unrecognized_images_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Z30 C 1.20'):
            compat.inspect(b'not an EG')
        with self.assertRaisesRegex(ValueError, 'Z fc C 1.81'):
            compat._reference(b'not an EG')

    def test_bad_mappings(self):
        with self.assertRaisesRegex(ValueError, 'mapping'):
            compat._network(bytes(12), compat.BASE)
        data = bytearray(0xC470C)
        struct.pack_into('<II', data, 0xC46FC, 0x84C91, compat.NET_BASE + 0xE7974)
        with self.assertRaisesRegex(ValueError, 'station descriptor'):
            compat._components(data)


@unittest.skipUnless(SOURCE.is_file(), 'needs stock Z_30_0120.bin')
class StockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.eg = compat.extract_eg(SOURCE.read_bytes())

    def test_published_baseline(self):
        report = compat.inspect(self.eg)
        core = report['network_core']
        self.assertEqual(core['bytes'], 2116096)
        self.assertNotEqual(core['sha256'], core['zfc_sha256'])
        self.assertTrue(core['matches_outside_build_date'])
        self.assertNotIn('different_bytes', core)
        parts = report['components']
        for name, size, offset in (
            ('station', 543889, '0xe7974'),
            ('softap', 545510, '0x16c608'),
            ('nvram', 2200, '0x1f19bd'),
        ):
            self.assertEqual((parts[name]['bytes'], parts[name]['network_offset']), (size, offset))
            self.assertTrue(parts[name]['matches_zfc'])
        self.assertEqual(parts['station']['version'], parts['softap']['version'])
        self.assertEqual(parts['softap']['version'], '7.45.244 (408afbc CY)')
        self.assertEqual(parts['softap']['banner_crc'], '9fa91a3d')

    def test_d36_analysis_window_is_larger_than_the_softap_payload(self):
        net = compat._network(self.eg, compat.Z30_LOADER)
        # B3_1_CR4_CAVE_AND_BRIDGE_DESIGN includes 128 bytes beyond the loader length.
        self.assertEqual(
            compat.sha256(net[0x16C608 : 0x16C608 + 0x85366]),
            'ec7bea61b4152b069b5b8615e8fc66ccda8710696cbec9176dab3681f7b5ce35',
        )

    @unittest.skipUnless(ZFC, 'set WL_ZFC_EG to compare directly')
    def test_direct_comparison(self):
        eg = Path(ZFC).read_bytes()
        report = compat.inspect(self.eg, eg)
        core = report['network_core']
        self.assertEqual((core['different_bytes'], core['different_bytes_outside_build_date']), (1, 0))
        self.assertEqual((core['build_date'], core['zfc_build_date']), ('Dec  6 2022', 'Dec  8 2022'))
        self.assertEqual(compat._components(compat._reference(eg[: compat.ZFC_SIZE])), report['components'])
        with self.assertRaisesRegex(ValueError, 'Z fc C 1.81'):
            compat._reference(eg[: compat.ZFC_SIZE] + b'\x00\x00')


if __name__ == '__main__':
    unittest.main()
