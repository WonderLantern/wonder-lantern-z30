# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay the Z30 C 1.20 Type 5 still exposure calculator on a local drive dump.

Run with the unmodified EG module and drive-data.bin from read_cmos_dump.py.
Only the final serial write is stubbed. TG results are RAM descriptors. The
candidate periods are arithmetic projections, never written to camera hardware.
"""

import argparse
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]
from native_runtime import Context
from unicorn import UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1

REQUEST = 0xC18E4EBC
DRIVE_POINTER = 0xC18E4FEC + 0x14
DRIVE = 0x81000000
TG_BUFFER = 0xC2A0D29C
SERIAL_WRITE = 0x1019D868
TV_STEPS = 192
TV_VALUES = (800, 829, 830, 831, 880, 881, 942, 943, 944, 960, 1024, 1152, 1472, *range(1851, 1858), 1920, 2304, 2496)


def shutter_b(a: int, b: int, lines: int) -> int | None:
    """Apply v89's integration-line bound to a valid Type 5 exposure."""
    delta = a - 2 * b
    if (a | lines) & 1 or not 4 <= delta <= lines - 4:
        return None
    result = (lines - delta) // 2
    # 0x1013A056 extracts only six high bits for sensor register 0x0007.
    return result if result < 1 << 14 else None


class ExposureReplay:
    def __init__(self, eg: bytes, drive: bytes):
        if len(drive) != 0x168000:
            raise ValueError('Expected a 0x168000-byte drive-data.bin')
        self.cx = Context(eg, eg)  # Pins the EG module identity and initializes stock scatter data.
        self.cx.map(DRIVE, len(drive))
        self.cx.u.mem_write(DRIVE, drive)
        self.cx.u.mem_write(DRIVE_POINTER, struct.pack('<I', DRIVE))
        self.cx.map(TG_BUFFER, 0x100)
        self.cx.map(0xC2A0DD90, 0x40)  # Sensor packet and its length list.
        self.packets = []
        self.cx.u.hook_add(UC_HOOK_CODE, self._serial, begin=SERIAL_WRITE, end=SERIAL_WRITE)

    def _serial(self, u, *_):
        address, length = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        if length != 5:
            raise ValueError(f'Unexpected Type 5 packet size {length}')
        self.packets.append(bytes(u.mem_read(address, length)))
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def sensor_packet(self, b: int) -> bytes:
        """Run the original op5 selector and sequence writer on the current request."""
        u = self.cx.u
        self.packets.clear()
        u.mem_write(REQUEST + 0xB8, struct.pack('<H', b))
        if self.cx.call(0x10139F44, (5, REQUEST), limit=2000):
            raise ValueError('Stock op5 failed')
        if len(self.packets) != 2 or self.packets[0][:3] != b'\x81\x00\x03':
            raise ValueError('Missing shutter setup packet')
        if self.packets[1] != struct.pack('<BBBH', 0x81, 0, 7, b):
            raise ValueError(f'Shutter packet differs from B={b}')
        return self.packets[1]

    def sample(self, tv: int) -> tuple[int, int, int]:
        """Return stock request fields +A0, +B8 and +BC for Tv in 1/192 EV."""
        u = self.cx.u
        request = bytearray(0x130)
        struct.pack_into('<B15xIi', request, 0, 5, TV_STEPS, tv)
        u.mem_write(REQUEST, bytes(request))
        if self.cx.call(0x1013F0E2, (REQUEST,), limit=2000):
            raise ValueError(f'Stock exposure failed at Tv={tv}')
        a, cycles, offset, b, fine = struct.unpack('<I4xH2xI8xH2xI', u.mem_read(REQUEST + 0xA0, 32))
        if (cycles, offset, b) != (490, 5640, 1980) or a % 2 or not 4096 <= fine <= 8192:
            raise ValueError(f'Unexpected Type 5 exposure profile at Tv={tv}')

        # Isolate the 0x1013B60E source selection. With +3C clear both banks
        # use drive table +6, even when +A0 differs. The flag is only varied
        # here, after calculation, to check the other branch of the TG builder.
        for flag, expected in ((1, a), (0, 3964)):
            u.mem_write(REQUEST + 0x3C, bytes([flag]))
            u.mem_write(TG_BUFFER, bytes(0x58))
            self.cx.call(0x1013B5EC, (DRIVE + 0x19B0, REQUEST), limit=2000)
            for bank in (0, 0x2C):
                line_cycles, period = struct.unpack('<H18xI', u.mem_read(TG_BUFFER + bank, 24))
                if (line_cycles + 1, period + 1) != (490, expected):
                    raise ValueError(f'Unexpected stock TG bank at Tv={tv}, flag={flag}')
        self.sensor_packet(b)
        return a, b, fine


def samples(eg: bytes, drive: bytes) -> dict[int, tuple[int, int, int]]:
    """Generate stock inputs and check both sides of the C20 and C30 cutoffs."""
    replay = ExposureReplay(eg, drive)
    result = {tv: replay.sample(tv) for tv in TV_VALUES}
    if result[1920] != (4102, 1980, 4115):
        raise ValueError('Tv=1920 failed to reproduce batch 15 exposure fields')
    checks = (
        (7348, 829, None),
        (7348, 830, 4),
        (4898, 942, None),
        (4898, 943, 9),
        (7348, 1920, 3603),
        (4898, 1920, 2378),
    )
    for lines, tv, expected in checks:
        a, b, _ = result[tv]
        if shutter_b(a, b, lines) != expected:
            raise ValueError(f'Unexpected shutter bound for {lines} lines at Tv={tv}')
        if expected is not None:
            replay.sample(tv)
            replay.sensor_packet(expected)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('eg', type=Path)
    parser.add_argument('drive', type=Path)
    args = parser.parse_args()
    rows = samples(args.eg.read_bytes(), args.drive.read_bytes())
    report = []
    for tv, (a, b, fine) in rows.items():
        predicted = {lines: shutter_b(a, b, lines) for lines in (7348, 4898)}
        report.append(dict(tv=tv, a=a, b=b, fine=fine, delta=a - 2 * b, predicted_b=predicted))
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
