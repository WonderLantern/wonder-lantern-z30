# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the research lens drive hook (features/research/lensdrv_hook.py) on the stock EG.

With the cell zero the builder runs as stock; with a callback in the cell it is called
with (params, cmd) first and the stock builder then fills the buffer from the params.
Needs the stock firmware (skipped without it) and unicorn.
"""
import struct, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC
except ImportError:                                   # pragma: no cover
    Uc = None


@unittest.skipIf(Uc is None or not SOURCE.is_file(), 'needs unicorn and Z_30_0120.bin')
class LensDriveHookTest(unittest.TestCase):
    def setUp(self):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import CARD_FEATURES, build, resolve_presets
        from z30_extensions.platform.z30_120 import BASE
        _, feats = resolve_presets('full')
        feats = [f for f in feats if f not in CARD_FEATURES]
        feats = [f for f in feats if f not in ('gyro-evr', 'af-enhance', 'af-tracker', 'focus-lock', 'level-type-a')]
        self.eg, report = build(extract_eg(SOURCE.read_bytes()), feats, module_host=True, imu_hook=True, lensdrv_hook=True)
        self.BASE = BASE

    def run_builder(self, cmd, site, cb):
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        size = (len(self.eg) + 0xFFFF) & ~0xFFFF
        u.mem_map(self.BASE, size); u.mem_write(self.BASE, bytes(self.eg))
        u.mem_map(0xC1800000, 0x200000); u.mem_map(0x20000000, 0x10000)
        PARAMS, BUF, STACK, RET, CB = 0x20001000, 0x20002000, 0x20008000, 0x20004000, 0x20005000
        u.mem_write(PARAMS, struct.pack('<4I', 0x12345678, 0x0A0B, 0x01010101, 0x1))
        u.mem_write(0xC1832D2C, struct.pack('<I', (CB | 1) if cb else 0))
        seen = []
        def hook(uc, addr, size, _):
            if addr == CB:
                seen.append((uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)))
                uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif addr == 0x100FBB6C:                     # buffer getter: our buffer
                uc.reg_write(UC_ARM_REG_R0, BUF); uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif addr == 0x100F7616:                     # common tail: stop
                uc.emu_stop()
        u.hook_add(UC_HOOK_CODE, hook)
        u.mem_write(CB, b'\x70\x47')                    # bx lr (not reached: hooked)
        u.reg_write(UC_ARM_REG_R0, PARAMS); u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(site | 1, RET, count=2000)
        return seen, bytes(u.mem_read(BUF, 9)), PARAMS

    def test_dormant_and_armed(self):
        for cb in (False, True):
            seen, buf, params = self.run_builder(0x48, 0x100F7CC4, cb)
            self.assertEqual(seen, [(params, 0x48)] if cb else [])
            self.assertEqual(buf[1:5], struct.pack('<I', 0x12345678))   # stock builder filled the buffer


if __name__ == '__main__':
    unittest.main()
