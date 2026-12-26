# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Push/pull whitelisted SD card files on Nikon Z30 over USB (Windows WPD / macOS ImageCaptureCore) or Wi-Fi (PTP/IP).

Requires a WL.PATCH containing `ptp_xfer` (0x9FF2..0x9FF6) on the camera.

Examples (USB via Windows WPD or macOS ImageCaptureCore — no driver change needed;
macOS requires Xcode Command Line Tools `clang` to build a cached helper on first run):
  python tools/z30_ptp_xfer.py push --target wl-patch output/card/Z30/WL.PATCH
  python tools/z30_ptp_xfer.py push --target zimage build/linux/zImage
  python tools/z30_ptp_xfer.py pull --file wl-log --out WL.LOG
  python tools/z30_ptp_xfer.py abort

Card mods (needs a WL.PATCH with the Core API; sync-mods needs the Phase 5 CHECK op):
  python tools/z30_ptp_xfer.py sync-mods output/kit            # only changed Z30/MODS files, MODS.LST last
  python tools/z30_ptp_xfer.py sync-mods output/kit --keep-list --dry-run

Examples (Wi-Fi LAN via stock PTP/IP on TCP 15740):
  python tools/z30_ptp_xfer.py --ip 192.168.1.136 push --target wl-patch output/card/Z30/WL.PATCH
  python tools/z30_ptp_xfer.py --ip 192.168.1.136 pull --file wl-log --out WL.LOG
"""

import argparse
import binascii
import ctypes
import socket
import struct
import sys
from ctypes import c_ubyte, c_ushort, POINTER, byref, c_wchar_p
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from z30_extensions.features.card import core_api as capi, debug_ptp as px
from z30_extensions.features.research import ptp_read_name as prn

WRITE_MAP = {name: i for i, (name, _, _) in enumerate(px.WRITE_TARGETS)}
READ_MAP = {name: i for i, (name, _) in enumerate(px.READ_TARGETS)}


# --- Windows WPD USB transport -----------------------------------------------


class WpdClient:
    def __init__(self, match='Z 30'):
        import comtypes
        import comtypes.client
        from comtypes import GUID

        comtypes.client.GetModule('portabledeviceapi.dll')
        comtypes.client.GetModule('portabledevicetypes.dll')
        from comtypes.gen import PortableDeviceApiLib as api
        from comtypes.gen import PortableDeviceTypesLib as types

        self.api, self.types = api, types
        self.MTP_EXT = GUID('{4D545058-1A2E-4106-A357-771E0819FC56}')
        self.COMMON = GUID('{F0422A9C-5DC8-4440-B5BD-5DF28835658A}')
        self.CMD_WITHOUT_DATA = 12
        self.CMD_WITH_DATA_TO_READ = 13
        self.CMD_WITH_DATA_TO_WRITE = 14
        self.CMD_READ_DATA = 15
        self.CMD_WRITE_DATA = 16
        self.CMD_END_DATA = 17
        self.P_OPCODE, self.P_PARAMS, self.P_RESPONSE_CODE = 1001, 1002, 1003
        self.P_CONTEXT, self.P_TOTAL = 1006, 1007
        self.P_TO_READ, self.P_READ = 1008, 1009
        self.P_TO_WRITE, self.P_WRITTEN = 1010, 1011
        self.P_DATA = 1012
        self.P_CATEGORY, self.P_COMMAND_ID, self.P_HRESULT = 1001, 1002, 1003

        manager = comtypes.client.CreateObject(api.PortableDeviceManager, interface=api.IPortableDeviceManager)
        count = manager.GetDevices(POINTER(c_wchar_p)(), 0)[1]
        ids = (c_wchar_p * count)()
        manager.GetDevices(ctypes.cast(ids, POINTER(c_wchar_p)), count)
        self.device_id = None
        for device_id in ids[:count]:
            length = manager.GetDeviceFriendlyName(device_id, POINTER(c_ushort)(), 0)[1]
            name = ctypes.create_unicode_buffer(length)
            manager.GetDeviceFriendlyName(device_id, ctypes.cast(name, POINTER(c_ushort)), length)
            if match in name.value:
                self.device_id, self.name = device_id, name.value
                break
        if self.device_id is None:
            raise SystemExit(f'No WPD device matching {match!r}')
        self.device = comtypes.client.CreateObject(api.PortableDevice, interface=api.IPortableDevice)
        client = comtypes.client.CreateObject(types.PortableDeviceValues, interface=types.IPortableDeviceValues)
        self.device.Open(self.device_id, client)

    def _call(self, values, method, fmtid, pid, *args):
        for module in (self.types, self.api):
            key = module._tagpropertykey()
            key.fmtid, key.pid = fmtid, pid
            try:
                return getattr(values, method)(byref(key), *args)
            except ctypes.ArgumentError:
                continue
        raise TypeError(f'No property key type accepted by {method}')

    def _values(self):
        import comtypes.client

        return comtypes.client.CreateObject(self.types.PortableDeviceValues, interface=self.types.IPortableDeviceValues)

    def _cmd(self, command_id, opcode=None, params=(), extra=None):
        import comtypes.client

        values = self._values()
        self._call(values, 'SetGuidValue', self.COMMON, self.P_CATEGORY, self.MTP_EXT)
        self._call(values, 'SetUnsignedIntegerValue', self.COMMON, self.P_COMMAND_ID, command_id)
        if opcode is not None:
            self._call(values, 'SetUnsignedIntegerValue', self.MTP_EXT, self.P_OPCODE, opcode)
            col = comtypes.client.CreateObject(
                self.types.PortableDevicePropVariantCollection,
                interface=self.types.IPortableDevicePropVariantCollection,
            )
            for p in params:
                v = self.types.tag_inner_PROPVARIANT()
                v.vt = 19  # VT_UI4
                getattr(v, v._fields_[-1][0]).ulVal = p & 0xFFFFFFFF
                col.Add(v)
            self._call(values, 'SetIPortableDevicePropVariantCollectionValue', self.MTP_EXT, self.P_PARAMS, col)
        if extra:
            extra(values)
        res = self.device.SendCommand(0, values)
        hr = self._call(res, 'GetErrorValue', self.COMMON, self.P_HRESULT)
        if hr:
            raise OSError(f'WPD command {command_id} failed: HRESULT {hr & 0xFFFFFFFF:#010x}')
        return res

    def _resp(self, res):
        return self._call(res, 'GetUnsignedIntegerValue', self.MTP_EXT, self.P_RESPONSE_CODE)

    def no_data(self, opcode, params=()):
        return self._resp(self._cmd(self.CMD_WITHOUT_DATA, opcode, params))

    def read_data(self, opcode, params=()):
        res = self._cmd(self.CMD_WITH_DATA_TO_READ, opcode, params)
        ctx = self._call(res, 'GetStringValue', self.MTP_EXT, self.P_CONTEXT)
        total = self._call(res, 'GetUnsignedLargeIntegerValue', self.MTP_EXT, self.P_TOTAL)
        data = bytearray()
        while len(data) < total:
            want = min(total - len(data), 0x40000)

            def setup(v, want=want):
                self._call(v, 'SetStringValue', self.MTP_EXT, self.P_CONTEXT, ctx)
                self._call(v, 'SetUnsignedIntegerValue', self.MTP_EXT, self.P_TO_READ, want)
                self._call(v, 'SetBufferValue', self.MTP_EXT, self.P_DATA, (c_ubyte * want)(), want)

            chunk = self._cmd(self.CMD_READ_DATA, extra=setup)
            got = self._call(chunk, 'GetUnsignedIntegerValue', self.MTP_EXT, self.P_READ)
            buf, _ = self._call(chunk, 'GetBufferValue', self.MTP_EXT, self.P_DATA)
            data.extend(bytes(buf[:got]))
            ctypes.windll.ole32.CoTaskMemFree(buf)
            if got == 0:
                break
        end = self._cmd(
            self.CMD_END_DATA, extra=lambda v: self._call(v, 'SetStringValue', self.MTP_EXT, self.P_CONTEXT, ctx)
        )
        return self._resp(end), bytes(data)

    def write_data(self, opcode, params, payload: bytes):
        def start_extra(v):
            self._call(v, 'SetUnsignedLargeIntegerValue', self.MTP_EXT, self.P_TOTAL, len(payload))

        res = self._cmd(self.CMD_WITH_DATA_TO_WRITE, opcode, params, extra=start_extra)
        ctx = self._call(res, 'GetStringValue', self.MTP_EXT, self.P_CONTEXT)
        pos = 0
        while pos < len(payload):
            part = payload[pos : pos + 0x40000]
            arr = (c_ubyte * len(part)).from_buffer_copy(part)

            def wr_extra(v, arr=arr, n=len(part)):
                self._call(v, 'SetStringValue', self.MTP_EXT, self.P_CONTEXT, ctx)
                self._call(v, 'SetUnsignedIntegerValue', self.MTP_EXT, self.P_TO_WRITE, n)
                self._call(v, 'SetBufferValue', self.MTP_EXT, self.P_DATA, arr, n)

            wr = self._cmd(self.CMD_WRITE_DATA, extra=wr_extra)
            written = self._call(wr, 'GetUnsignedIntegerValue', self.MTP_EXT, self.P_WRITTEN)
            if written == 0:
                break
            pos += written
        end = self._cmd(
            self.CMD_END_DATA, extra=lambda v: self._call(v, 'SetStringValue', self.MTP_EXT, self.P_CONTEXT, ctx)
        )
        return self._resp(end)


def open_usb_client(match='Z 30'):
    """Open a USB PTP client for the current OS (Windows WPD or macOS ImageCaptureCore)."""
    if sys.platform == 'win32':
        return WpdClient(match)
    if sys.platform == 'darwin':
        tools_dir = str(Path(__file__).resolve().parent)
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        from ptp_icc import IccClient

        return IccClient(match)
    raise SystemExit(f'USB PTP is supported on Windows and macOS only (got {sys.platform}); use --ip for Wi-Fi')


# --- Wi-Fi LAN PTP/IP (TCP 15740) transport ----------------------------------


class PtpIpClient:
    """Minimal PTP/IP initiator for stock Nikon Wi-Fi (TCP 15740)."""

    INIT_CMD_REQ, INIT_CMD_ACK = 1, 2
    INIT_EVT_REQ, INIT_EVT_ACK = 3, 4
    CMD_REQ, CMD_RESP = 6, 7
    START_DATA, DATA, END_DATA = 9, 10, 12

    def __init__(self, host, port=15740, timeout=15.0):
        self.name = f'PTP/IP {host}:{port}'
        self.txid = 1
        # The event channel may only be opened after InitCommandAck: the request
        # carries the connection number the camera just handed out, and cameras
        # that serve a single client drop the older socket when a second arrives.
        self.cmd_sock = socket.create_connection((host, port), timeout=timeout)
        # The camera answers InitFail (reason 1) to any non-zero GUID: it treats
        # the GUID as an owner token and only accepts an all-zero one.  Verified
        # on hardware with build\probe_ptpip_init2.py (zero -> Ack, random -> Fail,
        # twice, independent of the friendly name).
        guid = b'\x00' * 16
        friendly = 'WonderLantern\0'.encode('utf-16-le')
        self._send_pkt(self.cmd_sock, self.INIT_CMD_REQ, guid + friendly + struct.pack('<I', 0x00010000))
        ptype, payload = self._recv_pkt(self.cmd_sock)
        if ptype != self.INIT_CMD_ACK:
            raise OSError(f'PTP/IP InitCmdAck failed (type={ptype})')
        (conn_num,) = struct.unpack_from('<I', payload, 0)
        self.evt_sock = socket.create_connection((host, port), timeout=timeout)
        self._send_pkt(self.evt_sock, self.INIT_EVT_REQ, struct.pack('<I', conn_num))
        ptype, _ = self._recv_pkt(self.evt_sock)
        if ptype != self.INIT_EVT_ACK:
            raise OSError(f'PTP/IP InitEvtAck failed (type={ptype})')
        # OpenSession (0x1002, session_id=1)
        code = self.no_data(0x1002, (1,))
        if code not in (0x2001, 0x201E):  # OK or SessionAlreadyOpen
            raise OSError(f'PTP/IP OpenSession failed: {code:#06x}')

    @staticmethod
    def _send_pkt(sock, ptype, payload):
        sock.sendall(struct.pack('<II', 8 + len(payload), ptype) + payload)

    @staticmethod
    def _recv_exact(sock, n):
        buf = bytearray()
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise EOFError('PTP/IP connection closed')
            buf += chunk
        return bytes(buf)

    def _recv_pkt(self, sock):
        length, ptype = struct.unpack('<II', self._recv_exact(sock, 8))
        return ptype, self._recv_exact(sock, length - 8)

    def _send_cmd(self, opcode, params, data_phase):
        tid = self.txid
        self.txid += 1
        body = struct.pack('<IHI', data_phase, opcode, tid) + b''.join(
            struct.pack('<I', p & 0xFFFFFFFF) for p in params
        )
        self._send_pkt(self.cmd_sock, self.CMD_REQ, body)
        return tid

    def no_data(self, opcode, params=()):
        self._send_cmd(opcode, params, 1)
        ptype, payload = self._recv_pkt(self.cmd_sock)
        if ptype != self.CMD_RESP:
            raise OSError(f'Expected CMD_RESP, got {ptype}')
        return struct.unpack_from('<H', payload, 0)[0]

    def read_data(self, opcode, params=()):
        self._send_cmd(opcode, params, 1)
        data = bytearray()
        while True:
            ptype, payload = self._recv_pkt(self.cmd_sock)
            if ptype == self.START_DATA:
                continue
            elif ptype in (self.DATA, self.END_DATA):
                data.extend(payload[4:])
            elif ptype == self.CMD_RESP:
                return struct.unpack_from('<H', payload, 0)[0], bytes(data)
            else:
                raise OSError(f'Unexpected PTP/IP packet type {ptype}')

    def write_data(self, opcode, params, payload: bytes):
        tid = self._send_cmd(opcode, params, 2)
        self._send_pkt(self.cmd_sock, self.START_DATA, struct.pack('<IQ', tid, len(payload)))
        pos = 0
        while pos < len(payload):
            end = min(pos + 0x40000, len(payload))
            ptype = self.END_DATA if end == len(payload) else self.DATA
            self._send_pkt(self.cmd_sock, ptype, struct.pack('<I', tid) + payload[pos:end])
            pos = end
        ptype, resp = self._recv_pkt(self.cmd_sock)
        if ptype != self.CMD_RESP:
            raise OSError(f'Expected CMD_RESP, got {ptype}')
        return struct.unpack_from('<H', resp, 0)[0]


# --- High-level push / pull commands -----------------------------------------


def push_bytes(client, target_name: str, data: bytes, chunk_size: int, *, progress=None) -> dict:
    """Upload raw bytes to a whitelisted SD card target via 0x9FF2..0x9FF5."""
    if target_name not in WRITE_MAP:
        raise ValueError(f'Unsupported target: {target_name}')
    if not data:
        raise ValueError('Refusing to push empty payload')
    if chunk_size <= 0:
        raise ValueError(f'chunk_size must be positive, got {chunk_size}')
    target_id = WRITE_MAP[target_name]
    crc = binascii.crc32(data) & 0xFFFFFFFF
    code = client.no_data(px.OP_BEGIN, (target_id, len(data), crc))
    if code != px.OK:
        raise RuntimeError(f'BeginWrite failed: {code:#06x}')
    offset = 0
    try:
        while offset < len(data):
            part = data[offset : offset + chunk_size]
            code = client.write_data(px.OP_CHUNK, (offset,), part)
            if code != px.OK:
                raise RuntimeError(f'WriteChunk at offset {offset} failed: {code:#06x}')
            offset += len(part)
            if progress is not None:
                progress(offset, len(data))
        code = client.no_data(px.OP_COMMIT)
        if code != px.OK:
            raise RuntimeError(f'CommitWrite failed: {code:#06x}')
    except Exception:
        try:
            client.no_data(px.OP_ABORT)
        except Exception:
            pass
        raise
    return {
        'target': target_name,
        'camera_path': px.WRITE_TARGETS[target_id][1],
        'size': len(data),
        'crc32': f'{crc:#010x}',
    }


def do_push(client, target_name, local_path: Path, chunk_size: int):
    target_id = WRITE_MAP[target_name]
    data = local_path.read_bytes()
    crc = binascii.crc32(data) & 0xFFFFFFFF
    print(
        f'Pushing {local_path} ({len(data)} bytes, CRC32 {crc:#010x}) -> {px.WRITE_TARGETS[target_id][1]} via {client.name}'
    )
    try:
        push_bytes(
            client,
            target_name,
            data,
            chunk_size,
            progress=lambda done, total: print(
                f'  {done}/{total} bytes ({done * 100 // total}%)', end='\r', flush=True
            ),
        )
    except (RuntimeError, ValueError) as exc:
        sys.exit(str(exc))
    print()
    print('Commit OK! File atomically updated on SD card.')


def do_pull(client, file_name, out_path: Path, chunk_size: int, max_bytes=None):
    file_id = READ_MAP[file_name]
    _pull(client, px.READ_TARGETS[file_id][1], px.OP_READ, (file_id,), out_path, chunk_size, max_bytes)


def do_pull_name(client, name, out_path: Path, chunk_size: int):
    _pull(client, 'A:\\Z30\\' + name, prn.OP_READ_NAMED, _pack_mod_name(name), out_path, chunk_size)


def _pull(client, camera_path, opcode, which, out_path: Path, chunk_size: int, max_bytes=None):
    print(f'Pulling {camera_path} -> {out_path} via {client.name}')
    buf = bytearray()
    offset = 0
    while max_bytes is None or offset < max_bytes:
        want = chunk_size if max_bytes is None else min(chunk_size, max_bytes - offset)
        code, part = client.read_data(opcode, (*which, offset, want))
        if code != px.OK:
            why = {
                0x2002: ' (no such file?)',
                0x2005: ' (the running patch has no pull-name)',
                0x201D: ' (the camera does not know this file)',
            }
            sys.exit(f'ReadFile at offset {offset} failed: {code:#06x}{why.get(code, "")}')
        if not part:
            break
        buf.extend(part)
        offset += len(part)
        if len(part) < want:
            break
    out_path.write_bytes(bytes(buf))
    print(f'Saved {out_path} ({len(buf)} bytes, CRC32 {binascii.crc32(buf) & 0xFFFFFFFF:#010x})')


def _pack_mod_name(name: str):
    raw = name.encode('ascii')
    if not raw or len(raw) > 12 or any(c in name for c in ('/', '\\', ':')):
        sys.exit(f'Mod filename must be 1..12 ASCII chars without path separators: {name!r}')
    return struct.unpack('<3I', raw.ljust(12, b'\0'))


def do_push_mod(client, mod_name: str, local_path: Path, chunk_size: int):
    w0, w1, w2 = _pack_mod_name(mod_name)
    do_push(client, 'test-pat', local_path, chunk_size)
    code = client.no_data(capi.OP_MOD_FILE, (capi.MOD_OP_INSTALL, w0, w1, w2))
    if code != px.OK:
        sys.exit(f'ModFileOp INSTALL -> A:\\Z30\\MODS\\{mod_name} failed: {code:#06x}')
    print(f'Installed A:\\Z30\\MODS\\{mod_name} OK!')


def do_delete_mod(client, mod_name: str):
    w0, w1, w2 = _pack_mod_name(mod_name)
    code = client.no_data(capi.OP_MOD_FILE, (capi.MOD_OP_DELETE, w0, w1, w2))
    if code != px.OK:
        sys.exit(f'ModFileOp DELETE A:\\Z30\\MODS\\{mod_name} failed: {code:#06x}')
    print(f'Deleted A:\\Z30\\MODS\\{mod_name} OK!')


class OldCore(Exception):
    """The WL.PATCH on the camera answers ModFileOp CHECK with InvalidParameter (before Phase 5)."""


def mod_matches(client, mod_name: str, data: bytes):
    """True when A:\\Z30\\MODS\\<mod_name> on the card has DATA's CRC-32 (ModFileOp CHECK)."""
    w0, w1, w2 = _pack_mod_name(mod_name)
    crc = binascii.crc32(data) & 0xFFFFFFFF
    code = client.no_data(capi.OP_MOD_FILE, (capi.MOD_OP_CHECK, w0, w1, w2, crc))
    if code == px.OK:
        return True
    if code == px.GENERAL_ERROR:
        return False
    if code == px.INVALID_PARAMETER:
        raise OldCore('The WL.PATCH on the camera has no ModFileOp CHECK: update it first')
    raise OSError(f'ModFileOp CHECK {mod_name} failed: {code:#06x}')


def kit_mod_files(kit: Path):
    """[(name, path)] of KIT/Z30/MODS: the .PAT files, then MODS.LST (pushed last, so every
    file it names is on the card before the list refers to it)."""
    folder = kit / 'Z30' / 'MODS'
    if not folder.is_dir():
        raise FileNotFoundError(f'{folder} not found (build the kit with --mod)')
    pats = sorted((p.name.upper(), p) for p in folder.iterdir() if p.is_file() and p.suffix.upper() == '.PAT')
    listing = [(p.name.upper(), p) for p in folder.iterdir() if p.is_file() and p.name.upper() == 'MODS.LST']
    return pats + listing


def sync_mods(client, kit: Path, chunk_size: int, keep_list=False, dry_run=False):
    """Push the kit's Z30/MODS files the card lacks or holds in another version. Returns
    {'pushed': [...], 'same': [...], 'skipped': [...]}. MODS.LST is kept with KEEP_LIST
    (it holds the switches made on the camera's Mods page)."""
    result = dict(pushed=[], same=[], skipped=[])
    for name, path in kit_mod_files(kit):
        if keep_list and name == 'MODS.LST':
            result['skipped'].append(name)
            continue
        data = path.read_bytes()
        if mod_matches(client, name, data):
            result['same'].append(name)
            continue
        if not dry_run:
            do_push_mod(client, name, path, chunk_size)
        result['pushed'].append(name)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ip', help='Use Wi-Fi PTP/IP at this IP instead of USB (Windows WPD / macOS ImageCaptureCore)')
    p.add_argument('--port', type=int, default=15740)
    p.add_argument('--match', default='Z 30', help='USB device name substring (Windows WPD / macOS ImageCaptureCore)')
    p.add_argument('--chunk', type=int, default=256 * 1024, help='Chunk size in bytes (default 256 KiB)')
    sub = p.add_subparsers(dest='cmd', required=True)

    sp_push = sub.add_parser('push', help='Upload a local file to a whitelisted SD card path')
    sp_push.add_argument('--target', choices=sorted(WRITE_MAP), required=True)
    sp_push.add_argument('file', type=Path)

    sp_pull = sub.add_parser('pull', help='Download a whitelisted SD card file')
    sp_pull.add_argument('--file', choices=sorted(READ_MAP), required=True)
    sp_pull.add_argument('--out', type=Path, required=True)
    sp_pull.add_argument(
        '--max-bytes',
        type=int,
        help='stop after this many bytes (e.g. 512 for a .YF4 header; the camera reaches '
        'an offset by reading up to it, so whole 64 MiB files are slow)',
    )

    sp_name = sub.add_parser(
        'pull-name',
        help='Download any file directly in A:\\Z30\\ (needs a patch with ptp_read_name, kit-tcp-test9 or later)',
    )
    sp_name.add_argument('name', help='8.3 filename, no folders')
    sp_name.add_argument('--out', type=Path, required=True)

    sub.add_parser('abort', help='Abort any in-progress upload and delete temp file')

    sp_pmod = sub.add_parser(
        'push-mod', help='Upload a .PAT or MODS.LST directly into A:\\Z30\\MODS\\ (requires Core API)'
    )
    sp_pmod.add_argument('file', type=Path)
    sp_pmod.add_argument('--name', help='8.3 destination filename in Z30/MODS/ (default: source filename)')

    sp_dmod = sub.add_parser('delete-mod', help='Delete a file inside A:\\Z30\\MODS\\ (e.g. M900.PAT or .BOOTING)')
    sp_dmod.add_argument('name', help='8.3 filename inside Z30/MODS/')

    sp_cmod = sub.add_parser('check-mod', help='Compare a local file with A:\\Z30\\MODS\\<name> by CRC-32')
    sp_cmod.add_argument('file', type=Path)
    sp_cmod.add_argument('--name', help='8.3 filename in Z30/MODS/ (default: source filename)')

    sp_sync = sub.add_parser('sync-mods', help='Push the changed Z30/MODS files of a built kit (MODS.LST last)')
    sp_sync.add_argument('kit', type=Path, help='Kit folder (the one holding Z30/MODS)')
    sp_sync.add_argument('--keep-list', action='store_true', help="Leave the camera's MODS.LST as it is")
    sp_sync.add_argument('--dry-run', action='store_true', help='Only report what would be pushed')

    a = p.parse_args()
    client = PtpIpClient(a.ip, a.port) if a.ip else open_usb_client(a.match)
    try:
        if a.cmd == 'push':
            do_push(client, a.target, a.file, a.chunk)
        elif a.cmd == 'pull':
            do_pull(client, a.file, a.out, a.chunk, a.max_bytes)
        elif a.cmd == 'pull-name':
            do_pull_name(client, a.name, a.out, a.chunk)
        elif a.cmd == 'abort':
            code = client.no_data(px.OP_ABORT)
            print(f'AbortWrite response: {code:#06x}')
        elif a.cmd == 'push-mod':
            do_push_mod(client, a.name or a.file.name, a.file, a.chunk)
        elif a.cmd == 'delete-mod':
            do_delete_mod(client, a.name)
        elif a.cmd == 'check-mod':
            try:
                same = mod_matches(client, (a.name or a.file.name).upper(), a.file.read_bytes())
            except OldCore as error:
                sys.exit(str(error))
            print('Same' if same else 'Differs or missing')
        elif a.cmd == 'sync-mods':
            try:
                result = sync_mods(client, a.kit, a.chunk, keep_list=a.keep_list, dry_run=a.dry_run)
            except (OldCore, FileNotFoundError) as error:
                sys.exit(str(error))
            verb = 'Would push' if a.dry_run else 'Pushed'
            print(
                f'{verb}: {", ".join(result["pushed"]) or "nothing"}; unchanged: {", ".join(result["same"]) or "none"}'
                + (f'; kept: {", ".join(result["skipped"])}' if result['skipped'] else '')
            )
            if result['pushed'] and not a.dry_run:
                print('Restart the camera to load the new mods.')
    finally:
        if hasattr(client, 'close'):
            client.close()


if __name__ == '__main__':
    main()
