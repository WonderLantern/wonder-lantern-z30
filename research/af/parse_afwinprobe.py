# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Summarise an AF window builder probe (A:\\Z30\\WPnnnnnn.BIN from research/af/modules/af_winprobe, v40).

Usage: parse_afwinprobe.py WPnnnnnn.BIN [--list]
Lists every caller of 0x101D8F54 (return address; the bl is 4 bytes before it)
with its call count in all modes and during auto-area AF-C half-press, then,
per AF-C caller, the centres / sizes / output buffers it used, and checks which
caller's output matches the selection block window +0x92 sampled per tick.
"""
import struct, sys

BLOCK = 0xC21A23C0
NCALLER = 48


def load(data):
    d = data if isinstance(data, (bytes, bytearray)) else open(data, 'rb').read()
    assert d[:8] == b'AFWINP1\0', d[:8]
    count, rb, nc, ticks, calls, afc = struct.unpack_from('<6I', d, 8)
    assert rb == 24, rb
    callers = {}
    for i in range(NCALLER):
        lr, a, f = struct.unpack_from('<3I', d, 32 + 12 * i)
        if lr:
            c = callers.setdefault(lr, [0, 0]); c[0] += a; c[1] += f
    base = 32 + 12 * NCALLER
    recs = []
    for i in range(count):
        ms, a, b, v0, v1, v2, v3, kind, half, mode, area = struct.unpack_from('<3I4h4B', d, base + 24 * i)
        recs.append(dict(ms=ms, a=a, b=b, v=(v0, v1, v2, v3), kind=kind, half=half, afmode=mode, area=area))
    return dict(ticks=ticks, calls=calls, afc=afc, callers=callers, records=recs, ncaller=nc)


def window(c):
    cx, cy, w, h = c['v']
    hw, hh = int(w / 2), int(h / 2)    # the builder rounds w/2, h/2 towards zero
    return (cx - hw, cy - hh, cx + hw, cy + hh)


def main(path, *opts):
    s = load(path)
    print(f"{path}: {s['calls']} builder calls ({s['afc']} in auto-area AF-C half-press), {s['ticks']} IMU ticks, "
          f"{len(s['callers'])} callers")
    for lr, (a, f) in sorted(s['callers'].items(), key=lambda kv: -kv[1][1]):
        print(f'  bl at {lr - 4:#010x} (return {lr:#010x}): all {a}, AF-C {f}')
    calls = [e for e in s['records'] if e['kind'] == 1]
    blk = [e for e in s['records'] if e['kind'] == 2 and e['half'] and e['afmode'] == 2 and e['area'] == 6]
    by = {}
    for e in calls:
        by.setdefault(e['a'], []).append(e)
    wins = {e['v'] for e in blk}
    for lr, rows in sorted(by.items(), key=lambda kv: -len(kv[1])):
        outs = sorted({e['b'] for e in rows})
        sizes = sorted({e['v'][2:] for e in rows})
        cs = sorted({e['v'][:2] for e in rows})
        hit = sum(1 for e in rows if window(e) in wins)
        tag = ' (block +0x92)' if BLOCK + 0x92 in outs else ''
        print(f'  AF-C {lr - 4:#010x}: {len(rows)} calls, out {[hex(o) for o in outs[:6]]}{tag}, sizes {sizes[:6]}, '
              f'{len(cs)} centres e.g. {cs[:6]}; window seen in block {hit}/{len(rows)}')
    print(f'  block samples in AF-C half-press: {len(blk)}, distinct windows {len(wins)}')
    if '--list' in opts:
        for e in s['records']:
            if e['kind'] == 1:
                print(f"  {e['ms']:7d} call {e['a'] - 4:#010x} out {e['b']:#010x} centre {e['v'][:2]} size {e['v'][2:]}")
            else:
                print(f"  {e['ms']:7d} blk  main {e['a'] & 0xFFFF} class {e['a'] >> 16} centre ({e['b'] & 0xFFFF},{e['b'] >> 16}) "
                      f"win {e['v']} half {e['half']} mode {e['afmode']} area {e['area']}")


if __name__ == '__main__':
    main(*sys.argv[1:])
