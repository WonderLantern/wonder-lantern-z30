# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the research tracking-frame switch (features/research/trkui_hook.py) on the stock EG.

The patched test at 0x101915A6 reads the AF message's box mode (+0x24 of r6) and
branches like stock while the cell is zero; with the cell set it always takes the zone
list path with the frames the module's callback builds. Needs the stock firmware (skipped without it) and unicorn.
"""
import struct, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R4, UC_ARM_REG_R6, UC_ARM_REG_SP, UC_ARM_REG_PC
except ImportError:                                   # pragma: no cover
    Uc = None


@unittest.skipIf(Uc is None or not SOURCE.is_file(), 'needs unicorn and Z_30_0120.bin')
class TrackingFrameSwitchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import CARD_FEATURES, build, resolve_presets
        from z30_extensions.platform.z30_120 import BASE
        _, feats = resolve_presets('full')
        feats = [f for f in feats if f not in CARD_FEATURES]
        feats = [f for f in feats if f not in ('gyro-evr', 'af-enhance', 'af-tracker')]
        cls.eg, cls.report = build(extract_eg(SOURCE.read_bytes()), feats, module_host=True, imu_hook=True, trkui_hook=True)
        cls.BASE = BASE

    def branch(self, state, cell):
        from z30_extensions.features.research.trkui_hook import SITE, UI_CELL, NEXT, PLAIN, BOX, FRAMES, RECTS
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        size = (len(self.eg) + 0xFFFF) & ~0xFFFF
        u.mem_map(self.BASE, size); u.mem_write(self.BASE, bytes(self.eg))
        u.mem_map(0xC1800000, 0x200000); u.mem_map(0x20000000, 0x10000)
        u.mem_map(0xC2370000, 0x10000)
        MSG = 0x20001000
        u.mem_write(MSG + 0x24, bytes([state]))
        CB, P = 0x20002000, 0x20003000
        u.mem_write(UI_CELL, struct.pack('<I', (CB | 1) if cell else 0))
        ends, self.cb_args = [], []
        def hook(uc, addr, size, _):
            if addr == CB:                                  # callback: fill two rects, return 2
                from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_LR
                self.cb_args.append((uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)))
                uc.mem_write(uc.reg_read(UC_ARM_REG_R1), struct.pack('<8h', 1, 2, 3, 4, 5, 6, 7, 8))
                uc.reg_write(UC_ARM_REG_R0, 2); uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif addr in (NEXT, PLAIN, BOX, FRAMES):
                ends.append(addr); uc.emu_stop()
        u.hook_add(UC_HOOK_CODE, hook)
        u.reg_write(UC_ARM_REG_R6, MSG); u.reg_write(UC_ARM_REG_R4, P); u.reg_write(UC_ARM_REG_SP, 0x20008000)
        u.emu_start(SITE | 1, 0, count=200)
        self.copied = (struct.unpack('<I', u.mem_read(P + 0x28C, 4))[0], struct.unpack('<8h', u.mem_read(RECTS, 16)))
        return ends, {NEXT: 'next', PLAIN: 'plain', BOX: 'box', FRAMES: 'frames'}

    def copy_branch(self, flags, cell):
        from z30_extensions.features.research.trkui_hook import SITE2, UI_CELL, COPY, SKIP
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        size = (len(self.eg) + 0xFFFF) & ~0xFFFF
        u.mem_map(self.BASE, size); u.mem_write(self.BASE, bytes(self.eg))
        u.mem_map(0xC1800000, 0x200000); u.mem_map(0x20000000, 0x10000)
        P = 0x20001000
        u.mem_write(P + 0x364, bytes(flags))
        u.mem_write(UI_CELL, struct.pack('<I', cell))
        ends = []
        def hook(uc, addr, size, _):
            if addr in (COPY, SKIP):
                ends.append('copy' if addr == COPY else 'skip'); uc.emu_stop()
        u.hook_add(UC_HOOK_CODE, hook)
        u.reg_write(UC_ARM_REG_R4, P); u.reg_write(UC_ARM_REG_SP, 0x20008000)
        u.emu_start(SITE2 | 1, 0, count=50)
        return ends

    def test_display_copy_skipped_only_when_armed(self):
        for flags, stock in (((0, 0), 'copy'), ((1, 0), 'skip'), ((0, 1), 'skip')):
            self.assertEqual(self.copy_branch(flags, 0), [stock], flags)
            self.assertEqual(self.copy_branch(flags, 1), ['skip'], flags)

    def test_dormant_is_stock_and_armed_draws_zones(self):
        for state, stock in ((0, 'plain'), (1, 'box'), (2, 'next')):
            ends, name = self.branch(state, 0)
            self.assertEqual([name[e] for e in ends], [stock], state)
            ends, name = self.branch(state, 1)
            self.assertEqual([name[e] for e in ends], ['frames'], state)
            self.assertEqual(self.copied, (2, (1, 2, 3, 4, 5, 6, 7, 8)))
            from z30_extensions.features.research.trkui_hook import RECTS
            self.assertEqual(self.cb_args, [(0x20001000, RECTS)])
        self.assertIn('trkui-hook', self.report['enabled_features'])


if __name__ == '__main__':
    unittest.main()
