# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline protocol, failure, timeout, and dispatch checks for tools/ptp_icc.py."""

import io
import os
import struct
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import ptp_icc
import z30_ptp_xfer


def handshake(name: str = 'Z 30') -> bytes:
    raw = name.encode('utf-8')
    return struct.pack('<I', len(raw)) + raw


def reply(status: int, payload: bytes = b'', err_flag: int = 0, declared_len: int | None = None) -> bytes:
    in_len = len(payload) if declared_len is None else declared_len
    return struct.pack('<HHI', status, err_flag, in_len) + payload


class FakeProc:
    """In-memory stand-in for the ImageCaptureCore bridge subprocess."""

    def __init__(self, stdout_bytes: bytes, stderr_bytes: bytes = b''):
        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(stdout_bytes)
        self.stderr = io.BytesIO(stderr_bytes)
        self.returncode = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9


def open_fake_client(stdout_bytes: bytes, stderr_bytes: bytes = b'', timeout: float = 5.0):
    proc = FakeProc(stdout_bytes, stderr_bytes)
    with patch.object(ptp_icc, 'ensure_helper', return_value=Path('/fake/ptp_icc_bridge')):
        with patch.object(ptp_icc.subprocess, 'Popen', return_value=proc):
            client = ptp_icc.IccClient('Z 30', timeout=timeout)
    return client, proc


class PtpIccProtocolTests(unittest.TestCase):
    def test_round_trip_no_data_read_and_write(self):
        stream = handshake('Nikon Z 30') + reply(0x2001) + reply(0x2001, b'HELLO') + reply(0x2001)
        client, proc = open_fake_client(stream)
        self.assertEqual(client.name, 'macOS USB (Nikon Z 30)')

        self.assertEqual(client.no_data(0x9FF2, (1, 2, 3)), 0x2001)
        code, data = client.read_data(0x9FF5, (0, 0, 5))
        self.assertEqual((code, data), (0x2001, b'HELLO'))
        self.assertEqual(client.write_data(0x9FF3, (0,), b'ABCD'), 0x2001)
        sent_before_close = proc.stdin.getvalue()
        client.close()

        # Verify request framing on stdin: (cmd_len, out_len) + PTP container + optional out_data.
        pos = 0
        cmd_len, out_len = struct.unpack_from('<II', sent_before_close, pos)
        pos += 8
        self.assertEqual((cmd_len, out_len), (24, 0))
        self.assertEqual(struct.unpack_from('<IHHI3I', sent_before_close, pos), (24, 1, 0x9FF2, 1, 1, 2, 3))
        pos += cmd_len

        cmd_len, out_len = struct.unpack_from('<II', sent_before_close, pos)
        pos += 8
        self.assertEqual((cmd_len, out_len), (24, 0))
        self.assertEqual(struct.unpack_from('<IHHI3I', sent_before_close, pos), (24, 1, 0x9FF5, 2, 0, 0, 5))
        pos += cmd_len

        cmd_len, out_len = struct.unpack_from('<II', sent_before_close, pos)
        pos += 8
        self.assertEqual((cmd_len, out_len), (16, 4))
        self.assertEqual(struct.unpack_from('<IHHII', sent_before_close, pos), (16, 1, 0x9FF3, 3, 0))
        pos += cmd_len
        self.assertEqual(sent_before_close[pos : pos + 4], b'ABCD')

    def test_truncated_payload_raises_and_preserves_existing_file(self):
        # Declare 8 bytes of payload, deliver only 3 bytes, then close.
        stream = handshake() + reply(0x2001, b'abc', declared_len=8)
        client, proc = open_fake_client(stream)

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / 'WL.LOG'
            out_path.write_bytes(b'ORIGINAL')
            with self.assertRaises(EOFError):
                z30_ptp_xfer.do_pull(client, 'wl-log', out_path, chunk_size=256)
            self.assertEqual(out_path.read_bytes(), b'ORIGINAL')
        self.assertTrue(proc.terminated)

    def test_truncated_header_raises_eof(self):
        stream = handshake() + b'\x01\x20\x00'
        client, proc = open_fake_client(stream)
        with self.assertRaises(EOFError):
            client.no_data(0x1001)
        self.assertTrue(proc.terminated)

    def test_bridge_error_and_timeout_flags(self):
        stream = handshake() + reply(0, err_flag=ptp_icc.ERR_TRANSPORT) + reply(0, err_flag=ptp_icc.ERR_TIMEOUT)
        client, proc = open_fake_client(stream)
        with self.assertRaises(OSError):
            client.no_data(0x9FF2)
        with self.assertRaises(TimeoutError):
            client.no_data(0x9FF2)
        self.assertTrue(proc.terminated)

    @unittest.skipIf(sys.platform == 'win32', 'select on OS pipes is POSIX-only')
    def test_read_timeout_terminates_stalled_bridge(self):
        r_fd, w_fd = os.pipe()
        try:
            os.write(w_fd, handshake('Z 30'))
            proc = FakeProc(b'')
            proc.stdout = os.fdopen(r_fd, 'rb', buffering=0)
            with patch.object(ptp_icc, 'ensure_helper', return_value=Path('/fake/ptp_icc_bridge')):
                with patch.object(ptp_icc.subprocess, 'Popen', return_value=proc):
                    client = ptp_icc.IccClient('Z 30', timeout=0.05)
            with self.assertRaises(TimeoutError):
                client.no_data(0x9FF2)
            self.assertTrue(proc.terminated)
        finally:
            os.close(w_fd)


class PtpIccCacheAndDispatchTests(unittest.TestCase):
    def test_cache_key_changes_with_source_arch_and_flags(self):
        base = ptp_icc.helper_cache_key(b'src-v1', arch='arm64', flags=('-O2',))
        self.assertNotEqual(base, ptp_icc.helper_cache_key(b'src-v2', arch='arm64', flags=('-O2',)))
        self.assertNotEqual(base, ptp_icc.helper_cache_key(b'src-v1', arch='x86_64', flags=('-O2',)))
        self.assertNotEqual(base, ptp_icc.helper_cache_key(b'src-v1', arch='arm64', flags=('-O0',)))

    def test_open_usb_client_platform_dispatch(self):
        with patch.object(z30_ptp_xfer.sys, 'platform', 'win32'):
            with patch.object(z30_ptp_xfer, 'WpdClient', return_value='win') as mock_wpd:
                self.assertEqual(z30_ptp_xfer.open_usb_client('Z 30'), 'win')
                mock_wpd.assert_called_once_with('Z 30')

        with patch.object(z30_ptp_xfer.sys, 'platform', 'darwin'):
            with patch.object(ptp_icc, 'IccClient', return_value='mac') as mock_icc:
                self.assertEqual(z30_ptp_xfer.open_usb_client('Z 30'), 'mac')
                mock_icc.assert_called_once_with('Z 30')

        with patch.object(z30_ptp_xfer.sys, 'platform', 'linux'):
            with self.assertRaises(SystemExit):
                z30_ptp_xfer.open_usb_client('Z 30')


class _FakeWarmClient:
    def __init__(self):
        self.name = 'macOS USB (Z 30)'
        self.alive = True
        self.closed = 0
        self.opcodes = []

    def is_alive(self):
        return self.alive

    def read_data(self, opcode, params=()):
        self.opcodes.append(opcode)
        return ptp_icc.PTP_OK, b'device-info'

    def close(self):
        self.alive = False
        self.closed += 1


class PtpIccPrewarmerTests(unittest.TestCase):
    def test_timeout_does_not_start_a_second_bridge(self):
        import ptp_remote_client as rc

        entered, release = threading.Event(), threading.Event()
        created = []

        def factory(match):
            client = _FakeWarmClient()
            created.append(client)
            entered.set()
            release.wait(2)
            return client

        pw = ptp_icc.IccPrewarmer(client_factory=factory, retry_delay=0.01)
        session = rc.RemoteSession(prewarmer=pw)
        pw.start()
        try:
            self.assertTrue(entered.wait(1))
            take = pw.take_client
            with (
                patch.object(pw, 'take_client', side_effect=lambda: take(0.02)),
                patch.object(z30_ptp_xfer, 'open_usb_client') as direct,
            ):
                with self.assertRaises(TimeoutError):
                    session.reconnect()
                direct.assert_not_called()
            release.set()
            session.reconnect()
            self.assertIs(session._client, created[0])
            self.assertEqual(len(created), 1)
        finally:
            release.set()
            session.close()

    def test_prewarmer_runs_readonly_probe_hands_off_and_pauses(self):
        created = []

        def factory(_match):
            c = _FakeWarmClient()
            created.append(c)
            return c

        pw = ptp_icc.IccPrewarmer('Z 30', client_factory=factory, retry_delay=0.02)
        pw.start()
        try:
            deadline = ptp_icc.time.monotonic() + 2.0
            while pw.state() != 'ready' and ptp_icc.time.monotonic() < deadline:
                ptp_icc.time.sleep(0.01)
            self.assertEqual(pw.state(), 'ready')
            self.assertEqual(len(created), 1)
            # Only read-only GetDeviceInfo (0x1001) is sent during prewarm
            self.assertEqual(created[0].opcodes, [ptp_icc.OP_GET_DEVICE_INFO])

            taken = pw.take_client()
            self.assertIs(taken, created[0])

            # Pause releases and keeps prewarmer idle
            pw.pause()
            self.assertEqual(pw.state(), 'idle')
            ptp_icc.time.sleep(0.06)
            self.assertEqual(len(created), 1)

            # Resume allows warming a fresh session again
            pw.resume()
            deadline = ptp_icc.time.monotonic() + 2.0
            while pw.state() != 'ready' and ptp_icc.time.monotonic() < deadline:
                ptp_icc.time.sleep(0.01)
            self.assertEqual(pw.state(), 'ready')
            self.assertEqual(len(created), 2)
        finally:
            pw.stop()
        self.assertEqual(created[-1].closed, 1)


if __name__ == '__main__':
    unittest.main()
