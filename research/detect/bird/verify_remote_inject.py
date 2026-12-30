# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Validate the relocated remote and diagnostic dispatch without sending camera commands."""

import struct
import sys
from pathlib import Path
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0

root = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(root / 'src'))
from z30_extensions import card
from z30_extensions.features.card import debug_ptp as dbg


def verify(blob):
    p = card.parse(blob)
    assert len(p.init) == 4 and len(p.edits) == 4 and all(e.address != dbg.LOOKUP for e in p.edits)
    base = 0xC2C70000
    uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    stop = (len(p.tail) + 4095) & ~4095
    uc.mem_map(base, stop + 4096)
    uc.mem_map(dbg.DEBUG_STATE_CELL & ~4095, 4096)
    uc.mem_write(base, card.relocate(p.tail, p.relocs, base - card.LINK_BASE))

    def word(addr):
        return struct.unpack('<I', uc.mem_read(addr, 4))[0]

    def call(addr, x=0):
        uc.reg_write(UC_ARM_REG_LR, base + stop + 1)
        uc.reg_write(UC_ARM_REG_R0, x)
        uc.emu_start(addr | 1, base + stop, count=200)
        return uc.reg_read(UC_ARM_REG_R0)

    for j in (0, 1, 3):
        assert call(base + p.init[j]) == 1
    handler = word(word(dbg.DEBUG_STATE_CELL) + dbg.S_EXT_HANDLER)
    for op in (0x9FF0, 0x9FFC, 0x9FFD, 0x9FFE, 0x9FFF, 0x9FF7, 0x9FFA):
        assert word(call(handler, op)) == op
    assert call(handler, 0x1001) == 0
    print('Remote, UI, reboot and injection dispatch OK')


if __name__ == '__main__':
    verify((root / 'build/bird-target-remote/Z30/WL.PATCH').read_bytes())
