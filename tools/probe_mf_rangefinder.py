# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline Z30 C1.20 electronic rangefinder checks. No device access."""

from collections import Counter
from itertools import product
import struct
import sys
from pathlib import Path

from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
from unicorn.arm_const import UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_LR, UC_ARM_REG_R0
from probe_mf_measurement import BASE, ROOT, StockImage, extract_eg, M, RET, NONE, LENS

CTX = M - 0x10040
W = CTX + 0x129C
G = 0xC18858B4
J = 0xC1885918
CFG = 0xC2700000
H, SPEED, MOTION, FLAGS, DRIVE, TRACE, REPORT, IN, OUT = [0xC2740000 + i * 0x1000 for i in range(9)]


def probe():
    image = StockImage(extract_eg((ROOT / 'Z_30_0120.bin').read_bytes()))
    u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    u.mem_map(BASE, (len(image.data) + 4095) & ~4095)
    u.mem_write(BASE, image.data)
    u.mem_map(0xC1800000, 0x1000000)
    u.mem_write(0xC1800000, image.read(0xC1800000, 0xF8258))
    u.mem_map(0x28000000, 0x10000)

    def put(addr, *vals):
        u.mem_write(addr, struct.pack('<%dI' % len(vals), *(x & 0xFFFFFFFF for x in vals)))

    def get(addr):
        return struct.unpack('<i', u.mem_read(addr, 4))[0]

    def run(pc, *args):
        for i, x in enumerate(args):
            u.reg_write(UC_ARM_REG_R0 + i, x & 0xFFFFFFFF)
        u.reg_write(UC_ARM_REG_SP, 0x28008000)
        u.reg_write(UC_ARM_REG_LR, RET | 1)
        u.emu_start(pc | 1, RET, count=50000)
        assert u.reg_read(UC_ARM_REG_PC) == RET
        return u.reg_read(UC_ARM_REG_R0)

    put(G, CFG, 0, 0, CTX + 4, CTX + 0x238, CTX + 0x1EC, W, H, SPEED, MOTION, FLAGS, DRIVE)
    put(G + 0x40, TRACE)
    put(G + 0x50, REPORT)
    put(CTX + 0x124C, CFG)
    put(LENS + 4, 0, 0, 65536)
    put(LENS + 0x28, 1)
    put(LENS + 0x48, 10000)
    assert W + 0xEDA4 == M
    cases = 0
    for d, bias, k, delta in product((-20001, 0, 12500, NONE), (-300, 0, 400), (0, 128, 256), (-201, 501)):
        put(M, 0, d, bias, 775, 1000, 10000)
        put(CFG + 0x318, k)
        assert run(0x101AFFA0, delta, M, LENS, LENS) == 0
        res = NONE if d == NONE else d + bias + int(delta * k / 256)
        assert get(H) == get(G + 0x5C) == get(FLAGS + 4) == res
        assert run(0x101B1116) == res & 0xFFFFFFFF
        cases += 1
    print('residual, mirrors and getter:', cases)

    # Skip positioning services, clock and optional post-filter. Use direct history path.
    def service(machine, pc, size, data):
        if pc == 0x101DEA96:
            put(machine.reg_read(UC_ARM_REG_R0 + 1), 0)
        machine.reg_write(UC_ARM_REG_R0, 0)
        machine.reg_write(UC_ARM_REG_PC, machine.reg_read(UC_ARM_REG_LR))

    for addr in (0x101DEC00, 0x101DF260, 0x101DF276, 0x101DEBE8, 0x101DEB2A, 0x101DEA96):
        u.hook_add(UC_HOOK_CODE, service, begin=addr, end=addr)
    put(MOTION + 0x30, NONE)
    cases = 0
    for mode, scale, q, t, enabled in product((0, 2), (8, 16, 24), range(4), (0, 9400), (0, 1)):
        put(CTX + 0x38, mode)
        put(CFG + 0x218, scale, 16)
        put(IN, CTX, M, t, enabled, 1, 0, H, SPEED, MOTION, DRIVE, TRACE, REPORT)
        limit = min(t, t * (16 if mode == 2 else scale) // 16)
        for r in {0, limit, -limit, limit + 1, -limit - 1, t, -t, NONE}:
            put(H, r)
            put(H + 0x28, q)
            assert run(0x101B14E0, IN, OUT) == 0
            expected = 1 if enabled and q < 2 and abs(r) <= limit else 2
            assert get(OUT) == r and get(OUT + 8) == expected, (mode, scale, q, t, enabled, r, get(OUT), get(OUT + 8))
            cases += 1
    print('direct branch, both thresholds:', cases)
    # A zero tolerance can still confirm exact zero in this configuration.
    put(CTX + 0x38, 0)
    put(CTX + 0x238, 32 << 16)
    put(CTX + 0x1D4, 0)
    assert run(0x101B06B4, OUT) == 0 and get(OUT) == 0
    put(CTX + 0x1D4, 16)
    put(G + 4, CFG + 0x1000)
    put(CFG + 0x11E8, 4)
    assert run(0x101B06B4, OUT) == 0 and get(OUT) == 8000
    put(CFG + 0x11E8, 0)
    assert run(0x101B06B4, OUT) == 0xFFFFFFFF
    print('tolerance generation: 3 cases passed')
    put(CFG + 0x348, 3)
    for sign in (1, -1):
        put(J + 0x2C, 0)
        for state in (1, 0, 0, 2 if sign > 0 else 3):
            run(0x101B1236, 1 if state == 1 else 2, 0, sign * 12000, OUT)
            assert get(OUT) == state
    print('direction persistence: passed')
    # Exercise the caller too. Force the no-drive branch with byte +8 = 0.
    put(H + 0x28, 0)
    put(CTX + 0x14, 0)
    put(J + 0x40, 0)
    for mask, decision, residual, expected in [
        (1, 1, 0, 0),
        (0, 1, 0, 1),
        (0, 2, 20000, 1),
        (0, 2, 20000, 1),
        (0, 2, 20000, 2),
        (0, 1, 0, 1),
        (0, 2, -20000, 1),
        (0, 2, -20000, 1),
        (0, 2, -20000, 3),
    ]:
        put(CTX + 0x148, mask)
        put(IN, CTX, M, 0, decision, 9400, residual, 0)
        assert run(0x101B15D6, IN, OUT) == 0
        assert get(OUT + 16) == get(J + 0x2C) == expected, (expected, get(OUT + 16))
    print('state propagation, including prior-state hold: 9 cases passed')
    for decision, code in [(1, 2), (2, 0), (3, 2)]:
        put(W + 0xEF58, decision)
        run(0x100E3B4C, CTX, W + 0xEF28, OUT)
        assert u.mem_read(OUT, 1)[0] == code
    print('feedback packet: 3 cases passed')


def logs(paths):
    from af_shadow_log import load, signed, SAMPLE, RAW, OUT as DEC, DRIVE as DR

    c = Counter()
    for path in paths:
        for r in load(path)[0]:
            if (r[2] & 65535) != 1 or (r[2] >> 16 & 255) != 2:
                continue
            c['total'] += 1
            c['decision ' + str(r[DEC + 12])] += 1
            c['mirror match'] += int(r[DEC + 12] == r[DR + 1])
            if r[RAW + 1] == NONE or r[RAW] == NONE or r[13] == NONE:
                continue
            c['paired'] += 1
            c['paired mirror match'] += int(r[DEC + 12] == r[DR + 1])
            c['paired decision 1 grade ' + str(r[RAW + 10])] += int(r[DEC + 12] == 1)
            c['R=D'] += int(r[RAW] == r[13])
            c['R=d'] += int(r[RAW] == r[SAMPLE + 1])
            c['R=d+bias'] += int(signed(r[RAW]) == signed(r[SAMPLE + 1]) + signed(r[SAMPLE + 2]))
            c['pass and weak'] += int(r[DEC + 12] == 1 and r[RAW + 10] >= 2)
    print(dict(c))


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Assertions required')
    probe()
    if sys.argv[1:]:
        logs([Path(a) for a in sys.argv[1:]])
