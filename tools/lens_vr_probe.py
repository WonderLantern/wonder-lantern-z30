# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2027 everburstSun
# https://github.com/WonderLantern/wonder-lantern-z30
"""Watch the lens's VR state on a Z30 over USB or Wi-Fi (read-only: ReadMem 0x9FF1, needs Z30/WL.DEV).

Reads the status the lens last sent (docs/lens-vr-state.md) as fast as the connection
allows and prints a line whenever the state part changes, then how often the lens sent a
status and which of its bytes moved. Nothing is written to the camera.

Usage:
  python tools/lens_vr_probe.py                          one reading
  python tools/lens_vr_probe.py --seconds 20             watch for 20 s
  python tools/lens_vr_probe.py --seconds 20 --csv OUT   ... and keep every new status
  python tools/lens_vr_probe.py --transport icc          force macOS ImageCaptureCore
  python tools/lens_vr_probe.py --ip 192.168.1.136 ...   over Wi-Fi (PTP/IP)
"""

import argparse
import csv
import ctypes
import ctypes.util
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))
from z30_extensions.features.gyro import lens_vr as lv

READMEM, PTP_OK, GENERAL_ERROR = 0x9FF1, 0x2001, 0x2002  # features/card/debug_ptp.py
OPEN_SESSION, CLOSE_SESSION, SESSION_ALREADY_OPEN = 0x1002, 0x1003, 0x201E
NIKON_VID, Z30_PID = 0x04B0, 0x0452
FIRST = lv.STATUS_BUFFERS[0]
SPAN = lv.STATUS_BUFFERS[1] + lv.STATUS_LENGTH - FIRST
STATE = ('mode', 'inf_a', 'inf_b', 'inf2_a', 'inf2_b')
UNCHANGED = object()


class NoAccess(Exception):
    pass


def _find_libusb():
    for candidate in ('/opt/homebrew/lib/libusb-1.0.dylib', '/usr/local/lib/libusb-1.0.dylib'):
        if Path(candidate).is_file():
            return candidate
    return ctypes.util.find_library('usb-1.0')


class _EpDesc(ctypes.Structure):
    _fields_ = [
        ('bLength', ctypes.c_uint8),
        ('bDescriptorType', ctypes.c_uint8),
        ('bEndpointAddress', ctypes.c_uint8),
        ('bmAttributes', ctypes.c_uint8),
        ('wMaxPacketSize', ctypes.c_uint16),
        ('bInterval', ctypes.c_uint8),
        ('bRefresh', ctypes.c_uint8),
        ('bSynchAddress', ctypes.c_uint8),
        ('extra', ctypes.c_void_p),
        ('extra_length', ctypes.c_int),
    ]


class _IfDesc(ctypes.Structure):
    _fields_ = [
        ('bLength', ctypes.c_uint8),
        ('bDescriptorType', ctypes.c_uint8),
        ('bInterfaceNumber', ctypes.c_uint8),
        ('bAlternateSetting', ctypes.c_uint8),
        ('bNumEndpoints', ctypes.c_uint8),
        ('bInterfaceClass', ctypes.c_uint8),
        ('bInterfaceSubClass', ctypes.c_uint8),
        ('bInterfaceProtocol', ctypes.c_uint8),
        ('iInterface', ctypes.c_uint8),
        ('endpoint', ctypes.POINTER(_EpDesc)),
        ('extra', ctypes.c_void_p),
        ('extra_length', ctypes.c_int),
    ]


class _If(ctypes.Structure):
    _fields_ = [('altsetting', ctypes.POINTER(_IfDesc)), ('num_altsetting', ctypes.c_int)]


class _CfgDesc(ctypes.Structure):
    _fields_ = [
        ('bLength', ctypes.c_uint8),
        ('bDescriptorType', ctypes.c_uint8),
        ('wTotalLength', ctypes.c_uint16),
        ('bNumInterfaces', ctypes.c_uint8),
        ('bConfigurationValue', ctypes.c_uint8),
        ('iConfiguration', ctypes.c_uint8),
        ('bmAttributes', ctypes.c_uint8),
        ('MaxPower', ctypes.c_uint8),
        ('interface', ctypes.POINTER(_If)),
        ('extra', ctypes.c_void_p),
        ('extra_length', ctypes.c_int),
    ]


class LibUsbPtpClient:
    """Minimal read-only PTP client over libusb-1.0 (bypasses ptpcamerad card enumeration)."""

    def __init__(self, vid=NIKON_VID, pid=Z30_PID, timeout_ms=3000):
        path = _find_libusb()
        if not path:
            raise NoAccess('libusb-1.0 not found; install libusb or use --transport icc.')
        lib = ctypes.CDLL(path)
        c_vp = ctypes.c_void_p
        lib.libusb_init.argtypes = [ctypes.POINTER(c_vp)]
        lib.libusb_init.restype = ctypes.c_int
        lib.libusb_exit.argtypes = [c_vp]
        lib.libusb_exit.restype = None
        lib.libusb_open_device_with_vid_pid.argtypes = [c_vp, ctypes.c_uint16, ctypes.c_uint16]
        lib.libusb_open_device_with_vid_pid.restype = c_vp
        lib.libusb_close.argtypes = [c_vp]
        lib.libusb_close.restype = None
        lib.libusb_claim_interface.argtypes = [c_vp, ctypes.c_int]
        lib.libusb_claim_interface.restype = ctypes.c_int
        lib.libusb_release_interface.argtypes = [c_vp, ctypes.c_int]
        lib.libusb_release_interface.restype = ctypes.c_int
        lib.libusb_get_device.argtypes = [c_vp]
        lib.libusb_get_device.restype = c_vp
        lib.libusb_get_active_config_descriptor.argtypes = [c_vp, ctypes.POINTER(c_vp)]
        lib.libusb_get_active_config_descriptor.restype = ctypes.c_int
        lib.libusb_free_config_descriptor.argtypes = [c_vp]
        lib.libusb_free_config_descriptor.restype = None
        lib.libusb_bulk_transfer.argtypes = [
            c_vp,
            ctypes.c_uint8,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_int),
            ctypes.c_uint,
        ]
        lib.libusb_bulk_transfer.restype = ctypes.c_int

        self._lib = lib
        self._ctx = c_vp()
        self._dev = None
        self._claimed = False
        self._closed = False
        self._session_open = False
        self._timeout_ms = timeout_ms
        self._txid = 0
        self.name = 'macOS USB direct (Z 30)' if sys.platform == 'darwin' else 'USB direct (Z 30)'

        rc = lib.libusb_init(ctypes.byref(self._ctx))
        if rc != 0:
            self._ctx = None
            raise NoAccess(f'libusb_init failed (rc={rc}).')

        dev = lib.libusb_open_device_with_vid_pid(self._ctx, vid, pid)
        if not dev:
            lib.libusb_exit(self._ctx)
            self._ctx = None
            raise NoAccess('No Nikon Z 30 found on USB (is the camera on and connected?)')
        self._dev = dev

        rc = lib.libusb_claim_interface(dev, 0)
        if rc != 0:
            lib.libusb_close(dev)
            lib.libusb_exit(self._ctx)
            self._dev = None
            self._ctx = None
            raise NoAccess(
                f'Could not claim USB interface 0 (rc={rc}). Another process such as ptpcamerad, '
                'Photos, or Image Capture may be holding the camera; quit those apps or run '
                '`killall -9 ptpcamerad`, or retry with --transport icc.'
            )
        self._claimed = True

        udev = lib.libusb_get_device(dev)
        cfg_p = c_vp()
        rc = lib.libusb_get_active_config_descriptor(udev, ctypes.byref(cfg_p))
        if rc != 0:
            self.close()
            raise NoAccess(f'Could not read USB config descriptor (rc={rc}).')
        ep_in = ep_out = None
        try:
            cfg = ctypes.cast(cfg_p, ctypes.POINTER(_CfgDesc)).contents
            ifd = cfg.interface[0].altsetting[0]
            for i in range(ifd.bNumEndpoints):
                ep = ifd.endpoint[i]
                if (ep.bmAttributes & 3) == 2:
                    if ep.bEndpointAddress & 0x80:
                        ep_in = ep.bEndpointAddress
                    else:
                        ep_out = ep.bEndpointAddress
        finally:
            lib.libusb_free_config_descriptor(cfg_p)
        if ep_in is None or ep_out is None:
            self.close()
            raise NoAccess('Could not find PTP bulk endpoints on USB interface 0.')
        self._ep_in = ep_in
        self._ep_out = ep_out

        code, _ = self._ptp(OPEN_SESSION, (1,))
        if code not in (PTP_OK, SESSION_ALREADY_OPEN):
            self.close()
            raise NoAccess(f'OpenSession failed with PTP code {code:#x}.')
        self._session_open = True

    def _xfer(self, ep, buf):
        actual = ctypes.c_int(0)
        rc = self._lib.libusb_bulk_transfer(self._dev, ep, buf, len(buf), ctypes.byref(actual), self._timeout_ms)
        if rc != 0:
            raise OSError(f'USB bulk transfer on endpoint {ep:#x} failed (rc={rc}).')
        return bytes(buf[: actual.value])

    def _ptp(self, opcode, params=()):
        txid = self._txid
        self._txid = (self._txid + 1) & 0xFFFFFFFF
        pkt = struct.pack(f'<IHHI{len(params)}I', 12 + 4 * len(params), 1, opcode, txid, *params)
        self._xfer(self._ep_out, ctypes.create_string_buffer(pkt, len(pkt)))
        data = b''
        while True:
            chunk = self._xfer(self._ep_in, ctypes.create_string_buffer(4096))
            if len(chunk) < 12:
                raise OSError(f'Short PTP container ({len(chunk)} bytes) for {opcode:#x}.')
            clen, ctype, ccode, _ = struct.unpack_from('<IHHI', chunk, 0)
            if ctype == 2:
                buf = bytearray(chunk[12:])
                while len(buf) + 12 < clen:
                    buf.extend(self._xfer(self._ep_in, ctypes.create_string_buffer(4096)))
                data = bytes(buf)
            elif ctype == 3:
                return ccode, data
            else:
                raise OSError(f'Unexpected PTP container type {ctype} (code {ccode:#x}) for {opcode:#x}.')

    def read_data(self, opcode, params=()):
        return self._ptp(opcode, params)

    def close(self):
        if self._closed:
            return
        self._closed = True
        lib = self._lib
        if self._dev is not None:
            if self._session_open:
                self._session_open = False
                try:
                    self._ptp(CLOSE_SESSION)
                except Exception:
                    pass
            if self._claimed:
                self._claimed = False
                try:
                    lib.libusb_release_interface(self._dev, 0)
                except Exception:
                    pass
            lib.libusb_close(self._dev)
            self._dev = None
        if self._ctx is not None:
            lib.libusb_exit(self._ctx)
            self._ctx = None


def read(client, address, size):
    code, data = client.read_data(READMEM, (address, size))
    if code == GENERAL_ERROR:
        raise NoAccess(
            'The camera refused ReadMem (0x2002): put an empty file named WL.DEV into the folder '
            'Z30 on the memory card, then restart the camera.'
        )
    if code != PTP_OK or len(data) != size:
        raise NoAccess(
            f'ReadMem {address:#x} returned {code:#x} with {len(data)} of {size} bytes '
            '(does the camera run the resident loader 2.5 or newer?)'
        )
    return data


def poll_status(client, last_count=None):
    """(count, packet) if changed; UNCHANGED if count == last_count; None if torn three times."""
    before = struct.unpack('<I', read(client, lv.STATUS_COUNTER, 4))[0]
    if last_count is not None and before == last_count:
        return UNCHANGED
    for _ in range(3):
        packet = read(client, lv.STATUS_BUFFERS[before & 1], lv.STATUS_LENGTH)
        after = struct.unpack('<I', read(client, lv.STATUS_COUNTER, 4))[0]
        if (after - before) & 0xFFFFFFFF < 2:  # the buffer of `before` was not refilled
            return before, packet
        before = after
    return None


def status(client):
    """(count, packet): the newest status the lens sent; None when it changed three times while being read"""
    return poll_status(client)


def line(t, count, vr, flags=None):
    def pos(a, b):
        return f'{"-" if a is None else a:>6} {"-" if b is None else b:>6}'

    df = f'df {flags:#04x}  ' if flags is not None else ''
    return (
        f'{t:8.3f} s  #{count:<8} {df}mode {vr.mode:#04x}  inf {vr.inf_a}/{vr.inf_b}  inf2 {vr.inf2_a}/{vr.inf2_b}  '
        f'x y {pos(vr.x, vr.y)}  x2 y2 {pos(vr.x2, vr.y2)}  tx ty {pos(vr.tx, vr.ty)}'
    )


def watch(client, seconds, out=print, clock=time.monotonic, sink=None):
    """Poll for `seconds`; returns a summary dict"""
    start = clock()
    first = last = state = None
    seen, torn, polls = 0, 0, 0
    values = {name: [] for name in lv.LensVr._fields}
    low, high = None, None
    while True:
        got = poll_status(client, last[0] if last else None)
        t = clock() - start
        polls += 1
        if got is None:
            torn += 1
        elif got is not UNCHANGED:
            count, packet = got
            vr = lv.decode_status(packet)
            seen += 1
            low = bytearray(packet) if low is None else bytearray(map(min, low, packet))
            high = bytearray(packet) if high is None else bytearray(map(max, high, packet))
            for name, value in vr._asdict().items():
                values[name].append(value)
            if sink:
                sink(t, count, vr, packet)
            flags = packet[lv.VR_FLAGS_OFFSET]
            now = (flags, *(getattr(vr, name) for name in STATE))
            if now != state or first is None:
                out(line(t, count, vr, flags))
                state = now
            last = (count, t)
            first = first or last
        if t >= seconds:
            break
    summary = dict(
        polls=polls, polls_per_s=polls / max(t, 1e-9), seen=seen, torn=torn, rate=None, moved=[], values=values
    )
    if first and last[1] > first[1]:
        summary['rate'] = ((last[0] - first[0]) & 0xFFFFFFFF) / (last[1] - first[1])
        summary['moved'] = [i for i in range(lv.STATUS_LENGTH) if low[i] != high[i]]
    return summary


def report(summary, out=print):
    out(
        f'{summary["polls"]} readings ({summary["polls_per_s"]:.0f}/s), {summary["seen"]} different statuses'
        + (f', {summary["torn"]} unreadable (changed while read)' if summary['torn'] else '')
    )
    if summary['rate'] is None:
        out('The lens sent no new status meanwhile.')
        return
    out(f'The lens sent {summary["rate"]:.1f} statuses/s')
    for name, got in summary['values'].items():
        known = [v for v in got if v is not None]
        none = len(got) - len(known)
        text = (
            'no value' if not known else str(known[0]) if min(known) == max(known) else f'{min(known)} .. {max(known)}'
        )
        out(f'  {name:7} {text}' + (f'   ({none} without a value)' if none and known else ''))
    out('status bytes that moved: ' + (' '.join(f'{i:02X}' for i in summary['moved']) or 'none'))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ip', help='camera address (Wi-Fi) instead of USB')
    p.add_argument(
        '--transport',
        choices=('auto', 'direct', 'icc'),
        default='auto',
        help='USB transport: direct (libusb-1.0, default on macOS when available), icc (ImageCaptureCore)',
    )
    p.add_argument('--seconds', type=float, default=0.0, help='watch this long (default: one reading)')
    p.add_argument('--csv', type=Path, help='write every new status here')
    a = p.parse_args(argv)
    import z30_ptp_xfer as xfer

    client = None
    handle = None
    try:
        if a.ip:
            client = xfer.PtpIpClient(a.ip)
        elif a.transport == 'direct':
            client = LibUsbPtpClient()
        elif a.transport == 'icc':
            client = xfer.open_usb_client()
        elif sys.platform == 'darwin' and _find_libusb():
            client = LibUsbPtpClient()
        else:
            client = xfer.open_usb_client()
        print(client.name)
        kind = read(client, lv.LENS_KIND, 1)[0]
        count = struct.unpack('<I', read(client, lv.STATUS_COUNTER, 4))[0]
        if kind in lv.KINDS_WITHOUT or not count:
            print(f'Lens kind {kind}, {count} statuses: no lens, or one that does not send this status.')
            return 1
        sink = None
        if a.csv:
            handle = open(a.csv, 'w', newline='', encoding='ascii')
            rows = csv.writer(handle)
            rows.writerow(['t_s', 'count', *lv.LensVr._fields, 'status_hex'])
            sink = lambda t, count, vr, packet: rows.writerow(
                [f'{t:.4f}', count, *('' if v is None else v for v in vr), packet.hex()]
            )
        summary = watch(client, a.seconds, sink=sink)
        if a.seconds:
            report(summary)
        return 0
    except NoAccess as error:
        print(error, file=sys.stderr)
        return 2
    finally:
        if handle:
            handle.close()
        if client is not None and hasattr(client, 'close'):
            client.close()


if __name__ == '__main__':
    sys.exit(main())
