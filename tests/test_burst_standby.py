# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline C30 physical shutter supervisor tests. No camera libraries required."""

import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from research.high_speed_burst import physical_standby as standby

if __package__:
    from .test_burst_telemetry import R04, R05, R06, R07, fixture, put, seal
else:
    from test_burst_telemetry import R04, R05, R06, R07, fixture, put, seal

ST = 0xC2000450
BASE = 0xC3000000
CORE = bytes(standby.READY - standby.CORE)


class FakeCamera:
    def __init__(self):
        self.props = {
            0x5001: 78,
            0xD1A6: 0,
            0xD1AD: 1,
            0x5007: 450,
            0x500D: 8,
            0x500E: 1,
            0x500F: 640,
            0x5013: 1,
            0x5004: 2,
        }
        self.stat = (ST, 0, 0, 0, 0, 0, 0, 0)
        self.block = self.batch = 0
        self.done = (0,) * 8
        self.commands = []
        self.free = 2**32
        self.core = CORE
        self.tail_size = 0x1416C
        self.guard, self.branch = b'', b''
        self.drive, self.speed, self.silent = 0, 0, 1
        self.state = bytearray(standby.STATE_BYTES)

    def _check_remote_abi_unlocked(self):
        pass

    def _ensure_client_unlocked(self):
        return self

    def read_wl_log(self):
        return f'WL.PATCH S=01 B=C3000000 T={self.tail_size:08X} E=0000003B K=000A V=0205 R=6926A9DF F=00000000'

    def pull_card_file(self, name):
        return {'wl-patch': b'original'}[name]

    def read_mem(self, address, size):
        return {
            (0xC1832D30, 8): struct.pack('<II', BASE, ST - 0x450),
            (BASE + standby.CORE, len(CORE)): self.core,
            (BASE + 0x1416C, 0xC0): self.guard[:0xC0],
            (0x10063F90, 8): self.branch,
            (0xC2525574, 8): struct.pack('<2I', self.drive, self.speed),
            (0xC2525DBC, 4): struct.pack('<I', self.silent),
            (ST + standby.PHYSICAL, 12): bytes(12),
            (ST + standby.TICKET, 4): struct.pack('<I', 1),
            (ST + standby.HINT, 12): struct.pack('<3I', self.batch + 1, 1, self.batch),
            (ST, standby.STATE_BYTES): bytes(self.state),
        }[address, size]

    def read_data(self, op, args):
        if op == 0x1015:
            return standby.OK, struct.pack('<H', self.props[args[0]])
        if op == 0x1004:
            return standby.OK, struct.pack('<II', 1, 0x10001)
        if op == 0x1005:
            return standby.OK, bytes(14) + struct.pack('<Q', self.free)
        k, a, b = args
        if op != 0x9FFB or (a, b) != (int(k == 4), 0):
            raise AssertionError((op, args))
        self.commands.append(k)
        if k == 0:
            self.stat = ST, ST, 1, 0, 1, 0, 0, 0
            self.batch += 1
            self.block = 256
        data = {
            0: (1, 1, ST, 1),
            1: (),
            3: (),
            4: (self.block, self.stat[2], self.stat[4]),
            5: self.stat,
            11: self.done,
        }[k]
        return standby.OK, struct.pack('<8I', *(data + (0,) * (8 - len(data))))

    def finish(self):
        self.stat = ST, 0, 3, 0, 3, 0, 2, 0
        self.done = 40, 40, 40, 40, 0, 1, 1, self.batch
        self.block = 0


class TestStandby(unittest.TestCase):
    def test_experimental_finder_versions_are_offline_only(self):
        self.assertEqual(standby.DEFAULT_BUILD.name, 'burst-r07-usb')
        self.assertEqual(standby.SUPPORTED, (R04, R05, R06, R07))
        for tag in (0x26123001, 0x26123002, 0x26123003):
            with self.assertRaisesRegex(RuntimeError, 'R04 through R07'):
                self.m.identify(self.cam.core, b'original', tag)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.cam = FakeCamera()
        self.m = standby.Monitor(self.cam, self.folder)
        self.files = CORE, b'original'
        self.m.identify(*self.files)
        printer = patch('builtins.print')
        printer.start()
        self.addCleanup(printer.stop)

    def test_identity(self):
        for files in ((b'R03', b'original'), (CORE, b'changed'), (CORE, b'original', 0x26122932)):
            with self.assertRaises(RuntimeError):
                self.m.identify(*files)
        self.assertNotIn(0, self.cam.commands)

    def select_build(self, build, report_build=None):
        backup = self.folder / 'backup'
        backup.write_bytes(b'original')
        pkg = self.folder / 'C30/Z30/WL.PATCH'
        pkg.parent.mkdir(parents=True, exist_ok=True)
        self.cam.tail_size = 0x1426C if build in (R06, R07) else 0x1416C
        blob = bytearray(self.cam.tail_size)
        put(blob, standby.CORE + 8, build)
        parsed = SimpleNamespace(resident_id=standby.RESIDENT)
        if build in (R06, R07):
            parsed.link_base = 0x20000000
            parsed.relocs = [(0x14208, 0), (0x14224, 0)]
            jump = bytes.fromhex('dff800f0')
            branch = jump + struct.pack('<I', parsed.link_base + 0x1416D)
            parsed.edits = [SimpleNamespace(address=0x10063F90, replacement=branch, relocs=[(4, 0)])]
            self.cam.branch = jump + struct.pack('<I', BASE + 0x1416D)
            # The run-time diagnostic words can already differ from the package.
            self.cam.guard = bytearray(0xC0) + bytes([0xFF]) * 64
            for offset, addr in ((0x14208, 0xF7C4), (0x14224, 0x1422C)):
                put(blob, offset, parsed.link_base + addr)
                put(self.cam.guard, offset - 0x1416C, BASE + addr)
        parsed.tail = bytes(blob)
        pkg.write_bytes(blob)
        info = dict(
            build=hex(report_build or build),
            lines=4898,
            ceiling=46 if build == R07 else 40,
            sha256=hashlib.sha256(blob).hexdigest(),
        )
        report = dict(resident_id=hex(standby.RESIDENT), profiles={'C30': info})
        (self.folder / 'report.json').write_text(json.dumps(report), encoding='utf-8')
        self.cam.core = bytes(blob[standby.CORE : standby.READY])
        self.files = standby.local_files(self.folder, backup, lambda data: parsed)
        self.m.identify(*self.files)

    def test_wrong_build_stops_before_rearming(self):
        with self.assertRaisesRegex(RuntimeError, 'differs from report'):
            self.select_build(R04, report_build=R05)
        for selected, logged in ((R04, R05), (R05, R04), (R06, R05), (R05, R06), (R06, R07), (R07, R06)):
            with self.subTest(selected=selected):
                self.select_build(selected)
                self.cam.batch = 15
                self.cam.finish()
                self.cam.state[standby.LOG : standby.LOG + standby.telemetry.LENGTH] = seal(fixture(logged, 4898, 40))
                with self.assertRaisesRegex(RuntimeError, 'C3B mismatch'):
                    self.m.step()
        self.assertNotIn(0, self.cam.commands)
        self.assertFalse(list(self.folder.glob('C3B*.BIN')))

    def test_r05_saved_and_rearmed(self):
        self.select_build(R05)
        for batch, done in ((1, 0), (2, 1)):
            self.m.step()
            self.assertEqual(self.m.mode, 'ready')
            self.cam.finish()
            buf = fixture(R05, 4898, 40)
            put(buf, 116, batch)
            put(buf, 2636 + 40 * 4, 120_000, done)
            self.cam.state[standby.LOG : standby.LOG + standby.telemetry.LENGTH] = seal(buf)
            self.m.step()
            self.assertEqual(self.m.mode, 'saved')
            event = json.loads((self.folder / 'status.json').read_text())
            self.assertIs(event['last']['evf_recfg_done'], bool(done))
            self.assertEqual(event['last']['evf_recfg_wait_ms'], 2.5)
            report = json.loads((self.folder / f'report-{batch:03}.json').read_text())
            self.assertEqual(report['build'], hex(R05))
            self.assertIs(report['evf_recfg_done'], bool(done))

    def test_r06_guard_identity(self):
        self.select_build(R06)
        self.cam.tail_size = 0x1416C
        with self.assertRaisesRegex(RuntimeError, 'loader status'):
            self.m.identify(*self.files)
        self.cam.tail_size = 0x1426C
        with patch.object(self.cam, 'branch', bytes(8)), self.assertRaisesRegex(RuntimeError, 'hook mismatch'):
            self.m.identify(*self.files)
        for offset in (0, 0x9F, 0xBF):
            self.cam.guard[offset] ^= 1
            with self.assertRaisesRegex(RuntimeError, 'code mismatch'):
                self.m.identify(*self.files)
            self.cam.guard[offset] ^= 1
        self.cam.guard[0xC0:] = bytes(64)
        self.m.identify(*self.files)
        self.assertNotIn(0, self.cam.commands)

    def test_r06_mismatched_release_settings(self):
        self.select_build(R06)
        for prop, drive, speed, silent in (
            (1, 1, 2, 1),
            (0x8019, 0, 2, 1),
            (0x8019, 1, 1, 1),
            (0x8019, 1, 2, 0),
            (0x8010, 1, 2, 1),
        ):
            self.cam.props[0x5013] = prop
            self.cam.drive, self.cam.speed, self.cam.silent = drive, speed, silent
            with self.subTest(prop=prop, drive=drive, speed=speed, silent=silent), self.assertRaises(RuntimeError):
                self.m.step()
        self.assertNotIn(0, self.cam.commands)

    def guarded_finish(self, n, recovered=1, new_photo=0, target=None, stop=1):
        self.cam.finish()
        self.cam.done = n, n, n, n, 0, 1, 1, self.cam.batch
        buf = fixture(self.m.build, 4898, n)
        if target is not None:
            put(buf, 16, target)
        put(buf, 4452 + 8 * 4, stop)
        put(buf, 116, self.cam.batch)
        put(buf, 2636 + 40 * 4, 912_000, recovered)
        put(buf, 3172 + 32 + 24, new_photo)
        self.cam.state[standby.LOG : standby.LOG + standby.telemetry.LENGTH] = seal(buf)

    def test_r06_h_plus_release_and_single_with_saved_speed(self):
        self.select_build(R06)
        self.cam.props[0x5013] = 0x8019
        self.cam.drive, self.cam.speed = 1, 2
        self.m.step()
        self.assertEqual(json.loads((self.folder / 'status.json').read_text())['releaseMode'], 'H+')
        self.guarded_finish(29)
        self.cam.block = 1
        self.m.step()
        self.assertEqual(self.m.mode, 'release')
        self.cam.block = 0
        self.m.step()
        self.assertEqual((self.m.mode, self.m.last['n']), ('saved', 29))
        self.cam.props[0x5013], self.cam.drive = 1, 0
        self.m.step()
        self.assertEqual(json.loads((self.folder / 'status.json').read_text())['releaseMode'], 'S')
        self.guarded_finish(40)
        self.m.step()
        self.assertEqual((self.m.mode, self.m.last['n']), ('saved', 40))
        self.assertEqual([k for k in self.cam.commands if k <= 3], [3, 0, 3, 0])

    def test_r06_unconfirmed_recovery_preserves_evidence(self):
        self.select_build(R06)
        self.m.step()
        self.guarded_finish(40, recovered=0)
        with self.assertRaisesRegex(RuntimeError, 'reconfiguration'):
            self.m.watch(self.files)
        self.assertEqual(self.m.mode, 'error')
        self.assertEqual(self.cam.commands.count(0), 1)
        self.assertEqual((self.folder / 'state-001.bin').read_bytes(), self.cam.state)
        self.assertFalse(json.loads((self.folder / 'report-001.json').read_text())['evf_recfg_done'])

    def test_r06_incomplete_or_extra_capture(self):
        self.select_build(R06)
        self.m.step()
        self.guarded_finish(40)
        self.cam.done = 40, 39, 39, 39, 0, 1, 1, 1
        with self.assertRaisesRegex(RuntimeError, 'Incomplete'):
            self.m.step()
        self.guarded_finish(40, new_photo=1)
        with self.assertRaisesRegex(RuntimeError, 'Unexpected new photo'):
            self.m.step()
        self.assertEqual(self.cam.commands.count(0), 1)

    def test_r07_previous_usb_targets(self):
        for target, n in ((6, 6), (40, 40), (44, 44), (46, 43)):
            with self.subTest(target=target):
                self.m = standby.Monitor(self.cam, self.folder)
                self.select_build(R07)
                self.cam.batch = target
                self.guarded_finish(n, target=target, stop=2 if n < target else 1)
                self.m.step()
                self.assertEqual((self.m.mode, self.m.last['n'], self.m.last['target']), ('saved', n, target))
                self.m.step()
                self.assertEqual(self.m.mode, 'ready')

    def test_r07_card_reserve_and_target(self):
        self.select_build(R07)
        self.cam.free = 46 * 6711180 + 16 * 1024**2
        with self.assertRaisesRegex(RuntimeError, 'Insufficient'):
            self.m.step()
        self.assertNotIn(0, self.cam.commands)
        self.cam.free += 1
        self.m.step()
        self.guarded_finish(40, target=40)
        with self.assertRaisesRegex(RuntimeError, 'C3B mismatch'):
            self.m.step()
        self.guarded_finish(46)
        self.m.step()
        self.assertEqual((self.m.mode, self.m.last['n']), ('saved', 46))

    def test_r07_watch_accelerates_only_while_draining(self):
        self.select_build(R07)
        self.cam.props[0x5013] = 0x8019
        self.cam.drive, self.cam.speed = 1, 2
        delays = []

        def sleep(seconds):
            delays.append(seconds)
            if len(delays) <= 3:
                self.cam.stat = ST, ST, 23, 0, 1, 2, 0, 0
            elif len(delays) == 4:
                self.cam.stat = ST, ST, 24, 0, 1, 2, 4, 4
            elif len(delays) == 5:
                self.guarded_finish(43, stop=2)
            else:
                self.assertEqual(self.m.mode, 'ready')
                (self.folder / 'STOP').touch()

        with (
            patch.object(standby.time, 'monotonic', side_effect=lambda: sum(delays)),
            patch.object(standby.time, 'sleep', side_effect=sleep),
        ):
            self.m.watch(self.files)
        self.assertEqual(delays, [0.55, 1.1, 1.1, 1.1, 0.32, 0.55])
        self.assertEqual((self.m.last['n'], self.m.last['stop_reason'], self.m.armed), (43, 2, 2))
        self.assertEqual([k for k in self.cam.commands if k <= 3], [3, 0, 3, 0])

    def test_early_flush_keeps_low_frequency_until_1_5_seconds(self):
        self.m.mode, self.m.code = 'busy', 24
        with patch.object(standby.time, 'monotonic', side_effect=[0, 1.49, 1.5, 3]):
            self.assertEqual([self.m.poll_delay() for _ in range(3)], [1.1, 1.1, 0.32])
            self.m.mode = 'saved'
            self.assertEqual(self.m.poll_delay(), 0)
            self.m.mode = 'busy'
            self.assertEqual(self.m.poll_delay(), 1.1)

    def test_modes(self):
        for prop, bad in ((0x5013, 0x8019), (0x5001, 10), (0x500E, 2), (0xD1A6, 1), (0xD1AD, 0), (0x5004, 4)):
            with self.subTest(prop=prop), patch.dict(self.cam.props, {prop: bad}), self.assertRaises(RuntimeError):
                self.m.step()
        self.cam.free = 1
        with self.assertRaises(RuntimeError):
            self.m.step()
        self.assertNotIn(3, self.cam.commands)
        self.assertNotIn(0, self.cam.commands)

    def test_success_waits_for_release(self):
        self.cam.block = 1
        self.m.step()
        self.assertEqual(self.m.mode, 'release')
        self.cam.block = 0
        self.m.step()
        self.assertEqual(self.m.mode, 'ready')
        self.cam.stat = ST, ST, 23, 0, 1, 1, 0, 0
        self.m.step()
        self.assertEqual(self.m.mode, 'busy')
        self.cam.finish()
        self.cam.block = 1
        self.m.step()
        self.assertEqual(self.m.mode, 'release')
        self.cam.block = 0
        result = dict(build='0x26122933', target=40, batch=1, frames=40, fps=30.001)
        with patch.object(standby.telemetry, 'summarize', return_value=result):
            self.m.step()
        self.assertEqual(self.m.mode, 'saved')
        self.assertEqual((self.folder / 'C3B001.BIN').stat().st_size, standby.telemetry.LENGTH)
        self.m.step()
        self.assertEqual([k for k in self.cam.commands if k <= 3], [3, 0, 3, 0])
        text = (self.folder / 'status.json').read_text()
        self.assertEqual((self.folder / 'status.js').read_text(), 'window.c30status=' + text + ';')
        event = json.loads(text)
        self.assertEqual((event['next'], event['readyCount'], event['last']['n']), (2, 2, 40))

    def test_incomplete_or_invalid_log(self):
        self.m.step()
        self.cam.finish()
        self.cam.done = (40, 21, 21, 21, 0, 1, 1, 1)
        with self.assertRaisesRegex(RuntimeError, 'Incomplete'):
            self.m.step()
        self.cam.finish()
        with self.assertRaisesRegex(ValueError, 'CRC'):
            self.m.step()
        self.assertEqual(self.cam.commands.count(0), 1)

    def test_quarantine_or_partial_trial(self):
        self.cam.block = 64
        with self.assertRaises(RuntimeError):
            self.m.step()
        self.cam.finish()
        self.cam.done = (15, 15, 15, 15, 0, 1, 1, 0)
        with self.assertRaises(RuntimeError):
            self.m.step()
        self.assertNotIn(0, self.cam.commands)

    def test_previous_complete_trials(self):
        for n in (6, 40):
            with self.subTest(n=n):
                self.cam.batch = n
                self.cam.finish()
                self.cam.done = (n, n, n, n, 0, 1, 1, n)
                monitor = standby.Monitor(self.cam, self.folder)
                monitor.identify(*self.files)
                result = dict(build='0x26122933', target=n, batch=n, frames=n, fps=30)
                with patch.object(standby.telemetry, 'summarize', return_value=result):
                    monitor.step()
                self.assertEqual((monitor.mode, monitor.last['n']), ('saved', n))
                monitor.step()
                self.assertEqual((monitor.mode, monitor.slot), ('ready', n + 1))

    def test_previous_trial_requires_correct_target(self):
        self.cam.finish()
        self.cam.done = (6, 6, 6, 6, 0, 1, 1, 0)
        result = dict(build='0x26122933', target=40, batch=0, frames=6, fps=30)
        with patch.object(standby.telemetry, 'summarize', return_value=result), self.assertRaises(RuntimeError):
            self.m.step()
        self.assertNotIn(0, self.cam.commands)

    def test_error_preserves_state(self):
        self.cam.stat = ST, ST, 12, 0xC0002, 1, 0, 0, 0
        with self.assertRaisesRegex(RuntimeError, 'Camera error'):
            self.m.watch(self.files)
        self.assertEqual(self.m.mode, 'error')
        self.assertEqual(next(self.folder.glob('failed-*.bin')).stat().st_size, standby.STATE_BYTES)
        self.assertEqual(set(self.cam.commands), {5})

    def test_stop_does_not_cancel(self):
        self.m.step()
        (self.folder / 'STOP').touch()
        self.m.watch(self.files)
        self.assertNotIn(1, self.cam.commands)
        (self.folder / 'OFF').touch()
        self.m.watch(self.files)
        self.assertEqual(self.cam.commands[-1], 1)


if __name__ == '__main__':
    unittest.main()
