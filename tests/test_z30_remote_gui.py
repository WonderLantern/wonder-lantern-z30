# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline tests for tools/z30_remote_gui.py HTTP endpoints and security guards."""

import binascii
import io
import base64
import json
import sys
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

from tests.test_ptp_remote_client import FakePtpClient
from z30_extensions import card
from z30_extensions.features.research import ptp_remote as pr
import ptp_remote_client as rc
import z30_remote_gui as rg


def _make_valid_wlcp(resident_id=0x6926A9DF) -> bytes:
    body = card.SECTION.pack(card.TAIL, card.REQUIRED, 4) + b'\x00\x00\x00\x00'
    crc = binascii.crc32(body) & 0xFFFFFFFF
    return card.HEADER.pack(card.MAGIC, card.FORMAT, resident_id, card.LINK_BASE, len(body), crc) + body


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
        self.session = rc.RemoteSession(client=self.fake, chunk_size=1024)
        self.token = 'test-token-123'
        self.handler_cls = rg.make_handler(self.session, self.token)

    def _req(self, method, path, body=None, headers=None, content_length_override=None):
        hdrs = dict(headers or {})
        if content_length_override is not None:
            hdrs['Content-Length'] = str(content_length_override)
        elif body is not None:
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

    def test_index_and_token_enforcement(self):
        status, _, html = self._req('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'Nikon Z30', html)
        self.assertIn(self.token.encode('ascii'), html)

        # Missing token rejected on ALL /api/* endpoints including /api/frame.png
        for path in ('/api/status', '/api/log', '/api/frame.png'):
            status, _, _ = self._req('GET', path)
            self.assertEqual(status, 403, path)

        hdrs = {'X-Z30-Token': self.token}
        status, _, body = self._req('GET', '/api/status', headers=hdrs)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['transport'], 'FakeZ30')

        # Frame accepted with header token OR query token
        status, resp_hdrs, png = self._req('GET', '/api/frame.png', headers=hdrs)
        self.assertEqual(status, 200)
        self.assertTrue(png.startswith(b'\x89PNG\r\n\x1a\n'))
        self.assertEqual(resp_hdrs.get('X-Canvas-Ptr'), '0xc4000000')

        status, _, png2 = self._req('GET', f'/api/frame.png?token={self.token}')
        self.assertEqual(status, 200)
        self.assertTrue(png2.startswith(b'\x89PNG\r\n\x1a\n'))

        # Wrong query token rejected
        status, _, _ = self._req('GET', '/api/frame.png?token=wrong')
        self.assertEqual(status, 403)

    def test_cli_screenshot_reuses_live_module_without_loading(self):
        self.fake.loaded = True
        with tempfile.TemporaryDirectory() as tmp, patch.object(rc, 'RemoteSession', return_value=self.session):
            path = Path(tmp) / 'frame.png'
            with patch('sys.stdout', new_callable=io.StringIO) as out:
                rg.main(['--screenshot', str(path)])
            self.assertIn('UIFrame', out.getvalue())
            self.assertEqual(path.read_bytes(), rc.encode_rgba_png(self.fake.canvas))
        self.assertFalse(self.fake.uploads)
        self.assertEqual(self.fake.load_patch_calls, 0)

    def test_cli_layer_and_legacy_web_fallback(self):
        self.fake.loaded = True
        self.session._remote_loaded = {'already_enabled': True}
        headers = {'X-Z30-Token': self.token}
        with patch.object(self.fake, 'read_data', wraps=self.fake.read_data) as read:
            for _ in range(2):
                status, reply, _ = self._req('GET', '/api/frame.png', headers=headers)
                self.assertEqual((status, reply['X-Z30-Overlay']), (200, 'ui'))
            self.assertEqual(sum(c.args == (rc.ui.OP, (rc.ui.GRAPHICS,)) for c in read.call_args_list), 1)
        self.fake.graphics[rc.ui.GR1] = struct.pack('<4I', rc.ui.GR_MAGIC, 0, 0, 0x2130)
        with tempfile.TemporaryDirectory() as tmp, patch.object(rc, 'RemoteSession', return_value=self.session):
            path = Path(tmp) / 'gr1.png'
            with patch('sys.stdout', new_callable=io.StringIO) as out:
                rg.main(['--layer', 'gr1', str(path)])
            self.assertEqual(json.loads(out.getvalue())['gr1_mask'], 0)
            self.assertEqual(path.read_bytes(), rc.encode_rgba_png(bytes(rc.UI_CANVAS_BYTES)))
        self.assertFalse(self.fake.uploads)
        self.assertFalse(self.fake.remote_calls)

    def test_native_graphics_over_playback_and_fallback(self):
        self.fake.loaded = True
        self.fake.playback_planes = bytes([128]) * (2 * rc.ui.PLANE_SIZE)
        self.fake.canvas = bytes(rc.UI_CANVAS_BYTES)
        self.session._playback_active = True
        header = struct.pack('<4I', rc.ui.GR_MAGIC, 1, 32, 0x2130)
        lower = struct.pack('<4H', 4, 1, 0, 0) + bytes([16, 16, 128, 128] * 2 + [255] * 4)
        upper = struct.pack('<4H', 4, 1, 4, 0) + bytes([235, 235, 128, 128] * 2 + [255] * 4)
        self.fake.graphics = {rc.ui.GRAPHICS: header + lower + upper}

        def frame():
            return self._req('GET', '/api/frame.png', headers={'X-Z30-Token': self.token})

        with patch.object(self.fake, 'read_data', wraps=self.fake.read_data) as read:
            status, headers, png = frame()
            self.assertEqual(status, 200)
            self.assertEqual(headers['X-Z30-Overlay'], 'graphics')
            self.assertEqual(
                [c.args for c in read.call_args_list], [(rc.ui.OP, (rc.ui.GRAPHICS,)), (rc.ui.OP, (rc.ui.PLAYBACK,))]
            )
            pixels = (
                bytes([0, 0, 0, 255]) * 4 + bytes([255] * 16) + bytes([128, 128, 128, 255]) * (rc.ui.PLANE_SIZE - 8)
            )
            self.assertEqual(png, rc.encode_rgba_png(pixels))
        self.fake.graphics.clear()
        self.assertEqual(frame()[1]['X-Z30-Overlay'], 'ui')

    def test_web_and_cli_playback_overlay(self):
        self.fake.loaded = True
        self.fake.canvas = bytes([255, 255, 0, 255]) + bytes(rc.UI_CANVAS_BYTES - 4)
        self.fake.playback_planes = bytes([128]) * (2 * rc.ui.PLANE_SIZE)
        expected = rc.encode_rgba_png(bytes([255, 255, 0, 255]) + bytes([128, 128, 128, 255]) * (rc.ui.PLANE_SIZE - 1))
        headers = {'X-Z30-Token': self.token, 'Content-Type': 'application/json'}
        self.session.start_liveview()
        with patch.object(rc.time, 'sleep'):
            for live in (False, True):
                status, _, data = self._req('POST', '/api/input', body=b'{"action":"playback"}', headers=headers)
                self.assertEqual(status, 200)
                self.assertIs(json.loads(data)['liveview'], live)
                if not live:
                    self.assertEqual(self._req('GET', '/api/frame.png', headers=headers)[2], expected)
        with tempfile.TemporaryDirectory() as tmp, patch.object(rc, 'RemoteSession', return_value=self.session):
            path = Path(tmp) / 'index.png'
            with patch('sys.stdout', new_callable=io.StringIO):
                rg.main(['--playback-shot', str(path)])
            self.assertEqual(path.read_bytes(), expected)
        self.assertFalse(self.fake.uploads)
        self.assertEqual(self.fake.load_patch_calls, 0)

    def test_trust_prompt_uses_exception_type(self):
        headers = {'X-Z30-Token': self.token}
        self.session.reconnect = lambda: self.fake.name
        for exc, expected in [(rc.PreparedCardRequired('hidden'), True), (RuntimeError('无法核对 TEST.PAT'), False)]:
            with patch.object(self.session, 'enable_remote', side_effect=exc):
                _, _, body = self._req('POST', '/api/reconnect', headers=headers)
                self.assertEqual(json.loads(body)['needs_trust'], expected)

    def test_connect_reuses_bundle_without_writes_or_keys(self):
        self.session.reconnect = lambda: self.fake.name
        headers = {'X-Z30-Token': self.token}

        def connect():
            status, _, body = self._req('POST', '/api/reconnect', headers=headers)
            self.assertEqual(status, 200)
            return json.loads(body)

        self.assertFalse(connect()['ready'])
        self.assertEqual(self.fake.load_patch_calls, 0)
        self.assertEqual(self._req('POST', '/api/auto-load')[0], 403)

        def trust(value):
            return self._req('POST', '/api/auto-load', headers={**headers, 'X-Z30-Auto-Load': value})[0]

        self.assertEqual(trust('bad'), 400)
        self.assertEqual(trust('on'), 200)
        result = connect()
        self.assertTrue(result['ready'])
        self.assertEqual(base64.b64decode(result['preview']), rc.encode_rgba_png(self.fake.canvas))
        # Warm connections should only transfer one frame, even if WL.LOG is unavailable.
        original_log = self.fake.wl_log
        self.fake.wl_log = b''
        reused = connect()
        self.fake.wl_log = original_log
        self.assertTrue(reused['already_enabled'])
        self.assertEqual(result['preview'], reused['preview'])
        self.assertEqual(self.fake.load_patch_calls, 1)
        self.assertFalse(self.fake.uploads)
        self.assertFalse(self.fake.remote_calls)
        status, hdrs, data = self._req('GET', '/api/frame.png', headers=headers)
        self.assertEqual(status, 200)
        self.assertNotIn('X-Canvas-Ptr', hdrs)
        self.assertEqual(data, rc.encode_rgba_png(self.fake.canvas))
        self.fake.loaded = False
        self.session._remote_loaded = None
        self.assertFalse(connect()['already_enabled'])
        self.assertEqual(self.fake.load_patch_calls, 2)
        self.assertEqual(trust('off'), 200)
        self.fake.loaded = False
        self.session._remote_loaded = None
        self.assertFalse(connect()['ready'])
        self.assertEqual(self.fake.load_patch_calls, 2)

    def test_upload_target_scope_truncation_and_wlcp_validation(self):
        hdrs = {'X-Z30-Token': self.token, 'Content-Type': 'application/octet-stream'}
        valid_wlcp = _make_valid_wlcp()

        # Disallowed targets rejected with 403
        for bad_target in ('eg-bin', 'test-pat', 'zimage', 'autorun', ''):
            status, _, _ = self._req('POST', f'/api/push?target={bad_target}', body=valid_wlcp, headers=hdrs)
            self.assertEqual(status, 403, bad_target)
        self.assertEqual(self.fake.uploads, {})

        # Truncated upload rejected with 400 before touching camera
        status, _, body = self._req(
            'POST',
            '/api/push?target=wl-patch',
            body=valid_wlcp[:10],
            headers=hdrs,
            content_length_override=len(valid_wlcp),
        )
        self.assertEqual(status, 400)
        self.assertIn('Truncated', json.loads(body)['error'])
        self.assertEqual(self.fake.uploads, {})

        # Non-WLCP garbage rejected with 400
        status, _, _ = self._req('POST', '/api/push?target=wl-patch', body=b'NOT_A_PATCH' * 8, headers=hdrs)
        self.assertEqual(status, 400)
        self.assertEqual(self.fake.uploads, {})

        # Mismatched resident ID rejected with 400 even when --resident-id override is set
        wrong_wlcp = _make_valid_wlcp(resident_id=0x11223344)
        self.session.resident_id = 0x11223344
        status, _, body = self._req('POST', '/api/push?target=wl-patch', body=wrong_wlcp, headers=hdrs)
        self.session.resident_id = None
        self.assertEqual(status, 400)
        self.assertIn('does not match', json.loads(body)['error'])
        self.assertEqual(self.fake.uploads, {})

        # Universal resident_id=0 patch accepted
        univ_wlcp = _make_valid_wlcp(resident_id=0)
        status, _, _ = self._req('POST', '/api/push?target=wl-patch', body=univ_wlcp, headers=hdrs)
        self.assertEqual(status, 200)
        self.assertEqual(self.fake.uploads[0], univ_wlcp)

        # Valid matching WL.PATCH succeeds
        status, _, body = self._req('POST', '/api/push?target=wl-patch', body=valid_wlcp, headers=hdrs)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual(data['push']['size'], len(valid_wlcp))
        self.assertEqual(self.fake.uploads[0], valid_wlcp)

    def test_remote_input_and_enable_remote_error_propagation(self):
        hdrs = {'X-Z30-Token': self.token, 'Content-Type': 'application/json'}

        status, trace, body = self._req(
            'POST', '/api/input', body=json.dumps({'action': 'right'}).encode(), headers=hdrs
        )
        self.assertEqual(status, 200)
        self.assertIn('0x9FFC', trace['X-Z30-Commands'])
        self.assertGreater(int(trace['X-Z30-Sent-At']), 0)
        _, idle, _ = self._req('GET', '/api/status', headers=hdrs)
        self.assertNotIn('X-Z30-Commands', idle)
        inp = json.loads(body)
        self.assertEqual(inp['action'], 'right')
        self.assertEqual(inp['action_id'], pr.ACTION_IDS['right'])

        # Incomplete button execution returns 500
        self.fake.remote_synth_override = 1
        status, _, _ = self._req('POST', '/api/input', body=json.dumps({'action': 'ok'}).encode(), headers=hdrs)
        self.assertEqual(status, 500)
        self.fake.remote_synth_override = None

        # Disallowed action rejected with 400
        status, _, _ = self._req('POST', '/api/input', body=json.dumps({'action': 'shutter'}).encode(), headers=hdrs)
        self.assertEqual(status, 400)

        # Hot-load loader rejection returns 500 (never falsely reports ready)
        self.session.prepared_test_pat = True
        self.fake.load_patch_status = 0x0D
        status, _, body = self._req('POST', '/api/enable-remote', headers={'X-Z30-Token': self.token})
        self.assertEqual(status, 500)
        self.assertIn('0x0d', json.loads(body)['error'])

        # Explicit disconnect closes active client and reports idle state
        status, _, body = self._req('POST', '/api/disconnect', headers={'X-Z30-Token': self.token})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['state'], 'idle')
        self.assertEqual(self.fake.closed, 1)
        status, _, body = self._req('GET', '/api/status', headers={'X-Z30-Token': self.token})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['state'], 'idle')

    def test_liveview_http_endpoints(self):
        hdrs = {'X-Z30-Token': self.token}
        status, _, body = self._req('POST', '/api/liveview', headers={**hdrs, 'X-Z30-LiveView': 'on'})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['liveview'])

        status, resp_hdrs, body = self._req('GET', '/api/liveview.jpg', headers=hdrs)
        self.assertEqual(status, 200)
        self.assertEqual(resp_hdrs.get('Content-Type'), 'image/jpeg')
        self.assertEqual(body, self.fake.lv_jpeg)

        self.fake.lv_in_menu = True
        status, _, _ = self._req('GET', '/api/liveview.jpg', headers=hdrs)
        self.assertEqual(status, 204)
        self.fake.lv_in_menu = False

        status, _, body = self._req('POST', '/api/liveview', headers={**hdrs, 'X-Z30-LiveView': 'off'})
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)['liveview'])

    def test_touch_http_endpoint(self):
        hdrs = {'X-Z30-Token': self.token, 'Content-Type': 'application/json'}
        status, _, body = self._req('POST', '/api/touch', body=json.dumps({'x': 680, 'y': 155}).encode(), headers=hdrs)
        self.assertEqual(status, 200)
        data = json.loads(body)
        self.assertEqual((data['x'], data['y']), (680, 155))
        self.assertEqual([(x, y, c) for _s, x, y, c in self.fake.touch_calls], [(680, 155, 1), (680, 155, 0)])

        for bad in ({'x': 720, 'y': 10}, {'x': -1, 'y': 10}, {'x': 'a', 'y': 10}, {'x': True, 'y': 10}):
            status, _, _ = self._req('POST', '/api/touch', body=json.dumps(bad).encode(), headers=hdrs)
            self.assertEqual(status, 400, bad)

    def test_reboot_http_endpoint(self):
        hdrs = {'X-Z30-Token': self.token, 'Content-Type': 'application/json'}
        for bad in ({'delay_sec': 5}, {'delay_sec': 31}, {'delay_sec': True}, {'delay_sec': '8'}):
            status, _, _ = self._req('POST', '/api/reboot', body=json.dumps(bad).encode(), headers=hdrs)
            self.assertEqual(status, 400, bad)
        self.assertEqual(self.fake.reboot_calls, [])

        status, _, body = self._req('POST', '/api/reboot', body=json.dumps({'delay_sec': 8}).encode(), headers=hdrs)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {'rebooting': True, 'delay_sec': 8})
        self.assertEqual(self.fake.reboot_calls, [8])

    def test_selector_endpoint(self):
        self.assertEqual(self._req('POST', '/api/mode')[0], 403)
        for mode, expected in [('bad', 400), ('video', 200), ('photo', 200), ('body', 200)]:
            status, _, body = self._req('POST', '/api/mode', headers={'X-Z30-Token': self.token, 'X-Z30-Mode': mode})
            self.assertEqual(status, expected)
            if status == 200:
                self.assertEqual(json.loads(body)['mode'], mode)

    def test_capture_record_and_media_http_endpoints(self):
        hdrs = {'X-Z30-Token': self.token, 'Content-Type': 'application/json'}
        status, _, body = self._req('POST', '/api/capture', body=json.dumps({'af': False}).encode(), headers=hdrs)
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['captured'])

        status, _, body = self._req('POST', '/api/record', headers={'X-Z30-Token': self.token, 'X-Z30-Record': 'start'})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)['recording'])
        status, _, body = self._req('POST', '/api/record', headers={'X-Z30-Token': self.token, 'X-Z30-Record': 'stop'})
        self.assertEqual(status, 200)
        self.assertFalse(json.loads(body)['recording'])

        status, resp_hdrs, body = self._req('GET', '/api/media/latest', headers={'X-Z30-Token': self.token})
        self.assertEqual(status, 200)
        self.assertIn('DSC_0002.MOV', resp_hdrs.get('Content-Disposition', ''))
        self.assertEqual(body, self.fake.media_objects[0x20000002][1])

        status, _, _ = self._req('GET', '/api/media/latest-thumb')
        self.assertEqual(status, 403)
        status, resp_hdrs, body = self._req('GET', '/api/media/latest-thumb', headers={'X-Z30-Token': self.token})
        self.assertEqual(status, 200)
        self.assertEqual(resp_hdrs.get('Content-Type'), 'image/jpeg')
        self.assertEqual(resp_hdrs.get('X-Media-Filename'), 'DSC_0002.MOV')
        self.assertEqual(body, self.fake.lv_jpeg)


if __name__ == '__main__':
    unittest.main()
