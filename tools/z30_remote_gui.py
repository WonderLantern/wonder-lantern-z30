# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Local Web GUI and CLI entry point for Nikon Z30 USB/Wi-Fi remote debugging.

Usage:
  python tools/z30_remote_gui.py                      # start Web GUI on 127.0.0.1:8768
  python tools/z30_remote_gui.py --ip 192.168.1.136   # use Wi-Fi PTP/IP instead of USB
  python tools/z30_remote_gui.py --screenshot ui.png  # one-shot UI screenshot
  python tools/z30_remote_gui.py --layer graphics overlay.png  # LCD graphics without the underlying picture
  python tools/z30_remote_gui.py --log                # print A:\\Z30\\WL.LOG
  python tools/z30_remote_gui.py --enable-remote      # reuse or load a verified TEST.PAT
  python tools/z30_remote_gui.py --key menu           # send one whitelisted remote action
  python tools/z30_remote_gui.py --script "enable,menu,wait:300,shot:/tmp/m.png,menu"
"""

import argparse
import base64
import http.server
import json
import secrets
import sys
import time
import urllib.parse
import webbrowser
from pathlib import Path

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import ptp_remote_client as rc

HTML_PATH = Path(__file__).resolve().with_name('z30_remote_gui.html')
WEB_ALLOWED_TARGETS = frozenset({'wl-patch'})


def load_page_html(token: str) -> bytes:
    return HTML_PATH.read_text(encoding='utf-8').replace('__TOKEN__', token).encode('utf-8')


def _read_exact_body(rfile, length: int) -> bytes:
    """Read exactly `length` bytes from the HTTP request body; reject truncated uploads."""
    chunks = []
    remaining = length
    while remaining > 0:
        part = rfile.read(remaining)
        if not part:
            break
        chunks.append(part)
        remaining -= len(part)
    data = b''.join(chunks)
    if len(data) != length:
        raise ValueError(f'Truncated upload: expected {length} bytes, received {len(data)}')
    return data


def make_handler(session: rc.RemoteSession, token: str):
    page_bytes = load_page_html(token)

    class Handler(http.server.BaseHTTPRequestHandler):
        def handle_one_request(self):
            # A polling request can overlap a button press on another HTTP thread.
            session.command_trace.events = {}
            try:
                super().handle_one_request()
            finally:
                del session.command_trace.events

        def end_headers(self):
            events = session.command_trace.events
            if events:
                self.send_header('X-Z30-Sent-At', str(next(iter(events.values()))))
                self.send_header('X-Z30-Commands', ' '.join(f'0x{op:04X}' for op in events))
            super().end_headers()

        def log_message(self, fmt, *args):
            return

        def _valid_token(self, parsed_query: str = '') -> bool:
            header_tok = self.headers.get('X-Z30-Token')
            if header_tok is not None and secrets.compare_digest(header_tok, token):
                return True
            if parsed_query:
                qs = urllib.parse.parse_qs(parsed_query)
                q_tok = qs.get('token', [''])[0]
                if q_tok and secrets.compare_digest(q_tok, token):
                    return True
            return False

        def _require_token(self, *, allow_query: bool = False, query: str = '') -> bool:
            if not self._valid_token(query if allow_query else ''):
                self._send_json(403, {'error': 'Invalid or missing X-Z30-Token'})
                return False
            return True

        def _send_json(self, code: int, obj: dict):
            body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == '/':
                self.send_response(200)
                self.send_header('Content-Type', 'text/html; charset=utf-8')
                self.send_header('Content-Length', str(len(page_bytes)))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(page_bytes)
                return

            if parsed.path == '/api/status':
                if not self._require_token():
                    return
                self._send_json(
                    200,
                    {
                        'state': session.connection_state(),
                        'transport': session.transport_name(),
                        'auto_load': session.prepared_test_pat or session.trusted_resident is not None,
                        'liveview': session.liveview_active(),
                        'recording': session.recording_active(),
                        'mode': session.mode(),
                    },
                )
                return

            if parsed.path == '/api/media/latest-thumb':
                if not self._require_token(allow_query=True, query=parsed.query):
                    return
                try:
                    info = session.get_latest_thumb(None)
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                jpg = info['data']
                self.send_response(200)
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('Content-Length', str(len(jpg)))
                self.send_header('X-Media-Filename', info['filename'])
                self.send_header('X-Media-Size', str(info['size']))
                self.send_header('X-Media-Handle', f'{info["handle"]:#x}')
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(jpg)
                return

            if parsed.path == '/api/media/latest':
                if not self._require_token(allow_query=True, query=parsed.query):
                    return
                try:
                    items = session.pull_latest_media(None, count=1)
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                item = items[0]
                blob = item['data']
                fname = item['filename']
                ext = Path(fname).suffix.lower()
                ctype = {
                    '.jpg': 'image/jpeg',
                    '.jpeg': 'image/jpeg',
                    '.mov': 'video/quicktime',
                    '.mp4': 'video/mp4',
                }.get(ext, 'application/octet-stream')
                self.send_response(200)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(blob)))
                self.send_header('Content-Disposition', f'attachment; filename="{fname}"')
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                self.wfile.write(blob)
                return

            if parsed.path == '/api/liveview.jpg':
                if not self._require_token(allow_query=True, query=parsed.query):
                    return
                t0 = time.monotonic()
                try:
                    jpg = session.capture_liveview_jpeg()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                if jpg is None:
                    self.send_response(204)
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    return
                ms = int((time.monotonic() - t0) * 1000)
                self.send_response(200)
                self.send_header('Content-Type', 'image/jpeg')
                self.send_header('Content-Length', str(len(jpg)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Elapsed-Ms', str(ms))
                self.end_headers()
                self.wfile.write(jpg)
                return

            if parsed.path == '/api/frame.png':
                if not self._require_token(allow_query=True, query=parsed.query):
                    return
                t0 = time.monotonic()
                try:
                    png, ptr, source = session.capture_display_png()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                ms = int((time.monotonic() - t0) * 1000)
                self.send_response(200)
                self.send_header('Content-Type', 'image/png')
                self.send_header('Content-Length', str(len(png)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Z30-Overlay', source)
                if ptr is not None:
                    self.send_header('X-Canvas-Ptr', f'{ptr:#010x}')
                self.send_header('X-Elapsed-Ms', str(ms))
                self.end_headers()
                self.wfile.write(png)
                return

            if parsed.path == '/api/log':
                if not self._require_token():
                    return
                try:
                    text = session.read_wl_log()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, {'text': text})
                return

            self._send_json(404, {'error': 'Not found'})

        def do_POST(self):
            if not self._require_token():
                return
            parsed = urllib.parse.urlparse(self.path)

            if parsed.path == '/api/auto-load':
                value = self.headers.get('X-Z30-Auto-Load')
                if value not in ('on', 'off'):
                    self._send_json(400, {'error': 'Expected on or off'})
                    return
                try:
                    session.trust_prepared_card(value == 'on')
                except (RuntimeError, ValueError, OSError, EOFError) as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, {'auto_load': value == 'on'})
                return

            if parsed.path == '/api/liveview':
                value = self.headers.get('X-Z30-LiveView')
                if value not in ('on', 'off'):
                    self._send_json(400, {'error': 'Expected on or off'})
                    return
                try:
                    info = session.start_liveview() if value == 'on' else session.stop_liveview()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, info)
                return

            if parsed.path == '/api/disconnect':
                try:
                    session.disconnect()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, {'state': 'idle', 'transport': '未连接'})
                return

            if parsed.path == '/api/reconnect':
                try:
                    name = session.reconnect()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                try:
                    info = session.enable_remote(include_frame=True)
                except (RuntimeError, ValueError, OSError) as exc:
                    msg = str(exc)
                    needs_trust = isinstance(exc, rc.PreparedCardRequired)
                    self._send_json(
                        200, {'transport': name, 'ready': False, 'needs_trust': needs_trust, 'warning': msg}
                    )
                    return
                # Display the probe itself instead of a second 1.38 MB USB transfer.
                png = rc.encode_rgba_png(info.pop('frame'))
                self._send_json(
                    200, {'transport': name, 'ready': True, 'preview': base64.b64encode(png).decode('ascii'), **info}
                )
                return

            if parsed.path == '/api/push':
                qs = urllib.parse.parse_qs(parsed.query)
                target = qs.get('target', [''])[0]
                if target not in WEB_ALLOWED_TARGETS:
                    self._send_json(403, {'error': f'Target not permitted via Web GUI: {target!r}'})
                    return
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                except ValueError:
                    self._send_json(400, {'error': 'Invalid Content-Length'})
                    return
                if length <= 0 or length > rc.MAX_UPLOAD_BYTES:
                    self._send_json(400, {'error': f'Invalid payload size: {length}'})
                    return
                try:
                    payload = _read_exact_body(self.rfile, length)
                    result = session.push_wl_patch(payload)
                except ValueError as exc:
                    self._send_json(400, {'error': str(exc)})
                    return
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, result)
                return

            if parsed.path == '/api/enable-remote':
                try:
                    info = session.enable_remote()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, info)
                return

            if parsed.path == '/api/input':
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                except ValueError:
                    self._send_json(400, {'error': 'Invalid Content-Length'})
                    return
                if length <= 0 or length > 4096:
                    self._send_json(400, {'error': 'Invalid JSON body size'})
                    return
                try:
                    raw = _read_exact_body(self.rfile, length)
                    body = json.loads(raw.decode('utf-8'))
                    action = body.get('action', '')
                except Exception as exc:
                    self._send_json(400, {'error': f'Invalid JSON payload: {exc}'})
                    return
                if action not in rc.ACTION_META:
                    self._send_json(400, {'error': f'Unsupported action: {action!r}'})
                    return
                try:
                    info = session.send_remote_action(action)
                    info['liveview'] = session.liveview_active()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, info)
                return

            if parsed.path == '/api/touch':
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                except ValueError:
                    self._send_json(400, {'error': 'Invalid Content-Length'})
                    return
                if length <= 0 or length > 4096:
                    self._send_json(400, {'error': 'Invalid JSON body size'})
                    return
                try:
                    raw = _read_exact_body(self.rfile, length)
                    body = json.loads(raw.decode('utf-8'))
                    x = body.get('x')
                    y = body.get('y')
                except Exception as exc:
                    self._send_json(400, {'error': f'Invalid JSON payload: {exc}'})
                    return
                if (
                    not isinstance(x, int)
                    or not isinstance(y, int)
                    or isinstance(x, bool)
                    or isinstance(y, bool)
                    or not (0 <= x < rc.UI_WIDTH and 0 <= y < rc.UI_HEIGHT)
                ):
                    self._send_json(400, {'error': f'Invalid touch coordinates: ({x!r}, {y!r})'})
                    return
                try:
                    info = session.send_touch_tap(x, y)
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, info)
                return

            if parsed.path == '/api/reboot':
                delay_sec = rc.pr.REBOOT_DEFAULT_SEC
                length_hdr = self.headers.get('Content-Length')
                if length_hdr:
                    try:
                        length = int(length_hdr)
                    except ValueError:
                        self._send_json(400, {'error': 'Invalid Content-Length'})
                        return
                    if length < 0 or length > 4096:
                        self._send_json(400, {'error': 'Invalid JSON body size'})
                        return
                    if length > 0:
                        try:
                            raw = _read_exact_body(self.rfile, length)
                            body = json.loads(raw.decode('utf-8'))
                            if 'delay_sec' in body:
                                delay_sec = body['delay_sec']
                        except Exception as exc:
                            self._send_json(400, {'error': f'Invalid JSON payload: {exc}'})
                            return
                if (
                    not isinstance(delay_sec, int)
                    or isinstance(delay_sec, bool)
                    or not (rc.pr.REBOOT_MIN_SEC <= delay_sec <= rc.pr.REBOOT_MAX_SEC)
                ):
                    self._send_json(400, {'error': f'Invalid delay_sec: {delay_sec!r}'})
                    return
                try:
                    info = session.soft_reboot(delay_sec)
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, info)
                return

            if parsed.path == '/api/mode':
                try:
                    info = session.set_mode(self.headers.get('X-Z30-Mode'))
                except ValueError as exc:
                    self._send_json(400, {'error': str(exc)})
                    return
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, info)
                return

            test = self.headers.get('X-Z30-Test') == 'cleanup'
            if parsed.path == '/api/capture':
                af = False
                length_hdr = self.headers.get('Content-Length')
                if length_hdr:
                    try:
                        length = int(length_hdr)
                    except ValueError:
                        self._send_json(400, {'error': 'Invalid Content-Length'})
                        return
                    if 0 < length <= 4096:
                        try:
                            body = json.loads(_read_exact_body(self.rfile, length).decode('utf-8'))
                            af = bool(body.get('af', False))
                        except Exception as exc:
                            self._send_json(400, {'error': f'Invalid JSON payload: {exc}'})
                            return
                try:
                    info = session.capture_photo(af=af, test=test)
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, info)
                return

            if parsed.path == '/api/record':
                action = self.headers.get('X-Z30-Record')
                if action not in ('start', 'stop'):
                    self._send_json(400, {'error': 'Expected start or stop'})
                    return
                try:
                    info = session.start_recording(test=test) if action == 'start' else session.stop_recording()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, info)
                return

            self._send_json(404, {'error': 'Not found'})

    return Handler


def run_probe_input(session: rc.RemoteSession, interval: float = 0.15):
    """Read-only watch of the stock input ring at 0xC2008EA0."""
    print(f'Watching input ring {rc.INPUT_RING_ADDR:#010x} (Ctrl+C to stop)...')
    prev_idx = None
    prev_slot = None
    try:
        while True:
            idx, slot = session.read_latest_input()
            if idx != prev_idx or slot != prev_slot:
                ts = time.strftime('%H:%M:%S')
                print(f'[{ts}] slot={idx:02d}  {rc.format_input_diff(prev_slot, slot)}')
                prev_idx, prev_slot = idx, slot
            time.sleep(interval)
    except KeyboardInterrupt:
        print('\nStopped.')


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ip', help='Use Wi-Fi PTP/IP at this IP instead of USB')
    p.add_argument('--port', type=int, default=15740, help='PTP/IP TCP port (default 15740)')
    p.add_argument('--match', default='Z 30', help='USB device name substring')
    p.add_argument('--chunk', type=int, default=256 * 1024, help='Upload chunk size in bytes (must be > 0)')
    p.add_argument(
        '--prepared-test-pat',
        action='store_true',
        help='Trust a manually verified Z30/TEST.PAT when hidden by the camera (loads code on connect)',
    )
    p.add_argument('--source', type=Path, help='Stock Z_30_0120.bin path for one-click remote build')
    p.add_argument(
        '--resident-id',
        type=lambda s: int(s, 0),
        help='Require this resident ID for TEST.PAT (does not bypass WL.PATCH device checks)',
    )
    p.add_argument('--http-port', type=int, default=8768, help='Local Web GUI port (default 8768)')
    p.add_argument('--no-browser', action='store_true', help='Do not open browser automatically')
    shots = p.add_mutually_exclusive_group()
    shots.add_argument('--layer', nargs=2, metavar=('NAME', 'PATH'), help='Capture one layer: ' + ', '.join(rc.LAYERS))
    shots.add_argument('--playback-shot', type=Path, help='Capture the current playback index with UI, or UI alone')
    shots.add_argument('--screenshot', type=Path, help='One-shot UI screenshot to PNG file and exit')
    p.add_argument('--log', action='store_true', help='Print A:\\Z30\\WL.LOG and exit')
    p.add_argument('--enable-remote', action='store_true', help='Reuse or hot-load the prepared TEST.PAT and exit')
    p.add_argument('--key', choices=sorted(rc.ACTION_META), help='Send one remote action (0x9FFC) and exit')
    p.add_argument(
        '--capture', action='store_true', help='Trigger stock PTP photo capture to SD card (0x9207) and exit'
    )
    p.add_argument('--af', action='store_true', help='Use AF+Capture (0x9205) with --capture')
    p.add_argument(
        '--record', type=float, metavar='SECONDS', help='Record movie to SD card for SECONDS (0x920A/0x920B) and exit'
    )
    p.add_argument(
        '--liveview-shot',
        type=Path,
        metavar='PATH',
        help='Grab one viewfinder LiveView JPEG (0x9201/0x9203) to PATH and exit',
    )
    p.add_argument(
        '--thumb-latest',
        type=Path,
        metavar='PATH',
        help='Fetch the latest photo/video JPEG thumbnail (0x100A) to PATH and exit',
    )
    p.add_argument(
        '--pull-latest', type=Path, metavar='DIR', help='Download the latest photo/video from SD card into DIR and exit'
    )
    p.add_argument(
        '--reboot',
        action='store_true',
        help='Trigger a clean soft reboot (0x9FF0), wait for reconnect, and print new WL.LOG',
    )
    p.add_argument(
        '--reboot-delay',
        type=int,
        default=rc.pr.REBOOT_DEFAULT_SEC,
        help=f'Soft reboot wake delay in seconds ({rc.pr.REBOOT_MIN_SEC}..{rc.pr.REBOOT_MAX_SEC}, default {rc.pr.REBOOT_DEFAULT_SEC})',
    )
    p.add_argument(
        '--script',
        help='Run comma-separated steps in one session (e.g. "enable,back,wait:300,shot:01.png,right,wait:250,shot:02.png,back")',
    )
    p.add_argument('--probe-input', action='store_true', help='Watch 0xC2008EA0 input ring (read-only) and exit')
    p.add_argument('--mode', choices=['body', 'photo', 'video'], help='Temporary selector override for this command')
    p.add_argument('--test-cleanup', action='store_true', help='Verify and remove only new test captures')
    a = p.parse_args(argv)
    if a.layer and a.layer[0] not in rc.LAYERS:
        p.error('Unknown layer: ' + a.layer[0])
    if a.test_cleanup and not (a.capture or a.record is not None or a.script):
        p.error('--test-cleanup requires --capture, --record or --script')
    if a.chunk <= 0:
        p.error('--chunk must be a positive integer')

    prewarmer = None
    is_web_gui = not any(
        (
            a.mode,
            a.screenshot,
            a.playback_shot,
            a.layer,
            a.liveview_shot,
            a.thumb_latest,
            a.log,
            a.enable_remote,
            a.key,
            a.capture,
            a.record is not None,
            a.pull_latest,
            a.reboot,
            a.script,
            a.probe_input,
        )
    )
    if is_web_gui and sys.platform == 'darwin' and not a.ip:
        import ptp_icc

        prewarmer = ptp_icc.IccPrewarmer(match=a.match)
        prewarmer.start()

    session = rc.RemoteSession(
        ip=a.ip,
        port=a.port,
        match=a.match,
        chunk_size=a.chunk,
        source=a.source,
        prepared_test_pat=a.prepared_test_pat or bool(a.enable_remote or a.reboot or a.script),
        resident_id=a.resident_id,
        prewarmer=prewarmer,
    )
    try:
        if a.mode and a.script:
            a.script = f'{a.mode},{a.script}'
        elif a.mode:
            selected = session.set_mode(a.mode)
        if a.layer:
            print(json.dumps(session.capture_layer(a.layer[0], Path(a.layer[1]).expanduser()), ensure_ascii=False))
            return
        if a.screenshot or a.playback_shot:
            output = a.screenshot or a.playback_shot
            png, ptr = session.capture_screen_png(probe_fast=True, playback=bool(a.playback_shot))
            output.write_bytes(png)
            source = 'UIFrame' if ptr is None else f'canvas {ptr:#010x}'
            print(f'Saved {output} ({len(png)} bytes, {source})')
            return
        if a.liveview_shot:
            print(json.dumps(session.capture_liveview_shot(a.liveview_shot), ensure_ascii=False, indent=2))
            return
        if a.thumb_latest:
            print(json.dumps(session.get_latest_thumb(a.thumb_latest), ensure_ascii=False, indent=2))
            return
        if a.log:
            print(session.read_wl_log(), end='')
            return
        if a.enable_remote:
            print(json.dumps(session.enable_remote(), ensure_ascii=False, indent=2))
            return
        if a.key:
            print(json.dumps(session.send_remote_action(a.key), ensure_ascii=False))
            return
        if a.capture:
            print(json.dumps(session.capture_photo(af=a.af, test=a.test_cleanup), ensure_ascii=False))
            return
        if a.record is not None:
            print(json.dumps(session.record_movie(a.record, test=a.test_cleanup), ensure_ascii=False))
            return
        if a.pull_latest:
            print(json.dumps(session.pull_latest_media(a.pull_latest, count=1), ensure_ascii=False, indent=2))
            return
        if a.reboot:
            session.enable_remote()
            print(json.dumps(session.soft_reboot(a.reboot_delay, wait_reconnect=True), ensure_ascii=False, indent=2))
            return
        if a.script:
            print(json.dumps(rc.run_script(session, a.script, test=a.test_cleanup), ensure_ascii=False, indent=2))
            return
        if a.probe_input:
            run_probe_input(session)
            return

        if a.mode:
            print(json.dumps(selected))
            return
        token = secrets.token_hex(24)
        # WPD uses COM objects owned by the thread that opened the camera.
        # Keep USB requests and shutdown on that thread on Windows.
        handler = make_handler(session, token)
        server_type = http.server.ThreadingHTTPServer
        if sys.platform == 'win32' and not a.ip:
            handler.timeout = 3  # Bound idle speculative browser connections.
            server_type = http.server.HTTPServer
        server = server_type(('127.0.0.1', a.http_port), handler)
        url = f'http://127.0.0.1:{server.server_port}/'
        print(f'Nikon Z30 remote debug console: {url}')
        if not a.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print('\nServer stopped.')
        finally:
            server.server_close()
    finally:
        session.close()


if __name__ == '__main__':
    main()
