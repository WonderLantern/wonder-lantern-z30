# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Dump EG RAM over `0x9FF7` and diff two snapshots to find live state.

`nor_dump` installs `ptp_xfer` plus one `0x9FF7 ReadTrace(offset, max_len)`
window.  Built with `--base 0xC1800000` that window is EG main RAM instead of
NOR, so the running firmware's own variables become readable over USB with no
new code and no writes.

The point of this tool is the diff: take a snapshot while idle, take another
while a button is held, and every word that changed is a candidate for that
button's state.  See docs/BOOTLOADER.md in the z30-sapp repo for why the SAPP key
combination cannot be read out of the firmware statically.

Usage:
  python tools/build_nor_dump.py --source Z_30_0120.bin --resident-dir output/full-ptp-xfer-mark \\
      --output output/ram-dump --base 0xC1800000 --size 0x00400000
  python tools/z30_ptp_xfer.py push --target wl-patch output/ram-dump/Z30/WL.PATCH
  # reboot the camera so the loader applies the patch, then:
  python tools/ram_diff.py dump --save idle.bin
  python tools/ram_diff.py dump --save key.bin        # while holding a button
  python tools/ram_diff.py diff idle.bin key.bin
"""
import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

DEFAULT_BASE = 0xC1800000            # nor_dump.RAM_BASE: EG main RAM
DEFAULT_LENGTH = 0x00400000          # 4 MiB


def read_window(client, offset, length, chunk):
    """Read `length` bytes at `offset` through 0x9FF7, chunking as needed."""
    from z30_extensions.features.research import nor_dump
    chunk = min(chunk, nor_dump.TRACE_MAX)
    buf = bytearray()
    while len(buf) < length:
        want = min(chunk, length - len(buf))
        code, part = client.read_data(_op(), (offset + len(buf), want))
        if code != 0x2001:
            raise SystemExit(f'ReadTrace at offset {offset + len(buf):#x} failed: {code:#06x}')
        if not part:
            break
        buf.extend(part)
    return bytes(buf)


def _op():
    from z30_extensions.features.research import ptp_xfer
    return ptp_xfer.OP_TRACE


def diff_words(old, new, base, limit=400):
    """Return [(addr, old_word, new_word)] for every 4-byte word that changed."""
    n = min(len(old), len(new)) & ~3
    out = []
    for i in range(0, n, 4):
        a = struct.unpack_from('<I', old, i)[0]
        b = struct.unpack_from('<I', new, i)[0]
        if a != b:
            out.append((base + i, a, b))
            if len(out) >= limit:
                break
    return out


def _describe(addr, old, new):
    added = new & ~old
    removed = old & ~new
    parts = []
    if added:
        parts.append(f'+{added:#010x}')
    if removed:
        parts.append(f'-{removed:#010x}')
    if added and added & (added - 1) == 0:
        parts.append(f'single bit {added.bit_length() - 1}')
    return ' '.join(parts)


def cmd_dump(a):
    from z30_ptp_xfer import PtpIpClient, WpdClient
    client = PtpIpClient(a.ip, a.port) if a.ip else WpdClient(a.match)
    blob = read_window(client, a.offset, a.length, a.chunk)
    a.save.write_bytes(blob)
    nonzero = sum(1 for i in range(0, len(blob) - 3, 4) if struct.unpack_from('<I', blob, i)[0])
    print(f'Saved {a.save} ({len(blob)} bytes, {nonzero} non-zero words, '
          f'{a.base + a.offset:#010x}..{a.base + a.offset + len(blob):#010x})')


def cmd_diff(a):
    old = a.old.read_bytes()
    new = a.new.read_bytes()
    if len(old) != len(new):
        print(f'warning: {len(old)} vs {len(new)} bytes, comparing the common prefix')
    changed = diff_words(old, new, a.base)
    print(f'{len(changed)} changed words between {a.old.name} and {a.new.name}')
    for addr, o, n in changed:
        print(f'  {addr:#010x}  {o:#010x} -> {n:#010x}   {_describe(addr, o, n)}')


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--ip', help='Use Wi-Fi PTP/IP at this IP instead of USB WPD')
    p.add_argument('--port', type=int, default=15740)
    p.add_argument('--match', default='Z 30', help='USB WPD device name substring')
    p.add_argument('--chunk', type=int, default=0x1FFFF8, help='Bytes per 0x9FF7 call')
    sub = p.add_subparsers(dest='cmd', required=True)

    d = sub.add_parser('dump', help='Read a window into a file')
    d.add_argument('--save', type=Path, required=True)
    d.add_argument('--base', type=lambda s: int(s, 0), default=DEFAULT_BASE,
                   help='Window base the patch was built with (default 0xC1800000)')
    d.add_argument('--offset', type=lambda s: int(s, 0), default=0,
                   help='Offset into the window (default 0)')
    d.add_argument('--length', type=lambda s: int(s, 0), default=DEFAULT_LENGTH)

    f = sub.add_parser('diff', help='List words that differ between two dumps')
    f.add_argument('old', type=Path)
    f.add_argument('new', type=Path)
    f.add_argument('--base', type=lambda s: int(s, 0), default=DEFAULT_BASE,
                   help='Window base the dumps were taken from (default 0xC1800000)')

    a = p.parse_args()
    if a.cmd == 'dump':
        cmd_dump(a)
    else:
        cmd_diff(a)


if __name__ == '__main__':
    main()
