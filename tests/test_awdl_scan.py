# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the linked A9 scan command under Unicorn. The radio and its RX mailbox are synthetic."""

import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_awdl_frame as frame
import test_awdl_session as direct
import test_tcp_test as trial

REGION, START, EVENT = 0xC1200808, 0xC10D6624, 0xC10C1DD0
STOCK = {
    REGION: int.from_bytes(b'US\0\0', 'little'),
    REGION + 4: 0xFFFFFFFF,
    0xC107149C: 0xB085B5F0,
    START - 4: 1,
    START: 0xC107149D,
    0xC10C1D24: 0xD0512D38,
    0xC10C1D2C: 0x2D4BE04C,
    EVENT: 0x20010021,
    EVENT + 4: 0xE7E30280,
}
PROGRAM, BOX = 2048, 9408
DISCARD = 0x104836A8
CH6, CH149 = 0x1006, 0xD095


def word(u, address):
    return int.from_bytes(u.mem_read(address, 4), 'little')


class AwdlScanTests(trial.TcpFixture):
    @staticmethod
    def module():
        if not direct.lan.BEAR.is_file():
            raise unittest.SkipTest('needs bearssl-0.6.tar.gz')
        return direct.AwdlSessionTests.module()

    def scanner(self, fail=None, mode='ok', mismatch=None):
        fx = self.camera({}, fail=fail)
        fx.initial = STOCK.copy()
        if mismatch is not None:
            fx.initial[mismatch] = 0
        for address, value in fx.initial.items():
            fx.map(address, 4)
            fx.u.mem_write(address, struct.pack('<I', value))
        fx.program, fx.channels = None, []

        def mailbox(u, *_):
            # Publish setup and one slot when the A9 invalidates the setup cache line.
            if not fx.log or fx.log[-1] != 'wifi':
                return
            ptr, size = u.reg_read(trial.UC_ARM_REG_R0), u.reg_read(trial.UC_ARM_REG_R1)
            if mode == 'overwritten' and fx.program and ptr == fx.program + PROGRAM + 128 and size == 64:
                # The producer reused the slot while the A9 was copying the MPDU.
                u.mem_write(ptr, struct.pack('<I', 18))
                return
            if size != 64 or (0x10204B0C, ptr - PROGRAM, PROGRAM + BOX) not in fx.cache_ops:
                return
            fx.program = ptr - PROGRAM
            self.assertEqual(ptr % 64, 0)
            self.assertEqual(word(u, trial.RADIO), 1 if fail == 'wifi' else 3)
            for address in (START, EVENT + 4):
                entry = word(u, address)
                self.assertTrue(entry & 1 and fx.program <= entry < ptr)
            requested = word(u, ptr + 28)
            self.assertEqual(u.mem_read(ptr, BOX), bytes(28) + struct.pack('<I', requested) + bytes(BOX - 32))
            fx.channels.append(requested)
            if fail == 'wifi':
                return
            stage = 4 if mode == 'incomplete' else 5
            actual = CH149 if mode == 'wrong channel' else requested
            u.mem_write(ptr, struct.pack('<9I', stage, 0, 0, 0, 0, mode != 'unsubscribed', CH6, requested, actual))
            mpdu = frame.peer_action()
            sequence = 1 if mode == 'writing' else 2
            length = 1089 if mode == 'oversize' else len(mpdu)
            u.mem_write(ptr + 128, struct.pack('<II', sequence, length) + bytes(56) + mpdu)
            u.mem_write(ptr + 64, struct.pack('<III', 2, 1, 1))

        fx.u.hook_add(trial.UC_HOOK_CODE, mailbox, begin=DISCARD, end=DISCARD)
        return fx

    def diagnostics(self, fx):
        return struct.unpack('<37I', fx.u.mem_read(self.state + 68224, 148))

    def check_cleanup(self, fx, running=0):
        u = fx.u
        self.assertEqual({a: word(u, a) for a in STOCK}, fx.initial)
        self.assertEqual(struct.unpack('<II', u.mem_read(trial.RADIO, 8)), (running, 0x1234))
        self.assertEqual(struct.unpack('<II', u.mem_read(trial.LE_STARTED, 8)), (0x5678, 0x9ABC))
        self.assertFalse(fx.opened_to or fx.joins or fx.opened or fx.sock or fx.files)
        self.assertEqual(fx.held, [5, -5])
        if not running:
            self.assertEqual(fx.le[0x2007], direct.BLE)
            self.assertEqual(fx.log[-3:], [0x200B, 3, 1])
        if fx.program is not None:
            self.assertEqual(u.mem_read(fx.program, PROGRAM + BOX), bytes(PROGRAM + BOX))
            self.assertNotIn(frame.REMOTE, bytes(u.mem_read(self.state, trial.tcp_test.STATE_BYTES)))

    def test_one_mif_counts_a_node_without_claiming_an_airdrop_service(self):
        fx = self.scanner(fail='pending stop')
        for channel in (CH6, CH149):
            fx.posted.clear()
            fx.held.clear()
            self.assertEqual(self.run_trial(fx, 'start_awdl_scan'), 'AWDL nodes 1')
            self.assertIn(f'AWDL ch{channel & 255} 20', fx.shown)
            report = self.diagnostics(fx)
            self.assertEqual(report[:12], (0x31525841, 0, channel, 1, 2, 1, 1, 1, 0, 1, 1, 0))
            self.assertEqual((report[15], report[36]), (1, channel))
            self.assertEqual(report[16:25], (5, 0, 0, 0, 0, 1, CH6, channel, channel))
            self.check_cleanup(fx)
        self.assertEqual(fx.channels, [CH6, CH149])

    def test_guard_mismatch_leaves_stock_callbacks_untouched(self):
        for address in (REGION, 0xC107149C, START - 4, START, EVENT, EVENT + 4, 0xC10C1D24, 0xC10C1D2C):
            with self.subTest(address=hex(address)):
                fx = self.scanner(mismatch=address)
                expected = 'RX region unknown' if address == REGION else 'RX core mismatch'
                self.assertEqual(self.run_trial(fx, 'start_awdl_scan'), expected)
                self.assertNotIn('wifi', fx.log)
                self.assertEqual(self.diagnostics(fx)[1:4], (0, CH6, 0))
                self.check_cleanup(fx)

    def test_busy_radio_is_left_alone(self):
        fx = self.scanner(fail='in use')
        self.assertEqual(self.run_trial(fx, 'start_awdl_scan'), 'Fail: radio in use')
        self.assertFalse(fx.log or fx.channels)
        self.check_cleanup(fx, running=1)

    def test_busy_and_setup_failure_do_not_advance_the_channel(self):
        fx = self.scanner(fail='in use')
        for channel in (CH6, CH149):
            for running, region, status in (
                (1, STOCK[REGION], 'Fail: radio in use'),
                (0, 0, 'RX region unknown'),
                (0, STOCK[REGION], 'AWDL nodes 1'),
            ):
                fx.posted.clear()
                fx.u.mem_write(trial.RADIO, struct.pack('<I', running))
                fx.u.mem_write(REGION, struct.pack('<I', region))
                self.assertEqual(self.run_trial(fx, 'start_awdl_scan'), status)
                self.assertEqual(self.diagnostics(fx)[2], channel)
        self.assertEqual(fx.channels, [CH6, CH149])

    def test_setup_errors_do_not_consume_slots(self):
        for mode, expected in (
            ('wifi', 'Fail: AWDL Wi-Fi 0'),
            ('incomplete', 'RX setup stage 4'),
            ('wrong channel', 'RX setup stage 5'),
            ('unsubscribed', 'RX setup stage 5'),
        ):
            with self.subTest(mode=mode):
                fx = self.scanner(fail='wifi' if mode == 'wifi' else None, mode=mode)
                self.assertEqual(self.run_trial(fx, 'start_awdl_scan'), expected)
                self.assertEqual(self.diagnostics(fx)[3:12], (1,) + (0,) * 8)
                self.assertEqual(self.diagnostics(fx)[36], 0)
                self.check_cleanup(fx)

    def test_incomplete_overwritten_or_oversize_slot_is_skipped(self):
        for mode in ('writing', 'overwritten', 'oversize'):
            with self.subTest(mode=mode):
                fx = self.scanner(mode=mode)
                self.assertEqual(self.run_trial(fx, 'start_awdl_scan'), 'No AWDL ch 6')
                self.assertEqual(self.diagnostics(fx)[7:12], (1, 1, 0, 0, 0))
                self.check_cleanup(fx)

    def test_unconfirmed_radio_stop_keeps_shared_storage_busy(self):
        for fail, expected in ((3, 'RX stop timeout'), (1, 'RX off failed')):
            with self.subTest(fail=fail):
                fx = self.scanner(fail=fail)
                fx.call(int(self.trial['functions']['start_awdl_scan'], 16))
                fx.call(word(fx.u, fx.task[0] + 44) & ~1, (1,))
                self.assertEqual(self.status(fx), expected)
                self.assertEqual(self.diagnostics(fx)[1:4], (1, CH6, 0))
                self.assertEqual(self.diagnostics(fx)[15], int(fail != 3))
                self.assertEqual(word(fx.u, trial.RADIO), 3 if fail == 3 else 0)
                self.assertEqual(word(fx.u, self.state + 12), 1)
                self.assertEqual(word(fx.u, fx.program + PROGRAM), 5)
                self.assertEqual(fx.held, [5, -5])
                fx.call(int(self.trial['functions']['start_connect'], 16))
                self.assertEqual(len(fx.posted), 1)
