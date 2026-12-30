# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read a `ptp_xfer` ReadTrace window (0x9FF7) from the camera over USB or Wi-Fi.

Needs a WL.PATCH that installs `ptp_xfer` with a trace window -- build one with
`tools/build_nor_dump.py`, which points 0x9FF7 at the NOR window starting at
0x10000000.  Offset 0 is then the 128 KiB boot region (LAPP), the same thing the
Z5 bootloader dump captured at `0x10000000..0x1001FFFF`.

Examples (USB via Windows Portable Devices):
  python tools/read_trace.py --length 0x20000 --out LAPP.BIN
  python tools/read_trace.py --offset 0x1000 --length 0x800 --out HEAD.BIN --report HEAD.json

Examples (Wi-Fi LAN via stock PTP/IP on TCP 15740):
  python tools/read_trace.py --ip 192.168.1.136 --length 0x20000 --out LAPP.BIN

`--eg` compares the dump head with an EG image (the container module
`eg2090_0120a0.bi`) and warns when they match: the running EG sees NOR through
its DRAM copy, so a dump that starts with EG code means the copy began at
0x10020000 and offset 0 is not the bootloader.
"""
import argparse
import binascii
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from z30_extensions.features.research import nor_dump, ptp_xfer as px
from z30_ptp_xfer import PtpIpClient, WpdClient


def read_window(client, offset, length, chunk):
    """Return `length` bytes from `offset`, one 0x9FF7 call per `chunk` bytes."""
    buf = bytearray()
    pos = 0
    while pos < length:
        want = min(chunk, length - pos)
        code, part = client.read_data(px.OP_TRACE, (offset + pos, want))
        if code != px.OK:
            raise SystemExit(f'ReadTrace at offset {offset + pos:#x} failed: {code:#06x}')
        if not part:
            print(f'  camera returned no data at offset {offset + pos:#x}, stopping short', file=sys.stderr)
            break
        buf.extend(part)
        pos += len(part)
        print(f'  {pos}/{length} bytes ({pos * 100 // length}%)', end='\r', flush=True)
    if length:
        print()
    return bytes(buf)


def compare_with_eg(blob, eg_path):
    eg = Path(eg_path).read_bytes()
    n = min(32, len(blob), len(eg))
    if n and blob[:n] == eg[:n]:
        print(f'WARNING: the dump starts with EG code ({eg_path}), not a bootloader. '
              f'The DRAM copy must begin at 0x10020000, so offset 0 is not NOR 0x10000000.', file=sys.stderr)
        return False
    return True


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ip', help='Use Wi-Fi PTP/IP at this IP instead of USB WPD')
    p.add_argument('--port', type=int, default=15740)
    p.add_argument('--match', default='Z 30', help='USB WPD device name substring')
    p.add_argument('--offset', type=lambda s: int(s, 0), default=0,
                   help='Offset into the trace window (default 0 = NOR 0x10000000)')
    p.add_argument('--length', type=lambda s: int(s, 0), default=nor_dump.BOOT_SIZE,
                   help=f'Bytes to read (default {nor_dump.BOOT_SIZE:#x} = the 128 KiB boot region)')
    p.add_argument('--chunk', type=lambda s: int(s, 0), default=0x10000,
                   help=f'Bytes per 0x9FF7 call (default 0x10000, max {nor_dump.TRACE_MAX:#x})')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--report', type=Path, help='Write a JSON description of the dump here')
    p.add_argument('--eg', type=Path, help='EG image to compare the dump head against')
    a = p.parse_args()

    if a.length <= 0:
        sys.exit('--length must be positive')
    chunk = min(a.chunk, nor_dump.TRACE_MAX)
    client = PtpIpClient(a.ip, a.port) if a.ip else WpdClient(a.match)
    print(f'Reading {a.length:#x} bytes at window offset {a.offset:#x} via {client.name}')

    blob = read_window(client, a.offset, a.length, chunk)
    a.out.write_bytes(blob)
    print(f'Saved {a.out} ({len(blob)} bytes, CRC32 {binascii.crc32(blob) & 0xFFFFFFFF:#010x}, '
          f'SHA-256 {hashlib.sha256(blob).hexdigest()})')

    ok = True
    if a.eg:
        ok = compare_with_eg(blob, a.eg)
    if a.offset == 0 and len(blob) >= nor_dump.BOOT_SIZE:
        report = nor_dump.boot_report(blob[:nor_dump.BOOT_SIZE])
        print(f'Boot region: {report["nonzero_words"]} non-zero words, first words '
              f'{" ".join(report["first_words"][:4])}')
        if report['ascii_runs']:
            print(f'  ASCII runs: {", ".join(report["ascii_runs"][:12])}')
        if a.report:
            a.report.write_text(json.dumps(report, indent=2), encoding='utf-8')
            print(f'  report -> {a.report}')
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
