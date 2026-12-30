# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Decode v21 init_log.bin captured by tools/probe_nlog_ddr.py."""

import argparse
import struct
from pathlib import Path

SLOTS = 9
SLOT_SIZE = 1024
HEADER_SIZE = 32
SUB_DESCS = (
    (0x00, 17),
    (0x04, 13),
    (0x0C, 20),
    (0x10, 9),
    (0x14, 9),
    (0x18, 6),
    (0x1C, 3),
    (0x20, 3),
    (0x24, 6),
    (0x54, 44),
    (0xA0, 60),
    (0x34, 5),
)


def _u16(b, off):
    return struct.unpack_from('<H', b, off)[0]


def _u32(b, off):
    return struct.unpack_from('<I', b, off)[0]


def _s16(b, off):
    return struct.unpack_from('<h', b, off)[0]


def decode_p00(buf, unit):
    """Map *params[0x00] (68 B) to 0x203800xx..0x203801xx via 0x100ca1de."""
    u = unit << 18
    regs = {}
    # 0x1011bf6c (+0x00)
    regs[0x20380088 + u] = buf[0]
    regs[0x20380094 + u] = _u16(buf, 4)
    regs[0x20380098 + u] = _u16(buf, 6)
    regs[0x2038009C + u] = _u16(buf, 8)
    regs[0x203800A0 + u] = buf[1]
    regs[0x203800A8 + u] = buf[2]
    regs[0x2038008C + u] = buf[10]
    regs[0x20380084 + u] = _u32(buf, 12)
    # 0x1011bffe (+0x10)
    p10 = buf[0x10:]
    regs[0x203800B8 + u] = p10[0]
    regs[0x20380134 + u] = p10[1]
    regs[0x203800BC + u] = p10[10]
    regs[0x203800C0 + u] = _u16(p10, 2)
    regs[0x203800C4 + u] = _u16(p10, 4)
    regs[0x203800C8 + u] = _u16(p10, 6)
    regs[0x203800CC + u] = _u16(p10, 8)
    # 0x1011c04c (+0x1c)
    p1c = buf[0x1C:]
    regs[0x203800D4 + u] = (p1c[1] << 24) | (p1c[0] << 16) | (p1c[2] << 8) | p1c[3]
    regs[0x203800D8 + u] = p1c[4]
    regs[0x203800DC + u] = (p1c[5] << 16) | (p1c[6] << 8) | p1c[7]
    regs[0x203800E0 + u] = _u16(p1c, 8)
    # 0x1011c09a (+0x26)
    p26 = buf[0x26:]
    for i in range(6):
        regs[0x203800F8 + i * 4 + u] = p26[i]
    # 0x1011bf28 (+0x2c)
    p2c = buf[0x2C:]
    regs[0x20380044 + u] = (_u16(p2c, 0) << 16) | _u16(p2c, 2)
    regs[0x20380048 + u] = (_u16(p2c, 4) << 16) | _u16(p2c, 6)
    # 0x1011c166 (+0x34)
    p34 = buf[0x34:]
    regs[0x2038013C + u] = (_u16(p34, 0) << 16) | _u16(p34, 2)
    regs[0x20380140 + u] = (_u16(p34, 4) << 16) | _u16(p34, 6)
    regs[0x20380138 + u] = p34[8]
    # 0x1011c118 (+0x3e) - 5 enable bits!
    e3e = buf[0x3E]
    for bit in range(5):
        regs[0x20380120 + bit * 4 + u] = (e3e >> bit) & 1
    # 0x1011bf1c (+0x3f), 0x1011bf56 (+0x40,+0x41), 0x1011c1a2 (+0x42), 0x1011c0dc (+0x43)
    regs[0x20380040 + u] = buf[0x3F]
    regs[0x2038004C + u] = buf[0x40]
    regs[0x20380050 + u] = buf[0x41]
    regs[0x20380144 + u] = buf[0x42]
    regs[0x2038011C + u] = buf[0x43]
    return regs


def decode_p54(buf, unit):
    """Map *params[0x54] (176 B) to 0x20380bxx via 0x100ca15e."""
    u = unit << 18
    regs = {}
    # 0x1011d838 (+0x00, 0x14 B)
    regs[0x20380B00 + u] = ((_u16(buf, 0x12) & 0x7FFF) << 16) | (_u16(buf, 0) & 0x1FFF)
    regs[0x20380B04 + u] = ((_u16(buf, 2) & 0x1FFF) << 16) | (_u16(buf, 4) & 0x1FFF)
    regs[0x20380B08 + u] = ((_u16(buf, 6) & 0x1FFF) << 16) | (_u16(buf, 8) & 0x1FFF)
    regs[0x20380B0C + u] = ((_u16(buf, 0xA) & 0x1FFF) << 16) | (_u16(buf, 0xC) & 0x1FFF)
    regs[0x20380B10 + u] = ((_u16(buf, 0xE) & 0x1FFF) << 16) | (_u16(buf, 0x10) & 0x1FFF)
    # 0x1011db6a (+0x14, 0x12 B)
    p14 = buf[0x14:]
    regs[0x20380B64 + u] = _s16(p14, 0) & 0xFFFFFFFF
    regs[0x20380B68 + u] = ((_u16(p14, 2) & 0xFFF) << 16) | (_u16(p14, 4) & 0xFFF)
    regs[0x20380B6C + u] = ((_u16(p14, 6) & 0xFFF) << 16) | (_u16(p14, 8) & 0xFFF)
    regs[0x20380B70 + u] = ((_u16(p14, 0xA) & 0xFFF) << 16) | (_u16(p14, 0xC) & 0xFFF)
    regs[0x20380B74 + u] = ((_u16(p14, 0xE) & 0xFFF) << 16) | (_u16(p14, 0x10) & 0xFFF)
    # 0x1011d8be (+0x26, 8 B) -> 0x20380b14 / 0x20380b18
    p26 = buf[0x26:]
    regs[0x20380B14 + u] = (p26[4] << 31) | ((_u16(p26, 6) & 0x7FFF) << 16) | _u16(p26, 0)
    regs[0x20380B18 + u] = _u16(p26, 2)
    # 0x1011dc96 (+0x2e, 8 B) -> 0x20380b8c / 0x20380b90
    p2e = buf[0x2E:]
    regs[0x20380B8C + u] = p2e[4]
    regs[0x20380B90 + u] = (p2e[5] << 31) | (p2e[6] << 30) | ((_u16(p2e, 0) & 0x1FFF) << 16) | (_u16(p2e, 2) & 0x1FFF)
    # 0x1011daac (+0x36, 6 B) -> 0x20380b5c / 0x20380b60
    p36 = buf[0x36:]
    regs[0x20380B5C + u] = p36[4]
    regs[0x20380B60 + u] = (p36[5] << 31) | ((_u16(p36, 0) & 0x7FFF) << 16) | _u16(p36, 2)
    # 0x1011d91a (+0x3c, 0x18 B) -> 0x20380b20..0x20380b34
    p3c = buf[0x3C:]
    regs[0x20380B20 + u] = _u32(p3c, 0)
    regs[0x20380B24 + u] = _u32(p3c, 4)
    regs[0x20380B28 + u] = _u32(p3c, 8)
    regs[0x20380B34 + u] = (p3c[0xC] << 16) | (p3c[0xD] << 8) | p3c[0xE]
    regs[0x20380B2C + u] = (p3c[0xF] << 16) | (p3c[0x10] << 8) | p3c[0x11]
    regs[0x20380B30 + u] = (p3c[0x12] << 16) | (p3c[0x13] << 8) | p3c[0x14]
    # 0x1011d99e (+0x54, 0x24 B) -> 0x20380b38..0x20380b58
    p54 = buf[0x54:]
    regs[0x20380B3C + u] = _u32(p54, 0)
    regs[0x20380B40 + u] = _u32(p54, 4)
    regs[0x20380B38 + u] = (p54[0x14] << 31) | ((_u16(p54, 8) & 0x7FFF) << 16) | _u16(p54, 0xA)
    regs[0x20380B44 + u] = (_u16(p54, 0xC) << 16) | _u16(p54, 0xE)
    regs[0x20380B4C + u] = (_u16(p54, 0x10) << 16) | _u16(p54, 0x12)
    regs[0x20380B48 + u] = (p54[0x15] << 16) | p54[0x16]
    # 0x1011dbd0 (+0x78, 0x10 B) -> 0x20380b78..0x20380b88
    p78 = buf[0x78:]
    regs[0x20380B84 + u] = (p78[0xA] << 8) | (p78[9] << 4) | p78[8]
    regs[0x20380B7C + u] = _u16(p78, 0xC)
    regs[0x20380B78 + u] = p78[0xE]
    regs[0x20380B88 + u] = p78[0xF]
    # 0x1011dcec (+0x88, 0x12 B) -> 0x20380b94..0x20380ba4
    p88 = buf[0x88:]
    regs[0x20380B94 + u] = _s16(p88, 0) & 0xFFFFFFFF
    regs[0x20380B98 + u] = ((_u16(p88, 4) & 0x1FFF) << 16) | (_u16(p88, 2) & 0x1FFF)
    regs[0x20380B9C + u] = ((_u16(p88, 8) & 0x1FFF) << 16) | (_u16(p88, 6) & 0x1FFF)
    regs[0x20380BA0 + u] = ((_u16(p88, 0xC) & 0x1FFF) << 16) | (_u16(p88, 0xA) & 0x1FFF)
    regs[0x20380BA4 + u] = ((_u16(p88, 0x10) & 0x1FFF) << 16) | (_u16(p88, 0xE) & 0x1FFF)
    # 0x1011dd80 (+0x9a), 0x1011ddea (+0x9e), 0x1011dd54 (+0xae)
    regs[0x20380BAC + u] = _u32(buf, 0x9A)
    regs[0x20380BB0 + u] = _u32(buf, 0x9E)
    regs[0x20380BB4 + u] = _u32(buf, 0xA2)
    regs[0x20380BB8 + u] = (_u16(buf, 0xA6) << 16) | _u16(buf, 0xA8)
    regs[0x20380BBC + u] = (_u16(buf, 0xAA) << 16) | _u16(buf, 0xAC)
    regs[0x20380BA8 + u] = buf[0xAE]
    return regs


def decode_pa0(buf, unit):
    """Map key *params[0xa0] (240 B) bytes via 0x100c9ff2."""
    u = unit << 18
    regs = {}
    regs[0x20380D00 + u] = ((_u16(buf, 0) & 0x1FFF) << 16) | (_u16(buf, 2) & 0x1FFF)
    regs[0x20380D04 + u] = ((_u16(buf, 4) & 0x1FFF) << 16) | (_u16(buf, 6) & 0x1FFF)
    regs[0x20380D08 + u] = ((_u16(buf, 8) & 0x1FFF) << 16) | (_u16(buf, 0xA) & 0x1FFF)
    regs[0x20380D0C + u] = ((_u16(buf, 0xC) & 0x1FFF) << 16) | (_u16(buf, 0xE) & 0x1FFF)
    regs[0x20380D10 + u] = ((_u16(buf, 0x10) & 0x1FFF) << 16) | (_u16(buf, 0x12) & 0xFFF)
    regs[0x20380D14 + u] = (_u16(buf, 0x14) << 16) | _u16(buf, 0x16)
    regs[0x20380D18 + u] = buf[0x18]
    regs[0x20380D1C + u] = (buf[0x1B] << 16) | buf[0x1A]
    regs[0x20380E14 + u] = buf[0xEA]
    regs[0x20380E18 + u] = buf[0xEB]
    regs[0x203803C4 + u] = 0x8000 if buf[0xEC] else 0
    return regs


def parse_slot(raw):
    hdr = struct.unpack_from('<8I', raw, 0)
    params = struct.unpack_from('<53I', raw, 0x20)
    subs = {}
    pos = 0xF4
    for off, nwords in SUB_DESCS:
        subs[off] = raw[pos : pos + nwords * 4]
        pos += nwords * 4
    return dict(hdr=hdr, params=params, subs=subs)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('path', type=Path)
    args = p.parse_args()
    data = args.path.read_bytes()
    expected = HEADER_SIZE + SLOTS * SLOT_SIZE
    if len(data) != expected:
        raise ValueError(f'Expected {expected} bytes, got {len(data)}')
    hdr = struct.unpack_from('<8I', data, 0)
    print(
        f'HEADER: total_calls={hdr[0]} init_calls={hdr[1]} '
        f'u0_init={hdr[2]} u1_init={hdr[3]} u0_frame={hdr[4]} u1_frame={hdr[5]} '
        f'last_frame_lr={hdr[6]:#010x} last_unit_r2={hdr[7]:#010x}'
    )
    slots = {}
    for i in range(SLOTS):
        s = parse_slot(data[HEADER_SIZE + i * SLOT_SIZE : HEADER_SIZE + (i + 1) * SLOT_SIZE])
        if s['hdr'][0] == 0:
            continue
        slots[i] = s
        seq, unit, r2, r3, lr, mode, build, pptr = s['hdr']
        label = 'PER-FRAME' if i == 8 else 'INIT'
        print(f'\n=== SLOT {i} ({label}) ===')
        print(
            f'  seq={seq} unit={unit} r2={r2} r3={r3:#x} lr={lr:#010x} movie={mode} build={build} params={pptr:#010x}'
        )
        nz = [(idx * 4, v) for idx, v in enumerate(s['params']) if v]
        print('  params non-zero:', ' '.join(f'+{o:02x}={v:#x}' for o, v in nz))
        if s['params'][0]:
            p00 = decode_p00(s['subs'][0x00], unit)
            print(
                '  *params[0x00] MMIO (0x20380120..130 = 5 enable bits, raw +0x3e={:#04x}):'.format(
                    s['subs'][0x00][0x3E]
                )
            )
            for addr in sorted(p00):
                print(f'    {addr:#010x} = {p00[addr]:#010x}')
        for off in (0x04, 0x0C, 0x10, 0x14, 0x18, 0x1C, 0x20, 0x24, 0x34):
            if s['params'][off // 4]:
                ws = struct.unpack(f'<{len(s["subs"][off]) // 4}I', s['subs'][off])
                print(f'  *params[{off:#04x}]:', ' '.join(f'{w:#010x}' for w in ws))
        if s['params'][0x54 // 4]:
            p54 = decode_p54(s['subs'][0x54], unit)
            print('  *params[0x54] MMIO (0x20380bxx):')
            for addr in sorted(p54):
                print(f'    {addr:#010x} = {p54[addr]:#010x}')
        if s['params'][0xA0 // 4]:
            pa0 = s['subs'][0xA0]
            print(f'  *params[0xa0] +0xe4..+0xec: {pa0[0xE4:0xED].hex()}')
            pa0m = decode_pa0(pa0, unit)
            print('  *params[0xa0] MMIO (key):')
            for addr in sorted(pa0m):
                print(f'    {addr:#010x} = {pa0m[addr]:#010x}')

    # Diff init slot(s) against per-frame slot 8
    if 8 in slots:
        f8 = slots[8]
        for i in sorted(k for k in slots if k < 8):
            si = slots[i]
            print(f'\n--- DIFF SLOT {i} (unit={si["hdr"][1]}) vs SLOT 8 (per-frame unit={f8["hdr"][1]}) ---')
            pdiff = [
                f'+{j * 4:02x}:{si["params"][j]:#x}->{f8["params"][j]:#x}'
                for j in range(53)
                if si['params'][j] != f8['params'][j]
            ]
            print('  params ptr diffs:', ' '.join(pdiff) or '(none)')
            if si['params'][0x54 // 4] and f8['params'][0x54 // 4]:
                a = decode_p54(si['subs'][0x54], si['hdr'][1])
                b = decode_p54(f8['subs'][0x54], f8['hdr'][1])
                for addr in sorted(set(a) | set(b)):
                    va, vb = a.get(addr), b.get(addr)
                    if va != vb:
                        print(f'  p54 {addr:#010x}: {va:#010x} -> {vb:#010x}')
            if si['params'][0xA0 // 4] and f8['params'][0xA0 // 4]:
                aa, bb = si['subs'][0xA0], f8['subs'][0xA0]
                bdiff = [f'+{k:02x}:{aa[k]:02x}->{bb[k]:02x}' for k in range(len(aa)) if aa[k] != bb[k]]
                print('  pA0 byte diffs:', ' '.join(bdiff) or '(none)')


if __name__ == '__main__':
    main()
