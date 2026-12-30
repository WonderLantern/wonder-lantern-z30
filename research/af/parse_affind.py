# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""List the AF record finder hits (A:\\Z30\\FDnnnnnn.BIN from research/af/modules/af_find).

Usage: parse_affind.py FDnnnnnn.BIN [--dump]
For every address holding the two pattern rectangles: the u32 that would be the
record count if the hit were +0x42 of an AF record (+0x34), and whether the
display copies (0xC237xxxx) are among them. --dump prints the bytes around each.
Point finder (header word 13 = 1, -DFIND_POINTS): the pattern is {count, first
four zone indices}; each hit is shown as +0xE of a 0xBC-byte AF result, with
bytes [0] (result, 2 = in focus) and [1] (area mode, 6 = auto area).
"""
import struct, sys


def load(path):
    d = open(path, 'rb').read()
    assert d[:8] == b'AFFIND1\0', d[:8]
    hits, chunks, ticks, pms = struct.unpack_from('<4I', d, 8)
    pat = struct.unpack_from('<8h', d, 24)
    hitb, plo, phi, variant = struct.unpack_from('<4I', d, 40)
    if variant == 1: pat = pat[:5]
    out = []
    for i in range(hits):
        b = 64 + i * hitb
        a = struct.unpack_from('<I', d, b)[0]
        out.append(dict(addr=a, before=d[b + 4: b + 4 + 0x80], after=d[b + 4 + 0x80: b + hitb]))
    return dict(variant=variant, chunks=chunks, ticks=ticks, pattern_ms=pms, pattern=pat, pool=(plo, phi), hits=out)


def main(path, *opts):
    s = load(path)
    print(f"{path}: pattern {s['pattern']} taken at {s['pattern_ms'] / 1000:.1f} s, {s['chunks']} MiB scanned, "
          f"pool {s['pool'][0]:#x}..{s['pool'][1]:#x} skipped, {len(s['hits'])} hits")
    for h in s['hits']:
        if s['variant'] == 1:
            b = h['before'][0x80 - 0xE:]
            kind = 'UI copy' if 0xC2370000 <= h['addr'] < 0xC2380000 else ''
            print(f"  {h['addr']:#010x}  as result+0xE: base {h['addr'] - 0xE:#010x} [0]={b[0]} [1]={b[1]}  {kind}")
            if '--dump' in opts:
                for o in range(0, 0x80, 16): print('     -%02x' % (0x80 - o), h['before'][o:o + 16].hex(' '))
                print('     +00', h['after'][:32].hex(' '))
            continue
        cnt = struct.unpack_from('<I', h['before'], 0x80 - 0x42 + 0x34)[0]
        kind = 'UI display copy' if 0xC2370000 <= h['addr'] < 0xC2380000 else ''
        print(f"  {h['addr']:#010x}  as record+0x42: base {h['addr'] - 0x42:#010x} count(+0x34) {cnt}  {kind}")
        if '--dump' in opts:
            for o in range(0, 0x80, 16): print('     -%02x' % (0x80 - o), h['before'][o:o + 16].hex(' '))
            print('     +00', h['after'][:16].hex(' '))


if __name__ == '__main__':
    main(*sys.argv[1:])
