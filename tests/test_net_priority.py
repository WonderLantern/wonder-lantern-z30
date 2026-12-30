# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn: the network priority payload (modules/net_priority) and its IMU-task tick
(features/connect/net_priority.py), v97 (review of PR 50).

The payload runs from the committed bytes (no compiler needed). The kernel calls are
stubs: td_ref_dsname (Thumb veneer 0x10035D3D) answers from a fake task list,
tk_chg_pri (ARM stub 0x10035E48) records its arguments. The tick is assembled at a test
address with stub choice / get / payload functions and a stock millisecond clock.
"""
import struct, unittest

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_PC
except ImportError:                                   # pragma: no cover
    Uc = None

from z30_extensions.features.connect import net_priority as np
from z30_extensions.features.connect import net_priority_ui as ui
from z30_extensions.features.connect.net_priority_payload import CODE

LOAD, STACK, RET = 0x30000000, 0x2000F000, 0x30100000
TD_REF_DSNAME, TK_CHG_PRI = 0x10035D3C, 0x10035E48
TASKS = {0x01000001: 'InitTask', 0x0100004C: 'PTPSIC', 0x0100004D: 'PTPPOS', 0x01000050: 'PTPCCYC',
         0x01000060: 'LVENC', 0x01000070: 'PCW_SEND', 0x010001FF: 'LSWIFI'}


@unittest.skipIf(Uc is None, 'needs unicorn')
class NetPriorityPayloadTest(unittest.TestCase):
    def setUp(self):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (0x10035000, 0x1000), (RET, 0x1000)):
            u.mem_map(a, n)
        u.mem_write(LOAD, bytes(CODE))
        self.changes = []

        def ret(v):
            u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        def hook(uc, addr, size, _):
            r0, r1, r2 = (u.reg_read(x) for x in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
            if addr == TD_REF_DSNAME:
                self.assertEqual(r0, 1)                           # TN_TSK
                name = TASKS.get(r1)
                if name is None:
                    ret(0xFFEE0000)                               # E_ID
                else:
                    u.mem_write(r2, name.encode()[:8]); ret(0)
            elif addr == TK_CHG_PRI:
                self.changes.append((r0, r1)); ret(0)
        for a in (TD_REF_DSNAME, TK_CHG_PRI):
            u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)

    def apply(self, level):
        u = self.u
        self.changes = []
        u.reg_write(UC_ARM_REG_R0, level); u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(LOAD | 1, RET, count=5_000_000)
        return u.reg_read(UC_ARM_REG_R0)

    def test_levels_change_only_the_named_network_tasks(self):
        for level in (1, 2, 0):
            with self.subTest(level=level):
                n = self.apply(level)
                want = {tid: np.LEVELS[name][level] for tid, name in TASKS.items() if name in np.LEVELS}
                self.assertEqual(dict(self.changes), want)
                self.assertEqual(n, len(want))
        self.assertEqual(dict(self.changes)[0x0100004C], 32)        # stock
        self.apply(7)                                               # out of range: stock
        self.assertEqual(dict(self.changes)[0x0100004C], 32)

    def test_every_level_stays_below_the_camera_tasks(self):
        for name, levels in np.LEVELS.items():
            self.assertTrue(all(p > 24 for p in levels), name)    # live view, AF, detection, recording <= 24
            self.assertGreater(levels[0], levels[1]); self.assertGreater(levels[1], levels[2])

    def test_payload_table_matches_the_python_levels(self):
        from pathlib import Path
        src = (Path(__file__).resolve().parents[1] / 'modules' / 'net_priority' / 'net_priority.c').read_text()
        for name, (stock, high, aggressive) in np.LEVELS.items():
            self.assertRegex(src, rf'"{name}",\s*{{ {stock}, {high}, {aggressive} }}')


@unittest.skipIf(Uc is None, 'needs unicorn')
class NetPriorityTickTest(unittest.TestCase):
    CHOICE, GET, PAYLOAD, TICK, STATE = 0x30001000, 0x30001100, 0x30001200, 0x30002000, 0x20008000

    def setUp(self):
        from z30_extensions.assembly import assemble
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        for a, n in ((LOAD, 0x10000), (0x20000000, 0x10000), (np.MS_CLOCK & ~0xFFF, 0x1000), (RET, 0x1000)):
            u.mem_map(a, n)
        if np.UI_SERVICE_PHASE & ~0xFFF != np.MS_CLOCK & ~0xFFF:
            u.mem_map(np.UI_SERVICE_PHASE & ~0xFFF, 0x1000)
        u.mem_write(np.UI_SERVICE_PHASE, bytes([1]))        # the tick waits until the UI service is up
        code = assemble(np.tick_source(self.CHOICE, self.GET, self.PAYLOAD), self.TICK, 128)
        u.mem_write(self.TICK, code)
        self.row, self.state, self.applied = 0, self.STATE, []

        def ret(v):
            u.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

        def hook(uc, addr, size, _):
            if addr == self.CHOICE:
                ret(self.row)
            elif addr == self.GET:
                ret(self.state)
            elif addr == self.PAYLOAD:
                self.applied.append(u.reg_read(UC_ARM_REG_R0)); ret(15)
        for a in (self.CHOICE, self.GET, self.PAYLOAD):
            u.hook_add(UC_HOOK_CODE, hook, begin=a, end=a + 1)

    def tick(self, ms):
        u = self.u
        u.mem_write(np.MS_CLOCK, struct.pack('<I', ms))
        u.reg_write(UC_ARM_REG_SP, STACK); u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(self.TICK | 1, RET, count=100_000)
        self.assertEqual(u.reg_read(UC_ARM_REG_SP), STACK)

    def word(self, offset):
        return struct.unpack('<I', self.u.mem_read(self.state + offset, 4))[0]

    def test_once_a_window_whatever_the_imu_period(self):
        self.row = 1
        for ms in range(0, 10000, 10):                              # gyro-evr: a tick every 10 ms
            self.tick(ms)
        self.assertEqual(self.applied, [])                          # not in the first 10 s
        for ms in range(10000, 16144, 10):                         # 3 windows of 2.048 s
            self.tick(ms)
        self.assertEqual(self.applied, [1, 1, 1, 1])                # one call per window (4 touched), not 5 in a row
        self.assertEqual(self.word(ui.APPLIED), 2)

    def test_default_is_never_applied_until_another_level_was(self):
        for ms in range(10000, 20000, 50):
            self.tick(ms)
        self.assertEqual(self.applied, [])                          # stock: nothing changed
        self.assertEqual(self.word(ui.APPLIED), 1)
        self.row = 2
        for ms in range(20000, 22100, 50):
            self.tick(ms)
        self.assertEqual(self.applied[0], 2)
        self.row = 0
        self.applied = []
        for ms in range(22100, 30000, 50):
            self.tick(ms)
        self.assertEqual(self.applied, [0])                         # back to stock once
        self.assertEqual(self.word(ui.APPLIED), 1)

    def test_nothing_before_the_ui_service_is_up(self):
        self.u.mem_write(np.UI_SERVICE_PHASE, bytes([0]))
        self.row = 1
        for ms in range(10000, 14000, 50):
            self.tick(ms)
        self.assertEqual(self.applied, [])

    def test_no_state_no_work(self):
        self.state = 0
        self.row = 1
        for ms in range(10000, 14000, 50):
            self.tick(ms)
        self.assertEqual(self.applied, [])


if __name__ == '__main__':
    unittest.main()
