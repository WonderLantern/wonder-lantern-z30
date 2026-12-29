# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""PTP session client, PNG encoder, and batch runner for Z30 remote debugging.

Built on top of `tools/z30_ptp_xfer.py` (Windows WPD / macOS ImageCaptureCore /
Wi-Fi PTP/IP) and `src/z30_extensions/features/research/ptp_remote.py` (0x9FFC).
"""

import binascii
import math
import os
import re
import secrets
import struct
import sys
import threading
import time
import zlib
from contextlib import ExitStack
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = Path(__file__).resolve().parent
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from z30_extensions import card
from z30_extensions.container import extract_eg
from z30_extensions.features.card import debug_ptp as px
from z30_extensions.features.research import ptp_remote as pr, ptp_ui_frame as ui
import z30_ptp_xfer as xfer

# Stock Z30 C1.20 UI canvas & input ring addresses
UI_CANVAS_PTR_ADDR = ui.UI_CANVAS_PTR_ADDR
UI_WIDTH = 720
UI_HEIGHT = 480
UI_CANVAS_BYTES = UI_WIDTH * UI_HEIGHT * 4
DDR_LO = 0xC0000000
DDR_HI = 0xE0000000

INPUT_RING_ADDR = 0xC2008EA0
INPUT_RING_SLOTS = 16
INPUT_RING_STRIDE = 0x190
INPUT_RING_IDX_ADDR = 0xC182004C

READ_MEM_CHUNK = 0x40000
MAX_UPLOAD_BYTES = 16 * 1024 * 1024
LOADER_OK = 1

# Stock Nikon PTP LiveView & capture/movie/media operations
OP_GET_OBJECT_HANDLES = 0x1007
OP_GET_OBJECT_INFO = 0x1008
OP_GET_OBJECT = 0x1009
OP_GET_THUMB = 0x100A
OP_DELETE_OBJECT = 0x100B
OP_GET_PROPERTY = 0x1015
OP_SET_PROPERTY = 0x1016
OP_CONTROL_MODE = 0x90C2
OP_APPLICATION_MODE = 0x9435
PROP_SELECTOR = 0xD1A6
PROP_RECORD_PROHIBIT = 0xD0A4
OP_GET_PARTIAL_OBJECT = 0x101B
OP_AF_DRIVE = 0x90C1
OP_START_LIVEVIEW = 0x9201
OP_END_LIVEVIEW = 0x9202
OP_GET_LIVEVIEW_IMAGE = 0x9203
OP_AF_AND_CAPTURE_MEDIA = 0x9205
OP_CAPTURE_MEDIA = 0x9207
OP_START_MOVIE_REC = 0x920A
OP_END_MOVIE_REC = 0x920B
PTP_ACCESS_DENIED = 0x200F
PTP_DEVICE_BUSY = 0x2019
PTP_INVALID_STATUS = 0xA004
PTP_NOT_IN_LIVEVIEW = 0xA00B
MEDIA_EXTENSIONS = frozenset({'.JPG', '.JPEG', '.NEF', '.NRW', '.MOV', '.MP4'})
MEDIA_PARTIAL_CHUNK = 1024 * 1024

ACTION_META = {name: (idx + 1, kind) for idx, (name, kind, _off, _val, _act) in enumerate(pr.ACTIONS)}
_RESIDENT_ID_RE = re.compile(r'\bR=([0-9A-Fa-f]{8})\b')
_TRANSPORT_ERRORS = (OSError, EOFError, TimeoutError)


class PreparedCardRequired(RuntimeError):
    """The camera hides the Z30 directory, so the operator must confirm the card."""


def extract_liveview_jpeg(data: bytes) -> bytes | None:
    """Extract the embedded JPEG frame from a stock 0x9203 GetLiveViewImage payload."""
    if not data:
        return None
    start = data.find(b'\xff\xd8\xff')
    if start < 0:
        return None
    end = data.rfind(b'\xff\xd9')
    if end <= start:
        return None
    return data[start : end + 2]


LAYERS = ('liveview', 'playback', 'ui', 'image', 'gr0', 'gr1', 'graphics')
IMAGE_SURFACE_PTR = 0xC18200C0
GR_SELECTORS = {'gr0': ui.GR0, 'gr1': ui.GR1, 'graphics': ui.GRAPHICS}


def _decode_graphics(data, selector):
    """Reconstruct the LCD graphics only, without the underlying picture."""
    from PIL import Image

    if not 16 <= len(data) <= ui.SIZE:
        raise ValueError('Invalid graphics frame length')
    magic, gr0, gr1, priority = struct.unpack_from('<4I', data)
    if magic != ui.GR_MAGIC or (gr0 | gr1) > 0x3FF:
        raise ValueError('Invalid graphics frame header')
    if (selector == ui.GR0 and gr1) or (selector == ui.GR1 and gr0):
        raise ValueError('Unexpected graphics plane')
    # Match the limited-range YYUV422 + A8 model in tools/gr1_level_lab.py.
    # Stock overlap order is unverified. Preserve both masks and the priority
    # register for comparison against independent GR0/GR1 captures.
    result = Image.new('RGBA', (UI_WIDTH, UI_HEIGHT))
    offset = 16
    for mask in (gr0, gr1):
        for region in range(10):
            if not mask & (1 << region):
                continue
            if offset + 8 > len(data):
                raise ValueError('Missing graphics region')
            w, h, x, y = struct.unpack_from('<4H', data, offset)
            offset += 8
            count = w * h
            if not count or w % 4 or x + w > UI_WIDTH or y + h > UI_HEIGHT or offset + 3 * count > len(data):
                raise ValueError('Invalid graphics region')
            color = data[offset : offset + 2 * count]
            offset += 2 * count
            alpha = data[offset : offset + count]
            offset += count
            pixels = bytearray(3 * count)
            pixels[0::6], pixels[3::6] = color[0::4], color[1::4]
            pixels[1::6] = pixels[4::6] = color[2::4]
            pixels[2::6] = pixels[5::6] = color[3::4]
            tile = Image.frombytes('YCbCr', (w, h), bytes(pixels))
            tile = tile.point(_GR_LUT).convert('RGB')
            tile.putalpha(Image.frombytes('L', (w, h), alpha))
            result.alpha_composite(tile, (x, y))
    if offset != len(data):
        raise ValueError('Unexpected trailing graphics data')
    return result.tobytes(), {'gr0_mask': gr0, 'gr1_mask': gr1, 'priority': priority}


_GR_LUT = [round((v - 16) * 255 / 219) for v in range(256)] + [
    round((v - 128) * 255 / 224 + 128) for v in range(256)
] * 2


def _playback_image(planes):
    from PIL import Image

    size = (UI_WIDTH, UI_HEIGHT)
    pixels = bytearray(ui.PLANE_SIZE * 3)
    pixels[0::3] = planes[: ui.PLANE_SIZE]
    pixels[1::6] = pixels[4::6] = planes[ui.PLANE_SIZE :: 2]
    pixels[2::6] = pixels[5::6] = planes[ui.PLANE_SIZE + 1 :: 2]
    return Image.frombytes('YCbCr', size, bytes(pixels)).convert('RGBA')


def _compose_playback(rgba: bytes, planes: bytes) -> bytes:
    try:
        from PIL import Image
    except ImportError:
        return rgba
    base = _playback_image(planes)
    size = base.size
    return Image.alpha_composite(base, Image.frombytes('RGBA', size, rgba)).tobytes()


def encode_rgba_png(rgba: bytes, width: int = UI_WIDTH, height: int = UI_HEIGHT) -> bytes:
    """Encode packed RGBA8888 bytes into a valid PNG using Python stdlib only."""
    expected = width * height * 4
    if len(rgba) != expected:
        raise ValueError(f'Expected {expected} RGBA bytes for {width}x{height}, got {len(rgba)}')

    stride = width * 4
    raw = bytearray((stride + 1) * height)
    mv = memoryview(rgba)
    dst = 0
    for y in range(height):
        raw[dst] = 0
        raw[dst + 1 : dst + 1 + stride] = mv[y * stride : (y + 1) * stride]
        dst += stride + 1

    def chunk(tag: bytes, payload: bytes) -> bytes:
        crc = binascii.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack('>I', len(payload)) + tag + payload + struct.pack('>I', crc)

    ihdr = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=1)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', idat) + chunk(b'IEND', b'')


def parse_input_slot(raw: bytes) -> dict:
    """Decode one 0x190-byte entry from the stock input ring at 0xC2008EA0."""
    if len(raw) < 0x64:
        raise ValueError(f'Input slot too short: {len(raw)} bytes')
    (source,) = struct.unpack_from('<I', raw, 0x00)
    groups = []
    for g in range(4):
        down, prev, changed, pressed, released = struct.unpack_from('<5I', raw, 0x04 + g * 0x14)
        groups.append(
            {
                'group': g,
                'down': down,
                'prev': prev,
                'changed': changed,
                'pressed': pressed,
                'released': released,
            }
        )
    dials = list(struct.unpack_from('<4I', raw, 0x54))
    return {'source': source, 'groups': groups, 'dials': dials}


def format_input_diff(prev: dict | None, curr: dict) -> str:
    """Format human-readable changes between two parsed input ring slots."""
    parts = [f'src={curr["source"]:#010x}']
    for g in range(4):
        cg = curr['groups'][g]
        pg = prev['groups'][g] if prev else None
        if (pg is None and (cg['down'] or cg['changed'])) or (
            pg is not None and (cg['down'] != pg['down'] or cg['changed'] != pg['changed'])
        ):
            parts.append(
                f'g{g}(down={cg["down"]:#010x} chg={cg["changed"]:#010x} '
                f'prs={cg["pressed"]:#010x} rel={cg["released"]:#010x})'
            )
    if prev is None or curr['dials'] != prev['dials'] or any(curr['dials']):
        parts.append('dials=[' + ', '.join(f'{v:#010x}' for v in curr['dials']) + ']')
    return '  '.join(parts)


def parse_resident_id_from_log(log_text: str) -> int | None:
    """Extract resident loader ID (`R=6926A9DF`) from the latest entry in WL.LOG."""
    matches = _RESIDENT_ID_RE.findall(log_text or '')
    if not matches:
        return None
    return int(matches[-1], 16)


def find_stock_source(explicit: Path | None = None) -> Path:
    """Locate stock Z_30_0120.bin via explicit path, Z30_FIRMWARE env, or repo root."""
    if explicit is not None:
        if not explicit.is_file():
            raise FileNotFoundError(f'Stock firmware not found: {explicit}')
        return explicit
    env_path = os.environ.get('Z30_FIRMWARE')
    if env_path:
        candidate = Path(env_path)
        if candidate.is_file():
            return candidate
        raise FileNotFoundError(f'Z30_FIRMWARE points to missing file: {candidate}')
    default_path = ROOT / 'Z_30_0120.bin'
    if default_path.is_file():
        return default_path
    raise FileNotFoundError(
        f'Stock firmware Z_30_0120.bin not found at {default_path} (pass --source or set Z30_FIRMWARE)'
    )


def validate_wlcp_payload(data: bytes) -> dict:
    """Verify a WLCP card patch container before writing it to the camera."""
    try:
        parsed = card.parse(data)
    except Exception as exc:
        raise ValueError(f'Invalid WL.PATCH container: {exc}') from None
    return {
        'resident_id': f'{parsed.resident_id:#010x}',
        'resident_id_int': parsed.resident_id,
        'tail_bytes': len(parsed.tail),
        'edits': len(parsed.edits),
    }


def parse_script(spec: str) -> list[tuple]:
    """Validate and parse a full `--script` specification before executing any step."""
    raw_steps = [s.strip() for s in spec.split(',') if s.strip()]
    if not raw_steps:
        raise ValueError('Empty --script specification')
    parsed = []
    for raw in raw_steps:
        if raw == 'enable':
            parsed.append(('enable', None, raw))
        elif raw in ('photo', 'video', 'body'):
            parsed.append(('mode', raw, raw))
        elif raw == 'log':
            parsed.append(('log', None, raw))
        elif raw.startswith('wait:'):
            try:
                ms = int(raw.split(':', 1)[1])
            except ValueError:
                raise ValueError(f'Invalid wait duration: {raw!r}') from None
            if ms < 0 or ms > 30000:
                raise ValueError(f'wait ms out of range (0..30000): {ms}')
            parsed.append(('wait', ms, raw))
        elif raw.startswith('layer:'):
            name, _, path = raw[6:].partition(':')
            if name not in LAYERS or not path.strip():
                raise ValueError(f'Expected layer:<name>:<path>, got {raw!r}')
            parsed.append(('layer', (name, Path(path.strip()).expanduser()), raw))
        elif raw.startswith('shot:'):
            path_str = raw.split(':', 1)[1].strip()
            if not path_str:
                raise ValueError(f'Missing screenshot path in step: {raw!r}')
            parsed.append(('shot', Path(path_str).expanduser(), raw))
        elif raw.startswith('lv:'):
            path_str = raw.split(':', 1)[1].strip()
            if not path_str:
                raise ValueError(f'Missing liveview output path in step: {raw!r}')
            parsed.append(('lv', Path(path_str).expanduser(), raw))
        elif raw.startswith('thumb:'):
            path_str = raw.split(':', 1)[1].strip()
            if not path_str:
                raise ValueError(f'Missing thumbnail output path in step: {raw!r}')
            parsed.append(('thumb', Path(path_str).expanduser(), raw))
        elif raw in ('capture', 'af_capture'):
            parsed.append((raw, None, raw))
        elif raw.startswith('record:'):
            try:
                sec = float(raw.split(':', 1)[1])
            except ValueError:
                raise ValueError(f'Invalid record duration: {raw!r}') from None
            if not math.isfinite(sec) or not 0 < sec <= 120:
                raise ValueError(f'record seconds out of range (0..120]: {sec}')
            parsed.append(('record', sec, raw))
        elif raw.startswith('pull:'):
            out_str = raw.split(':', 1)[1].strip()
            if not out_str:
                raise ValueError(f'Missing output directory in step: {raw!r}')
            parsed.append(('pull', Path(out_str).expanduser(), raw))
        elif raw == 'reboot' or raw.startswith('reboot:'):
            if raw == 'reboot':
                sec = pr.REBOOT_DEFAULT_SEC
            else:
                try:
                    sec = int(raw.split(':', 1)[1])
                except ValueError:
                    raise ValueError(f'Invalid reboot delay: {raw!r}') from None
            if not (pr.REBOOT_MIN_SEC <= sec <= pr.REBOOT_MAX_SEC):
                raise ValueError(f'reboot delay out of range ({pr.REBOOT_MIN_SEC}..{pr.REBOOT_MAX_SEC}): {sec}')
            parsed.append(('reboot', sec, raw))
        elif raw.startswith('tap:'):
            parts = raw.split(':')[1:]
            if len(parts) != 2:
                raise ValueError(f'Invalid tap syntax (expected tap:x:y): {raw!r}')
            try:
                tx, ty = int(parts[0]), int(parts[1])
            except ValueError:
                raise ValueError(f'Invalid tap coordinates: {raw!r}') from None
            if not (0 <= tx < UI_WIDTH and 0 <= ty < UI_HEIGHT):
                raise ValueError(f'tap coordinates out of range (0..{UI_WIDTH - 1}, 0..{UI_HEIGHT - 1}): {raw!r}')
            parsed.append(('tap', (tx, ty), raw))
        else:
            action = raw.split(':', 1)[1] if raw.startswith('key:') else raw
            if action not in ACTION_META:
                raise ValueError(f'Unknown script step or action: {raw!r}')
            parsed.append(('key', action, raw))
    return parsed


class _TracedTransport:
    """Collect distinct PTP operations per request without retaining payloads."""

    def __init__(self, client, trace):
        self.client = client
        self.trace = trace

    def __getattr__(self, name):
        return getattr(self.client, name)

    def _note(self, opcode):
        events = getattr(self.trace, 'events', None)
        if events is not None and opcode not in events:
            events[opcode] = time.time_ns() // 1_000_000

    def read_data(self, opcode, params=()):
        self._note(opcode)
        return self.client.read_data(opcode, params)

    def write_data(self, opcode, params, payload):
        self._note(opcode)
        return self.client.write_data(opcode, params, payload)

    def no_data(self, opcode, params=()):
        self._note(opcode)
        return self.client.no_data(opcode, params)


class RemoteSession:
    """Thread-safe wrapper over a single Z30 PTP transport client."""

    def __init__(
        self,
        *,
        ip: str | None = None,
        port: int = 15740,
        match: str = 'Z 30',
        chunk_size: int = 256 * 1024,
        source: Path | None = None,
        resident_id: int | None = None,
        prepared_test_pat: bool = False,
        prewarmer=None,
        client=None,
    ):
        if chunk_size <= 0:
            raise ValueError(f'chunk_size must be positive, got {chunk_size}')
        self.ip = ip
        self.port = port
        self.match = match
        self.chunk_size = chunk_size
        self.source = source
        self.resident_id = resident_id
        self._lock = threading.RLock()
        self._client = client
        self.command_trace = threading.local()
        self._prewarmer = prewarmer
        self._seq = secrets.randbelow(0xFFFFFFFF) + 1
        self.prepared_test_pat = prepared_test_pat
        self.trusted_resident = None
        self._remote_loaded: dict | None = None
        self._liveview_active = False
        self._remote_mode_set = False
        self._recording_active = False
        self._mode_stack = ExitStack()
        self._mode = 'body'
        self._record_restore = None
        self._test_handles = None
        self._resume_after_playback = False
        self._playback_active = False
        self._graphics_retry_at = 0.0

    def _ensure_client_unlocked(self):
        if self._client is None:
            try:
                if self._prewarmer is not None:
                    self._client = self._prewarmer.take_client()
                elif self.ip:
                    self._client = xfer.PtpIpClient(self.ip, self.port)
                else:
                    self._client = xfer.open_usb_client(self.match)
            except SystemExit as exc:
                raise RuntimeError(str(exc) or 'Unable to connect to Nikon Z30') from None
        if hasattr(self.command_trace, 'events') and not isinstance(self._client, _TracedTransport):
            self._client = _TracedTransport(self._client, self.command_trace)
        return self._client

    def close(self):
        with self._lock:
            self._close_unlocked()
        if self._prewarmer is not None:
            self._prewarmer.stop()

    def disconnect(self):
        """Close the active session and pause background prewarm to release the camera."""
        with self._lock:
            try:
                if self._recording_active:
                    self.stop_recording()
                if self._liveview_active:
                    self.stop_liveview()
                self._mode_stack.close()
            finally:
                self._close_unlocked(notify_prewarmer=False)
                if self._prewarmer is not None:
                    self._prewarmer.pause()

    def _close_unlocked(self, *, notify_prewarmer: bool = True):
        self._remote_loaded = None
        self._test_handles = None
        self._resume_after_playback = False
        self._playback_active = False
        self._graphics_retry_at = 0.0
        self._record_restore = None
        if self._recording_active and self._client is not None:
            try:
                self._command(OP_END_MOVIE_REC)
                time.sleep(0.5)
            except Exception as exc:
                print(f'Could not stop recording: {exc}', file=sys.stderr)
        if self._liveview_active and self._client is not None:
            try:
                self._client.no_data(OP_END_LIVEVIEW, ())
            except Exception:
                pass
        try:
            self._mode_stack.close()
        except Exception as exc:
            print(f'Could not restore camera mode: {exc}', file=sys.stderr)
        self._mode = 'body'
        if self._remote_mode_set and self._client is not None:
            try:
                self._client.no_data(pr.OP_SET_REMOTE_MODE, (0,))
            except Exception:
                pass
        self._liveview_active = False
        self._remote_mode_set = False
        self._recording_active = False
        if self._client is not None:
            try:
                if hasattr(self._client, 'close'):
                    self._client.close()
            finally:
                self._client = None
        if notify_prewarmer and self._prewarmer is not None:
            self._prewarmer.notify_disconnected()

    def reconnect(self) -> str:
        with self._lock:
            if self._prewarmer is not None:
                self._prewarmer.resume()
            if self._client is not None:
                alive = getattr(self._client, 'is_alive', None)
                if alive is None or not alive():
                    self._close_unlocked()
            client = self._ensure_client_unlocked()
            return getattr(client, 'name', 'Z30')

    def transport_name(self) -> str:
        with self._lock:
            if self._client is None:
                return '未连接'
            proc = getattr(self._client, 'proc', None)
            if proc is not None and proc.poll() is not None:
                self._close_unlocked()
                return '未连接'
            return getattr(self._client, 'name', 'Z30')

    def connection_state(self) -> str:
        """Return UI connection state: 'connected' | 'ready' | 'warming' | 'idle'."""
        with self._lock:
            if self._client is not None:
                proc = getattr(self._client, 'proc', None)
                if proc is None or proc.poll() is None:
                    return 'connected'
                self._close_unlocked()
        if self._prewarmer is not None:
            return self._prewarmer.state()
        return 'idle'

    def _run_io(self, fn):
        """Execute a camera I/O callable under lock, dropping the client on transport errors."""
        try:
            return fn()
        except _TRANSPORT_ERRORS:
            self._close_unlocked()
            raise

    def read_mem(self, address: int, length: int) -> bytes:
        with self._lock:
            return self._run_io(lambda: self._read_mem_unlocked(address, length))

    def _read_mem_unlocked(self, address: int, length: int) -> bytes:
        client = self._ensure_client_unlocked()
        out = bytearray()
        while len(out) < length:
            want = min(READ_MEM_CHUNK, length - len(out))
            code, part = client.read_data(px.OP_READMEM, (address + len(out), want))
            if code != px.OK:
                hint = ' (verify A:\\Z30\\WL.DEV and Resident Loader 2.5+)' if code == px.GENERAL_ERROR else ''
                raise RuntimeError(f'ReadMem {address + len(out):#010x} failed: {code:#06x}{hint}')
            if not part:
                raise RuntimeError(f'ReadMem returned 0 bytes at {address + len(out):#010x}')
            out.extend(part)
        return bytes(out)

    def _graphics_unlocked(self, selector):
        code, data = self._ensure_client_unlocked().read_data(ui.OP, (selector,))
        if code != px.OK or not data.startswith(struct.pack('<I', ui.GR_MAGIC)):
            raise ValueError(f'Graphics unavailable ({code:#06x}), check TEST.PAT and LCD mode')
        return _decode_graphics(data, selector)

    def capture_layer(self, name, out_path=None):
        """Read only the requested layer. Never substitute UI for a missing layer."""
        if name not in LAYERS:
            raise ValueError(f'Unknown layer: {name}')
        if name in GR_SELECTORS or name == 'playback':
            try:
                import PIL.Image  # noqa: F401
            except ImportError:
                raise RuntimeError('Install Pillow to capture playback and graphics layers') from None
        if name == 'liveview':
            return {'layer': name, **self.capture_liveview_shot(out_path)}
        t0 = time.monotonic()
        meta = {}

        def read():
            if name in GR_SELECTORS:
                rgba, info = self._graphics_unlocked(GR_SELECTORS[name])
                meta.update(info)
                return rgba
            if name == 'playback':
                code, data = self._ensure_client_unlocked().read_data(ui.OP, (ui.PLAYBACK,))
                if code != px.OK or len(data) != 2 * ui.PLANE_SIZE:
                    raise RuntimeError('Playback picture unavailable; enter a supported playback view first')
                return _playback_image(data).tobytes()
            # Read the lower RGBA surface only on explicit request. It is not
            # the final scanout, and ReadMem is slower than UIFrame.
            ptr = self._read_mem_unlocked(IMAGE_SURFACE_PTR, 4)
            address = int.from_bytes(ptr, 'little')
            if address % 4 or not DDR_LO <= address <= DDR_HI - UI_CANVAS_BYTES:
                raise RuntimeError('Invalid image surface pointer')
            data = self._read_mem_unlocked(address, UI_CANVAS_BYTES)
            if self._read_mem_unlocked(IMAGE_SURFACE_PTR, 4) != ptr:
                raise RuntimeError('Image surface changed during capture')
            return data

        if name == 'ui':
            png, _ = self.capture_screen_png(probe_fast=True, ui_only=True)
        else:
            with self._lock:
                rgba = self._run_io(read)
            png = encode_rgba_png(rgba)
        entry = {'layer': name, 'bytes': len(png), 'elapsed_ms': int((time.monotonic() - t0) * 1000), **meta}
        if out_path is None:
            entry['data'] = png
        else:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(png)
            entry['path'] = str(out_path)
        return entry

    def capture_display_png(self):
        """Web overlay. The browser already has the independent LiveView JPEG."""
        with self._lock:
            if (self._remote_loaded or self._playback_active) and time.monotonic() >= self._graphics_retry_at:
                try:
                    rgba, info = self._run_io(lambda: self._graphics_unlocked(ui.GRAPHICS))
                    if info['gr0_mask'] or info['gr1_mask']:
                        if self._playback_active:
                            client = self._ensure_client_unlocked()
                            code, data = self._run_io(lambda: client.read_data(ui.OP, (ui.PLAYBACK,)))
                            if code == px.OK and len(data) == 2 * ui.PLANE_SIZE:
                                rgba = _compose_playback(rgba, data)
                        return encode_rgba_png(rgba), None, 'graphics'
                except (ImportError, ValueError):
                    # Avoid an extra round trip on every frame with legacy bundles.
                    self._graphics_retry_at = time.monotonic() + 3
            png, ptr = self.capture_screen_png()
            return png, ptr, 'ui'

    def capture_screen_png(self, *, probe_fast=False, playback=False, ui_only=False) -> tuple[bytes, int | None]:
        with self._lock:

            def _do():
                if probe_fast or self._remote_loaded or playback or self._playback_active:
                    frame = self._probe_frame_unlocked(playback=not ui_only and (playback or self._playback_active))
                    if frame is not None:
                        return frame, None
                    self._remote_loaded = None
                raw_ptr = self._read_mem_unlocked(UI_CANVAS_PTR_ADDR, 4)
                (ptr,) = struct.unpack('<I', raw_ptr)
                if ptr < DDR_LO or ptr > DDR_HI - UI_CANVAS_BYTES or (ptr % 4) != 0:
                    raise RuntimeError(f'Invalid UI canvas pointer: {ptr:#010x}')
                rgba = self._read_mem_unlocked(ptr, UI_CANVAS_BYTES)
                return rgba, ptr

            rgba, ptr = self._run_io(_do)
        return encode_rgba_png(rgba), ptr

    def _read_wl_log_unlocked(self, max_bytes: int = 16384) -> str:
        client = self._ensure_client_unlocked()
        file_id = xfer.READ_MAP['wl-log']
        buf = bytearray()
        offset = 0
        while offset < max_bytes:
            want = min(4096, max_bytes - offset)
            code, part = client.read_data(px.OP_READ, (file_id, offset, want))
            if code != px.OK:
                raise RuntimeError(f'ReadFile(wl-log) failed: {code:#06x}')
            if not part:
                break
            buf.extend(part)
            offset += len(part)
            if len(part) < want:
                break
        return bytes(buf).decode('utf-8', 'replace')

    def read_wl_log(self, max_bytes: int = 16384) -> str:
        with self._lock:
            return self._run_io(lambda: self._read_wl_log_unlocked(max_bytes))

    def _push_bytes_unlocked(self, target_name: str, data: bytes) -> dict:
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError(f'Payload exceeds {MAX_UPLOAD_BYTES} bytes')
        client = self._ensure_client_unlocked()
        return xfer.push_bytes(client, target_name, data, self.chunk_size)

    def push_bytes(self, target_name: str, data: bytes) -> dict:
        with self._lock:
            return self._run_io(lambda: self._push_bytes_unlocked(target_name, data))

    def _detect_camera_resident_id_unlocked(self) -> int:
        """Read the connected camera's actual resident ID from A:\\Z30\\WL.LOG."""
        log_text = self._read_wl_log_unlocked()
        res_id = parse_resident_id_from_log(log_text)
        if res_id is None:
            raise RuntimeError('Could not verify connected camera resident ID (R=xxxxxxxx missing from WL.LOG)')
        return res_id

    def push_wl_patch(self, data: bytes) -> dict:
        """Validate WLCP format and compatibility against the connected camera's WL.LOG."""
        patch_meta = validate_wlcp_payload(data)
        patch_res = patch_meta['resident_id_int']
        with self._lock:

            def _do():
                cam_res = self._detect_camera_resident_id_unlocked()
                if patch_res not in (0, cam_res):
                    raise ValueError(
                        f'Patch resident ID {patch_res:#010x} does not match '
                        f'connected camera resident ID {cam_res:#010x}'
                    )
                push_info = self._push_bytes_unlocked('wl-patch', data)
                return {
                    'push': push_info,
                    'patch': {k: v for k, v in patch_meta.items() if k != 'resident_id_int'},
                    'camera_resident_id': f'{cam_res:#010x}',
                }

            return self._run_io(_do)

    def _load_test_patch_unlocked(self) -> dict:
        client = self._ensure_client_unlocked()
        code, payload = client.read_data(px.OP_LOADPAT)
        if code != px.OK:
            hint = ' (verify A:\\Z30\\WL.DEV)' if code == px.GENERAL_ERROR else ''
            raise RuntimeError(f'LoadPatch(0x9FF9) failed: {code:#06x}{hint}')
        if len(payload) < 20:
            raise RuntimeError(f'LoadPatch returned {len(payload)} bytes (expected 20)')
        status, tail_base, tail_size, edits, detail = struct.unpack_from('<5I', payload, 0)
        info = {
            'status': status,
            'status_hex': f'{status:#04x}',
            'tail_base': f'{tail_base:#010x}',
            'tail_size': tail_size,
            'edits': edits,
            'detail': f'{detail:#010x}',
        }
        if status != LOADER_OK:
            raise RuntimeError(f'Loader rejected TEST.PAT: status={status:#04x}, detail={detail:#010x}')
        return info

    def load_test_patch(self) -> dict:
        with self._lock:
            return self._run_io(self._load_test_patch_unlocked)

    def read_latest_input(self) -> tuple[int, dict]:
        with self._lock:

            def _do():
                idx_bytes = self._read_mem_unlocked(INPUT_RING_IDX_ADDR, 4)
                write_idx = idx_bytes[0] % INPUT_RING_SLOTS
                latest_idx = (write_idx - 1) % INPUT_RING_SLOTS
                slot_raw = self._read_mem_unlocked(
                    INPUT_RING_ADDR + latest_idx * INPUT_RING_STRIDE,
                    0x64,
                )
                return latest_idx, parse_input_slot(slot_raw)

            return self._run_io(_do)

    def _next_seq_unlocked(self):
        seq = self._seq
        self._seq = (seq + 1) & 0xFFFFFFFF or 1
        return seq

    def _check_remote_abi_unlocked(self):
        code, data = self._ensure_client_unlocked().read_data(pr.OP_REMOTE_INPUT, (0, 0))
        if code != px.OK or data != struct.pack('<2I', pr.REMOTE_MAGIC, pr.REMOTE_ABI):
            self._remote_loaded = None
            raise RuntimeError('遥控模块版本不匹配或无法确认，请更新 TEST.PAT 后重启相机')

    def _command(self, opcode, params=()):
        code = self._client.no_data(opcode, params)
        if code != px.OK:
            raise RuntimeError(f'PTP {opcode:#06x} failed: {code:#06x}')

    def _property(self, prop, size):
        code, data = self._client.read_data(OP_GET_PROPERTY, (prop,))
        if code != px.OK or len(data) != size:
            raise RuntimeError(f'GetDevicePropValue({prop:#06x}) failed: {code:#06x}')
        return int.from_bytes(data, 'little')

    def _select(self, value):
        code = self._client.write_data(OP_SET_PROPERTY, (PROP_SELECTOR,), bytes([value]))
        if code != px.OK or self._property(PROP_SELECTOR, 1) != value:
            raise RuntimeError(f'LiveViewSelector({value}) failed: {code:#06x}')

    def _enter_application(self, stack):
        # Z30 C1.20: bit 14 means the camera is outside application mode.
        if self._property(PROP_RECORD_PROHIBIT, 4) & 0x4000:
            self._command(OP_APPLICATION_MODE, (1,))
            stack.callback(self._command, OP_APPLICATION_MODE, (0,))

    def mode(self):
        with self._lock:
            return self._mode

    def set_mode(self, mode):
        """Override the physical selector only while necessary. Restore in reverse order."""
        if mode not in ('photo', 'video', 'body'):
            raise ValueError('Expected photo, video or body')
        with self._lock:
            if self._recording_active:
                raise RuntimeError('请先停止录像')
            self._ensure_client_unlocked()
            if self._resume_after_playback:
                self.start_liveview()
            if mode != self._mode:
                resume = self._liveview_active
                if resume:
                    self.stop_liveview()
                try:
                    self._mode = 'body'
                    self._mode_stack.close()
                    if mode != 'body':
                        original = self._property(PROP_SELECTOR, 1)
                        if original not in (0, 1):
                            raise RuntimeError('Unknown LiveView selector')
                        target = int(mode == 'video')
                        with ExitStack() as stack:
                            if target != original:
                                self._command(OP_CONTROL_MODE, (1,))
                                stack.callback(self._command, OP_CONTROL_MODE, (0,))
                            self._enter_application(stack)
                            if target != original:
                                stack.callback(self._select, original)
                                self._select(target)
                            self._mode_stack = stack.pop_all()
                            self._mode = mode
                finally:
                    if resume:
                        self.start_liveview()
            return {'mode': self._mode, 'liveview': self._liveview_active}

    def send_remote_action(self, action_name: str) -> dict:
        with self._lock:
            if self._recording_active:
                raise RuntimeError('请先停止录像')
            if self._mode != 'body':
                self.set_mode('body')
            if action_name != 'playback':
                return self._send_key(action_name)
            if self._playback_active:
                result = self._send_key(action_name)
                if result.get('duplicate'):
                    return result
                self._playback_active = False
                time.sleep(0.6)
                if self._resume_after_playback:
                    self.start_liveview()
                return result
            resume = self._liveview_active
            if resume:
                self.stop_liveview()
            try:
                self._ensure_client_unlocked()
                with ExitStack() as stack:
                    self._enter_application(stack)
                    result = self._send_key(action_name)
                    # Allow the stock playback task to open the index before releasing control.
                    time.sleep(1.5)
                # Restarting LiveView immediately dismisses the camera's playback index.
                if result.get('duplicate'):
                    if resume:
                        self.start_liveview()
                    return result
                self._playback_active = True
                self._resume_after_playback = resume
                return result
            except Exception:
                if resume and self._client is not None:
                    self.start_liveview()
                raise

    def _send_key(self, action_name: str) -> dict:
        if action_name not in ACTION_META:
            raise ValueError(f'Unknown remote action: {action_name!r}')
        action_id, kind = ACTION_META[action_name]
        expected_bits = 3 if kind == pr.KIND_BUTTON else 1
        with self._lock:

            def _do():
                if not self._remote_loaded:
                    self._check_remote_abi_unlocked()
                seq = self._next_seq_unlocked()
                client = self._ensure_client_unlocked()
                code, payload = client.read_data(pr.OP_REMOTE_INPUT, (seq, action_id))
                if code == 0x2005:
                    self._remote_loaded = None
                    raise RuntimeError('Remote module not loaded (0x9FFC unsupported): reconnect the camera')
                if code != px.OK:
                    hint = ' (verify A:\\Z30\\WL.DEV)' if code == px.GENERAL_ERROR else ''
                    raise RuntimeError(f'RemoteInput({action_name}) failed: {code:#06x}{hint}')
                if len(payload) < 8:
                    raise RuntimeError(f'RemoteInput returned {len(payload)} bytes (expected 8)')
                result, synth_bits = struct.unpack_from('<2I', payload, 0)
                if result == pr.RESULT_DUPLICATE:
                    return {
                        'action': action_name,
                        'action_id': action_id,
                        'seq': seq,
                        'result': result,
                        'synth_bits': synth_bits,
                        'duplicate': True,
                    }
                if result != pr.RESULT_APPLIED:
                    raise RuntimeError(
                        f'RemoteInput({action_name}) returned unexpected result={result}, synth_bits={synth_bits}'
                    )
                if synth_bits != expected_bits:
                    raise RuntimeError(
                        f'RemoteInput({action_name}) incomplete: synth_bits={synth_bits} (expected {expected_bits})'
                    )
                return {
                    'action': action_name,
                    'action_id': action_id,
                    'seq': seq,
                    'result': result,
                    'synth_bits': synth_bits,
                    'duplicate': False,
                }

            return self._run_io(_do)

    def _send_touch_event_unlocked(self, x: int, y: int, contact: int) -> dict:
        seq = self._next_seq_unlocked()
        packed_xy = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
        client = self._ensure_client_unlocked()
        code, payload = client.read_data(pr.OP_REMOTE_TOUCH, (seq, packed_xy, contact))
        if code == 0x2005:
            raise RuntimeError('触屏模块未加载 (0x9FFF 不支持)，请重新构建并部署新版 TEST.PAT')
        if code != px.OK:
            hint = ' (verify A:\\Z30\\WL.DEV)' if code == px.GENERAL_ERROR else ''
            raise RuntimeError(f'RemoteTouch({x},{y},contact={contact}) failed: {code:#06x}{hint}')
        if len(payload) < 8:
            raise RuntimeError(f'RemoteTouch returned {len(payload)} bytes (expected 8)')
        result, queued = struct.unpack_from('<2I', payload, 0)
        if result == pr.RESULT_DUPLICATE:
            return {
                'x': x,
                'y': y,
                'contact': contact,
                'seq': seq,
                'result': result,
                'queued': queued,
                'duplicate': True,
            }
        if result != pr.RESULT_APPLIED:
            raise RuntimeError(f'RemoteTouch({x},{y}) returned unexpected result={result}, queued={queued}')
        if queued != 1:
            raise RuntimeError(f'RemoteTouch({x},{y},contact={contact}) not queued (queued={queued})')
        return {'x': x, 'y': y, 'contact': contact, 'seq': seq, 'result': result, 'queued': queued, 'duplicate': False}

    def send_touch_tap(self, x: int, y: int, *, hold_ms: int = 40) -> dict:
        if not isinstance(x, int) or not isinstance(y, int) or isinstance(x, bool) or isinstance(y, bool):
            raise ValueError(f'Touch coordinates must be integers: ({x!r}, {y!r})')
        if not (0 <= x < UI_WIDTH and 0 <= y < UI_HEIGHT):
            raise ValueError(f'Touch coordinates out of range (0..{UI_WIDTH - 1}, 0..{UI_HEIGHT - 1}): ({x}, {y})')
        with self._lock:

            def _do():
                if not self._remote_loaded:
                    self._check_remote_abi_unlocked()
                if self._recording_active:
                    raise RuntimeError('请先停止录像')
                if self._mode != 'body':
                    self.set_mode('body')
                down = self._send_touch_event_unlocked(x, y, 1)
                if hold_ms > 0:
                    time.sleep(hold_ms / 1000.0)
                up = self._send_touch_event_unlocked(x, y, 0)
                return {'x': x, 'y': y, 'down': down, 'up': up}

            return self._run_io(_do)

    def soft_reboot(
        self,
        delay_sec: int = pr.REBOOT_DEFAULT_SEC,
        *,
        wait_reconnect: bool = False,
        reconnect_timeout: float = 40.0,
    ) -> dict:
        """Trigger a clean stock BSShutdown + volatile DDR RAM RTC wake-up (0x9FF0)."""
        if not isinstance(delay_sec, int) or isinstance(delay_sec, bool):
            raise ValueError(f'delay_sec must be an integer: {delay_sec!r}')
        if not (pr.REBOOT_MIN_SEC <= delay_sec <= pr.REBOOT_MAX_SEC):
            raise ValueError(f'delay_sec must be in {pr.REBOOT_MIN_SEC}..{pr.REBOOT_MAX_SEC}, got {delay_sec}')
        t0 = time.monotonic()
        with self._lock:
            self.set_mode('body')

            def _do():
                client = self._ensure_client_unlocked()
                if not self._remote_loaded:
                    self._check_remote_abi_unlocked()
                if self._liveview_active:
                    try:
                        client.no_data(OP_END_LIVEVIEW, ())
                    except Exception:
                        pass
                    self._liveview_active = False
                if self._remote_mode_set:
                    try:
                        client.no_data(pr.OP_SET_REMOTE_MODE, (0,))
                    except Exception:
                        pass
                    self._remote_mode_set = False
                code = client.no_data(pr.OP_SOFT_REBOOT, (delay_sec,))
                if code == 0x2005:
                    raise RuntimeError('软重启模块未加载 (0x9FF0 不支持)，请重新构建并部署新版 TEST.PAT')
                if code != px.OK:
                    hint = ' (verify A:\\Z30\\WL.DEV)' if code == px.GENERAL_ERROR else ''
                    raise RuntimeError(f'SoftReboot({delay_sec}) failed: {code:#06x}{hint}')
                self._close_unlocked()
                return {'rebooting': True, 'delay_sec': delay_sec}

            result = self._run_io(_do)

        if not wait_reconnect:
            return result

        time.sleep(max(1.0, delay_sec - 1.0))
        deadline = t0 + max(reconnect_timeout, delay_sec + 15.0)
        last_err = None
        while time.monotonic() < deadline:
            try:
                transport = self.reconnect()
                wl_log = self.read_wl_log()
                return {
                    **result,
                    'reconnected': True,
                    'transport': transport,
                    'elapsed_s': round(time.monotonic() - t0, 1),
                    'wl_log': wl_log.strip(),
                }
            except (RuntimeError, ValueError, OSError, EOFError, TimeoutError) as exc:
                last_err = exc
                time.sleep(1.0)
        raise RuntimeError(f'SoftReboot({delay_sec}) timed out waiting for camera reconnect: {last_err}')

    def _probe_frame_unlocked(self, *, playback=False):
        # A full frame proves only screenshot support, not remote compatibility.
        client = self._ensure_client_unlocked()
        code, data = client.read_data(ui.OP, (ui.PLAYBACK,) if playback else ())
        # Older bundles ignore the selector and return a regular RGBA frame.
        if playback and code == px.OK and len(data) == 2 * ui.PLANE_SIZE:
            code, overlay = client.read_data(ui.OP, ())
            if code != px.OK or len(overlay) != UI_CANVAS_BYTES:
                raise RuntimeError(f'Playback overlay failed ({code:#06x}, {len(overlay)} bytes)')
            return _compose_playback(overlay, data)
        if code == 0x2005:  # OperationNotSupported
            return None
        if code != px.OK or len(data) != UI_CANVAS_BYTES:
            raise RuntimeError(f'UI frame failed ({code:#06x}, {len(data)} bytes), check WL.DEV')
        return data

    def trust_prepared_card(self, enabled):
        """Scope the operator's confirmation to this server and loader ID."""
        with self._lock:
            if enabled:
                self.trusted_resident = self._run_io(self._detect_camera_resident_id_unlocked)
            else:
                self.trusted_resident = None
                self.prepared_test_pat = False

    def _verify_card_patch_unlocked(self, resident_id):
        # Resident 2.5 ReadFile omits TEST.PAT. Only positive PTP object
        # matches are useful: an empty listing never proves the slot is free.
        client = self._ensure_client_unlocked()

        def child(parent, name):
            code, data = client.read_data(0x1007, (0xFFFFFFFF, 0, parent))
            if code != px.OK or len(data) < 4:
                raise RuntimeError('无法读取 PTP 目录，未加载 TEST.PAT')
            count = struct.unpack_from('<I', data)[0]
            if count > 128 or len(data) != 4 + 4 * count:
                raise RuntimeError('无法完整核对 PTP 目录')
            matches = []
            for (handle,) in struct.iter_unpack('<I', data[4:]):
                code, info = client.read_data(0x1008, (handle,))
                if code != px.OK or len(info) < 53 or len(info) < 53 + 2 * info[52]:
                    raise RuntimeError('无法核对 PTP 文件名')
                filename = info[53 : 53 + 2 * info[52]]
                if filename.upper() == (name + '\0').encode('utf-16le'):
                    matches.append((handle, struct.unpack_from('<I', info, 8)[0]))
            if len(matches) > 1:
                raise RuntimeError('PTP 目录中存在重名对象')
            return matches[0] if matches else None

        folder = child(0xFFFFFFFF, 'Z30')
        if not folder:
            if self.prepared_test_pat or self.trusted_resident == resident_id:
                return
            raise PreparedCardRequired('相机隐藏了 Z30 目录，无法核对 TEST.PAT')
        target = child(folder[0], 'TEST.PAT')
        if target is None:
            raise RuntimeError('Z30 目录中未找到 TEST.PAT')
        eg = extract_eg(find_stock_source(self.source).read_bytes())
        expected = pr.build_patch_bytes(eg, resident_id)
        if target[1] == len(expected):
            code, data = client.read_data(0x1009, (target[0],))
            if code == px.OK and data == expected:
                return
        raise RuntimeError('TEST.PAT 与本工具不匹配，已保留原文件')

    def liveview_active(self) -> bool:
        with self._lock:
            return self._liveview_active

    def start_liveview(self) -> dict:
        with self._lock:

            def _do():
                client = self._ensure_client_unlocked()
                code = client.no_data(OP_START_LIVEVIEW, ())
                if code == PTP_ACCESS_DENIED:
                    # Windows WPD/MTP needs the remote flag set via TEST.PAT 0x9FFE first.
                    rm_code = client.no_data(pr.OP_SET_REMOTE_MODE, (1,))
                    if rm_code == 0x2005:
                        self._liveview_active = False
                        raise RuntimeError('当前驱动未开启远程取景权限 (0x200F)，请重新构建并部署新版 TEST.PAT')
                    if rm_code != px.OK:
                        self._liveview_active = False
                        raise RuntimeError(f'SetRemoteMode(1) failed: {rm_code:#06x}')
                    self._remote_mode_set = True
                    code = client.no_data(OP_START_LIVEVIEW, ())
                    if code not in (px.OK, PTP_INVALID_STATUS):
                        try:
                            client.no_data(pr.OP_SET_REMOTE_MODE, (0,))
                        except Exception:
                            pass
                        self._remote_mode_set = False
                if code not in (px.OK, PTP_INVALID_STATUS):
                    self._liveview_active = False
                    raise RuntimeError(f'StartLiveView failed: {code:#06x}')
                self._liveview_active = True
                self._resume_after_playback = False
                self._playback_active = False
                return {'liveview': True, 'remote_mode': self._remote_mode_set}

            return self._run_io(_do)

    def stop_liveview(self) -> dict:
        with self._lock:
            if self._recording_active:
                raise RuntimeError('请先停止录像')
            self._resume_after_playback = False
            self._playback_active = False

            def _do():
                if self._client is not None:
                    code = self._client.no_data(OP_END_LIVEVIEW, ())
                    if code not in (px.OK, PTP_NOT_IN_LIVEVIEW, PTP_INVALID_STATUS):
                        self._liveview_active = False
                        raise RuntimeError(f'EndLiveView failed: {code:#06x}')
                    if self._remote_mode_set:
                        try:
                            self._client.no_data(pr.OP_SET_REMOTE_MODE, (0,))
                        finally:
                            self._remote_mode_set = False
                self._liveview_active = False
                return {'liveview': False}

            return self._run_io(_do)

    def capture_liveview_jpeg(self) -> bytes | None:
        with self._lock:
            if self._playback_active:
                return None

            def _do():
                client = self._ensure_client_unlocked()
                code, data = client.read_data(OP_GET_LIVEVIEW_IMAGE, ())
                if code == PTP_ACCESS_DENIED:
                    self._liveview_active = False
                    raise RuntimeError('当前驱动未开启远程取景权限 (0x200F)')
                if code in (PTP_NOT_IN_LIVEVIEW, PTP_DEVICE_BUSY, PTP_INVALID_STATUS):
                    return None
                if code != px.OK:
                    raise RuntimeError(f'GetLiveViewImage failed: {code:#06x}')
                return extract_liveview_jpeg(data)

            return self._run_io(_do)

    def capture_liveview_shot(self, out_path: Path | None = None, *, attempts: int = 10) -> dict:
        """Start LiveView if needed and grab one viewfinder JPEG frame (0x9201 / 0x9203)."""
        t0 = time.monotonic()
        if not self._liveview_active:
            self.start_liveview()
        jpg = None
        for idx in range(max(1, attempts)):
            jpg = self.capture_liveview_jpeg()
            if jpg:
                break
            if idx + 1 < attempts:
                time.sleep(0.15)
        if not jpg:
            raise RuntimeError('未能读取到实时取景画面（相机可能正忙或处于菜单界面）')
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        entry = {'bytes': len(jpg), 'elapsed_ms': elapsed_ms}
        if out_path is not None:
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_bytes(jpg)
            entry['path'] = str(out_path)
        else:
            entry['data'] = jpg
        return entry

    def _run_remote_no_data_unlocked(self, opcode: int, params=(), *, label: str) -> int:
        client = self._ensure_client_unlocked()
        code = client.no_data(opcode, params)
        if code == PTP_ACCESS_DENIED:
            rm_code = client.no_data(pr.OP_SET_REMOTE_MODE, (1,))
            if rm_code == 0x2005:
                raise RuntimeError(f'{label} 需要远程模式权限 (0x200F)，请部署新版 TEST.PAT')
            if rm_code != px.OK:
                raise RuntimeError(f'SetRemoteMode(1) failed: {rm_code:#06x}')
            self._remote_mode_set = True
            code = client.no_data(opcode, params)
        return code

    def _parse_object_info(self, info: bytes) -> tuple[str, int] | None:
        if len(info) < 53:
            return None
        (obj_size,) = struct.unpack_from('<I', info, 8)
        nchars = info[52]
        if nchars == 0 or len(info) < 53 + 2 * nchars:
            return None
        name = info[53 : 53 + 2 * nchars].decode('utf-16le', errors='replace').rstrip('\x00')
        return name, obj_size

    def _handles(self):
        client = self._ensure_client_unlocked()
        code, data = client.read_data(OP_GET_OBJECT_HANDLES, (0xFFFFFFFF, 0, 0))
        if code != px.OK or len(data) < 4:
            raise RuntimeError(f'GetObjectHandles failed: {code:#06x}')
        (count,) = struct.unpack_from('<I', data, 0)
        if len(data) != 4 + 4 * count:
            raise RuntimeError('Incomplete object handle list')
        return [h for (h,) in struct.iter_unpack('<I', data[4:])]

    def _list_media_unlocked(self, *, limit: int = 20) -> list[dict]:
        handles = self._handles()
        client = self._client
        items = []
        for handle in reversed(handles):
            rc_i, info = client.read_data(OP_GET_OBJECT_INFO, (handle,))
            if rc_i != px.OK:
                continue
            parsed = self._parse_object_info(info)
            if not parsed:
                continue
            name, size = parsed
            ext = Path(name).suffix.upper()
            if ext in MEDIA_EXTENSIONS and size > 0:
                items.append({'handle': handle, 'filename': name, 'size': size})
                if len(items) >= limit:
                    break
        return items

    def list_media(self, *, limit: int = 20) -> list[dict]:
        with self._lock:
            return self._run_io(lambda: self._list_media_unlocked(limit=limit))

    def _download_object_unlocked(self, handle: int, size: int) -> bytes:
        client = self._ensure_client_unlocked()
        if size <= 4 * 1024 * 1024:
            code, data = client.read_data(OP_GET_OBJECT, (handle,))
            if code != px.OK:
                raise RuntimeError(f'GetObject({handle:#x}) failed: {code:#06x}')
            if len(data) != size:
                raise RuntimeError(f'GetObject size mismatch: expected {size}, got {len(data)}')
            return data
        out = bytearray()
        while len(out) < size:
            want = min(MEDIA_PARTIAL_CHUNK, size - len(out))
            code, part = client.read_data(OP_GET_PARTIAL_OBJECT, (handle, len(out), want))
            if code != px.OK:
                raise RuntimeError(f'GetPartialObject({handle:#x}, {len(out)}) failed: {code:#06x}')
            if not part or len(part) > want:
                raise RuntimeError(f'Invalid media chunk at {len(out)}/{size}: requested {want}, got {len(part)}')
            out.extend(part)
        return bytes(out)

    def pull_latest_media(self, out_dir: Path | None = None, *, count: int = 1) -> list[dict]:
        """Download the newest `count` photo/video files from the camera SD card."""
        if count <= 0:
            raise ValueError(f'count must be positive, got {count}')
        with self._lock:

            def _do():
                items = self._list_media_unlocked(limit=count)
                if not items:
                    raise RuntimeError('相机存储卡上没有可拉取的照片或视频文件')
                out = []
                if out_dir is not None:
                    out_dir.mkdir(parents=True, exist_ok=True)
                for item in items:
                    blob = self._download_object_unlocked(item['handle'], item['size'])
                    entry = {**item, 'bytes': len(blob)}
                    if out_dir is not None:
                        dest = out_dir / item['filename']
                        dest.write_bytes(blob)
                        entry['path'] = str(dest)
                    else:
                        entry['data'] = blob
                    out.append(entry)
                return out

            return self._run_io(_do)

    def get_latest_thumb(self, out_path: Path | None = None) -> dict:
        """Fetch the JPEG thumbnail of the latest photo/video via standard PTP 0x100A GetThumb."""
        with self._lock:

            def _do():
                items = self._list_media_unlocked(limit=1)
                if not items:
                    raise RuntimeError('相机存储卡上没有可预览的照片或视频文件')
                item = items[0]
                client = self._ensure_client_unlocked()
                code, data = client.read_data(OP_GET_THUMB, (item['handle'],))
                if code != px.OK:
                    raise RuntimeError(f'GetThumb({item["handle"]:#x}) failed: {code:#06x}')
                jpg = extract_liveview_jpeg(data) or data
                if not jpg.startswith(b'\xff\xd8'):
                    raise RuntimeError('相机返回的缩略图不是有效的 JPEG 数据')
                entry = {**item, 'bytes': len(jpg)}
                if out_path is not None:
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    out_path.write_bytes(jpg)
                    entry['path'] = str(out_path)
                else:
                    entry['data'] = jpg
                return entry

            return self._run_io(_do)

    def _finish_test(self, before, *, video):
        # No user-supplied handles. Any uncertainty leaves the original on the card.
        client = self._client
        before = set(before)
        for _ in range(20):
            time.sleep(0.3)
            current = set(self._handles())
            if current != before:
                break
        added = current.difference(before)
        if len(added) != 1 or not current.issuperset(before):
            raise RuntimeError('无法唯一确定测试文件，未删除')
        handle = added.pop()
        if handle in (0, 0xFFFFFFFF):
            raise RuntimeError('Invalid test handle')
        code, info = client.read_data(OP_GET_OBJECT_INFO, (handle,))
        item = self._parse_object_info(info) if code == px.OK else None
        allowed = {'.MOV', '.MP4'} if video else MEDIA_EXTENSIONS - {'.MOV', '.MP4'}
        if not item or not item[1] or Path(item[0]).suffix.upper() not in allowed:
            raise RuntimeError('测试文件类型或长度异常，未删除')
        name, size = item
        if size > 256 * 1024 * 1024:
            raise RuntimeError('测试文件超过 256 MiB，保留原文件')
        data = self._download_object_unlocked(handle, size)
        if video and (data[4:8] != b'ftyp' or b'moov' not in data or b'mdat' not in data):
            raise RuntimeError('视频容器不完整，未删除')
        if not video and not (
            data.startswith((b'II*\x00', b'MM\x00*')) or (data.startswith(b'\xff\xd8') and data.endswith(b'\xff\xd9'))
        ):
            raise RuntimeError('照片格式异常，未删除')
        if set(self._handles()) != current or client.read_data(OP_GET_OBJECT_INFO, (handle,)) != (px.OK, info):
            raise RuntimeError('测试文件已变化，未删除')
        self._command(OP_DELETE_OBJECT, (handle, 0))
        if set(self._handles()) != before or client.read_data(OP_GET_OBJECT_INFO, (handle,))[0] != 0x2009:
            raise RuntimeError('无法确认测试文件已删除，请核对卡片')
        return {'filename': name, 'bytes': size, 'deleted': True}

    def capture_photo(self, *, af: bool = False, test=False) -> dict:
        """Trigger stock Nikon PTP shutter capture to SD card (0x9207 / 0x9205)."""
        opcode = OP_AF_AND_CAPTURE_MEDIA if af else OP_CAPTURE_MEDIA
        label = 'AfAndCaptureRecInMedia' if af else 'InitiateCaptureRecInMedia'
        with self._lock:

            def _do():
                if self._resume_after_playback:
                    self.start_liveview()
                if self._recording_active or self._mode == 'video':
                    raise RuntimeError('请切回照片模式')
                before = self._handles() if test else None
                code = self._run_remote_no_data_unlocked(opcode, (0xFFFFFFFF, 0), label=label)
                if code == PTP_DEVICE_BUSY:
                    raise RuntimeError('相机正忙或正在对焦，请稍后重试 (0x2019)')
                if code == PTP_INVALID_STATUS:
                    raise RuntimeError('当前模式无法拍照，请确认相机处于照片模式且不在菜单中 (0xA004)')
                if code != px.OK:
                    raise RuntimeError(f'{label} failed: {code:#06x}')
                result = {'captured': True, 'af': af, 'opcode': f'{opcode:#06x}'}
                if before is not None:
                    result['test'] = self._finish_test(before, video=False)
                return result

            return self._run_io(_do)

    def recording_active(self) -> bool:
        with self._lock:
            return self._recording_active

    def start_recording(self, *, test=False) -> dict:
        with self._lock:
            if self._recording_active:
                raise RuntimeError('录像已开始')
            self._ensure_client_unlocked()
            before = self._handles() if test else None
            self._record_restore = (self._mode, self._liveview_active or self._resume_after_playback)
            try:
                self.set_mode('video')
                if not self._liveview_active:
                    self.start_liveview()
                for _ in range(15):
                    mask = self._property(PROP_RECORD_PROHIBIT, 4)
                    if not mask:
                        break
                    time.sleep(0.1)
                if mask:
                    raise RuntimeError(f'录像受限 0xD0A4={mask:#06x}')
                time.sleep(0.35)
                result = self._start_movie()
                self._test_handles = before
                return result
            except Exception:
                self._restore_record_mode()
                raise

    def _restore_record_mode(self):
        if self._record_restore is not None:
            mode, resume = self._record_restore
            self._record_restore = None
            if not resume and self._liveview_active:
                self.stop_liveview()
            self.set_mode(mode)

    def _start_movie(self) -> dict:
        """Start stock Nikon PTP movie recording to SD card (0x920A)."""
        with self._lock:

            def _do():
                code = self._run_remote_no_data_unlocked(OP_START_MOVIE_REC, (), label='StartMovieRecInCard')
                if code == PTP_INVALID_STATUS:
                    raise RuntimeError('当前无法录像，请先将机身切换至视频模式并退出菜单 (0xA004)')
                if code == PTP_DEVICE_BUSY:
                    raise RuntimeError('相机正忙，无法开始录像 (0x2019)')
                if code != px.OK:
                    raise RuntimeError(f'StartMovieRecInCard failed: {code:#06x}')
                self._recording_active = True
                return {'recording': True}

            return self._run_io(_do)

    def stop_recording(self) -> dict:
        """Stop stock Nikon PTP movie recording (0x920B)."""
        with self._lock:

            def _do():
                if not self._recording_active:
                    raise RuntimeError('本会话没有正在录制的视频')
                code = self._run_remote_no_data_unlocked(OP_END_MOVIE_REC, (), label='EndMovieRec')
                if code not in (px.OK, PTP_INVALID_STATUS):
                    raise RuntimeError(f'EndMovieRec failed: {code:#06x}')
                self._recording_active = False
                before, self._test_handles = self._test_handles, None
                time.sleep(0.5)
                self._restore_record_mode()
                result = {'recording': False}
                if before is not None:
                    if code != px.OK:
                        raise RuntimeError('录像结束状态不确定，未删除')
                    result['test'] = self._finish_test(before, video=True)
                return result

            return self._run_io(_do)

    def record_movie(self, seconds: float, *, test=False) -> dict:
        """Record a movie clip to SD card for `seconds` seconds and stop cleanly."""
        if not math.isfinite(seconds) or not 0 < seconds <= 120:
            raise ValueError(f'seconds must be in (0, 120], got {seconds}')
        self.start_recording(test=test)
        t0 = time.monotonic()
        try:
            time.sleep(seconds)
        finally:
            duration = time.monotonic() - t0
            result = self.stop_recording()
        return {**result, 'recorded': True, 'duration_s': round(duration, 2)}

    def enable_remote(self, *, include_frame=False) -> dict:
        """Reuse the live bundle or load a verified/prepared card. Never upload."""
        with self._lock:

            def _do():
                if self._remote_loaded and not include_frame:
                    self._check_remote_abi_unlocked()
                    return {**self._remote_loaded, 'already_enabled': True}
                warm = bool(self._remote_loaded and include_frame and self.resident_id is None)
                if warm:
                    frame = self._probe_frame_unlocked()
                    if frame is not None:
                        self._check_remote_abi_unlocked()
                        return {**self._remote_loaded, 'already_enabled': True, 'frame': frame}
                    self._remote_loaded = None
                resident = self._detect_camera_resident_id_unlocked()
                if self.resident_id is not None and self.resident_id != resident:
                    raise RuntimeError('Resident ID mismatch')
                result = {'resident_id': f'{resident:#010x}', 'already_enabled': True}
                if not warm:
                    frame = self._probe_frame_unlocked()
                if frame is None:
                    # Check the dev gate before attempting any load.
                    self._read_mem_unlocked(UI_CANVAS_PTR_ADDR, 4)
                    self._verify_card_patch_unlocked(resident)
                    result['load_patch'] = self._load_test_patch_unlocked()
                    frame = self._probe_frame_unlocked()
                    if frame is None:
                        raise RuntimeError('TEST.PAT did not provide UI capture')
                    result['already_enabled'] = False
                self._check_remote_abi_unlocked()
                self._remote_loaded = result
                if include_frame:
                    return {**result, 'frame': frame}
                return result

            return self._run_io(_do)


def run_script(session: RemoteSession, spec: str, *, test=False) -> list[dict]:
    """Validate all steps first, then execute them sequentially in one PTP session."""
    plan = parse_script(spec)
    if test and any(kind in ('pull', 'thumb') for kind, _, _ in plan):
        raise ValueError('测试清理后不能再读取最新文件，请将 pull 或 thumb 放在独立的非清理流程中')
    results = []
    for idx, (kind, arg, raw) in enumerate(plan):
        if kind == 'enable':
            results.append({'step': raw, 'result': session.enable_remote()})
        elif kind == 'mode':
            results.append({'step': raw, 'result': session.set_mode(arg)})
        elif kind == 'log':
            results.append({'step': raw, 'text': session.read_wl_log()})
        elif kind == 'wait':
            time.sleep(arg / 1000.0)
            results.append({'step': raw, 'waited_ms': arg})
        elif kind == 'layer':
            results.append({'step': raw, **session.capture_layer(*arg)})
        elif kind == 'shot':
            arg.parent.mkdir(parents=True, exist_ok=True)
            t0 = time.monotonic()
            png, ptr = session.capture_screen_png(probe_fast=True)
            arg.write_bytes(png)
            results.append(
                {
                    'step': raw,
                    'path': str(arg),
                    'bytes': len(png),
                    'canvas_ptr': f'{ptr:#010x}' if ptr is not None else None,
                    'elapsed_ms': int((time.monotonic() - t0) * 1000),
                }
            )
        elif kind == 'lv':
            results.append({'step': raw, **session.capture_liveview_shot(arg)})
        elif kind == 'thumb':
            results.append({'step': raw, **session.get_latest_thumb(arg)})
        elif kind == 'key':
            res = session.send_remote_action(arg)
            if res.get('duplicate'):
                raise RuntimeError(f'RemoteInput({arg}) reported duplicate seq={res["seq"]}')
            results.append({'step': raw, 'result': res})
        elif kind == 'tap':
            tx, ty = arg
            res = session.send_touch_tap(tx, ty)
            results.append({'step': raw, 'result': res})
        elif kind == 'reboot':
            session.enable_remote()
            res = session.soft_reboot(arg, wait_reconnect=True)
            if any(k in ('key', 'tap', 'shot') for k, _, _ in plan[idx + 1 :]) and plan[idx + 1][0] != 'enable':
                session.enable_remote()
            results.append({'step': raw, 'result': res})
        elif kind == 'capture':
            results.append({'step': raw, 'result': session.capture_photo(af=False, test=test)})
        elif kind == 'af_capture':
            results.append({'step': raw, 'result': session.capture_photo(af=True, test=test)})
        elif kind == 'record':
            results.append({'step': raw, 'result': session.record_movie(arg, test=test)})
        elif kind == 'pull':
            results.append({'step': raw, 'files': session.pull_latest_media(arg, count=1)})
    return results
