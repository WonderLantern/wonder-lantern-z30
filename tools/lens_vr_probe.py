# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 everburstSun
# https://github.com/WonderLantern/wonder-lantern-z30
"""Watch the lens's VR state on a Z30 over USB or Wi-Fi (read-only: ReadMem 0x9FF1, needs Z30/WL.DEV).

Reads the status the lens last sent (docs/lens-vr-state.md) as fast as the connection
allows and prints a line whenever the state part changes, then how often the lens sent a
status and which of its bytes moved. Nothing is written to the camera.

Usage:
  python tools/lens_vr_probe.py                          one reading
  python tools/lens_vr_probe.py --seconds 20             watch for 20 s
  python tools/lens_vr_probe.py --seconds 20 --csv OUT   ... and keep every new status
  python tools/lens_vr_probe.py --ip 192.168.1.136 ...   over Wi-Fi (PTP/IP)
"""
import argparse
import csv
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))
from z30_extensions.features.gyro import lens_vr as lv

READMEM, PTP_OK, GENERAL_ERROR = 0x9FF1, 0x2001, 0x2002       # features/card/debug_ptp.py
FIRST = lv.STATUS_BUFFERS[0]
SPAN = lv.STATUS_BUFFERS[1] + lv.STATUS_LENGTH - FIRST
STATE = ('mode', 'inf_a', 'inf_b', 'inf2_a', 'inf2_b')


class NoAccess(Exception):
    pass


def read(client, address, size):
    code, data = client.read_data(READMEM, (address, size))
    if code == GENERAL_ERROR:
        raise NoAccess('The camera refused ReadMem (0x2002): put an empty file named WL.DEV into the folder '
                       'Z30 on the memory card, then restart the camera.')
    if code != PTP_OK or len(data) != size:
        raise NoAccess(f'ReadMem {address:#x} returned {code:#x} with {len(data)} of {size} bytes '
                       '(does the camera run the resident loader 2.5 or newer?)')
    return data


def status(client):
    """(count, packet): the newest status the lens sent; None when it changed three times while being read"""
    for _ in range(3):
        before = struct.unpack('<I', read(client, lv.STATUS_COUNTER, 4))[0]
        both = read(client, FIRST, SPAN)
        after = struct.unpack('<I', read(client, lv.STATUS_COUNTER, 4))[0]
        if (after - before) & 0xFFFFFFFF < 2:      # the buffer of `before` was not refilled
            at = lv.STATUS_BUFFERS[before & 1] - FIRST
            return before, both[at:at + lv.STATUS_LENGTH]
    return None


def line(t, count, vr):
    def pos(a, b): return f'{"-" if a is None else a:>6} {"-" if b is None else b:>6}'
    return (f'{t:8.3f} s  #{count:<8} mode {vr.mode:#04x}  inf {vr.inf_a}/{vr.inf_b}  inf2 {vr.inf2_a}/{vr.inf2_b}  '
            f'x y {pos(vr.x, vr.y)}  x2 y2 {pos(vr.x2, vr.y2)}  tx ty {pos(vr.tx, vr.ty)}')


def watch(client, seconds, out=print, clock=time.monotonic, sink=None):
    """Poll for `seconds`; returns a summary dict"""
    start = clock()
    first = last = state = None
    seen, torn, polls = 0, 0, 0
    values = {name: [] for name in lv.LensVr._fields}
    low, high = None, None
    while True:
        got = status(client)
        t = clock() - start
        polls += 1
        if got is None:
            torn += 1
        elif last is None or got[0] != last[0]:
            count, packet = got
            vr = lv.decode_status(packet)
            seen += 1
            low = bytearray(packet) if low is None else bytearray(map(min, low, packet))
            high = bytearray(packet) if high is None else bytearray(map(max, high, packet))
            for name, value in vr._asdict().items():
                values[name].append(value)
            if sink:
                sink(t, count, vr, packet)
            now = tuple(getattr(vr, name) for name in STATE)
            if now != state or first is None:
                out(line(t, count, vr))
                state = now
            last = (count, t)
            first = first or last
        if t >= seconds:
            break
    summary = dict(polls=polls, polls_per_s=polls / max(t, 1e-9), seen=seen, torn=torn, rate=None, moved=[], values=values)
    if first and last[1] > first[1]:
        summary['rate'] = ((last[0] - first[0]) & 0xFFFFFFFF) / (last[1] - first[1])
        summary['moved'] = [i for i in range(lv.STATUS_LENGTH) if low[i] != high[i]]
    return summary


def report(summary, out=print):
    out(f"{summary['polls']} readings ({summary['polls_per_s']:.0f}/s), {summary['seen']} different statuses"
        + (f", {summary['torn']} unreadable (changed while read)" if summary['torn'] else ''))
    if summary['rate'] is None:
        out('The lens sent no new status meanwhile.')
        return
    out(f"The lens sent {summary['rate']:.1f} statuses/s")
    for name, got in summary['values'].items():
        known = [v for v in got if v is not None]
        none = len(got) - len(known)
        text = 'no value' if not known else str(known[0]) if min(known) == max(known) else f'{min(known)} .. {max(known)}'
        out(f'  {name:7} {text}' + (f'   ({none} without a value)' if none and known else ''))
    out('status bytes that moved: ' + (' '.join(f'{i:02X}' for i in summary['moved']) or 'none'))


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ip', help='camera address (Wi-Fi) instead of USB')
    p.add_argument('--seconds', type=float, default=0.0, help='watch this long (default: one reading)')
    p.add_argument('--csv', type=Path, help='write every new status here')
    a = p.parse_args(argv)
    import z30_ptp_xfer as xfer
    client = xfer.PtpIpClient(a.ip) if a.ip else xfer.open_usb_client()
    handle = None
    try:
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
                [f'{t:.4f}', count, *('' if v is None else v for v in vr), packet.hex()])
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
        if hasattr(client, 'close'):       # the USB helper on macOS; the other transports end with us
            client.close()


if __name__ == '__main__':
    sys.exit(main())
