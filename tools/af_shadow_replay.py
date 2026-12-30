# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the built subject shield payload on AF shadow log records (tools/af_shadow_log.py)."""
import struct

from unicorn import UC_ARCH_ARM, UC_MODE_THUMB, Uc
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP

LOAD, STACK, RET = 0x30000000, 0x28008000, 0x2800F000
MEAS, G, TABLE, PARAMS, USED = 0xC21A23C0, 0xC1885208, 0xC2600000, 0xC2700000, 0xC2701000
RECIPE, STATE, BLOCK, A, B = 0xC2702000, 0xC2705000, 0xC2706000, 0xC21B7354, 0xC21B7674
A_CELLS, B_CELLS = 24, 74


class Shield:
    def __init__(self):
        from z30_extensions.features.photo.subject_shield_payload import CODE
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for at, size in ((LOAD, 0x10000), (0x28000000, 0x10000), (0xC1800000, 0x100000), (0xC2100000, 0x100000),
                         (0xC2300000, 0x100000), (0xC2600000, 0x200000)):
            u.mem_map(at, size)
        u.mem_write(LOAD, bytes(CODE))
        for at, value in ((G + 0x10, TABLE), (G + 0x14, RECIPE), (G + 0x24, PARAMS), (G - 0x20, USED), (BLOCK + 8, TABLE),
                          (STATE, 1), (MEAS + 0xA4, A)):
            self.put(at, '<I', value)

    def put(self, at, fmt, *values):
        self.u.mem_write(at, struct.pack(fmt, *values))

    def gap(self):
        self.put(STATE + 12, '<I', 0)

    def step(self, r):
        """(stock's defocus, the shield's) when it would change the point, else None."""
        n = r[17] >> 16 & 255
        cells = [(r[A_CELLS + 2 * i], r[A_CELLS + 2 * i + 1]) for i in range(n)]
        chosen = [i for i, (c, _) in enumerate(cells) if c >> 24 == r[14] & 0xFFFF]
        if not chosen or r[14] >> 16 != 1:
            self.gap()
            return None
        self.put(TABLE + 4, '<H', n)
        for table, first, count in ((A, A_CELLS, n), (B, B_CELLS, r[17] >> 24)):
            for i in range(count):
                c, d = r[first + 2 * i], r[first + 2 * i + 1]
                xy = (c & 255) | (c >> 8 & 255) << 16
                self.put(table + 16 * i, '<4I', xy, d, c >> 16 & 127, 0)
                if table == A:
                    self.put(TABLE + 0x1F8 + i * 0x260, '<I', xy ^ (0xFFFF if c >> 16 & 128 else 0))
        self.put(TABLE + 0x76CC, '<H', r[17] >> 24)
        for grid, at in ((r[10] & 255, 18), (r[10] >> 8 & 255, 21)):
            if grid < 4:
                self.put(0xC21B7994 + 4 * grid, '<I', r[at])
                self.put(0xC21B79A4 + 8 * grid, '<I', r[at + 1])
                self.put(0xC21B79E4 + 4 * grid, '<I', r[at + 2])
        for at, value in ((RECIPE + 0x10, r[5]), (RECIPE + 0x80, r[6]), (RECIPE + 0x88, r[7]), (RECIPE + 0x94, r[8]),
                          (RECIPE + 0x98, r[9]), (RECIPE + 0x1A8, r[10] & 255), (RECIPE + 0x1AC, r[10] >> 8 & 255),
                          (PARAMS + 0x28, r[11]), (MEAS + 0x50, r[12]), (MEAS + 0x54, r[13]), (MEAS + 0x64, 1),
                          (MEAS + 0xA8, r[15]), (MEAS + 0xAC, r[16]), (0xC18EB098, r[1]), (0xC237F680, 1), (0xC18292AC, 0)):
            self.put(at, '<I', value)
        self.put(MEAS + 0x60, '<H', chosen[0])
        self.put(USED + 9, 'B', r[4] >> 16 & 255)
        self.put(USED + 0x3C, 'B', r[4] >> 24)
        self.put(0xC237F588, '<H', r[4] & 0xFFFF)
        self.put(0xC237C7F9, 'B', r[2] >> 16 & 255)
        for reg, value in ((UC_ARM_REG_R0, BLOCK), (UC_ARM_REG_R1, MEAS), (UC_ARM_REG_R2, STATE), (UC_ARM_REG_SP, STACK),
                           (UC_ARM_REG_LR, RET | 1)):
            self.u.reg_write(reg, value)
        self.u.emu_start(LOAD | 1, RET, count=200000)
        index, = struct.unpack('<H', self.u.mem_read(MEAS + 0x60, 2))
        if index == chosen[0]:
            return None
        new, = struct.unpack('<i', self.u.mem_read(MEAS + 0x54, 4))
        return struct.unpack('<i', struct.pack('<I', r[13]))[0], new
