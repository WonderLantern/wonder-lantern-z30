# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the ARM926 start and stop callbacks against synthetic Wi-Fi diagnostics."""

import shutil
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import build_airdrop

try:
    from unicorn import UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_THUMB, Uc
    from unicorn import arm_const as reg
except ImportError:  # pragma: no cover
    Uc = None

CODE, SP, RETURN = 0xC1224000, 0x40000, 0x50000
BOX, SIZE = CODE + 2048, 128
START, STOP, CACHE, MODE = 0xC107149C, 0xC10715FA, 0xC10A1430, 0xC12007F0
POWER, BAND, SPEC, CHANNEL, WIFI = 0xC10BF5FC, 0xC10B4376, 0xC10C044A, 0xC10BF9A2, 0xC10BF350
START_ARGS = (0, 0x20000, 0x1234, 0x5678)
STOP_ARGS = (0, 0x20040, 0x3456, 0x789A)
CH6, CH149 = 0x1006, 0xD095
SETUP, FINISH = struct.Struct('<3I9i4I'), struct.Struct('<4I4i8I')
CANARY = b'\xa5' * 64


def summary_tag(nodes, frames):
    return (frames << 16) | (nodes << 8) | 0x35


@unittest.skipUnless(Uc and shutil.which('arm-none-eabi-gcc'), 'needs Unicorn and ARM GCC')
class SyncRadioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.code, start, stop = build_airdrop.compile_rx(sync=True)
        cls.start, cls.stop = CODE + start, CODE + stop

    def setUp(self):
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.u.ctl_set_cpu_model(reg.UC_CPU_ARM_926)
        self.u.mem_map(CODE, 4096)
        self.u.mem_write(CODE, self.code)
        self.u.mem_write(BOX + SIZE, CANARY)
        self.u.mem_map(START_ARGS[1], 4096)
        self.u.mem_map(SP - 0x2000, 0x2000)
        self.u.mem_map(RETURN, 4096)
        self.u.mem_map(MODE & ~4095, 4096)
        addresses = (START, STOP, CACHE, POWER, BAND, SPEC, CHANNEL, WIFI)
        for page in {a & ~4095 for a in addresses}:
            self.u.mem_map(page, 4096)
        for address in addresses:
            self.u.hook_add(UC_HOOK_CODE, self.driver, begin=address, end=address)

    def driver(self, u, address, size, context):
        args = tuple(u.reg_read(reg.UC_ARM_REG_R0 + i) for i in range(4))
        a, b, c, d = args
        result = 0
        if address == CACHE:
            self.assertTrue(BOX <= a and a + b <= BOX + SIZE)
            self.cache.append((a, b, c, struct.unpack('<I', u.mem_read(a, 4))[0]))
        elif address == START:
            self.assertEqual(args, START_ARGS)
            self.assertEqual(self.cache, [(BOX, SIZE, 2, 0), (BOX, 64, 1, 1)])
            self.calls.append('start')
            u.mem_write(MODE, struct.pack('<I', self.mode))
            result = 0x123  # Distinct sentinels check that the wrappers preserve the stock result.
        elif address == STOP:
            self.assertEqual(args, STOP_ARGS)
            if 'poll' in self.calls:
                self.assertEqual(self.cache[-1], (BOX + 64, 64, 1, 1))
            self.calls.append('stop')
            result = 0x456
        else:
            if address == POWER:
                self.assertIn((a, b), ((0, 0), (1, 0)))
                name = 'up' if a else 'down'
            elif address == BAND:
                self.assertEqual(a, 1 if self.requested == CH149 else 2)
                name = 'band'
            elif address == SPEC:
                self.assertIn((b, c), ((0, 0), (1, 0)))
                name = 'set' if b else 'read'
                if b:
                    self.assertEqual(struct.unpack('<H', u.mem_read(a, 2))[0], self.requested)
                elif name != self.fail:
                    u.mem_write(a, struct.pack('<H', self.selected))
            elif address == CHANNEL:
                self.assertEqual((b, c), (0, 0))
                self.assertEqual(u.mem_read(a, 12), bytes(12))
                name = 'hw_end' if 'hw' in self.calls else 'hw'
                if name != self.fail:
                    u.mem_write(a, struct.pack('<3I', *self.channels[name]))
            else:
                self.assertEqual(address, WIFI)
                flags = struct.unpack('<3I', u.mem_read(u.reg_read(reg.UC_ARM_REG_SP), 12))
                if a == 0x6000:
                    self.assertEqual((c, d, *flags), (16, 16, 0, 0, 0))
                    self.assertEqual(u.mem_read(b, 16), b'\xff' * 12 + bytes(4))
                    name = 'poll' if 'probe' in self.calls else 'probe'
                    if self.counts[name] is not None:
                        u.mem_write(b, struct.pack('<3I', *self.counts[name]))
                    if self.tag is not None:
                        u.mem_write(b + 12, struct.pack('<I', self.tag))
                else:
                    self.assertEqual((c, d, *flags), (4, 4, 1, 0, 0))
                    value = struct.unpack('<I', u.mem_read(b, 4))[0]
                    name = {(10, 1): 'filter', (108, 1): 'listen', (108, 0): 'quiet', (10, 0): 'release'}[a, value]
            self.calls.append(name)
            if name == self.fail:
                result = -17
        u.reg_write(reg.UC_ARM_REG_R0, result & 0xFFFFFFFF)
        u.reg_write(reg.UC_ARM_REG_PC, u.reg_read(reg.UC_ARM_REG_LR))

    def invoke(self, address, args):
        u = self.u
        u.reg_write(reg.UC_ARM_REG_SP, SP)
        u.reg_write(reg.UC_ARM_REG_LR, RETURN | 1)
        for i, value in enumerate(args):
            u.reg_write(reg.UC_ARM_REG_R0 + i, value)
        u.emu_start(address | 1, RETURN, count=100000)
        self.assertEqual(u.reg_read(reg.UC_ARM_REG_PC), RETURN)
        self.assertEqual(u.reg_read(reg.UC_ARM_REG_SP), SP)
        self.assertEqual(u.mem_read(BOX + SIZE, len(CANARY)), CANARY)
        self.assertEqual(u.mem_read(CODE, len(self.code)), self.code)
        return u.reg_read(reg.UC_ARM_REG_R0)

    def boot(self, requested=CH149, *, mode=1, fail=None, selected=None, hw=None, probe=(0, 0, 0), tag=0x35):
        self.calls, self.cache = [], []
        self.tag = tag
        self.requested, self.mode, self.fail = requested, mode, fail
        self.selected = requested if selected is None else selected
        n = requested & 255
        self.channels = dict(hw=hw or (n, n, 0), hw_end=(n, n, 0))
        self.counts = dict(probe=probe, poll=(128, 9, 4))
        self.u.mem_write(MODE, bytes(4))
        self.u.mem_write(BOX, bytes(SIZE))
        self.u.mem_write(BOX + 8, struct.pack('<I', requested))
        self.u.mem_write(START_ARGS[1], struct.pack('<II', 0, int(mode == 1)))
        self.assertEqual(self.invoke(self.start, START_ARGS), 0x123)
        setup = SETUP.unpack(self.u.mem_read(BOX, SETUP.size))
        self.assertEqual(self.cache[-1], (BOX, 64, 1, setup[0]))
        return setup

    def shutdown(self):
        self.assertEqual(self.invoke(self.stop, STOP_ARGS), 0x456)
        self.assertEqual(self.calls[-1], 'stop')
        return FINISH.unpack(self.u.mem_read(BOX + 64, FINISH.size))

    def test_count_window_and_stock_callbacks(self):
        for spec in (CH6, CH149):
            with self.subTest(spec=spec):
                n = spec & 255
                self.assertEqual(self.boot(spec), (10, 1, spec) + (0,) * 9 + (spec, n, n, 0))
                self.assertEqual(self.calls, 'start probe down band set up read hw filter listen'.split())
                self.assertEqual(self.u.mem_read(BOX + 64, 64), bytes(64))
                final = self.shutdown()
                self.assertEqual(final, (1, 128, 9, 4, 0, 0, 0, 0, n, n, 0) + (0,) * 5)
                self.assertEqual(self.calls[-5:], ['quiet', 'release', 'poll', 'hw_end', 'stop'])
                before = self.calls.copy()
                self.assertEqual(self.shutdown(), final)
                self.assertEqual(self.calls, before + ['stop'])

    def test_reject_other_modes_and_channels_before_query(self):
        for mode, spec in ((0, CH149), (4, CH6), (1, 0), (1, 0xD024), (1, 0x10000 | CH149)):
            with self.subTest(mode=mode, spec=spec):
                self.assertEqual(self.boot(spec, mode=mode)[:3], (2, mode, spec))
                self.assertEqual(self.shutdown(), (0,) * 16)
                self.assertEqual(self.calls, ['start', 'stop'])

    def test_probe_requires_fresh_complete_counters(self):
        for counts, rc in ((None, -100), ((0, 1, 0), -100), ((1, 0, 0), 0)):
            with self.subTest(counts=counts):
                setup = self.boot(probe=counts)
                self.assertEqual((setup[0], setup[3]), (3, rc))
                self.shutdown()
                self.assertEqual(self.calls, ['start', 'probe', 'stop'])

    def test_missing_or_wrong_summary_marker_at_start_and_stop(self):
        for tag in (None, 0x34, 0x00010134):
            with self.subTest(tag=tag):
                setup = self.boot(tag=tag)
                self.assertEqual((setup[0], setup[3]), (3, -101))
                self.shutdown()
                self.assertEqual(self.calls, ['start', 'probe', 'stop'])
                self.boot()
                self.tag = tag
                self.assertEqual(self.shutdown()[:5], (1, 0, 0, 0, -101))

    def test_reject_stale_ios_summary_before_radio_changes(self):
        for counts, nodes, frames in (((1, 0, 1), 1, 1), ((0, 0, 0), 1, 0), ((0, 0, 0), 0, 1)):
            with self.subTest(counts=counts, nodes=nodes, frames=frames):
                setup = self.boot(probe=counts, tag=summary_tag(nodes, frames))
                self.assertEqual((setup[0], setup[3]), (3, 0 if counts[0] else -102))
                self.assertEqual(self.shutdown(), (0,) * 16)
                self.assertEqual(self.calls, ['start', 'probe', 'stop'])

    def test_ios_summary_at_mailbox_offsets_108_and_112(self):
        cases = (
            ((11, 2, 7), 3, 9),
            ((8, 0, 8), 8, 8),
            ((65535, 65535, 0), 1, 65535),
            ((75000, 32000, 39000), 8, 65535),
        )
        for counts, nodes, frames in cases:
            with self.subTest(counts=counts, nodes=nodes, frames=frames):
                self.boot()
                self.counts['poll'] = counts
                self.tag = summary_tag(nodes, frames)
                result = self.shutdown()
                self.assertEqual(result[:5], (1, *counts, 0))
                self.assertEqual(result[11:], (nodes, frames, 0, 0, 0))
                self.assertEqual(self.u.mem_read(BOX + 108, 8), struct.pack('<II', nodes, frames))

    def test_invalid_ios_summary_does_not_publish_counts(self):
        # The fixture has nine PSFs and four MIFs. Reject each inconsistent field independently.
        for nodes, frames in ((9, 9), (8, 7), (1, 0), (3, 14)):
            with self.subTest(nodes=nodes, frames=frames):
                self.boot()
                self.tag = summary_tag(nodes, frames)
                result = self.shutdown()
                self.assertEqual(result[:5], (1, 0, 0, 0, -102))
                self.assertEqual(result[11:13], (0, 0))

    def test_setting_readback_and_actual_hardware_must_agree(self):
        self.assertEqual(self.boot(selected=CH6)[0], 6)
        self.assertNotIn('hw', self.calls)
        for hw in ((0, 149, 0), (6, 149, 0), (149, 149, 6)):
            with self.subTest(hw=hw):
                setup = self.boot(hw=hw)
                self.assertEqual((setup[0], *setup[12:]), (7, CH149, *hw))
                self.shutdown()
                self.assertEqual(self.calls[-2:], ['hw', 'stop'])

    def test_start_failure_stops_at_each_stage_and_rolls_back(self):
        steps = 'probe down band set up read hw filter listen'.split()
        for index, (name, stage) in enumerate(zip(steps, (3, 4, 5, 5, 5, 6, 7, 8, 9)), 3):
            with self.subTest(name=name):
                setup = self.boot(fail=name)
                self.assertEqual((setup[0], setup[index]), (stage, -17))
                self.assertEqual(self.shutdown(), (0,) * 16)
                rollback = {'band': ['up'], 'set': ['up'], 'listen': ['release']}.get(name, [])
                self.assertEqual(self.calls, ['start'] + steps[: index - 2] + rollback + ['stop'])

    def test_stop_validates_statistics_and_reports_final_channel(self):
        for bad in (None, (3, 4, 0), (5, 4, 2), (0xFFFFFFFE, 0xFFFFFFFE, 3)):
            with self.subTest(counts=bad):
                self.boot()
                self.counts['poll'] = bad
                self.channels['hw_end'] = (6, 149, 36)
                self.assertEqual(self.shutdown()[:11], (1, 0, 0, 0, -100, 0, 0, 0, 6, 149, 36))

    def test_stop_preserves_each_error_and_runs_remaining_cleanup(self):
        for index, name in enumerate(('poll', 'quiet', 'release', 'hw_end'), 4):
            with self.subTest(name=name):
                self.boot(fail=name)
                result = self.shutdown()
                self.assertEqual(result[0], 1)
                self.assertEqual(result[index], -17)
                self.assertEqual(result[1:4], (0, 0, 0) if name == 'poll' else self.counts['poll'])
                self.assertEqual(result[8:11], (0, 0, 0) if name == 'hw_end' else self.channels['hw_end'])
                self.assertEqual(self.calls[-5:], ['quiet', 'release', 'poll', 'hw_end', 'stop'])


if __name__ == '__main__':
    unittest.main()
