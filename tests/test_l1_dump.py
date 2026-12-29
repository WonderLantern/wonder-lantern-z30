# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end Unicorn test of the read-only L1 page table dumper card patch."""
import struct
import unittest
from pathlib import Path

try:
    from unicorn import Uc  # noqa: F401
    import keystone  # noqa: F401
except ImportError:
    Uc = None

from z30_extensions import card
from z30_extensions.container import extract_eg
from z30_extensions.features.card import loader as cl
from z30_extensions.features.research import l1_dump
from tests.test_card_loader import Camera

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
L1_TABLE = 0x00000000   # TTBR0 resets to 0 in Unicorn
L2_TABLE = 0x00010000   # fake L2 table PA (identity-mapped in Unicorn)


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn, keystone and Z_30_0120.bin')
class L1DumpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resident = card.build_resident(extract_eg(SOURCE.read_bytes()))
        cls.functions = {k: int(v, 16) for k, v in cls.resident.report['features']['card_loader']['functions'].items()}

    def test_load_and_dump_l1_and_l2(self):
        patch = l1_dump.build_patch(self.resident.identity)
        self.assertEqual(patch.edits, [])
        self.assertEqual(patch.init, [0])

        files = {'A:\\Z30\\WL.PATCH': card.pack(patch)}
        cam = Camera(self.resident.image, self.functions, files)

        # Stub CACHE_CLEAN (0x10204B0C) and record cleaned ranges
        cleaned = []

        def cache_clean():
            cleaned.append((cam.r(66), cam.r(67)))  # r0, r1 (checked below via arm_const)
            return 0

        from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1
        cleaned.clear()
        cam.services[l1_dump.CACHE_CLEAN] = lambda: (cleaned.append((cam.r(UC_ARM_REG_R0), cam.r(UC_ARM_REG_R1))), 0)[1]
        from unicorn import UC_HOOK_CODE
        cam.uc.hook_add(UC_HOOK_CODE, cam._service, begin=l1_dump.CACHE_CLEAN, end=l1_dump.CACHE_CLEAN)

        # Map fake L1 table at 0x00000000 and one L2 table at 0x00010000
        cam.uc.mem_map(0x00000000, 0x20000)
        # Put a few realistic L1 entries:
        #   0x100..0x106 -> DRAM 0xCC400000.. (PrivRO Normal)
        #   0x107 -> ROM 0x10700000 (PrivRO Normal)
        #   0x200 -> MMIO 0x20000000 (Shareable Device, XN=1)
        #   0x300 -> Page Table at L2_TABLE
        for i in range(7):
            cam.uc.mem_write(L1_TABLE + (0x100 + i) * 4, struct.pack('<I', 0xCC40C426 + (i << 20)))
        cam.uc.mem_write(L1_TABLE + 0x107 * 4, struct.pack('<I', 0x1070C426))
        cam.uc.mem_write(L1_TABLE + 0x200 * 4, struct.pack('<I', 0x20000416))
        cam.uc.mem_write(L1_TABLE + 0x300 * 4, struct.pack('<I', L2_TABLE | 0x01))
        for j in range(256):
            cam.uc.mem_write(L2_TABLE + j * 4, struct.pack('<I', 0x55000002 + (j << 12)))

        for _ in range(cl.START):
            self.assertTrue(cam.tick())

        self.assertIn('A:\\Z30\\WL.LOG', files)
        log = files['A:\\Z30\\WL.LOG'].decode()
        self.assertIn('WL.PATCH S=01 ', log, log)
        self.assertIn(' E=00000000', log, log)

        self.assertIn('A:\\Z30\\L1DUMP.BIN', files)
        dump_bytes = files['A:\\Z30\\L1DUMP.BIN']
        expected_len = l1_dump.HEADER_BYTES + l1_dump.L1_BYTES + l1_dump.L2_REC_BYTES
        self.assertEqual(len(dump_bytes), expected_len)

        # Every write must have been preceded by a cache clean of the same size
        self.assertEqual([sz for _, sz in cleaned],
                         [l1_dump.HEADER_BYTES, l1_dump.L1_BYTES, l1_dump.L2_REC_BYTES])
        # Freed: the loader's transient body buffer and the dump's bounce buffer; the tail stays
        self.assertEqual((len(cam.allocations), len(cam.freed)), (3, 2))
        self.assertTrue(set(cam.freed) <= {a for a, _ in cam.allocations})

        parsed = l1_dump.parse_dump(dump_bytes)
        h = parsed['header']
        self.assertEqual(h['magic'], l1_dump.MAGIC)
        self.assertEqual(h['version'], l1_dump.VERSION)
        self.assertTrue(h['flags'] & l1_dump.FLAG_HAS_L1)
        self.assertEqual(h['l2_dumped'], 1)
        self.assertEqual(h['l2_total'], 1)
        self.assertEqual(parsed['trailing_bytes'], 0)

        # Verify merged regions
        regions = parsed['regions']
        self.assertEqual(len(regions), 4)
        self.assertEqual((regions[0]['va'], regions[0]['pa'], regions[0]['size']),
                         (0x10000000, 0xCC400000, 0x700000))
        self.assertEqual((regions[1]['va'], regions[1]['pa'], regions[1]['size']),
                         (0x10700000, 0x10700000, 0x100000))
        self.assertEqual((regions[2]['va'], regions[2]['mem_type']),
                         (0x20000000, 'Shareable-Device'))
        self.assertEqual((regions[3]['va'], regions[3]['kind'], regions[3]['pa']),
                         (0x30000000, 'page_table', L2_TABLE))

        # Verify L2 record contents
        self.assertEqual(len(parsed['l2_records']), 1)
        rec = parsed['l2_records'][0]
        self.assertEqual(rec['l1_index'], 0x300)
        self.assertEqual(rec['l2_pa'], L2_TABLE)
        self.assertEqual(rec['entries'][0], 0x55000002)
        self.assertEqual(rec['entries'][255], 0x550FF002)


if __name__ == '__main__':
    unittest.main()
