# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the shared MF rangefinder (docs/mf-rangefinder-api.md), alone and in the stock code."""

import importlib.util
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]
from replay_mf_rangefinder import SAMPLE, Judge
from z30_extensions.features.photo import mf_rangefinder as mf
from z30_extensions.features.photo.mf_rangefinder import BUSY, CONFIRMED, CTX, INVALID, M, OUT, PENDING, WEAK

FIRMWARE = ROOT / 'Z_30_0120.bin'
UNICORN = importlib.util.find_spec('unicorn')
FIELDS = (
    'usable gen now ms frame defocus grade cell main_xy point_ok point_xy point_defocus point_kind '
    's_gen s_frame rc native applied residual s_grade tolerance condition decision_rc compared verdict'
).split()
CELL = 9 | 5 << 16
NO_DEFOCUS = 0x7FFFFFFF


def cycle(seq, defocus=0, grade=0, cell=CELL, **changes):
    d, near = defocus & 0xFFFFFFFF, abs(defocus) <= 9400 and grade < 2
    v = dict(usable=1, gen=2 * seq, now=33 * seq + 2, ms=33 * seq, frame=seq + 17, defocus=d, grade=grade)
    v.update(cell=cell, main_xy=cell, point_ok=1, point_xy=cell, point_defocus=d, point_kind=grade)
    v.update(s_gen=2 * seq, s_frame=seq + 17, rc=0, native=2 - near, applied=1 + near, residual=d, s_grade=grade)
    v.update(tolerance=0, condition=int(grade < 2), decision_rc=0, compared=d, verdict=2 - near)
    unknown = set(changes) - set(v)
    assert not unknown, unknown
    v.update(changes)
    return [v[k] & 0xFFFFFFFF for k in FIELDS]


@unittest.skipUnless(UNICORN, 'needs unicorn')
class JudgeTests(unittest.TestCase):
    def statuses(self, *cycles):
        judge = Judge()
        return [judge.feed(c)[5] for c in cycles]

    def test_two_cycles_confirm(self):
        got = self.statuses(cycle(1, 30000), cycle(2, 9400), cycle(3, -9400), cycle(4), cycle(5, -9401))
        self.assertEqual(got, [OUT, PENDING, CONFIRMED, CONFIRMED, OUT])

    def test_the_sample(self):
        self.assertEqual(Judge().feed(cycle(7, -20000, 1)), (7, 231, CELL, -20000, 1, OUT))
        self.assertEqual(Judge().feed(cycle(7, -20000, usable=0)), (7, 231, CELL, 0, 3, INVALID))

    def test_the_same_cycle_never_counts_twice(self):
        self.assertEqual(self.statuses(*[cycle(3)] * 5), [PENDING] * 5)
        self.assertEqual(self.statuses(cycle(3), cycle(4), cycle(4), cycle(5)), [PENDING] + [CONFIRMED] * 3)

    def test_weak_readings_never_confirm(self):
        """The four in a row of the MF07 blank paper scene: grade 2, condition 0, small distances."""
        self.assertEqual(self.statuses(*[cycle(i, 400, 2) for i in range(1, 9)]), [WEAK] * 8)
        self.assertEqual(self.statuses(*[cycle(i, point_kind=2) for i in range(1, 5)]), [WEAK] * 4)
        self.assertEqual(self.statuses(*[cycle(i, condition=0) for i in range(1, 5)]), [WEAK] * 4)

    def test_interruptions_start_again(self):
        other = 2 << 16
        lost = cycle(3, NO_DEFOCUS, 3)
        for middle in (lost, cycle(3, 0, 2), cycle(3, 20000), cycle(3, usable=0), cycle(3, applied=0)):
            got = self.statuses(cycle(1), cycle(2), middle, cycle(4), cycle(5))
            self.assertEqual((got[1], got[3], got[4]), (CONFIRMED, PENDING, CONFIRMED))
            self.assertNotIn(got[2], (PENDING, CONFIRMED))
        self.assertEqual(self.statuses(cycle(1), cycle(3), cycle(4)), [PENDING, PENDING, CONFIRMED])
        moved = self.statuses(cycle(1), cycle(2), cycle(3, cell=other), cycle(4, cell=other))
        self.assertEqual(moved, [PENDING, CONFIRMED, PENDING, CONFIRMED])
        late = dict(ms=200, now=202)
        self.assertEqual(self.statuses(cycle(1), cycle(2, **late)), [PENDING, PENDING])

    def test_every_mismatch_is_invalid(self):
        bad = dict(gen=5, s_gen=2, frame=1, s_frame=1, rc=1, applied=0, decision_rc=1, point_ok=0, main_xy=1)
        bad.update(point_xy=1, point_defocus=1, residual=1, compared=1, s_grade=1, point_kind=3, now=33 * 2 + 86)
        for key, value in bad.items():
            self.assertEqual(self.statuses(cycle(1), cycle(2, **{key: value}))[1], INVALID, key)
        for cell in (25, 11 << 16):
            self.assertEqual(self.statuses(cycle(1, cell=cell)), [INVALID])

    def test_near_focus_needs_the_stock_verdict(self):
        for key, value in dict(applied=1, verdict=2, native=2).items():
            self.assertEqual(self.statuses(cycle(1), cycle(2, **{key: value}))[1], WEAK, key)


@unittest.skipUnless(UNICORN and FIRMWARE.exists(), 'needs unicorn and Z_30_0120.bin')
class CameraTests(unittest.TestCase):
    """add(plan) in the stock measurement end, stage 12 and decision. Lens services are stubs."""

    TAIL, STACK, END, ARGS = 0xC5000000, 0x2800C000, 0x2800F000, 0x28001000
    CONFIG, HISTORY, SPEED, MOTION, DRIVE, TRACE, REPORT, PARAMS, RESULT = range(0xC2740000, 0xC2749000, 0x1000)
    TABLE, RECIPE, LENS = 0xC2600000, 0xC2700000, 0xC2710000

    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg

        cls.stock = bytes(extract_eg(FIRMWARE.read_bytes()))

    def plan(self, **kw):
        from z30_extensions.plan import Plan

        return Plan(self.stock, tail_base=self.TAIL, card=True, **kw)

    def setUp(self):
        from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_MODE_THUMB
        from unicorn import arm_const as arm

        self.arm = arm
        plan = self.plan()
        self.read_at = mf.add(plan)
        self.burst, self.verify, self.reset = mf.add_precapture(plan, max_gap_ms=150)
        self.standard, _, _ = mf.add_precapture(plan)
        self.state = plan.features['mf_rangefinder']['state']
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for at, size in ((self.TAIL, 0x10000), (0x10000000, 0x800000), (0x28000000, 0x20000), (0xC1800000, 0x1000000)):
            u.mem_map(at, size)
        u.mem_write(0x10020000, self.stock[:0x300000])
        u.mem_write(self.TAIL, bytes(plan.tail))
        for e in plan.edits:
            self.assertEqual(self.stock[e.offset : e.offset + len(e.expected)], e.expected)
            u.mem_write(0x10020000 + e.offset, e.replacement)
        # The measurement: one reliable point in table A.
        self.put(0xC1885218, self.TABLE, self.RECIPE, self.LENS)
        self.put(self.LENS + 4, 0, 0, 65536)
        self.put(self.LENS + 0x28, 1)
        self.put(self.LENS + 0x48, 10000)
        self.put(0xC181F6FC, 1)
        self.put(M + 0x7E, CELL)
        self.put(M + 0x50, CELL)
        self.put(M + 0x60, 0, 1)
        # Stage 12 and the arguments its decision gets.
        self.put(CTX + 0x124C, self.CONFIG)
        self.put(self.CONFIG + 0x218, 16, 16)
        self.put(self.MOTION + 0x30, NO_DEFOCUS)
        self.skip, self.seq, self.writes = False, 0, []
        services = (0x101DEC00, 0x101DF260, 0x101DF276, 0x101DEBE8, 0x101DEB2A, 0x101DEA96)
        for at in (mf.STAGE + 10, 0x101B1110, *services):
            u.hook_add(UC_HOOK_CODE, self.service, begin=at, end=at)
        u.hook_add(UC_HOOK_MEM_WRITE, lambda m, access, at, size, value, data: self.writes.append(at))

    def put(self, at, *values):
        self.u.mem_write(at, struct.pack(f'<{len(values)}I', *(v & 0xFFFFFFFF for v in values)))

    def get(self, at):
        return struct.unpack('<I', self.u.mem_read(at, 4))[0]

    def call(self, at, *args):
        arm = self.arm
        for i, value in enumerate(args):
            self.u.reg_write(arm.UC_ARM_REG_R0 + i, value)
        saved = [arm.UC_ARM_REG_R4 + i for i in range(8)]
        for i, register in enumerate(saved):
            self.u.reg_write(register, 0x44440000 + i)
        self.u.reg_write(arm.UC_ARM_REG_LR, self.END | 1)
        self.u.reg_write(arm.UC_ARM_REG_SP, self.STACK)
        self.u.emu_start(at | 1, self.END, count=250000)
        self.assertEqual(self.u.reg_read(arm.UC_ARM_REG_PC), self.END)
        self.assertEqual(self.u.reg_read(arm.UC_ARM_REG_SP), self.STACK)
        self.assertEqual([self.u.reg_read(r) for r in saved], [0x44440000 + i for i in range(8)])
        return self.u.reg_read(arm.UC_ARM_REG_R0)

    def service(self, u, pc, size, data):
        arm = self.arm
        if pc == mf.STAGE + 10:  # after the displaced prologue: go to the real decision, or fail
            if self.skip:
                u.reg_write(arm.UC_ARM_REG_R0, 7)
                u.reg_write(arm.UC_ARM_REG_PC, 0x101B1111)
                return
            u.reg_write(arm.UC_ARM_REG_R0, self.PARAMS)
            u.reg_write(arm.UC_ARM_REG_R1, self.RESULT)
            u.reg_write(arm.UC_ARM_REG_LR, 0x101B1111)
            u.reg_write(arm.UC_ARM_REG_PC, mf.DECIDE | 1)
        elif pc == 0x101B1110:  # the stock epilogue of stage 12
            if not self.skip:
                self.put(M + 0x1B4, self.get(self.RESULT + 8))
        else:
            if pc == 0x101DEA96:
                self.put(u.reg_read(arm.UC_ARM_REG_R1), 0)
            u.reg_write(arm.UC_ARM_REG_R0, 0)
            u.reg_write(arm.UC_ARM_REG_PC, u.reg_read(arm.UC_ARM_REG_LR))

    def measure(self, defocus, grade=0):
        """The stock measurement end runs, then the results stage 12 will see are filled in."""
        self.seq += 1
        self.put(mf.CLOCK, 1000 + 33 * self.seq)
        self.put(CTX + 0x2B8, self.seq + 17)
        self.put(self.TABLE + 4, 1)
        self.put(self.TABLE + 0x10, defocus, grade)
        self.put(self.TABLE + 0x10 + 0x1E8, CELL)
        self.put(0xC21B7354, CELL, defocus, grade)
        self.put(M, grade, defocus)
        self.put(M + 0x54, defocus)
        self.assertEqual(self.call(mf.FINISH, 0, M), 0)
        stored = struct.unpack('<5I', self.u.mem_read(self.state, 20))
        self.assertEqual(stored, (2 * self.seq, 1000 + 33 * self.seq, self.get(M + 0x54), self.get(M), self.seq + 17))
        self.put(M, grade, defocus)
        self.put(M + 0x54, defocus)
        self.put(self.state + mf.AF_DEFOCUS, defocus, grade)  # the synthetic lens data adds an offset

    def stage(self, defocus, grade=0):
        self.put(self.HISTORY, defocus)
        self.put(self.HISTORY + 0x28, grade)
        self.put(0xC1885910, defocus)
        tail = (0, self.HISTORY, self.SPEED, self.MOTION, self.DRIVE, self.TRACE, self.REPORT)
        self.put(self.PARAMS, CTX, M, 0, int(grade < 2), 0, *tail)
        before = bytes(self.u.mem_read(self.PARAMS, 48))
        rc = self.call(mf.STAGE, CTX, CTX + 0x129C, M + 0x184)
        self.assertEqual(rc, 7 if self.skip else 0)
        self.assertEqual(bytes(self.u.mem_read(self.PARAMS, 48)), before)

    def cycle(self, defocus, grade=0):
        self.measure(defocus, grade)
        self.stage(defocus, grade)
        return self.read()[5]

    def read(self):
        self.writes.clear()
        status = self.call(self.read_at, self.ARGS)
        allowed = (*range(self.ARGS, self.ARGS + 24), *range(self.STACK - 256, self.STACK))
        self.assertEqual(set(self.writes) - set(allowed), set())
        sample = SAMPLE.unpack(self.u.mem_read(self.ARGS, SAMPLE.size))
        self.assertEqual(sample[5], status)
        return sample

    def timed(self, ms, grade=0, defocus=0):
        self.measure(defocus, grade)
        self.put(mf.CLOCK, ms)
        self.put(self.state + mf.AF_MS, ms)
        self.stage(defocus, grade)

    def test_optional_non_cpu_point_colour(self):
        from z30_extensions.features.photo import mf_assist_ui as aid

        plan = self.plan()
        getter, switch = self.TAIL + 0xE000, self.TAIL + 0xE100
        plan.mf_assist_get = getter
        aid.install(plan)
        self.read_at = plan.features['mf_rangefinder']['read']
        self.state = plan.features['mf_rangefinder']['state']
        self.u.mem_write(self.TAIL, bytes(plan.tail))
        self.u.mem_write(getter, aid.assemble(f'{aid.c("r0", switch)}bx lr;', getter, 16))
        for e in plan.edits:
            self.u.mem_write(0x10020000 + e.offset, e.replacement)
        self.u.mem_write(0xC181A27C + 9, bytes([26]))

        def render(style=1, visible=1):
            u, arm = self.u, self.arm
            u.mem_write(self.ARGS + 10, bytes([style, visible]))
            u.reg_write(arm.UC_ARM_REG_R0, self.ARGS)
            u.reg_write(arm.UC_ARM_REG_SP, self.STACK - 40)
            u.emu_start(aid.SITE | 1, 0x1039D516, count=10000)
            self.assertEqual(u.reg_read(arm.UC_ARM_REG_PC), 0x1039D516)
            self.assertEqual(u.reg_read(arm.UC_ARM_REG_SP), self.STACK)
            self.assertEqual(u.reg_read(arm.UC_ARM_REG_R0), style)
            return u.mem_read(self.ARGS + 10, 1)[0]

        self.cycle(100)
        self.assertEqual(self.get(self.state + mf.APPLIED), 1)
        self.assertEqual(render(), 1)
        self.put(switch, 1)
        self.assertEqual(self.cycle(100), PENDING)
        self.assertEqual(render(), 1)
        self.assertEqual(self.cycle(100), CONFIRMED)
        self.assertEqual((render(), render(4), render(3), render(1, 0)), (2, 2, 3, 1))
        self.put(switch, 0)
        self.assertEqual(render(), 1)
        self.put(switch, 1)
        self.put(0xC2502438, 14950)
        self.assertEqual(render(), 1)
        self.put(0xC2502438, 0)
        self.put(mf.CLOCK, self.get(mf.CLOCK) + 86)
        self.assertEqual(render(), 1)
        self.cycle(100, grade=2)
        self.assertEqual(render(), 1)

    def test_pre_capture_intervals(self):
        for gap in (85, 86, 110, 111, 150, 151):
            self.call(self.reset)
            t = 5000 + self.seq * 1000
            self.timed(t)
            self.assertEqual(self.call(self.burst, self.ARGS), PENDING)
            self.assertEqual(self.call(self.burst, self.ARGS), PENDING)
            self.timed(t + gap)
            self.assertEqual(self.read()[5], CONFIRMED if gap <= 85 else PENDING)
            result = self.call(self.burst, self.ARGS)
            self.assertEqual(result, CONFIRMED if gap <= 150 else INVALID)
            if gap <= 150:
                self.put(mf.CLOCK, t + gap + 85)
                self.assertEqual(self.call(self.verify, self.ARGS), CONFIRMED)
                self.put(mf.CLOCK, t + gap + 86)
                self.assertEqual(self.call(self.verify, self.ARGS), INVALID)

    def test_expired_copy_cannot_vote(self):
        self.timed(1000)
        for reader in (self.burst, self.standard):
            self.assertEqual(self.call(reader, self.ARGS), PENDING)
        self.put(mf.CLOCK, 1086)
        self.assertEqual(self.call(self.standard, self.ARGS), INVALID)
        for age in (86, 100, 150):
            self.put(mf.CLOCK, 1000 + age)
            self.assertEqual(self.call(self.burst, self.ARGS), mf.WAIT)
            self.assertEqual(SAMPLE.unpack(self.u.mem_read(self.ARGS, 24))[3:], (0, 3, mf.WAIT))
        self.timed(1150)
        self.assertEqual(self.call(self.burst, self.ARGS), CONFIRMED)
        self.put(mf.CLOCK, 1301)
        self.assertEqual(self.call(self.burst, self.ARGS), INVALID)

    def test_burst_loss_move_and_weak(self):
        self.timed(1000, defocus=30000)
        self.assertEqual(self.call(self.burst, self.ARGS), OUT)
        self.put(mf.CLOCK, 1090)
        self.assertEqual(self.call(self.burst, self.ARGS), mf.WAIT)
        self.put(M + 0x7E, CELL + 1)
        self.assertEqual(self.call(self.burst, self.ARGS), INVALID)
        self.put(M + 0x7E, CELL)
        self.timed(1120)
        self.assertEqual(self.call(self.burst, self.ARGS), PENDING)
        self.timed(1240, grade=2)
        self.assertEqual(self.call(self.burst, self.ARGS), WEAK)
        self.timed(1360)
        self.assertEqual(self.call(self.burst, self.ARGS), PENDING)
        self.timed(1480)
        self.timed(1490)
        self.assertEqual(self.call(self.burst, self.ARGS), INVALID)

    def test_nothing_measured(self):
        self.assertEqual(self.read()[3:], (0, 3, INVALID))

    def test_focus_through_the_stock_decision(self):
        got = [self.cycle(d) for d in (30000, 9400, 100, -9400, -9401, 0)]
        self.assertEqual(got, [OUT, PENDING, CONFIRMED, CONFIRMED, OUT, PENDING])
        self.assertEqual(self.read()[:3], (6, 1000 + 33 * 6, CELL))
        self.assertEqual([self.cycle(300, 2) for _ in range(4)], [WEAK] * 4)

    def test_polling_changes_nothing(self):
        self.cycle(0)
        self.assertEqual([self.read()[5] for _ in range(5)], [PENDING] * 5)

    def test_busy_until_the_cycle_is_judged(self):
        self.cycle(0), self.cycle(0)
        self.measure(0)
        self.assertEqual(self.read()[3:], (0, 3, BUSY))
        self.stage(0)
        self.assertEqual(self.read()[5], CONFIRMED)
        self.put(self.state + mf.STAGE_SEQ, self.get(self.state + mf.STAGE_SEQ) + 1)
        self.assertEqual(self.read()[5], BUSY)
        self.put(mf.CLOCK, self.get(mf.CLOCK) + 86)
        self.assertEqual(self.read()[5], INVALID)

    def test_a_missed_or_failed_stage_starts_again(self):
        self.cycle(0), self.cycle(0)
        self.measure(0)
        self.assertEqual([self.cycle(0), self.cycle(0)], [PENDING, CONFIRMED])
        self.skip = True
        self.assertEqual(self.cycle(0), INVALID)
        self.skip = False
        self.assertEqual([self.cycle(0), self.cycle(0)], [PENDING, CONFIRMED])

    def test_reading_stops_with_the_view(self):
        self.cycle(0), self.cycle(0)
        self.assertEqual(self.read()[5], CONFIRMED)
        places = (0xC237C7F9, 1), (0xC2502438, 50), (0xC18292AC, 1), (0xC181F6FC, 3), (0xC2016904, 1), (0xC20168F8, 1)
        for at, value in (*places, (M + 0x7E, CELL + 1), (mf.CLOCK, 1000 + 33 * 2 + 86)):
            old = bytes(self.u.mem_read(at, 4))
            self.u.mem_write(at, struct.pack('<I', value) if at in (M + 0x7E, mf.CLOCK) else bytes([value]))
            self.assertEqual(self.read()[3:], (0, 3, INVALID), hex(at))
            self.u.mem_write(at, old)
        self.assertEqual(self.read()[5], CONFIRMED)

    def test_other_calls_stay_stock(self):
        """Another caller of stage 12, or a mode with its own tolerance, sees no trial tolerance."""
        self.put(0xC237C7F9, 1)
        self.measure(0)
        self.stage(1000)
        self.assertEqual((self.get(self.state + mf.APPLIED), self.get(self.state + mf.VERDICT)), (1, 2))
        before = bytes(self.u.mem_read(self.state, mf.SOURCE_BYTES))
        self.skip = True
        self.assertEqual(self.call(mf.STAGE, CTX + 4, CTX + 0x129C, M + 0x184), 7)
        self.assertEqual(bytes(self.u.mem_read(self.state, mf.SOURCE_BYTES)), before)

    def test_one_installation_on_card_builds_only(self):
        from z30_extensions.plan import Plan

        plan = self.plan()
        self.assertEqual(mf.add(plan), mf.add(plan))
        self.assertEqual(len(plan.edits), 3)
        with self.assertRaises(ValueError):
            mf.add(Plan(self.stock))


if __name__ == '__main__':
    unittest.main()
