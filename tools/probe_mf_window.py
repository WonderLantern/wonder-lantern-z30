# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline Z30 C1.20 window builder and raw coordinate transfer. No USB."""

import struct
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB
from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR
from probe_mf_measurement import BASE, ROOT, StockImage, extract_eg, M, G, RET

C = M - 0x10040
Q = C + 0x10224
R = C + 4
A = 0xC18852C4
B = 0xC188531C


def probe():
    image = StockImage(extract_eg((ROOT / 'Z_30_0120.bin').read_bytes()))
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(BASE, (len(image.data) + 4095) & ~4095)
    u.mem_write(BASE, image.data)
    u.mem_map(0xC1800000, 0x1000000)
    u.mem_write(0xC1800000, image.read(0xC1800000, 0xF8258))
    u.mem_map(0x28000000, 0x10000)

    def put(a, f, *v):
        u.mem_write(a, struct.pack('<' + f, *v))

    def get(a, f):
        return struct.unpack('<' + f, u.mem_read(a, struct.calcsize('<' + f)))

    def call(pc, *args):
        for i, v in enumerate(args):
            u.reg_write(UC_ARM_REG_R0 + i, v)
        u.reg_write(UC_ARM_REG_SP, 0x28008000)
        u.reg_write(UC_ARM_REG_LR, RET | 1)
        try:
            u.emu_start(pc | 1, RET, count=200000)
        except Exception:
            print(hex(u.reg_read(UC_ARM_REG_PC)))
            raise
        assert u.reg_read(UC_ARM_REG_PC) == RET

    # One distinct marker per synthetic source block, first channel only.
    for row in range(11):
        for col in range(19):
            put(0xC2300004 + row * 0x14000 + col * 0x1000, 'I', 1 + 20 * row + col)

    def run(width, x=9, y=5, force=0, limited=False, packed=0, clip=False):
        put(A, 'HH', width, width)
        u.mem_write(C, bytes(0x17000))
        put(G + 0x14, 'I', R)
        for a in (R + 0x1BC, R + 0x1C4, 0xC21B79C4):
            put(a, '4h', 0, 0, 18, 10)
        for o in (0x74, 0x78, 0x7E, 0x82):
            put(M + o, 'hh', x, y)
        if clip:
            put(R + 0x1BC, '4h', 8, 4, 10, 6)
        call(0x101AC44E, M, Q, force)
        put(C + 0x1244, 'II', 0xC2700000, 0xC2710000)
        put(C + 0x11D8, '6I', 0xC2300000, 0, 0x1000, 0x14000, 0x1000, 0x14000)
        put(C + 0x11F0, '4H', 0, 18, 0, 10)
        if limited:
            put(C + 0x11F0, '4H', 9, 9, 5, 5)
        put(C + 0x1210, 'I', packed)
        put(C + 0x12A0, 'II', 0xC2400000, 0xC2500000)
        call(0x1012D320, C)

        for i in range(2):
            q = Q + i * 0x350C
            rect = M + 0x92 + 8 * i
            dest = C + (0x8974 if i else 0x12AC)
            n = get(q, 'H')[0]
            pts = [get(q + 4 + j * 0x74, 'hh') for j in range(n)]
            call(0x1012D3F0, rect, q, dest)
            k = get(dest, 'H')[0]
            raw = [get(dest + 0x1F4 + j * 0x260, 'hh') for j in range(k)]
            assert raw == pts
            assert pts[0] == (x, y) and len(set(pts)) == n

            if i:
                assert n == 1
                continue
            size = 3 if clip else width
            assert n == ((size * size + 1) // 2 if force else size * size)
            mapped = [get(q + 4 + j * 0x74 + 12, 'hh') for j in range(n)]
            assert mapped == ([(9, 5)] * n if limited else pts)
            # Source offsets are relative to the lower descriptor limits.
            expected = [1 + 20 * yy + (xx >> bool(packed)) for xx, yy in mapped] if not limited else [1] * n
            seen = [get(dest + 0x1F4 + j * 0x260 + 0x2C, 'H')[0] for j in range(k)]
            assert seen == expected, (seen, expected)
            print(width, (x, y), force, limited, packed, clip, get(rect, '4h'), n, len(set(seen)))

    assert get(A, 'HHI') == get(B, 'HHI') == (1, 1, 0)
    print('width center force limited packed clip rect A reads')
    for width in (1, 3, 5):
        for x, y in ((9, 5), (0, 0), (18, 10)):
            run(width, x, y)
        for force in (1, 2):
            run(width, force=force)
        run(width, limited=True)
        for packed in (1, 2):
            run(width, packed=packed)
            run(width, force=packed, packed=packed)
    run(5, clip=True)


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run without -O')
    probe()
