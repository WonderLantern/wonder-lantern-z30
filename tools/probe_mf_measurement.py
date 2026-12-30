# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline C 1.20 AF measurement probes. No camera access. See docs/mf-measurement.md."""

import argparse
from collections import Counter
from itertools import product
from pathlib import Path
import struct
import sys

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_R0

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions.container import extract_eg
from z30_extensions.platform.z30_120 import BASE, StockImage

M, G, A, B = 0xC21A23C0, 0xC1885208, 0xC21B7354, 0xC21B7674
TABLE, RECIPE, LENS = 0xC2600000, 0xC2700000, 0xC2710000
RET = 0x2800F000
NONE = 0x7FFFFFFF


def probe(source):
    image = StockImage(extract_eg(source.read_bytes()))
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(BASE, (len(image.data) + 4095) & ~4095)
    u.mem_write(BASE, image.data)
    u.mem_map(0xC1800000, 0x1000000)
    u.mem_write(0xC1800000, image.read(0xC1800000, 0xF8258))
    u.mem_map(0x28000000, 0x10000)

    def call(pc, *args):
        for i, v in enumerate(args):
            u.reg_write(UC_ARM_REG_R0 + i, v)
        u.reg_write(UC_ARM_REG_SP, 0x28008000)
        u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(pc | 1, RET, count=50000)
        assert u.reg_read(UC_ARM_REG_PC) == RET
        return u.reg_read(UC_ARM_REG_R0)

    def put(a, *words):
        u.mem_write(a, struct.pack('<%dI' % len(words), *(v & 0xFFFFFFFF for v in words)))

    def read(a, fmt='i'):
        return struct.unpack('<' + fmt, u.mem_read(a, struct.calcsize('<' + fmt)))[0]

    # Classifier inputs, independent of lens calibration. Use mode 2 to isolate
    # the two interpolated limits from the extra mode 4 and 6 conditions.
    config, point, limits, out = 0xC2720000, 0xC2730000, 0xC2731000, 0xC2732000
    put(0xC1884CB4 + 8, config, 0, RECIPE)
    put(config + 0x7C, 40 * 256)
    put(config + 0x338, 30 * 256)
    put(limits, 1000, 3000, 1000, 3000, 10 * 256, 20 * 256, 20 * 256, 30 * 256)
    cases = 0
    for x, y, tag in product(
        (-4000, -2000, 0, 1000, 2000, 3000), (0, 10, -11, 15, 16, 20, 25, 30, 31, 40, 41), (0, -999)
    ):
        put(point, 2, x, 0, y, 0, 0, tag)
        call(0x101A71D6, point, limits, out)
        bound = min(20, 10 + max(0, abs(x) - 1000) // 200)
        q = 0 if abs(y) <= bound else 1 if abs(y) <= bound + 10 else 2 if tag != -999 and abs(y) <= 40 else 3
        assert read(out) == q and read(out + 4) == int(abs(y) > 30), (x, y, tag, read(out))
        cases += 1
    print('quality classifier:', cases, 'cases passed')

    put(G + 0x10, TABLE, RECIPE, LENS)
    put(M + 0x178, 50000, -50000)
    put(RECIPE + 0x78, 200)
    cases = 0
    for bank, count in ((A, TABLE + 4), (B, TABLE + 0x76CC)):
        put(count, 1)
        p = count + 12
        put(p + 0x1E8, 0x00030005)
        put(p + 0x28, -100)
        for q, flags, d in product(range(5), product((0, 1), repeat=3), (-50101, -50100, 0, 49900, 49901, NONE)):
            put(p, d, q)
            for off, value in zip((0x2C, 0x1A8, 0x204), flags):
                put(p + off, value)
            call(0x101A839C, M, count, bank)
            value = d + 100 if d != NONE else NONE
            kind = int(any(flags)) if q <= 1 else min(q, 3)
            outside = d != NONE and abs(value) > 50000
            expected = (0x30005, value, 3 if outside else kind, kind if outside else 3)
            assert struct.unpack('<4i', u.mem_read(bank, 16)) == expected, (q, flags, d, expected)
            cases += 1
    print('candidate builder:', cases, 'cases passed')
    for a, b in product(range(4), repeat=2):
        put(A, 0x30005, 11000, a, 3)
        put(B, 0x40006, -9000, b, 3)
        call(0x101A858A, A, B, M)
        rank = next((i for i, ok in enumerate((a < 2, b < 2, a == 2, b == 2)) if ok), 65535)
        assert read(M + 0x7C, 'H') == rank
        assert read(M + 0x60, 'H') == (65535 if rank == 65535 else 0)
        if rank != 65535:
            assert read(M + 0x64) == 1 - rank % 2
            assert read(M + 0x54) == (11000 if rank % 2 == 0 else -9000)
    print('point-zero selector: 16 pairs passed')

    # Use a synthetic linear lens. Trace the input and output of the original conversion.
    put(LENS + 4, 0, 0, 65536)
    put(LENS + 0x28, 1)
    put(LENS + 0x40, 12345)
    put(LENS + 0x48, 10000)
    put(RECIPE + 0x78, 300)
    observed = []
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R1

    def collect(machine, pc, size, data):
        observed.append(machine.reg_read(UC_ARM_REG_R1))

    u.hook_add(UC_HOOK_CODE, collect, begin=0x101ACC1E, end=0x101ACC1E)
    for bank, p in ((1, TABLE + 0x10), (0, TABLE + 0x76D8)):
        for q, d in product(range(3), (-17999, -999, 0, 999, 17999)):
            put(p, d, q)
            put(p + 0x28, -100)
            put(p + 0x1E8, 0)
            put(M + 0x50, 0, d + 200)
            put(M + 0x60, 0, bank)
            observed.clear()
            call(0x101ACB28, 0, M)
            assert observed == [int(d / 1000) & 0xFFFFFFFF], observed
            assert struct.unpack('<4i', u.mem_read(M, 16)) == (q, d, 300, -100)
            assert read(M + 0x14) == 10000 and read(M + 0x10) == 1000
            assert read(M + 0x18) == 12345
            assert read(M + 0x4C) == 1000 - int(d / 1000), (read(M + 0x4C), d)
    print('selected record decomposition and signed lens conversion: 30 cases passed')
    put(M + 0x60, 0xFFFF, 1)
    observed.clear()
    call(0x101ACB28, 0, M)
    assert not observed and read(M) == 3 and read(M + 4) == NONE
    print('no selected point: grade 3, sentinel, no conversion')


def logs(paths):
    from af_shadow_log import load, signed, SAMPLE, RAW

    stats = Counter()
    for path in paths:
        for r in load(path)[0]:
            if (r[2] & 0xFFFF) != 1 or (r[2] >> 16 & 255) != 2:
                continue
            q = r[SAMPLE]
            d = signed(r[13])
            stats['rows'] += 1
            if d == NONE:
                stats['invalid D'] += 1
                continue
            stats['identity holds' if d == sum(map(signed, r[SAMPLE + 1 : SAMPLE + 4])) else 'identity mismatch'] += 1
            stats[f'grade {q}'] += 1
            if r[RAW + 1] != NONE:
                stats['history present'] += 1
                stats['same sample time'] += int(r[SAMPLE + 6] == r[RAW + 3])
                stats['same sample grade'] += int(r[SAMPLE] == r[RAW + 10])
            base = signed(r[SAMPLE + 1])
            if abs(base) >= 17000 and r[RAW + 1] != NONE:
                stats['direction comparisons'] += 1
                stats['opposite sign'] += int((signed(r[RAW + 1]) - signed(r[SAMPLE + 4])) * base < 0)
            stats['band decisions differ'] += int((abs(base) <= 17000) != (abs(d) <= 17000))
            if abs(d) <= 17000:
                stats[f'within band grade {q}'] += 1
                if r[RAW + 1] == NONE:
                    stats[f'within band, empty history grade {q}'] += 1
            if r[14] >> 16 == 1:
                for j in range(24, 24 + 2 * (r[17] >> 16 & 255), 2):
                    if r[j] >> 24 == r[14] & 65535:
                        stats['A matched index'] += 1
                        stats['A grade differs'] += int((r[j] >> 16 & 127) != q)
                        stats['A value differs'] += int(r[j + 1] != r[13])
                        break
    print(dict(stats))


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run without -O to enable probe assertions')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'Z_30_0120.bin')
    parser.add_argument('logs', type=Path, nargs='*')
    args = parser.parse_args()
    probe(args.source)
    if args.logs:
        logs(args.logs)
