# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Poke a 32-bit register on the camera and print what the address reads back.

A write that sticks answers with the value just written.  A read-only register
(or a pad-status register) answers with its old contents, which is the signal we
want when probing the SAPP strap line.

The value is mandatory.  Pass ``0xFFFFFFFF`` to skip the write and only read the
four bytes at that address; any other value is written and read back.

Usage:
  python tools/poke32.py 0x0428201C 0xFFFFFFFF            # read only
  python tools/poke32.py 0x0428201C 0x0000C208            # poke + readback
  python tools/poke32.py 0x0428201C 0x0000C208 --ip 192.168.1.20
"""
import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('address', type=lambda s: int(s, 0))
    p.add_argument('value', type=lambda s: int(s, 0),
                   help='exact 32-bit value to write; 0xFFFFFFFF skips the write '
                        'and only reads the address')
    p.add_argument('--ip', help='use PTP/IP over Wi-Fi instead of USB WPD')
    p.add_argument('--port', type=int, default=15740)
    p.add_argument('--match', default='Z 30')
    a = p.parse_args()

    from z30_extensions.features.research import ptp_xfer as px
    from z30_ptp_xfer import PtpIpClient, WpdClient

    addr = a.address & 0xFFFFFFFF
    value = a.value & 0xFFFFFFFF

    client = PtpIpClient(a.ip, a.port) if a.ip else WpdClient(a.match)
    print(f'{client.name}: 0x{addr:08X}')

    resp, data = client.read_data(px.OP_TRACE, (addr, value))
    print(f'  response {resp:#06x}')
    if resp != px.OK:
        sys.exit(1)
    if len(data) < 4:
        sys.exit(f'  short readback ({len(data)} bytes)')
    back = struct.unpack_from('<I', data, 0)[0]
    print(f'  wrote    {value & 0xFFFFFFFF:#010x}')
    print(f'  readback {back:#010x}')
    if value is not None and (back & 0xFFFFFFFF) == (value & 0xFFFFFFFF):
        print('  -> write STUCK')
    else:
        print('  -> write did not stick (read-only, or the register ignores it)')


if __name__ == '__main__':
    main()
