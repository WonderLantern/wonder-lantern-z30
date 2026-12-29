# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""No code of a flashed full build stores into the read-only EG range (tools/check_rom_writes.py).

The camera maps 0x10000000..0x13FFFFFF read-only (docs/card-loader-probe.md); a store there is a
permission fault and the task hangs (photo-lut before v105: the camera hung 3 s after power on
and on MENU). The runtime counterpart is tools/verify_runtime_qemu.py.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / 'Z_30_0120.bin'
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

try:
    import capstone  # noqa: F401
except ImportError:
    capstone = None


class ScanTests(unittest.TestCase):
    @unittest.skipUnless(capstone, 'needs Capstone')
    def test_finds_a_store_through_a_constant_and_an_index(self):
        from check_rom_writes import scan_function
        from z30_extensions.assembly import keystone_assemble
        src = ('movw r4,#0xbf94;movt r4,#0x1214;movs r0,#0;add r6,r4,r0;str r0,[r6,#4];'
               'movw r1,#0x1000;movt r1,#0xc180;str r0,[r1];bx lr;')
        hits = scan_function(0x12000000, keystone_assemble(src, 0x12000000), lambda a: None)
        self.assertEqual([h[2] for h in hits], [0x1214bf98])

    @unittest.skipUnless(capstone, 'needs Capstone')
    def test_ram_stores_pass(self):
        from check_rom_writes import scan_function
        from z30_extensions.assembly import keystone_assemble
        src = 'movw r0,#0x2d34;movt r0,#0xc183;ldr r0,[r0];str r1,[r0,#8];bx lr;'
        self.assertEqual(scan_function(0x12000000, keystone_assemble(src, 0x12000000), lambda a: None), [])


@unittest.skipUnless(FIRMWARE.exists() and capstone, 'needs Z_30_0120.bin and Capstone')
class FullBuildTests(unittest.TestCase):
    def test_full_flash_build_has_no_store_into_the_eg_range(self):
        from check_rom_writes import check
        from z30_extensions.container import extract_eg
        report, findings = check(extract_eg(FIRMWARE.read_bytes()), ['full'])
        self.assertEqual(findings, [], '\n'.join(f'{f[1]:#x} {f[2]} -> {f[3]:#x}' for f in findings))
        self.assertIsNotNone(report['features']['photo_lut_control']['ram_offset'])


if __name__ == '__main__':
    unittest.main()
