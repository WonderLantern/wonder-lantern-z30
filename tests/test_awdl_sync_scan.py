# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""RX5 A9 scan lifecycle on a private Unicorn copy of the local Z30 C1.20 image.

The companion is modelled by two cache lines of aggregate counters. No radio runs,
and no received packets, photographs or network interfaces are needed.
"""

import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_tcp_test as trial
import awdl_compat as compat
import test_airdrop_lan as lan
from test_awdl_scan import CH6, CH149, DISCARD, PROGRAM, word
from test_awdl_session import BLE

TABLE = 0xC10D6620
BOX = 128
SCAN_BLE = BLE[:2] + b'\x1a' + BLE[3:]


class AwdlSyncScanTests(trial.TcpFixture):
    @staticmethod
    def module():
        if not lan.BEAR.is_file():
            raise unittest.SkipTest('needs bearssl-0.6.tar.gz')
        return lan.build_airdrop.compile_code(lan.BEAR, awdl=True, sync=True)[0]

    def scanner(self, fail=None, *, corrupt_image=False):
        fx = self.camera({}, fail=fail, wifi_mode=1)
        u = fx.u
        net = bytearray(compat._network(self.stock, compat.Z30_LOADER))
        length, addr = struct.unpack_from('<II', net, compat.COMPONENTS['softap'][0])
        offset = addr - compat.NET_BASE
        if corrupt_image:
            # A change at the very end must invalidate the entire image.
            net[offset + length - 1] ^= 1
        fx.network = bytes(net)
        fx.map(compat.NET_BASE, len(net))
        u.mem_write(compat.NET_BASE, fx.network)
        fx.box = fx.stop_reply = None
        fx.stage, fx.counts = 10, (0, 0, 0)
        fx.classifier = self.trial['airdrop']['discovery'].get('ios_classifier', False)
        fx.size = PROGRAM + BOX + (768 if fx.classifier else 0)
        fx.channels = []

        def setup(cpu, *_):
            # Publish the start reply only when the A9 refreshes the first cache line.
            if fx.box is not None or not fx.log or fx.log[-1] != 'wifi':
                return
            ptr, size = cpu.reg_read(trial.UC_ARM_REG_R0), cpu.reg_read(trial.UC_ARM_REG_R1)
            if size != 64 or not self.state <= ptr < self.state + trial.tcp_test.STATE_BYTES:
                return
            self.assertEqual(ptr % 64, 0)
            self.assertIn((0x10204B0C, ptr - PROGRAM, fx.size), fx.cache_ops)
            fx.box = ptr
            key1, start, key2, stop = struct.unpack('<4I', cpu.mem_read(TABLE, 16))
            self.assertEqual((key1, key2), (1, 2))
            self.assertNotEqual(start, stop)
            for entry in (start, stop):
                self.assertTrue(entry & 1 and ptr - PROGRAM <= entry < ptr)
            self.assertTrue(cpu.mem_read(addr, length) != fx.network[offset : offset + length])
            ch = word(cpu, ptr + 8)
            self.assertEqual(cpu.mem_read(ptr, BOX), bytes(8) + struct.pack('<I', ch) + bytes(BOX - 12))
            fx.channels.append(ch)
            fx.header = struct.pack('<16I', fx.stage, 1, ch, *([0] * 9), ch, ch & 255, ch & 255, 0)
            cpu.mem_write(ptr, fx.header)

        class Replies(list):
            def append(self, reply):
                # The companion publishes the second line before completing RADIO_STOP.
                if reply == (3, 1) and fx.box is not None and fx.stage == 10:
                    ch = fx.channels[-1] & 255
                    fx.summary = struct.pack('<16I', 1, *fx.counts, 0, 0, 0, 0, ch, ch, *([0] * 6))
                    if fx.stop_reply is not None:
                        fx.summary = fx.stop_reply
                    u.mem_write(fx.box + 64, fx.summary)
                super().append(reply)

        fx.sent = Replies()
        u.hook_add(trial.UC_HOOK_CODE, setup, begin=DISCARD, end=DISCARD)
        return fx

    def scan(self, fx, *, locked=False):
        fx.box, fx.header, fx.summary = None, bytes(64), bytes(64)
        fx.posted.clear()
        fx.held.clear()
        fx.call(int(self.trial['functions']['start_awdl_scan'], 16))
        self.assertEqual(fx.posted, [(fx.task[0], 1)])
        # Hashing the full SoftAP image exceeds the short command instruction limit.
        # The fixture's wall-clock timeout still applies.
        fx.call(word(fx.u, fx.task[0] + 44) & ~1, (1,), 0)
        self.assertEqual(word(fx.u, self.state + 12), int(locked))
        self.assertEqual(fx.held, [5, -5])
        self.assertFalse(fx.opened_to or fx.joins or fx.opened or fx.sock or fx.files)
        return self.status(fx)

    def restored(self, fx):
        u = fx.u
        self.assertTrue(u.mem_read(compat.NET_BASE, len(fx.network)) == fx.network, 'network image not restored')
        self.assertEqual(struct.unpack('<II', u.mem_read(trial.RADIO, 8)), (0, 0x1234))
        self.assertEqual(struct.unpack('<II', u.mem_read(trial.LE_STARTED, 8)), (0x5678, 0x9ABC))
        if fx.box is not None:
            self.assertFalse(any(u.mem_read(fx.box - PROGRAM, fx.size)))
            report = u.mem_read(self.state + 68224, 192)
            self.assertEqual(report[64:], fx.header + fx.summary)
            self.assertEqual(struct.unpack_from('<I', report, 60)[0], 1)

    def test_counts_priority_alternation_and_full_restore(self):
        fx = self.scanner(fail='pending stop')
        for counts, expected in (
            ((4, 1, 2), 'AWDL MIF 2'),
            ((2, 2, 0), 'AWDL PSF 2'),
            ((9, 0, 0), 'No AWDL ch 149'),
            ((0, 0, 0), 'No RX ch 6'),
        ):
            fx.counts = counts
            self.assertEqual(self.scan(fx), expected)
            self.assertEqual(fx.le[0x2007], SCAN_BLE)
            self.assertEqual(fx.log[-3:], [0x200B, 3, 1])
            channel = fx.channels[-1]
            self.assertIn(f'AWDL ch{channel & 255} 15', fx.shown)
            self.assertEqual(
                struct.unpack('<6I', fx.u.mem_read(self.state + 68224, 24)), (0x35525841, 0, channel, 1, channel, 1)
            )
            self.restored(fx)
        self.assertEqual(fx.channels, [CH149, CH6, CH149, CH6])
        if fx.classifier:
            fx.stop_reply = struct.pack('<16I', 1, 337, 2, 142, 0, 0, 0, 0, 149, 149, 0, 2, 46, 0, 0, 0)
            self.assertEqual(self.scan(fx), 'iOS nearby 2')
            self.restored(fx)

    def test_changed_softap_image_stops_before_wifi(self):
        fx = self.scanner(corrupt_image=True)
        self.assertEqual(self.scan(fx), 'RX core mismatch')
        self.assertNotIn('wifi', fx.log)
        self.assertFalse(fx.channels)
        self.restored(fx)

    def test_busy_radio_is_untouched(self):
        fx = self.scanner(fail='in use')
        self.assertEqual(self.scan(fx), 'Fail: radio in use')
        self.assertFalse(fx.log or fx.channels)
        self.assertTrue(fx.u.mem_read(compat.NET_BASE, len(fx.network)) == fx.network)

    def test_setup_failure_restores_image_without_consuming_channel(self):
        fx = self.scanner()
        fx.stage = 7
        self.assertEqual(self.scan(fx), 'RX setup stage 7')
        self.restored(fx)
        fx.stage = 10
        self.assertEqual(self.scan(fx), 'No RX ch 149')
        self.assertEqual(fx.channels, [CH149, CH149])
        self.restored(fx)

    def test_failed_stop_summary_cannot_claim_a_positive_scan(self):
        fx = self.scanner()
        for words, expected in (
            ((0,), 'No RX stop event'),
            ((1, 4, 2, 2, -9), 'RX read failed -9'),
            ((1, 4, 2, 2, 0, 1), 'RX exit error'),
            ((1, 4, 2, 2, 0, 0, 1), 'RX exit error'),
            ((1, 4, 2, 2, 0, 0, 0, 0, 6, 6), 'RX ch changed 6'),
        ):
            with self.subTest(words=words):
                fx.stop_reply = struct.pack('<16i', *words, *([0] * (16 - len(words))))
                self.assertEqual(self.scan(fx), expected)
                self.assertEqual(fx.channels[-1], CH149)
                self.restored(fx)

    def test_unconfirmed_shutdown_blocks_reuse(self):
        for fail in (1, 3):
            with self.subTest(fail=fail):
                fx = self.scanner(fail=fail)
                self.assertEqual(self.scan(fx, locked=True), 'RX stop timeout')
                self.assertEqual(word(fx.u, self.state + 68224 + 4), 1)
                self.assertEqual(word(fx.u, fx.box), 10)
                fx.call(int(self.trial['functions']['start_connect'], 16))
                self.assertEqual(len(fx.posted), 1)
