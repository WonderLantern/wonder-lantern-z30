# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Save the movie encoder's state, then main RAM, over USB (ReadMem 0x9FF1, needs Z30/WL.DEV).

Read-only. For a recording that stopped by itself or a camera that hangs: connect USB before
taking the battery out. The encoder part is read and saved first, in case the camera stops
answering. OUTDIR gets one file per range, named by its address.

Usage: python tools/read_movie_state.py OUTDIR [--wait SECONDS] [--no-ram]
"""
import argparse
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ptp_wpd import Camera

READMEM = 0x9FF1
CODEC, PARAMS = 0xC1808868, 0xC1D6EAC4     # task state; parameters, buffers and output records
FIRST = ((CODEC, 0x100), (PARAMS - 0x40, 0x600), (0xC1D6ED84, 0xBC00))
RAM = (0xC1800000, 0xC2C00000)
STEP = 0x10000


def read(camera, address, size):
    data = bytearray()
    while len(data) < size:
        code, part = camera.run(READMEM, (address + len(data), min(STEP, size - len(data))))
        if code != 0x2001 or not part:
            raise SystemExit(f'ReadMem {address + len(data):#x}: {code:#x} (is Z30/WL.DEV on the card?)')
        data += part
    return bytes(data)


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('outdir', type=Path)
    p.add_argument('--wait', type=int, default=0, help='wait this many seconds for the camera')
    p.add_argument('--no-ram', action='store_true', help='only the encoder state')
    a = p.parse_args()
    end = time.monotonic() + a.wait
    while True:
        try:
            camera = Camera()
            break
        except (SystemExit, OSError) as error:
            if time.monotonic() >= end:
                raise SystemExit(f'No camera: {error}')
            time.sleep(3)
    a.outdir.mkdir(parents=True, exist_ok=True)
    for address, size in FIRST:
        data = read(camera, address, size)
        (a.outdir / f'{address:08X}.bin').write_bytes(data)
        if address == CODEC:
            print(f'encoder phase {data[0]}, words', ' '.join(f'{w:x}' for w in struct.unpack_from('<20I', data)))
    if not a.no_ram:
        with open(a.outdir / f'{RAM[0]:08X}.bin', 'wb') as f:
            for address in range(*RAM, STEP):
                f.write(read(camera, address, STEP))
                f.flush()
    print('saved to', a.outdir)


if __name__ == '__main__':
    main()
