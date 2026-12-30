# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The menu reopens on the extension tab it was left on (features/menu/tab.py, card builds).

Unicorn, optional: the stock last-tab store (0x1042897A) and restore (0x10428A64) with the
card build's edits; page lookup and the property store are modelled.
"""
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP
except ImportError:  # pragma: no cover
    Uc = None

TAIL = 0x20000000
STACK = 0x30000000
OBJECTS = 0x31000000            # fake page objects, 0x100 apart; headers at +0x80
RETURN = 0x32000000


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class MenuTabRestoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.plan import Plan
        from z30_extensions.features.menu import tab
        cls.tab = tab
        cls.plan = Plan(extract_eg(SOURCE.read_bytes()), tail_base=TAIL, card=True)
        tab.add(cls.plan, open_function=RETURN)
        cls.report = cls.plan.features['menu_tab']

    def emulator(self, stored):
        from z30_extensions.platform.z30_120 import BASE
        plan = self.plan
        code = bytearray(plan.image.data)
        for edit in plan.edits:
            if edit.offset + len(edit.replacement) <= len(code):
                code[edit.offset:edit.offset + len(edit.replacement)] = edit.replacement
        mu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        mu.mem_map(BASE & ~0xFFFFF, (len(code) + (BASE & 0xFFFFF) + 0xFFFFF) & ~0xFFFFF)
        mu.mem_write(BASE, bytes(code))
        mu.mem_map(TAIL, 0x200000)
        mu.mem_write(TAIL, bytes(plan.tail))
        for base in (STACK - 0x10000, OBJECTS, RETURN):
            mu.mem_map(base, 0x10000)
        mu.mem_write(RETURN, bytes.fromhex('fee7'))                 # b .
        self.objects = {}
        self.props = dict(stored)

        def page(index):
            if index not in self.objects:
                obj = OBJECTS + 0x100 * len(self.objects)
                mu.mem_write(obj, struct.pack('<HH', 2, index))
                mu.mem_write(obj + 0x28, struct.pack('<I', obj + 0x80))
                mu.mem_write(obj + 0x80 + 0x14, struct.pack('<HH', 8, 8))   # rows, rows a screen
                self.objects[index] = obj
            return self.objects[index]

        def ret(value):
            mu.reg_write(UC_ARM_REG_R0, value)
            mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))

        def hook(address, action):
            mu.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: action(), begin=address, end=address)
        hook(self.tab.PAGE_GET, lambda: ret(page(mu.reg_read(UC_ARM_REG_R1))))
        hook(0x10465984, lambda: ret(self.props.get(mu.reg_read(UC_ARM_REG_R0), 0)))
        hook(self.tab.PROPERTY_SET,
             lambda: (self.props.__setitem__(mu.reg_read(UC_ARM_REG_R0), mu.reg_read(UC_ARM_REG_R1)), ret(0)))
        self.mu, self.page = mu, page
        return mu

    def call(self, address):
        self.mu.reg_write(UC_ARM_REG_SP, STACK)
        self.mu.reg_write(UC_ARM_REG_LR, RETURN | 1)
        self.mu.emu_start(address | 1, RETURN, count=100000)

    def window(self, index):
        return struct.unpack('<2H', self.mu.mem_read(self.page(index) + 22, 4))   # cursor, first

    def leave_on(self, row):
        self.mu.mem_write(self.page(self.tab.TAB_BAR) + 22, struct.pack('<2H', row, 0))
        self.call(self.tab.STORE_SITE - 0xA)

    def test_reopens_on_the_extension_tab(self):
        self.emulator({0x3D07: 2, 0x3D01: 5})
        self.leave_on(7)
        self.assertEqual(self.props[0x3D07], 4)          # never 7 in the property
        self.mu.mem_write(self.page(self.tab.ROOT_PAGE) + 22, struct.pack('<2H', 3, 0))
        self.call(self.tab.RESTORE)
        self.assertEqual(self.window(self.tab.TAB_BAR), (7, 0))
        self.assertEqual(self.window(self.tab.ROOT_PAGE), (0, 0))
        # Left on a stock tab: the stock restore alone.
        self.leave_on(2)
        self.assertEqual(self.props[0x3D07], 2)
        self.call(self.tab.RESTORE)
        self.assertEqual(self.window(self.tab.TAB_BAR), (2, 0))

    def test_report(self):
        self.assertIsNotNone(self.report['last_tab_cell'])
        names = [e.name for e in self.plan.edits]
        self.assertIn('Menu tab: reopen on the extension tab', names)


if __name__ == '__main__':
    unittest.main()
