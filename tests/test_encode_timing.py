# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The encode-gateway timing thunk records each effect's time per site and splits shots."""
import struct
import unittest

from z30_extensions.assembly import assemble, constant as c
from z30_extensions.features.photo import date_stamp, encode_timing as et, photo_lut as pl

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP
except ImportError:  # pragma: no cover
    Uc = None

CODE = 0x10000000
GET = 0x10008000
HOOKS = 0x10009000
STATE = 0x20000000
STATE_OFFSET = 0x100
STACK = 0x21000000
DONE = 0x30000000
SEEN = 0x20008000          # each hook stores the r0/r1/r2 it got here
COST = {0: 40, 2: 700, 3: 90}   # effect -> ms its fake hook advances the clock


def _hook(effect):
    return (f'push {{r4,lr}};{c("r3", SEEN)}stmia r3,{{r0-r2}};'
            f'{c("r3", pl.MS_CLOCK)}ldr r4,[r3];adds r4,#{COST[effect]};str r4,[r3];pop {{r4,pc}};')


@unittest.skipUnless(Uc, 'needs unicorn')
class EncodeTimingTest(unittest.TestCase):
    def setUp(self):
        u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for base in (CODE, STATE, STACK - 0x10000, DONE, pl.MS_CLOCK & ~0xFFF):
            u.mem_map(base, 0x10000)
        u.mem_write(GET, assemble(f'{c("r0", STATE)}bx lr;', GET, 64))
        self.thunks = {}
        for k, effect in enumerate(COST):
            hook = HOOKS + k * 0x100
            u.mem_write(hook, assemble(_hook(effect), hook, 0x100))
            thunk = CODE + k * et.THUNK_BYTES
            u.mem_write(thunk, assemble(et.thunk_asm(hook, effect, GET, STATE_OFFSET), thunk, et.THUNK_BYTES))
            self.thunks[effect] = thunk
        self.u = u
        self.clock = 1000

    def call(self, effect, site, gap=0):
        self.clock += gap
        u = self.u
        u.mem_write(pl.MS_CLOCK, struct.pack('<I', self.clock))
        u.reg_write(UC_ARM_REG_R0, 0x1234)
        u.reg_write(UC_ARM_REG_R1, 0x5678)
        u.reg_write(UC_ARM_REG_R2, site + 5)
        u.reg_write(UC_ARM_REG_SP, STACK)
        u.reg_write(UC_ARM_REG_LR, DONE | 1)
        u.emu_start(self.thunks[effect] | 1, DONE)
        self.assertEqual(struct.unpack('<3I', u.mem_read(SEEN, 12)), (0x1234, 0x5678, site + 5))
        self.clock = struct.unpack('<I', u.mem_read(pl.MS_CLOCK, 4))[0]

    def shots(self):
        return et.parse(bytes(self.u.mem_read(STATE + STATE_OFFSET + et.TL_OFFSET, et.TL_BYTES)))

    def shoot(self):
        main, prev = date_stamp.CALL_SITES[0], date_stamp.CALL_SITES[2]
        start = self.clock + 300
        self.call(0, main, gap=300)
        self.call(2, main)
        self.call(3, main)
        self.call(0, prev, gap=250)      # the stock encoder of the main image in between
        self.call(2, prev)
        self.call(3, prev)
        return start

    def test_shots(self):
        starts = [self.shoot() for _ in range(5)]          # wraps the 4-shot ring
        shots = self.shots()
        self.assertEqual([s for s, _ in shots], starts[1:])
        want = [(0, 0, 0, 40), (0, 2, 40, 700), (0, 3, 740, 90),
                (2, 0, 1080, 40), (2, 2, 1120, 700), (2, 3, 1820, 90)]
        for _, entries in shots:
            self.assertEqual(entries, want)

    def test_gap_and_unknown_site(self):
        self.call(2, date_stamp.CALL_SITES[0])
        self.call(2, 0x10000001, gap=et.GAP_MS + 1)       # long pause: a new shot, other caller = 7
        shots = self.shots()
        self.assertEqual(len(shots), 2)
        self.assertEqual(shots[-1][1], [(7, 2, 0, 700)])

    def test_no_state(self):
        self.u.mem_write(GET, assemble('movs r0,#0;bx lr;', GET, 64))
        self.call(3, date_stamp.CALL_SITES[0])           # the hook still runs (SEEN checked)
        self.assertEqual(self.clock, 1090)


class ExclusiveTest(unittest.TestCase):
    def test_nested_calls(self):
        # main: skin 40; soft focus contains LUT, which contains grain, which contains the fused
        # strips; preview A soft focus alone.
        entries = [(0, 0, 0, 40), (0, 1, 40, 2000), (0, 2, 300, 1700), (0, 3, 400, 1500), (0, 4, 420, 1400),
                   (2, 1, 2100, 100)]
        self.assertEqual(et.exclusive(entries), [40, 300, 200, 100, 1400, 100])

    def test_equal_spans(self):
        # Grain's call holds only the fused strips: both span 1708..5610; LUT keeps its load.
        entries = [(0, 0, 0, 0), (0, 1, 0, 5610), (0, 2, 168, 5442), (0, 3, 1708, 3902), (0, 4, 1708, 3902)]
        self.assertEqual(et.exclusive(entries), [0, 168, 1540, 0, 3902])

    def test_sequential_calls(self):
        entries = [(0, 1, 0, 500), (0, 2, 500, 300), (1, 1, 900, 50)]
        self.assertEqual(et.exclusive(entries), [500, 300, 50])


if __name__ == '__main__':
    unittest.main()
