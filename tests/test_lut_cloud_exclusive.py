# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Photo LUT and Cloud Color are exclusive: Unicorn runs of the pieces that keep only one on."""
import struct
import sys
import unittest
from pathlib import Path

from z30_extensions.assembly import assemble
from z30_extensions.features.photo import cloud_np3, photo_lut as pl

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_cloud_np3_runtime import (
    EMPTY_STR, NP3_CACHE, NP3_CORE, NP3_HDR_BUF, NP3_MIPU_BUF, MIPU_BUF, OFF_STR, STACK, STOCK_SNAP,
    STOP, Uc, _make_payload,
)

try:
    from unicorn import UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_CPSR, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, \
        UC_ARM_REG_R2, UC_ARM_REG_SP
except ImportError:  # pragma: no cover
    pass

LUT_STATE = 0x20030000      # Photo LUT state (plut_get)
NP3_STATE = 0x20030400      # Cloud Color state (np3_get)
PLUT_GET = 0x10F00000
NP3_GET = 0x10F00100
CORE_STUB = 0x10F00400
ENSURE = 0x10F00500
CODE = 0x10F10000


def _u32(uc, addr):
    return struct.unpack('<I', bytes(uc.mem_read(addr, 4)))[0]


@unittest.skipUnless(Uc, 'needs unicorn')
class LutCloudExclusiveTest(unittest.TestCase):
    def _vm(self):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x10000000, 0x01000000)
        uc.mem_map(0x20000000, 0x00080000)
        uc.mem_map(0xC1800000, 0x00100000)
        uc.mem_map(0xC2300000, 0x00100000)
        calls = []
        stubs = {PLUT_GET: LUT_STATE, NP3_GET: NP3_STATE, ENSURE: 1, CORE_STUB: 1, CORE_STUB + 4: 1}
        for addr in stubs:
            uc.mem_write(addr, assemble('bx lr;', addr, 4))

        def hook(u, addr, size, _):
            if addr == STOP:
                u.emu_stop()
            elif addr in stubs:
                calls.append(addr)
                u.reg_write(UC_ARM_REG_R0, stubs[addr])
            elif addr in (pl.CACHE_CLEAN_INVALIDATE, pl.CACHE_CLEAN, pl.RTOS_SLEEP, pl.PROP_SET):
                u.reg_write(UC_ARM_REG_R0, 0)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            elif addr == pl.PROP_GET:
                u.reg_write(UC_ARM_REG_R0, 1)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        uc.hook_add(UC_HOOK_CODE, hook)
        return uc, calls

    def _call(self, uc, entry, *args, count=200000):
        uc.reg_write(UC_ARM_REG_CPSR, 0x30)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        for reg, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2), args):
            uc.reg_write(reg, value)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.emu_start(entry | 1, STOP, count=count)
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), STACK)
        return uc.reg_read(UC_ARM_REG_R0)

    def test_choosing_a_preset_switches_the_lut_off_in_ram(self):
        uc, calls = self._vm()
        uc.mem_write(NP3_CORE, assemble(
            cloud_np3._np3_core_asm(NP3_CACHE, NP3_HDR_BUF, NP3_MIPU_BUF, OFF_STR, EMPTY_STR, STOCK_SNAP,
                                    plut_get=PLUT_GET, mipu_buf=MIPU_BUF),
            NP3_CORE, cloud_np3.NP3_CORE_BYTES))
        uc.mem_write(pl.VG_UI_PHASE, b'\x00')   # standby: no Picture Control nudge
        # A cached, valid slot 1 (cache flag bit 0 = scanned).
        entry = NP3_CACHE + 4
        uc.mem_write(NP3_CACHE, struct.pack('<I', 1 | (1 << 8)))
        uc.mem_write(entry, struct.pack('<I', 3))
        uc.mem_write(entry + 36, _make_payload(direct_isp=True, rgb65=True)[:808])
        lut = _make_payload(direct_isp=False, rgb65=True)
        uc.mem_write(MIPU_BUF, lut[:8])
        uc.mem_write(LUT_STATE, struct.pack('<I', 4))
        uc.mem_write(LUT_STATE + pl.ST_CODE, struct.pack('<I', 7))
        uc.mem_write(STOCK_SNAP + pl.SNAP_SEQ, struct.pack('<I', 10))

        self.assertEqual(self._call(uc, NP3_CORE + 4, NP3_STATE, 1, 1), 1)
        self.assertEqual(_u32(uc, LUT_STATE + pl.ST_SLOT), 0)
        self.assertEqual(_u32(uc, LUT_STATE + pl.ST_CODE), 0)
        self.assertEqual(_u32(uc, MIPU_BUF), 0)
        self.assertEqual(_u32(uc, STOCK_SNAP + pl.SNAP_SEQ), 12)       # even: one complete pair
        self.assertNotEqual(_u32(uc, NP3_MIPU_BUF), 0)

        # Cloud Color OFF never touches the LUT.
        uc.mem_write(LUT_STATE, struct.pack('<I', 5))
        self.assertEqual(self._call(uc, NP3_CORE + 4, NP3_STATE, 0, 1), 1)
        self.assertEqual(_u32(uc, LUT_STATE), 5)

    def test_boot_keeps_the_lut_when_both_were_saved(self):
        uc, calls = self._vm()
        boot = CODE + 0x8000
        uc.mem_write(boot, assemble(cloud_np3._np3_boot_asm(ENSURE, NP3_GET, CORE_STUB, plut_get=PLUT_GET),
                                    boot, cloud_np3.NP3_BOOT_BYTES))
        uc.mem_write(LUT_STATE, struct.pack('<I', 2))
        uc.mem_write(NP3_STATE, struct.pack('<I', 3))
        self._call(uc, boot)
        self.assertEqual(_u32(uc, NP3_STATE), 0)
        self.assertEqual(calls.count(CORE_STUB), 1)              # the scan
        self.assertEqual(calls.count(CORE_STUB + 4), 0)          # no np3_apply_preview

        # Only Cloud Color saved: it is applied with its slot.
        calls.clear()
        uc.mem_write(LUT_STATE, struct.pack('<I', 0))
        uc.mem_write(NP3_STATE, struct.pack('<I', 3))
        self._call(uc, boot)
        self.assertEqual(_u32(uc, NP3_STATE), 3)
        self.assertEqual(calls.count(CORE_STUB + 4), 1)


if __name__ == '__main__':
    unittest.main()
