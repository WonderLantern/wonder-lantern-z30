# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read the Photo LUT live-view counters from the camera (ReadMem 0x9FF1, needs Z30/WL.DEV).

Usage:
  python tools/read_lut_lv.py 0x<stock_snap>      (address from the build's photo_lut info)
"""
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from z30_extensions.features.photo import photo_lut as pl
import ptp_wpd

NAMES = ('calls', 'tone_seen', 'cmat_seen', 'tone_wr', 'cmat_wr', 'restores', 'y2c_wr', 'new_gen')


def main():
    base = int(sys.argv[1], 16)
    dev = ptp_wpd.Camera()
    for k in range(pl.SNAP_INSTANCES):
        addr = base + k * pl.STOCK_SNAP_BYTES
        code, head = dev.run(0x9FF1, (addr, 12))
        code2, diag = dev.run(0x9FF1, (addr + pl.SNAP_DIAG, 32))
        if code != 0x2001 or code2 != 0x2001:
            raise SystemExit(f'ReadMem failed: {code:#x} {code2:#x} (WL.DEV on the card?)')
        flags, applied, gen = struct.unpack('<3I', bytes(head))
        vals = struct.unpack('<8I', bytes(diag))
        print(f'inst {k}: flags={flags:#x} gen={gen} applied={applied} ' +
              ' '.join(f'{n}={v}' for n, v in zip(NAMES, vals)))


if __name__ == '__main__':
    main()
