# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline tests for tools/z30_remote_gui.py (no camera required)."""

import binascii
import io
import json
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

from z30_extensions.features.card import debug_ptp as px
from z30_extensions.features.research import ptp_remote as pr
import z30_remote_gui as rg


class FakePtpClient:
    """In-memory mock of the Z30 resident debug_ptp (0x9FF1..0x9FF9) protocol."""

    def __init__(self, *, canvas_ptr=0xC4000000, wl_log=b'WL.PATCH S=01 B=D0010000 V=0205 R=6926A9DF\n'):
        self.name = 'FakeZ30'
        self.canvas_ptr = canvas_ptr
        self.canvas = bytes([(i * 13) & 0xFF for i in range(rg.UI_CANVAS_BYTES)])
        self.wl_log = wl_log
        self.mem = {
            rg.UI_CANVAS_PTR_ADDR: struct.pack('<I', canvas_ptr),
            rg.INPUT_RING_IDX_ADDR: bytes([3, 2, 0, 0]),
        }
        # Populate slot 2 (latest = write_idx - 1 = 2) with a realistic OK press
        slot = bytearray(0x64)
        struct.pack_into('<I', slot, 0x00, 0xC1818814)
        struct.pack_into('<5I', slot, 0x04, 0x200, 0x200, 0, 0, 0)
        struct.pack_into('<5I', slot, 0x18, 0x1, 0x0, 0x1, 0x1, 0x0)
        struct.pack_into('<4I', slot, 0x54, 1, 0, 0, 0)
        self.mem[rg.INPUT_RING_ADDR + 2 * rg.INPUT_RING_STRIDE] = bytes(slot)

        self.uploads = {}
        self.in_flight = None
        self.aborted = 0
        self.fail_chunk_at = None
        self.load_patch_calls = 0
        self.remote_calls = []

    def no_data(self, opcode, params=()):
        if opcode == px.OP_BEGIN:
            target_id, total_size, expected_crc = params
            self.in_flight = {'target_id': target_id, 'total': total_size, 'crc': expected_crc, 'buf': bytearray()}
            return px.OK
        if opcode == px.OP_COMMIT:
            assert self.in_flight is not None
            data = bytes(self.in_flight['buf'])
            if len(data) != self.in_flight['total']:
                return px.GENERAL_ERROR
            if (binascii.crc32(data) & 0xFFFFFFFF) != self.in_flight['crc']:
                return px.GENERAL_ERROR
            self.uploads[self.in_flight['target_id']] = data
            self.in_flight = None
            return px.OK
        if opcode == px.OP_ABORT:
            self.in_flight = None
            self.aborted += 1
            return px.OK
        return px.INVALID_PARAMETER

    def write_data(self, opcode, params, payload):
        if opcode != px.OP_CHUNK or self.in_flight is None:
            return px.GENERAL_ERROR
        offset, = params
        if offset != len(self.in_flight['buf']):
            return px.INVALID_PARAMETER
        if self.fail_chunk_at is not None and offset == self.fail_chunk_at:
            return px.GENERAL_ERROR
        self.in_flight['buf'].extend(payload)
        return px.OK

    def read_data(self, opcode, params=()):
        if opcode == px.OP_READMEM:
            addr, length = params
            if addr in self.mem and len(self.mem[addr]) >= length:
                return px.OK, self.mem[addr][:length]
            if self.canvas_ptr <= addr < self.canvas_ptr + len(self.canvas):
                off = addr - self.canvas_ptr
                return px.OK, self.canvas[off:off + length]
            return px.INVALID_PARAMETER, b''
        if opcode == px.OP_READ:
            file_id, offset, max_len = params
            if file_id != 0:
                return px.INVALID_PARAMETER, b''
            return px.OK, self.wl_log[offset:offset + max_len]
        if opcode == px.OP_LOADPAT:
            self.load_patch_calls += 1
            return px.OK, struct.pack('<5I', 1, 0xD0020000, 0x1200, 4, 0)
        if opcode == pr.OP_REMOTE_INPUT:
            seq, action_id = params
            self.remote_calls.append((seq, action_id))
            return px.OK, struct.pack('<2I', pr.RESULT_APPLIED, 3)
        return px.INVALID_PARAMETER, b''


class TestPngEncoder(unittest.TestCase):
    def test_encode_small_rgba(self):
        rgba = bytes([255, 0, 0, 255, 0, 255, 0, 128])  # 2x1
        png = rg.encode_rgba_png(rgba, width=2, height=1)
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        # Parse chunks
        pos = 8
        chunks = {}
        while pos < len(png):
            length, tag = struct.unpack_from('>I4s', png, pos)
            data = png[pos + 8:pos + 8 + length]
            crc, = struct.unpack_from('>I', png, pos + 8 + length)
            self.assertEqual(crc, binascii.crc32(tag + data) & 0xFFFFFFFF)
            chunks[tag] = data
            pos += 12 + length
        self.assertEqual(struct.unpack('>IIBBBBB', chunks[b'IHDR']), (2, 1, 8, 6, 0, 0, 0))
        self.assertEqual(zlib.decompress(chunks[b'IDAT']), b'\x00' + rgba)
        self.assertIn(b'IEND', chunks)


class TestRemoteSession(unittest.TestCase):
    def test_capture_screen_and_reject_bad_ptr(self):
        fake = FakePtpClient()
        sess = rg.RemoteSession(client=fake)
        png, ptr = sess.capture_screen_png()
        self.assertEqual(ptr, 0xC4000000)
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))

        fake.mem[rg.UI_CANVAS_PTR_ADDR] = struct.pack('<I', 0x00001000)
        with self.assertRaises(RuntimeError):
            sess.capture_screen_png()

    def test_read_log_and_input_ring(self):
        fake = FakePtpClient(wl_log=b'line1\nline2\n')
        sess = rg.RemoteSession(client=fake)
        self.assertEqual(sess.read_wl_log(), 'line1\nline2\n')
        idx, slot = sess.read_latest_input()
        self.assertEqual(idx, 2)
        self.assertEqual(slot['source'], 0xC1818814)
        self.assertEqual(slot['groups'][0]['down'], 0x200)
        self.assertEqual(slot['groups'][1]['pressed'], 0x1)
        self.assertEqual(slot['dials'], [1, 0, 0, 0])
        diff = rg.format_input_diff(None, slot)
        self.assertIn('g1(down=0x00000001', diff)
        self.assertIn('dials=[0x00000001', diff)

    def test_push_and_hotload(self):
        fake = FakePtpClient()
        sess = rg.RemoteSession(client=fake, chunk_size=1024)
        payload = b'WLCP' + bytes(range(256)) * 10
        info = sess.push_bytes('test-pat', payload)
        self.assertEqual(info['size'], len(payload))
        self.assertEqual(fake.uploads[7], payload)

        lp = sess.load_test_patch()
        self.assertEqual(lp['status'], 1)
        self.assertEqual(lp['edits'], 4)
        self.assertEqual(fake.load_patch_calls, 1)

    def test_parse_resident_id_and_enable_remote(self):
        self.assertEqual(
            rg.parse_resident_id_from_log('WL.PATCH S=01 V=0205 R=6926A9DF F=00000000\n'),
            0x6926A9DF,
        )
        self.assertIsNone(rg.parse_resident_id_from_log('WL.PATCH S=01\n'))

        try:
            rg.find_stock_source()
        except FileNotFoundError:
            self.skipTest('Z_30_0120.bin not found locally')

        fake = FakePtpClient()
        sess = rg.RemoteSession(client=fake, chunk_size=1024)
        first = sess.enable_remote()
        self.assertEqual(first['resident_id'], '0x6926a9df')
        self.assertFalse(first['cached'])
        self.assertEqual(first['load_patch']['status'], 1)
        self.assertIn(7, fake.uploads)

        second = sess.enable_remote()
        self.assertTrue(second['cached'])
        self.assertEqual(fake.load_patch_calls, 2)

    def test_push_abort_on_chunk_failure(self):
        fake = FakePtpClient()
        fake.fail_chunk_at = 1024
        sess = rg.RemoteSession(client=fake, chunk_size=1024)
        with self.assertRaises(RuntimeError):
            sess.push_bytes('wl-patch', b'A' * 2048)
        self.assertEqual(fake.aborted, 1)

    def test_run_script_batch(self):
        fake = FakePtpClient()
        sess = rg.RemoteSession(client=fake, chunk_size=1024)
        with tempfile.TemporaryDirectory() as tmp:
            shot_path = Path(tmp) / 'step1.png'
            res = rg.run_script(sess, f'back,wait:0,shot:{shot_path},key:right,log')
            self.assertEqual(len(res), 5)
            self.assertEqual(res[0]['result']['action'], 'back')
            self.assertEqual(res[1]['waited_ms'], 0)
            self.assertTrue(shot_path.is_file())
            self.assertTrue(shot_path.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'))
            self.assertEqual(res[3]['result']['action'], 'right')
            self.assertIn('WL.PATCH S=01', res[4]['text'])

        with self.assertRaises(ValueError):
            rg.run_script(sess, 'shutter')


class _FakeSocket:
    def __init__(self, raw_request: bytes):
        self._rfile = io.BytesIO(raw_request)
        self._wfile = io.BytesIO()

    def makefile(self, mode, *args, **kwargs):
        return self._rfile if 'r' in mode else self._wfile

    def sendall(self, data: bytes):
        self._wfile.write(data)


class TestWebGui(unittest.TestCase):
    def setUp(self):
        self.fake = FakePtpClient()
        self.session = rg.RemoteSession(client=self.fake, chunk_size=1024)
        self.token = 'test-token-123'
        self.handler_cls = rg.make_handler(self.session, self.token)

    def _req(self, method, path, body=None, headers=None):
        hdrs = dict(headers or {})
        if body is not None:
            hdrs.setdefault('Content-Length', str(len(body)))
        lines = [f'{method} {path} HTTP/1.1', 'Host: 127.0.0.1']
        for k, v in hdrs.items():
            lines.append(f'{k}: {v}')
        raw = ('\r\n'.join(lines) + '\r\n\r\n').encode('ascii') + (body or b'')
        sock = _FakeSocket(raw)
        self.handler_cls(sock, ('127.0.0.1', 0), None)
        resp_raw = sock._wfile.getvalue()
        head, _, resp_body = resp_raw.partition(b'\r\n\r\n')
        head_lines = head.decode('iso-8859-1').split('\r\n')
        status = int(head_lines[0].split(' ', 2)[1])
        resp_hdrs = {}
        for line in head_lines[1:]:
            if ':' in line:
                k, v = line.split(':', 1)
                resp_hdrs[k.strip()] = v.strip()
        return status, resp_hdrs, resp_body

    def test_endpoints_and_token_guard(self):
        status, _, html = self._req('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'Nikon Z30', html)

        # Missing token rejected on API
        status, _, _ = self._req('GET', '/api/status')
        self.assertEqual(status, 403)

        hdrs = {'X-Z30-Token': self.token}
        status, _, body = self._req('GET', '/api/status', headers=hdrs)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['transport'], 'FakeZ30')

        status, resp_hdrs, png = self._req('GET', '/api/frame.png', headers=hdrs)
        self.assertEqual(status, 200)
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(resp_hdrs.get('X-Canvas-Ptr'), '0xc4000000')

        status, _, body = self._req('GET', '/api/log', headers=hdrs)
        self.assertEqual(status, 200)
        self.assertIn('WL.PATCH S=01', json.loads(body)['text'])

        payload = b'WLCP' + b'\x55' * 1500
        status, _, body = self._req(
            'POST',
            '/api/push?target=test-pat&hotload=1',
            body=payload,
            headers={**hdrs, 'Content-Type': 'application/octet-stream'},
        )
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data['push']['size'], len(payload))
        self.assertEqual(data['load_patch']['status'], 1)
        self.assertEqual(self.fake.uploads[7], payload)

        # Remote input endpoint (0x9FFC)
        status, _, body = self._req(
            'POST',
            '/api/input',
            body=json.dumps({'action': 'right'}).encode('utf-8'),
            headers={**hdrs, 'Content-Type': 'application/json'},
        )
        self.assertEqual(status, 200)
        inp = json.loads(body)
        self.assertEqual(inp['action'], 'right')
        self.assertEqual(inp['action_id'], pr.ACTION_IDS['right'])
        self.assertEqual(inp['result'], pr.RESULT_APPLIED)
        self.assertEqual(len(self.fake.remote_calls), 1)

        # Disallowed action rejected with 400
        status, _, _ = self._req(
            'POST',
            '/api/input',
            body=json.dumps({'action': 'shutter'}).encode('utf-8'),
            headers={**hdrs, 'Content-Type': 'application/json'},
        )
        self.assertEqual(status, 400)


if __name__ == '__main__':
    unittest.main()
