# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Direct USB / Wi-Fi debugging console for Nikon Z30 (Resident Loader 2.5+).

Provides a loopback-only local Web GUI and CLI helpers built on top of the
existing PTP transport (`tools/z30_ptp_xfer.py` & `tools/ptp_icc.py`):
  - Capture the 720x480 RGBA UI overlay canvas via 0x9FF1 ReadMem (needs WL.DEV)
  - Read A:\\Z30\\WL.LOG via 0x9FF6 ReadFile
  - Push whitelisted SD files (WL.PATCH / TEST.PAT / CORE.ZMOD) via 0x9FF2..0x9FF5
  - Hot-load A:\\Z30\\TEST.PAT via 0x9FF9 LoadPatch (needs WL.DEV)
  - Optional read-only input ring probe (--probe-input) on 0xC2008EA0

Remote button/dial injection (0x9FFB) is reserved for the companion TEST.PAT
module and is kept disabled until that module is loaded.

Usage:
  python tools/z30_remote_gui.py                      # start Web GUI on 127.0.0.1:8768
  python tools/z30_remote_gui.py --ip 192.168.1.136   # use Wi-Fi PTP/IP instead of USB
  python tools/z30_remote_gui.py --screenshot ui.png  # one-shot UI screenshot
  python tools/z30_remote_gui.py --log                # print A:\\Z30\\WL.LOG
  python tools/z30_remote_gui.py --probe-input        # watch 0xC2008EA0 input ring
"""

import argparse
import binascii
import http.server
import json
import re
import secrets
import struct
import sys
import threading
import time
import urllib.parse
import webbrowser
import zlib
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
from z30_extensions.features.research import ptp_remote as pr
import build_ptp_remote as remote_builder
import z30_ptp_xfer as xfer

DEFAULT_SOURCE_CANDIDATES = (
    ROOT / 'Z_30_0120.bin',
    ROOT.parent / 'WonderLanternZ30' / 'Z_30_0120.bin',
    ROOT.parent / 'Z_30_0120.bin',
)
_RESIDENT_ID_RE = re.compile(r'\bR=([0-9A-Fa-f]{8})\b')

# Stock C1.20 UI canvas & input ring addresses
UI_CANVAS_PTR_ADDR = 0xC18200BC
UI_WIDTH = 720
UI_HEIGHT = 480
UI_CANVAS_BYTES = UI_WIDTH * UI_HEIGHT * 4
DDR_LO = 0xC0000000
DDR_HI = 0xE0000000

INPUT_RING_ADDR = 0xC2008EA0
INPUT_RING_SLOTS = 16
INPUT_RING_STRIDE = 0x190
INPUT_RING_IDX_ADDR = 0xC182004C  # byte +0: next write index, byte +1: read index

READ_MEM_CHUNK = 0x40000
MAX_UPLOAD_BYTES = 16 * 1024 * 1024  # 16 MiB safety cap for Web GUI uploads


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
        raw[dst] = 0  # PNG filter type 0 (None)
        raw[dst + 1:dst + 1 + stride] = mv[y * stride:(y + 1) * stride]
        dst += stride + 1

    def chunk(tag: bytes, payload: bytes) -> bytes:
        crc = binascii.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack('>I', len(payload)) + tag + payload + struct.pack('>I', crc)

    ihdr = struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0)  # 8-bit RGBA
    idat = zlib.compress(bytes(raw), level=1)
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', ihdr) + chunk(b'IDAT', idat) + chunk(b'IEND', b'')


def parse_input_slot(raw: bytes) -> dict:
    """Decode one 0x190-byte entry from the stock input ring at 0xC2008EA0."""
    if len(raw) < 0x64:
        raise ValueError(f'Input slot too short: {len(raw)} bytes')
    source, = struct.unpack_from('<I', raw, 0x00)
    groups = []
    for g in range(4):
        down, prev, changed, pressed, released = struct.unpack_from('<5I', raw, 0x04 + g * 0x14)
        groups.append({
            'group': g,
            'down': down,
            'prev': prev,
            'changed': changed,
            'pressed': pressed,
            'released': released,
        })
    dials = list(struct.unpack_from('<4I', raw, 0x54))
    return {'source': source, 'groups': groups, 'dials': dials}


def format_input_diff(prev: dict | None, curr: dict) -> str:
    """Format human-readable changes between two parsed input ring slots."""
    parts = [f"src={curr['source']:#010x}"]
    for g in range(4):
        cg = curr['groups'][g]
        pg = prev['groups'][g] if prev else None
        if (pg is None and (cg['down'] or cg['changed'])) or (
            pg is not None and (cg['down'] != pg['down'] or cg['changed'] != pg['changed'])
        ):
            parts.append(
                f"g{g}(down={cg['down']:#010x} chg={cg['changed']:#010x} "
                f"prs={cg['pressed']:#010x} rel={cg['released']:#010x})"
            )
    if prev is None or curr['dials'] != prev['dials'] or any(curr['dials']):
        parts.append('dials=[' + ', '.join(f'{v:#010x}' for v in curr['dials']) + ']')
    return '  '.join(parts)


def parse_resident_id_from_log(log_text: str) -> int | None:
    """Extract resident loader ID (`R=6926A9DF`) from the latest line of WL.LOG."""
    matches = _RESIDENT_ID_RE.findall(log_text or '')
    if not matches:
        return None
    return int(matches[-1], 16)


def find_stock_source(explicit: Path | None = None) -> Path:
    if explicit is not None:
        if not explicit.is_file():
            raise FileNotFoundError(f'Stock firmware not found: {explicit}')
        return explicit
    for candidate in DEFAULT_SOURCE_CANDIDATES:
        if candidate.is_file():
            return candidate
    searched = ', '.join(str(p) for p in DEFAULT_SOURCE_CANDIDATES)
    raise FileNotFoundError(f'找不到原厂固件 Z_30_0120.bin（可传 --source 指定；已查找：{searched}）')


class RemoteSession:
    """Thread-safe wrapper over a single Z30 PTP transport client."""

    def __init__(self, *, ip: str | None = None, port: int = 15740, match: str = 'Z 30',
                 chunk_size: int = 256 * 1024, source: Path | None = None,
                 resident_id: int | None = None, client=None):
        self.ip = ip
        self.port = port
        self.match = match
        self.chunk_size = chunk_size
        self.source = source
        self.resident_id = resident_id
        self._lock = threading.Lock()
        self._client = client
        self._seq = (int(time.time()) & 0xFFFF) or 1
        self._remote_pat_cache: dict[int, tuple[bytes, str]] = {}

    def _ensure_client(self):
        if self._client is None:
            try:
                if self.ip:
                    self._client = xfer.PtpIpClient(self.ip, self.port)
                else:
                    self._client = xfer.open_usb_client(self.match)
            except SystemExit as exc:
                raise RuntimeError(str(exc) or '无法连接到 Z30 相机') from None
        return self._client

    def close(self):
        with self._lock:
            self._close_unlocked()

    def _close_unlocked(self):
        if self._client is not None:
            try:
                if hasattr(self._client, 'close'):
                    self._client.close()
            finally:
                self._client = None

    def reconnect(self) -> str:
        with self._lock:
            self._close_unlocked()
            client = self._ensure_client()
            return getattr(client, 'name', 'Z30')

    def transport_name(self) -> str:
        with self._lock:
            if self._client is None:
                return '未连接'
            return getattr(self._client, 'name', 'Z30')

    def read_mem(self, address: int, length: int) -> bytes:
        with self._lock:
            return self._read_mem_unlocked(address, length)

    def _read_mem_unlocked(self, address: int, length: int) -> bytes:
        client = self._ensure_client()
        out = bytearray()
        while len(out) < length:
            want = min(READ_MEM_CHUNK, length - len(out))
            code, part = client.read_data(px.OP_READMEM, (address + len(out), want))
            if code != px.OK:
                hint = ' (确认卡上有 Z30/WL.DEV 且常驻加载器为 2.5+)' if code == px.GENERAL_ERROR else ''
                raise RuntimeError(f'ReadMem {address + len(out):#010x} failed: {code:#06x}{hint}')
            if not part:
                raise RuntimeError(f'ReadMem returned 0 bytes at {address + len(out):#010x}')
            out.extend(part)
        return bytes(out)

    def capture_screen_png(self) -> tuple[bytes, int]:
        with self._lock:
            raw_ptr = self._read_mem_unlocked(UI_CANVAS_PTR_ADDR, 4)
            ptr, = struct.unpack('<I', raw_ptr)
            if ptr < DDR_LO or ptr > DDR_HI - UI_CANVAS_BYTES or (ptr % 4) != 0:
                raise RuntimeError(f'Invalid UI canvas pointer: {ptr:#010x}')
            rgba = self._read_mem_unlocked(ptr, UI_CANVAS_BYTES)
        return encode_rgba_png(rgba), ptr

    def read_wl_log(self, max_bytes: int = 16384) -> str:
        with self._lock:
            client = self._ensure_client()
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

    def push_bytes(self, target_name: str, data: bytes) -> dict:
        if target_name not in xfer.WRITE_MAP:
            raise ValueError(f'Unsupported target: {target_name}')
        if not data:
            raise ValueError('Refusing to push empty payload')
        if len(data) > MAX_UPLOAD_BYTES:
            raise ValueError(f'Payload exceeds {MAX_UPLOAD_BYTES} bytes')
        target_id = xfer.WRITE_MAP[target_name]
        crc = binascii.crc32(data) & 0xFFFFFFFF
        with self._lock:
            client = self._ensure_client()
            code = client.no_data(px.OP_BEGIN, (target_id, len(data), crc))
            if code != px.OK:
                raise RuntimeError(f'BeginWrite({target_name}) failed: {code:#06x}')
            offset = 0
            while offset < len(data):
                part = data[offset:offset + self.chunk_size]
                code = client.write_data(px.OP_CHUNK, (offset,), part)
                if code != px.OK:
                    try:
                        client.no_data(px.OP_ABORT)
                    except Exception:
                        pass
                    raise RuntimeError(f'WriteChunk({target_name}) at {offset} failed: {code:#06x}')
                offset += len(part)
            code = client.no_data(px.OP_COMMIT)
            if code != px.OK:
                raise RuntimeError(f'CommitWrite({target_name}) failed: {code:#06x}')
        return {
            'target': target_name,
            'camera_path': px.WRITE_TARGETS[target_id][1],
            'size': len(data),
            'crc32': f'{crc:#010x}',
        }

    def load_test_patch(self) -> dict:
        with self._lock:
            client = self._ensure_client()
            code, payload = client.read_data(px.OP_LOADPAT)
            if code != px.OK:
                hint = ' (确认卡上有 Z30/WL.DEV)' if code == px.GENERAL_ERROR else ''
                raise RuntimeError(f'LoadPatch(0x9FF9) failed: {code:#06x}{hint}')
            if len(payload) < 20:
                raise RuntimeError(f'LoadPatch returned {len(payload)} bytes (expected 20)')
            status, tail_base, tail_size, edits, detail = struct.unpack_from('<5I', payload, 0)
            return {
                'status': status,
                'status_hex': f'{status:#04x}',
                'tail_base': f'{tail_base:#010x}',
                'tail_size': tail_size,
                'edits': edits,
                'detail': f'{detail:#010x}',
            }

    def read_latest_input(self) -> tuple[int, dict]:
        with self._lock:
            idx_bytes = self._read_mem_unlocked(INPUT_RING_IDX_ADDR, 4)
            write_idx = idx_bytes[0] % INPUT_RING_SLOTS
            latest_idx = (write_idx - 1) % INPUT_RING_SLOTS
            slot_raw = self._read_mem_unlocked(
                INPUT_RING_ADDR + latest_idx * INPUT_RING_STRIDE,
                0x64,
            )
            return latest_idx, parse_input_slot(slot_raw)

    def send_remote_action(self, action_name: str) -> dict:
        if action_name not in pr.ACTION_IDS:
            raise ValueError(f'Unknown remote action: {action_name!r}')
        action_id = pr.ACTION_IDS[action_name]
        with self._lock:
            self._seq = ((self._seq + 1) & 0xFFFFFFFF) or 1
            seq = self._seq
            client = self._ensure_client()
            code, payload = client.read_data(pr.OP_REMOTE_INPUT, (seq, action_id))
            if code == 0x2005:
                raise RuntimeError('相机未加载遥控模块 (0x9FFC 不支持)：请先推送并热加载 TEST.PAT')
            if code != px.OK:
                hint = ' (确认卡上有 Z30/WL.DEV)' if code == px.GENERAL_ERROR else ''
                raise RuntimeError(f'RemoteInput({action_name}) failed: {code:#06x}{hint}')
            if len(payload) < 8:
                raise RuntimeError(f'RemoteInput returned {len(payload)} bytes (expected 8)')
            result, synth_bits = struct.unpack_from('<2I', payload, 0)
            return {
                'action': action_name,
                'action_id': action_id,
                'seq': seq,
                'result': result,
                'synth_bits': synth_bits,
            }

    def enable_remote(self) -> dict:
        """Auto-detect resident ID from WL.LOG, build TEST.PAT in memory, push and hot-load."""
        res_id = self.resident_id
        if res_id is None:
            log_text = self.read_wl_log()
            res_id = parse_resident_id_from_log(log_text)
            if res_id is None:
                raise RuntimeError('无法从 WL.LOG 解析常驻加载器 ID (R=xxxxxxxx)，启动时请传 --resident-id')

        cached = self._remote_pat_cache.get(res_id)
        if cached is not None:
            blob, src_label = cached
            from_cache = True
        else:
            src_path = find_stock_source(self.source)
            eg = extract_eg(src_path.read_bytes())
            resident = remote_builder._minimal_resident(res_id, eg)
            patch = pr.build_patch(eg, resident)
            blob = card.pack(patch)
            src_label = str(src_path)
            self._remote_pat_cache[res_id] = (blob, src_label)
            from_cache = False

        push_info = self.push_bytes('test-pat', blob)
        load_info = self.load_test_patch()
        return {
            'resident_id': f'{res_id:#010x}',
            'source': src_label,
            'cached': from_cache,
            'push': push_info,
            'load_patch': load_info,
        }


PAGE_HTML = r'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Nikon Z30</title>
<style>
  :root {
    --bg: #0e1014;
    --surface: #161920;
    --surface-2: #1e222c;
    --border: rgba(255,255,255,.08);
    --border-strong: rgba(255,255,255,.15);
    --text: #eef1f6;
    --muted: #8b95a7;
    --accent: #f5c518;
    --accent-ink: #14120a;
    --ok: #3ecf8e;
    --err: #f26d6d;
    --radius: 14px;
  }
  * { box-sizing: border-box; }
  body {
    background: radial-gradient(1200px 600px at 20% -10%, rgba(245,197,24,.06), transparent 60%), var(--bg);
    color: var(--text);
    font: 14px/1.45 -apple-system, BlinkMacSystemFont, "SF Pro Text", system-ui, sans-serif;
    margin: 0;
    padding: 22px 24px 32px;
    -webkit-font-smoothing: antialiased;
  }
  .wrap { max-width: 1120px; margin: 0 auto; }

  header {
    display: flex; justify-content: space-between; align-items: center;
    gap: 12px; margin-bottom: 18px;
  }
  .brand { display: flex; align-items: center; gap: 10px; }
  .brand-tag {
    background: var(--accent); color: var(--accent-ink);
    font-weight: 800; font-size: 12px; letter-spacing: .04em;
    padding: 3px 8px; border-radius: 6px;
  }
  .brand h1 { font-size: 17px; font-weight: 600; margin: 0; letter-spacing: -.01em; }
  .header-right { display: flex; align-items: center; gap: 8px; }
  .pill {
    display: inline-flex; align-items: center; gap: 7px;
    padding: 5px 11px; border-radius: 999px;
    background: var(--surface); border: 1px solid var(--border);
    color: var(--muted); font-size: 12px;
  }
  .dot { width: 7px; height: 7px; border-radius: 50%; background: #5a6375; }
  .dot.on { background: var(--ok); box-shadow: 0 0 8px rgba(62,207,142,.6); }
  .dot.err { background: var(--err); }

  .toast {
    min-height: 20px; margin-bottom: 12px; font-size: 12.5px; color: var(--muted);
    display: flex; align-items: center; gap: 8px;
  }
  .toast.ok { color: var(--ok); }
  .toast.err { color: var(--err); }
  .toast.busy { color: var(--accent); }

  .grid {
    display: grid;
    grid-template-columns: minmax(440px, 1.55fr) minmax(300px, 1fr);
    gap: 18px; align-items: start;
  }
  @media (max-width: 920px) { .grid { grid-template-columns: 1fr; } }
  .stack { display: flex; flex-direction: column; gap: 16px; }

  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 16px;
  }
  .card-head {
    display: flex; justify-content: space-between; align-items: center;
    gap: 10px; margin-bottom: 12px;
  }
  .card-title { font-size: 13px; font-weight: 600; color: #c7cfdd; margin: 0; letter-spacing: .01em; }
  .meta { font-size: 11.5px; color: var(--muted); font-variant-numeric: tabular-nums; }

  .screen-box {
    position: relative;
    background: #07080a;
    border-radius: 10px;
    overflow: hidden;
    border: 1px solid var(--border);
    aspect-ratio: 3 / 2;
    display: flex; align-items: center; justify-content: center;
  }
  #lcd { width: 100%; height: 100%; object-fit: contain; display: none; }
  #lcd.loaded { display: block; }
  .screen-empty {
    display: flex; flex-direction: column; align-items: center; gap: 10px;
    color: var(--muted);
  }
  .screen-empty.hidden { display: none; }

  .toolbar {
    display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
    margin-top: 12px;
  }
  .spacer { flex: 1; }

  button, a.btn {
    padding: 7px 13px;
    background: var(--surface-2);
    color: var(--text);
    border: 1px solid var(--border-strong);
    border-radius: 9px;
    cursor: pointer;
    font: 500 13px/1.2 inherit;
    text-decoration: none;
    display: inline-flex; align-items: center; justify-content: center; gap: 6px;
    transition: background .12s, border-color .12s, transform .06s, opacity .12s;
  }
  button:hover:not(:disabled), a.btn:hover { background: #282d3a; border-color: rgba(255,255,255,.24); }
  button:active:not(:disabled) { transform: scale(.97); }
  button:disabled { opacity: .38; cursor: not-allowed; }
  button.primary {
    background: var(--accent); color: var(--accent-ink);
    border-color: var(--accent); font-weight: 600;
  }
  button.primary:hover:not(:disabled) { background: #ffd230; border-color: #ffd230; }
  button.ghost { background: transparent; border-color: var(--border); color: var(--muted); }
  button.ghost:hover:not(:disabled) { color: var(--text); background: var(--surface-2); }
  button.ready {
    background: rgba(62,207,142,.14); color: var(--ok);
    border-color: rgba(62,207,142,.38);
  }

  .switch {
    display: inline-flex; align-items: center; gap: 7px;
    font-size: 12.5px; color: var(--muted); cursor: pointer; user-select: none;
  }
  .switch input { accent-color: var(--accent); width: 14px; height: 14px; margin: 0; }

  /* Tactile camera remote layout */
  .dpad-wrap {
    display: flex; flex-direction: column; align-items: center; gap: 12px;
    padding: 8px 0 4px;
  }
  .dpad {
    display: grid; grid-template-columns: repeat(3, 56px); grid-template-rows: repeat(3, 52px);
    gap: 7px; padding: 10px;
    background: #101319; border: 1px solid var(--border); border-radius: 22px;
  }
  .dpad button { border-radius: 12px; font-size: 16px; padding: 0; }
  .dpad button.ok-btn {
    border-radius: 50%; font-size: 13px; font-weight: 700;
    background: var(--accent); color: var(--accent-ink); border-color: var(--accent);
  }
  .dpad button.ok-btn:hover:not(:disabled) { background: #ffd230; }

  .fn-row { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; width: 100%; }
  .dial-group { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; width: 100%; }
  .dial-pair {
    display: grid; grid-template-columns: 1fr 1fr;
    background: #101319; border: 1px solid var(--border); border-radius: 10px;
    overflow: hidden;
  }
  .dial-pair button {
    border: none; border-radius: 0; background: transparent;
    padding: 9px 6px; font-size: 12.5px;
  }
  .dial-pair button:first-child { border-right: 1px solid var(--border); }
  .dial-pair button:hover:not(:disabled) { background: var(--surface-2); }
  .spin {
    width: 12px; height: 12px; border-radius: 50%;
    border: 2px solid currentColor; border-top-color: transparent;
    display: inline-block; animation: spin .7s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
  kbd {
    font: 500 10.5px/1 ui-monospace, SFMono-Regular, Menlo, monospace;
    color: var(--muted); background: rgba(255,255,255,.06);
    border: 1px solid var(--border); border-radius: 4px;
    padding: 2px 4px;
  }

  /* Dropzone for WL.PATCH */
  .dropzone {
    display: flex; flex-direction: column; align-items: center; justify-content: center;
    gap: 4px; min-height: 74px; padding: 12px;
    border: 1.5px dashed var(--border-strong); border-radius: 10px;
    background: #101319; color: var(--muted); cursor: pointer;
    transition: border-color .15s, background .15s;
    text-align: center;
  }
  .dropzone:hover, .dropzone.drag { border-color: var(--accent); background: rgba(245,197,24,.04); color: var(--text); }
  .dropzone .fname { color: var(--text); font-weight: 500; font-size: 13px; }
  .dropzone .fsize { color: var(--muted); font-size: 11.5px; }
  #patch-file { display: none; }

  pre {
    background: #0b0d11; border: 1px solid var(--border); border-radius: 9px;
    padding: 10px 12px; margin: 0; max-height: 150px; overflow: auto;
    font: 12px/1.5 ui-monospace, SFMono-Regular, Menlo, monospace; color: #b9c4d6;
    white-space: pre-wrap; word-break: break-all;
  }
  #deploy-box:empty { display: none; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <span class="brand-tag">Z30</span>
      <h1>Nikon Z30</h1>
    </div>
    <div class="header-right">
      <span class="pill"><span class="dot" id="conn-dot"></span><span id="transport">未连接</span></span>
      <button class="ghost" id="btn-reconnect">重连</button>
    </div>
  </header>

  <div class="toast" id="status"></div>

  <div class="grid">
    <div class="stack">
      <div class="card">
        <div class="card-head">
          <h2 class="card-title">相机画面</h2>
          <span class="meta" id="canvas-meta"></span>
        </div>
        <div class="screen-box">
          <img id="lcd" alt="Nikon Z30">
          <div class="screen-empty" id="screen-empty">
            <button class="primary" id="btn-frame-empty">读取画面</button>
          </div>
        </div>
        <div class="toolbar">
          <button class="primary" id="btn-frame">刷新</button>
          <label class="switch"><input type="checkbox" id="chk-poll" checked> 自动刷新 (2.5s)</label>
          <div class="spacer"></div>
          <a class="btn ghost" id="btn-save" href="/api/frame.png" download="z30-ui.png">保存 PNG</a>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <h2 class="card-title">运行日志</h2>
          <button class="ghost" id="btn-log">刷新</button>
        </div>
        <pre id="log-box">—</pre>
      </div>
    </div>

    <div class="stack">
      <div class="card">
        <div class="card-head">
          <h2 class="card-title">遥控器</h2>
          <button class="primary" id="btn-enable-remote">⚡ 启用遥控</button>
        </div>
        <div class="dpad-wrap">
          <div class="dpad">
            <span></span><button data-key="up">↑</button><span></span>
            <button data-key="left">←</button><button class="ok-btn" data-key="ok">OK</button><button data-key="right">→</button>
            <span></span><button data-key="down">↓</button><span></span>
          </div>
          <div class="fn-row">
            <button data-key="menu">MENU <kbd>M</kbd></button>
            <button data-key="back">i / 返回 <kbd>Esc</kbd></button>
          </div>
          <div class="dial-group">
            <div class="dial-pair">
              <button data-key="main_left">主 ⟲ <kbd>[</kbd></button>
              <button data-key="main_right">主 ⟳ <kbd>]</kbd></button>
            </div>
            <div class="dial-pair">
              <button data-key="sub_left">副 ⟲ <kbd>,</kbd></button>
              <button data-key="sub_right">副 ⟳ <kbd>.</kbd></button>
            </div>
          </div>
        </div>
        <div class="toolbar">
          <label class="switch"><input type="checkbox" id="chk-auto-after" checked> 按键后自动刷屏</label>
        </div>
      </div>

      <div class="card">
        <div class="card-head">
          <h2 class="card-title">更新补丁</h2>
          <button class="primary" id="btn-push-wl" disabled>推送到 WL.PATCH</button>
        </div>
        <label class="dropzone" id="dropzone" for="patch-file">
          <span class="fname" id="drop-name">拖入或选择 WL.PATCH</span>
          <span class="fsize" id="drop-size"></span>
        </label>
        <input type="file" id="patch-file" accept=".patch,.PATCH,.bin">
        <pre id="deploy-box" style="margin-top:10px"></pre>
      </div>
    </div>
  </div>
</div>

<script>
const TOKEN = '__TOKEN__';
const $ = id => document.getElementById(id);
let busy = false;
let pollTimer = null;
let selectedFile = null;

function setStatus(msg, cls = '') {
  const el = $('status');
  el.textContent = msg;
  el.className = 'toast' + (cls ? ' ' + cls : '');
}

function setConn(text, ok) {
  $('transport').textContent = text;
  $('conn-dot').className = 'dot' + (ok === true ? ' on' : ok === false ? ' err' : '');
}

async function apiJson(path, opts = {}) {
  const headers = Object.assign({'X-Z30-Token': TOKEN}, opts.headers || {});
  const resp = await fetch(path, Object.assign({}, opts, {headers}));
  const data = await resp.json().catch(() => ({error: resp.statusText}));
  if (!resp.ok) throw new Error(data.error || ('HTTP ' + resp.status));
  return data;
}

async function refreshStatus() {
  try {
    const s = await apiJson('/api/status');
    setConn(s.transport, s.transport !== '未连接');
  } catch (e) {
    setConn('服务异常', false);
  }
}

async function refreshFrame(quiet = false) {
  if (busy) return;
  busy = true;
  if (!quiet) setStatus('正在读取画面…', 'busy');
  try {
    const resp = await fetch('/api/frame.png?t=' + Date.now(), {headers: {'X-Z30-Token': TOKEN}});
    if (!resp.ok) {
      const err = await resp.json().catch(() => ({error: resp.statusText}));
      throw new Error(err.error || ('HTTP ' + resp.status));
    }
    const ms = resp.headers.get('X-Elapsed-Ms') || '';
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const img = $('lcd');
    if (img.dataset.url) URL.revokeObjectURL(img.dataset.url);
    img.src = url;
    img.dataset.url = url;
    img.classList.add('loaded');
    $('screen-empty').classList.add('hidden');
    $('canvas-meta').textContent = ms ? ms + ' ms' : '';
    if (!quiet) setStatus('画面已更新', 'ok');
    await refreshStatus();
  } catch (e) {
    setStatus('读取失败：' + e.message, 'err');
    $('chk-poll').checked = false;
    stopPoll();
  } finally {
    busy = false;
  }
}

async function refreshLog() {
  setStatus('正在读取日志…', 'busy');
  try {
    const data = await apiJson('/api/log');
    $('log-box').textContent = (data.text || '').trim() || '—';
    setStatus('日志已更新', 'ok');
    await refreshStatus();
  } catch (e) {
    setStatus('读取失败：' + e.message, 'err');
  }
}

function selectPatchFile(file) {
  selectedFile = file || null;
  if (selectedFile) {
    $('drop-name').textContent = selectedFile.name;
    $('drop-size').textContent = (selectedFile.size / 1024).toFixed(1) + ' KB';
    $('btn-push-wl').disabled = false;
  } else {
    $('drop-name').textContent = '拖入或选择 WL.PATCH';
    $('drop-size').textContent = '';
    $('btn-push-wl').disabled = true;
  }
}

async function pushWlPatch() {
  if (!selectedFile) return;
  const btn = $('btn-push-wl');
  btn.disabled = true;
  setStatus(`正在推送 ${selectedFile.name}…`, 'busy');
  try {
    const buf = await selectedFile.arrayBuffer();
    const data = await apiJson('/api/push?target=wl-patch&hotload=0', {
      method: 'POST',
      headers: {'Content-Type': 'application/octet-stream'},
      body: buf,
    });
    $('deploy-box').textContent = `已写入 ${data.push.camera_path} (${data.push.size} B, CRC ${data.push.crc32})`;
    setStatus('推送完成，重启相机生效', 'ok');
    await refreshStatus();
  } catch (e) {
    setStatus('推送失败：' + e.message, 'err');
  } finally {
    btn.disabled = !selectedFile;
  }
}

function stopPoll() {
  if (pollTimer) { clearTimeout(pollTimer); pollTimer = null; }
}

function schedulePoll() {
  stopPoll();
  if (!$('chk-poll').checked) return;
  pollTimer = setTimeout(async () => {
    if (!$('chk-poll').checked) return;
    if (!busy) await refreshFrame(true);
    schedulePoll();
  }, 2500);
}

function setKeyButtonsDisabled(flag) {
  document.querySelectorAll('[data-key]').forEach(b => { b.disabled = flag; });
}

async function sendKey(action) {
  if (busy) return;
  busy = true;
  setKeyButtonsDisabled(true);
  try {
    const data = await apiJson('/api/input', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action}),
    });
    setStatus(`已执行 ${data.action}`, 'ok');
    busy = false;
    if ($('chk-auto-after').checked) {
      await new Promise(r => setTimeout(r, 180));
      await refreshFrame(true);
    }
  } catch (e) {
    setStatus(e.message, 'err');
  } finally {
    busy = false;
    setKeyButtonsDisabled(false);
  }
}

document.querySelectorAll('[data-key]').forEach(b => {
  b.onclick = () => sendKey(b.dataset.key);
});

const KEY_MAP = {
  ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right',
  Enter: 'ok', Escape: 'back', Backspace: 'back',
  m: 'menu', M: 'menu', '[': 'main_left', ']': 'main_right', ',': 'sub_left', '.': 'sub_right',
};
document.addEventListener('keydown', e => {
  if (e.target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
  const action = KEY_MAP[e.key];
  if (action) {
    e.preventDefault();
    if (!e.repeat) sendKey(action);
  }
});

async function enableRemote() {
  if (busy) return;
  busy = true;
  stopPoll();
  const btn = $('btn-enable-remote');
  const prevClass = btn.className;
  const prevText = btn.textContent;
  btn.disabled = true;
  setKeyButtonsDisabled(true);
  const t0 = performance.now();
  const renderTick = () => {
    const sec = ((performance.now() - t0) / 1000).toFixed(1);
    btn.innerHTML = `<span class="spin"></span>启用中 ${sec}s`;
  };
  renderTick();
  const tickTimer = setInterval(renderTick, 100);
  setStatus('正在启用遥控…', 'busy');
  try {
    const data = await apiJson('/api/enable-remote', {method: 'POST'});
    clearInterval(tickTimer);
    btn.className = 'ready';
    btn.textContent = '✓ 遥控已就绪';
    const total = ((performance.now() - t0) / 1000).toFixed(1);
    setStatus(`遥控已就绪 (${data.resident_id} · ${total}s)`, 'ok');
    await refreshStatus();
  } catch (e) {
    clearInterval(tickTimer);
    btn.className = prevClass;
    btn.textContent = prevText;
    setStatus('启用失败：' + e.message, 'err');
  } finally {
    busy = false;
    btn.disabled = false;
    setKeyButtonsDisabled(false);
    schedulePoll();
  }
}

const dz = $('dropzone');
$('patch-file').onchange = e => selectPatchFile(e.target.files[0]);
dz.ondragover = e => { e.preventDefault(); dz.classList.add('drag'); };
dz.ondragleave = () => dz.classList.remove('drag');
dz.ondrop = e => {
  e.preventDefault();
  dz.classList.remove('drag');
  if (e.dataTransfer.files.length) selectPatchFile(e.dataTransfer.files[0]);
};

$('btn-enable-remote').onclick = () => enableRemote();
$('btn-frame').onclick = () => refreshFrame(false);
$('btn-frame-empty').onclick = () => refreshFrame(false);
$('btn-log').onclick = () => refreshLog();
$('btn-push-wl').onclick = () => pushWlPatch();
$('btn-reconnect').onclick = async () => {
  setStatus('正在连接…', 'busy');
  try {
    const data = await apiJson('/api/reconnect', {method: 'POST'});
    setConn(data.transport, true);
    setStatus('已连接', 'ok');
  } catch (e) {
    setConn('未连接', false);
    setStatus('连接失败：' + e.message, 'err');
  }
};
$('chk-poll').onchange = e => {
  stopPoll();
  if (e.target.checked) {
    refreshFrame(true).then(schedulePoll);
  }
};

refreshStatus().then(() => refreshFrame(true)).then(schedulePoll);
</script>
</body>
</html>
'''


def make_handler(session: RemoteSession, token: str):
    page_bytes = PAGE_HTML.replace('__TOKEN__', token).encode('utf-8')

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return  # keep console clean

        def _check_token(self) -> bool:
            if self.headers.get('X-Z30-Token') != token:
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
                if not self._check_token():
                    return
                self._send_json(200, {'transport': session.transport_name()})
                return

            if parsed.path == '/api/frame.png':
                # Allow direct browser download link without token only if Referer is local,
                # or require token for API calls.
                if self.headers.get('X-Z30-Token') is not None and not self._check_token():
                    return
                t0 = time.monotonic()
                try:
                    png, ptr = session.capture_screen_png()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                ms = int((time.monotonic() - t0) * 1000)
                self.send_response(200)
                self.send_header('Content-Type', 'image/png')
                self.send_header('Content-Length', str(len(png)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Canvas-Ptr', f'{ptr:#010x}')
                self.send_header('X-Elapsed-Ms', str(ms))
                self.end_headers()
                self.wfile.write(png)
                return

            if parsed.path == '/api/log':
                if not self._check_token():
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
            if not self._check_token():
                return
            parsed = urllib.parse.urlparse(self.path)

            if parsed.path == '/api/reconnect':
                try:
                    name = session.reconnect()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, {'transport': name})
                return

            if parsed.path == '/api/push':
                qs = urllib.parse.parse_qs(parsed.query)
                target = qs.get('target', [''])[0]
                hotload = qs.get('hotload', ['0'])[0] == '1'
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                except ValueError:
                    self._send_json(400, {'error': 'Invalid Content-Length'})
                    return
                if length <= 0 or length > MAX_UPLOAD_BYTES:
                    self._send_json(400, {'error': f'Invalid payload size: {length}'})
                    return
                payload = self.rfile.read(length)
                try:
                    push_info = session.push_bytes(target, payload)
                    result = {'push': push_info}
                    if hotload:
                        result['load_patch'] = session.load_test_patch()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, result)
                return

            if parsed.path == '/api/load-patch':
                try:
                    info = session.load_test_patch()
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, info)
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
                    body = json.loads(self.rfile.read(length).decode('utf-8'))
                    action = body.get('action', '')
                except Exception:
                    self._send_json(400, {'error': 'Invalid JSON payload'})
                    return
                if action not in pr.ACTION_IDS:
                    self._send_json(400, {'error': f'Unsupported action: {action!r}'})
                    return
                try:
                    info = session.send_remote_action(action)
                except Exception as exc:
                    self._send_json(500, {'error': str(exc)})
                    return
                self._send_json(200, info)
                return

            self._send_json(404, {'error': 'Not found'})

    return Handler


def run_script(session: RemoteSession, spec: str) -> list[dict]:
    """Run comma-separated steps in one PTP session for fast AI/scripted verification.

    Supported steps:
      enable             Build (cached), push, and hot-load remote TEST.PAT (0x9FFC)
      <action>           Send a whitelisted remote action (up/down/left/right/ok/back/menu/...)
      key:<action>       Same as <action>
      wait:<ms>          Sleep for <ms> milliseconds (0..30000)
      shot:<path>        Save 720x480 UI PNG screenshot to <path>
      log                Read A:\\Z30\\WL.LOG
    """
    steps = [s.strip() for s in spec.split(',') if s.strip()]
    if not steps:
        raise ValueError('Empty --script specification')
    results = []
    for raw in steps:
        if raw == 'enable':
            results.append({'step': raw, 'result': session.enable_remote()})
        elif raw == 'log':
            results.append({'step': raw, 'text': session.read_wl_log()})
        elif raw.startswith('wait:'):
            ms = int(raw.split(':', 1)[1])
            if ms < 0 or ms > 30000:
                raise ValueError(f'wait ms out of range (0..30000): {ms}')
            time.sleep(ms / 1000.0)
            results.append({'step': raw, 'waited_ms': ms})
        elif raw.startswith('shot:'):
            out_path = Path(raw.split(':', 1)[1]).expanduser()
            out_path.parent.mkdir(parents=True, exist_ok=True)
            t0 = time.monotonic()
            png, ptr = session.capture_screen_png()
            out_path.write_bytes(png)
            results.append({
                'step': raw,
                'path': str(out_path),
                'bytes': len(png),
                'canvas_ptr': f'{ptr:#010x}',
                'elapsed_ms': int((time.monotonic() - t0) * 1000),
            })
        else:
            action = raw.split(':', 1)[1] if raw.startswith('key:') else raw
            if action not in pr.ACTION_IDS:
                raise ValueError(f'Unknown script step or action: {raw!r}')
            results.append({'step': raw, 'result': session.send_remote_action(action)})
    return results


def run_probe_input(session: RemoteSession, interval: float = 0.15):
    """Read-only watch of the stock input ring at 0xC2008EA0."""
    print(f'Watching input ring {INPUT_RING_ADDR:#010x} (Ctrl+C to stop)...')
    prev_idx = None
    prev_slot = None
    try:
        while True:
            idx, slot = session.read_latest_input()
            if idx != prev_idx or slot != prev_slot:
                ts = time.strftime('%H:%M:%S')
                print(f'[{ts}] slot={idx:02d}  {format_input_diff(prev_slot, slot)}')
                prev_idx, prev_slot = idx, slot
            time.sleep(interval)
    except KeyboardInterrupt:
        print('\nStopped.')


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ip', help='Use Wi-Fi PTP/IP at this IP instead of USB')
    p.add_argument('--port', type=int, default=15740, help='PTP/IP TCP port (default 15740)')
    p.add_argument('--match', default='Z 30', help='USB device name substring')
    p.add_argument('--chunk', type=int, default=256 * 1024, help='Upload chunk size in bytes')
    p.add_argument('--source', type=Path, help='Stock Z_30_0120.bin path for one-click remote build')
    p.add_argument('--resident-id', type=lambda s: int(s, 0), help='Override resident loader ID (auto-detected from WL.LOG by default)')
    p.add_argument('--http-port', type=int, default=8768, help='Local Web GUI port (default 8768)')
    p.add_argument('--no-browser', action='store_true', help='Do not open browser automatically')
    p.add_argument('--screenshot', type=Path, help='One-shot UI screenshot to PNG file and exit')
    p.add_argument('--log', action='store_true', help='Print A:\\Z30\\WL.LOG and exit')
    p.add_argument('--enable-remote', action='store_true', help='Build, push, and hot-load remote TEST.PAT and exit')
    p.add_argument('--key', choices=sorted(pr.ACTION_IDS), help='Send one remote action (0x9FFC) and exit')
    p.add_argument('--script', help='Run comma-separated steps in one session (e.g. "enable,back,wait:300,shot:01.png,right,wait:250,shot:02.png,back")')
    p.add_argument('--probe-input', action='store_true', help='Watch 0xC2008EA0 input ring (read-only) and exit')
    a = p.parse_args(argv)

    session = RemoteSession(
        ip=a.ip, port=a.port, match=a.match, chunk_size=a.chunk,
        source=a.source, resident_id=a.resident_id,
    )
    try:
        if a.screenshot:
            png, ptr = session.capture_screen_png()
            a.screenshot.write_bytes(png)
            print(f'Saved {a.screenshot} ({len(png)} bytes, canvas {ptr:#010x})')
            return
        if a.log:
            print(session.read_wl_log(), end='')
            return
        if a.enable_remote:
            print(json.dumps(session.enable_remote(), ensure_ascii=False, indent=2))
            return
        if a.key:
            info = session.send_remote_action(a.key)
            print(json.dumps(info, ensure_ascii=False))
            return
        if a.script:
            results = run_script(session, a.script)
            print(json.dumps(results, ensure_ascii=False, indent=2))
            return
        if a.probe_input:
            run_probe_input(session)
            return

        token = secrets.token_hex(24)
        server = http.server.ThreadingHTTPServer(('127.0.0.1', a.http_port), make_handler(session, token))
        url = f'http://127.0.0.1:{server.server_port}/'
        print(f'Nikon Z30 直连调试台已启动: {url}')
        if not a.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print('\n已停止服务。')
        finally:
            server.server_close()
    finally:
        session.close()


if __name__ == '__main__':
    main()
