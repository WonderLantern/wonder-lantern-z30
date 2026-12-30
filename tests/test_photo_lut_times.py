# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The Photo LUT hook records the segment times of the main image and keeps the last 8 photos."""
import struct
import sys
from pathlib import Path
import unittest

from z30_extensions.assembly import assemble, constant as c
from z30_extensions.features.photo import photo_lut as pl

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from read_lut_times import summarize


class HistorySummaryTest(unittest.TestCase):
    def test_overlapping_windows_and_cold_split(self):
        hot = [[i, 5568 | 3712 << 16, 0x10100 | (i << 24), 300+i, 1, 0, 299+i, 0]
               for i in range(1, 21)]
        cold = [22, hot[0][1], 0x10100, 700, 380, 0, 320, 0]
        rows = list(summarize([hot[:8], hot[5:13], hot[12:], [cold]]))
        self.assertIn('21 unique shots, 1 missing', rows[0])
        self.assertIn('hot', rows[1])
        self.assertIn('P50 310.5, P95 319, max 320', rows[2])
        self.assertIn('cold', rows[5])
        self.assertIn('>=500 ms: 1', rows[6])
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            list(summarize([hot, [[1, *cold[1:]]]]))

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP
except ImportError:  # pragma: no cover
    Uc = None

CODE = 0x10000000
GET = 0x10008000
STATE = 0x20000000
STATE_OFFSET = 0x100
ARGS, DESC, CTX, INFO = 0x20010000, 0x20010100, 0x20010200, 0x20011000
YB, CB = 0x20100000, 0x20200000
STACK = 0x21000000
DONE = 0x30000000
CLOCK_PAGE = pl.MS_CLOCK & ~0xFFF
# Fake clock steps: table check/load, each pre-kernel clean+invalidate, the kernel, each clean.
LOAD, PRE, KERNEL, POST = 3, 5, 100, 7


def _bump(step):
    return f'{c("r0", pl.MS_CLOCK)}ldr r1,[r0];adds r1,#{step};str r1,[r0];'


def _image():
    stubs = (
        'plut_check_pages:movs r0,#2;bx lr;'          # cacheable planes: both cache passes run
        f'plut_ensure_loaded:push {{lr}};{_bump(LOAD)}movs r0,#1;pop {{pc}};'
        'plut_release_pool:bx lr;'
        f'plut_cache_range:push {{lr}};{c("r3", pl.CACHE_CLEAN | 1)}cmp r2,r3;beq cr_clean;'
        f'{_bump(PRE)}pop {{pc}};cr_clean:{_bump(POST)}pop {{pc}};'
        f'plut_split:push {{lr}};{_bump(KERNEL)}movs r0,#3;pop {{pc}};')   # 3 strips done by the worker
    return assemble(pl._hook_asm(GET, STATE_OFFSET) + stubs, CODE, 0x1000)


@unittest.skipUnless(Uc, 'needs unicorn')
class LutTimesTest(unittest.TestCase):
    def setUp(self):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base, size in ((CODE, 0x10000), (STATE, 0x20000), (YB, 0x200000), (STACK - 0x10000, 0x10000),
                           (DONE, 0x1000), (CLOCK_PAGE, 0x1000)):
            u.mem_map(base, size)
        u.mem_write(CODE, _image())
        u.mem_write(GET, assemble(f'{c("r0", STATE)}bx lr;', GET, 16))
        st = STATE + STATE_OFFSET
        for off, val in ((pl.ST_SLOT, 2), (pl.ST_TABLE, 0x40000000), (pl.ST_STRENGTH, 1)):
            u.mem_write(st + off, struct.pack('<I', val))
        # NV16 64x8 main JPEG at SITE_MAIN.
        u.mem_write(ARGS, struct.pack('<I', DESC))
        desc = bytearray(32)
        desc[0] = 1
        struct.pack_into('<HH', desc, 2, 64, 64)
        struct.pack_into('<HH', desc, 10, 64, 8)
        struct.pack_into('<II', desc, 20, YB, CB)
        u.mem_write(DESC, bytes(desc))
        u.mem_write(CTX + pl.INFO_FIELD, struct.pack('<I', INFO))
        u.mem_write(INFO + pl.KIND_OFFSET, bytes([pl.KIND_JPEG]))

    def shoot(self):
        u = self.u
        u.reg_write(UC_ARM_REG_R0, ARGS)
        u.reg_write(UC_ARM_REG_R1, CTX)
        u.reg_write(UC_ARM_REG_R2, pl.SITE_MAIN)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        u.emu_start(CODE | 1, DONE, count=100000)
        self.assertEqual(u.reg_read(UC_ARM_REG_SP), STACK)

    def word(self, off):
        return struct.unpack('<I', self.u.mem_read(STATE + STATE_OFFSET + off, 4))[0]

    def test_segments_and_history(self):
        for _ in range(10):
            self.shoot()
        self.assertEqual(self.word(pl.ST_CODE), pl.R_OK)
        self.assertEqual(self.word(pl.ST_COUNT), 10)
        self.assertEqual([self.word(o) for o in (pl.ST_T_LOAD, pl.ST_T_PRE, pl.ST_T_KERNEL, pl.ST_T_POST)],
                         [LOAD, 2 * PRE, KERNEL, 2 * POST])
        total = LOAD + 2 * PRE + KERNEL + 2 * POST
        self.assertEqual(self.word(pl.ST_MS), total)
        self.assertEqual(self.word(pl.ST_BUSY), 0)
        self.assertEqual(self.word(pl.ST_PEER), 3)
        self.assertEqual(self.word(pl.ST_HIST_POS), 10 % pl.HIST_ENTRIES)
        counts = []
        for k in range(pl.HIST_ENTRIES):
            entry = [self.word(pl.ST_HIST + k * pl.HIST_ENTRY_BYTES + 4 * i) for i in range(8)]
            counts.append(entry[0])
            # Bit 8: PLD (photo_lut.KERNEL_PLD; 'ab' = on when the count before the photo is odd).
            pld = {'off': 0, 'on': 1, 'ab': (entry[0] - 1) & 1}[pl.KERNEL_PLD]
            self.assertEqual(entry[1:], [64 | 8 << 16, 1 | pld << 8 | 2 << 16 | 3 << 24, total, LOAD, 2 * PRE, KERNEL, 2 * POST])
        # Entries 0 and 1 were overwritten by photos 9 and 10.
        self.assertEqual(counts, [9, 10, 3, 4, 5, 6, 7, 8])

    def _shoot_planes(self, fmt, yb, cb):
        """Shoot one 64x8 frame (stride 64) with the given format and plane bases; return ST_CODE."""
        desc = bytearray(self.u.mem_read(DESC, 32))
        desc[0] = fmt
        struct.pack_into('<II', desc, 20, yb, cb)
        self.u.mem_write(DESC, bytes(desc))
        self.u.mem_write(STATE + STATE_OFFSET + pl.ST_CODE, struct.pack('<I', 0xFFFFFFFF))
        self.shoot()
        self.assertEqual(self.word(pl.ST_BUSY), 0)
        return self.word(pl.ST_CODE)

    def test_plane_overlap_is_rejected(self):
        # Y span = 7*64+64 = 512 B; UV span = 512 B (NV16, fmt 1) or 256 B (NV12, fmt 2).
        for fmt, uv_span in ((1, 512), (2, 256)):
            cases = {
                'same base': (YB, YB),
                'UV inside Y': (YB, YB + 256),
                'UV ends inside Y': (YB + 256, YB + 256 - uv_span + 4),
                'Y inside UV tail': (YB + uv_span - 4, YB),
            }
            for name, (yb, cb) in cases.items():
                with self.subTest(fmt=fmt, case=name):
                    self.assertEqual(self._shoot_planes(fmt, yb, cb), pl.R_DESCRIPTOR)

    def test_adjacent_planes_are_accepted(self):
        for fmt, uv_span in ((1, 512), (2, 256)):
            for name, (yb, cb) in {'UV right after Y': (YB, YB + 512),
                                   'UV right before Y': (YB + uv_span, YB)}.items():
                with self.subTest(fmt=fmt, case=name):
                    self.assertEqual(self._shoot_planes(fmt, yb, cb), pl.R_OK)


if __name__ == '__main__':
    unittest.main()
