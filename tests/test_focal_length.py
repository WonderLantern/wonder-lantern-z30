# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline execution of the focal-length gate hook (Unicorn fixture, optional)."""
import struct
import unittest
from pathlib import Path

try:
    import unicorn  # noqa: F401
    import keystone  # noqa: F401
except ImportError:  # optional research dependencies
    unicorn = None

SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'


def own_edits(stock, report, reference='m900'):
    """(start, end) runtime ranges of the edits REPORT has and a REFERENCE build does not:
    direct builds also carry build-wide edits (language unlock, font tables) since 4a959bd."""
    from z30_extensions.build import build
    _, other = build(stock, reference)
    common = {e['name'] for e in other['edits']}
    return [(0x10020000 + int(e['offset'], 16), 0x10020000 + int(e['offset'], 16) + e['size'])
            for e in report['edits'] if e['name'] not in common]


@unittest.skipUnless(unicorn and SOURCE.exists(), 'needs unicorn, keystone and the stock container')
class FocalLengthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, 'focal-length')

    def run_hook(self, element_value):
        from native_runtime import Context, STACK
        from unicorn.arm_const import UC_ARM_REG_SP, UC_ARM_REG_PC
        from z30_extensions.features.photo import focal_length as fl
        cx = Context(self.stock, self.image)
        u = cx.u
        descriptor = struct.unpack('<I', cx.stock.read(fl.TABLE + fl.WIDGET * 4, 4))[0]
        element = 0xC1850000
        u.mem_write(descriptor + 0x30, struct.pack('<I', element if element_value is not None else 0))
        u.mem_write(descriptor + 0x2C, b'\x01' if element_value is not None else b'\x00')
        u.mem_write(element, bytes(4))
        u.reg_write(UC_ARM_REG_SP, STACK + 0x80000)
        u.emu_start(fl.SITE | 1, fl.RESUME, count=500)
        return bytes(u.mem_read(element, 4)), u.reg_read(UC_ARM_REG_PC)

    def test_show_byte_is_set_and_flow_resumes_at_the_stock_branch(self):
        from z30_extensions.features.photo import focal_length as fl
        data, pc = self.run_hook(1)
        self.assertEqual(data[1], 1)
        self.assertEqual(pc, fl.RESUME)

    def test_null_element_pointer_is_left_alone(self):
        from z30_extensions.features.photo import focal_length as fl
        data, pc = self.run_hook(None)
        self.assertEqual(data, bytes(4))
        self.assertEqual(pc, fl.RESUME)

    def test_only_the_gate_window_changes(self):
        from z30_extensions.features.photo import focal_length as fl
        base = 0x10020000
        mine = own_edits(self.stock, self.report)
        self.assertTrue(mine)
        self.assertGreaterEqual(min(a for a, _ in mine), fl.SITE)
        self.assertLessEqual(max(b for _, b in mine), fl.RESUME)
        changed = [i + base for i in range(0x1032AC40 - base, 0x1032AC80 - base) if self.stock[i] != self.image[i]]
        self.assertGreaterEqual(min(changed), fl.SITE)
        self.assertLessEqual(max(changed), fl.RESUME - 1)


if __name__ == '__main__':
    unittest.main()
