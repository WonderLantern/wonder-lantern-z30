# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Summarise an AF-C anchor log (A:\\Z30\\ANnnnnnn.BIN from research/af/modules/af_anchor).

Usage: parse_afanchor.py ANnnnnnn.BIN [--list]
AFANCH2 files (af_anchor -DDIAG, v39) hold raw hook calls and per-tick samples of
the selection block instead; they are summarised by diag().
Per AF cycle: the centre the stock code would use (last main cell, 25 x 11
grid), the anchor (cells) and the event. Reports how often the stock centre
moved versus the anchored one, and how often the region was lost.
"""
import struct, sys

EVENTS = {0: 'invalid', 1: 'anchored', 2: 'followed', 3: 'jump ignored', 4: 'lost, re-anchored'}


DIAG_FIELDS = ('ms', 'kind', 'half', 'afmode', 'area', 'x', 'y', 'px', 'py', 'w0', 'w1', 'w2', 'w3')


def load_diag(d):
    count, preset, rb, calls, gated, ticks = struct.unpack_from('<6I', d, 8)
    assert rb == 24, rb
    recs = [dict(zip(DIAG_FIELDS, struct.unpack_from('<I4B8h', d, 32 + i * rb))) for i in range(count)]
    return dict(preset=preset, calls=calls, gated=gated, ticks=ticks, records=recs)


def diag(path, d, opts):
    s = load_diag(d)
    r = s['records']
    cb = [e for e in r if e['kind'] == 1]
    tk = [e for e in r if e['kind'] == 2]
    print(f"{path}: preset {s['preset']} (diag): hook calls {s['calls']}, passed the AF-C gate {s['gated']}, "
          f"IMU ticks {s['ticks']}; records {len(cb)} calls + {len(tk)} block samples")
    afc = lambda e: e['afmode'] == 2 and e['area'] == 6
    for name, rows in (('hook calls', cb), ('block samples', tk)):
        if not rows:
            print(f'  {name}: none')
            continue
        modes = {}
        for e in rows:
            k = (e['half'], e['afmode'], e['area'])
            modes[k] = modes.get(k, 0) + 1
        print(f'  {name} by (half, AF mode, area): ' + ', '.join(f'{k}: {v}' for k, v in sorted(modes.items())))
        sub = [e for e in rows if afc(e) and e['half']]
        if sub:
            xs = sorted({(e['x'], e['y']) for e in sub})
            ps = sorted({(e['px'], e['py']) for e in sub})
            print(f'    AF-C auto half-pressed: {len(sub)}; centres +0x7E {xs[:12]}{" ..." if len(xs) > 12 else ""}')
            print(f'    previous +0x74 {ps[:12]}{" ..." if len(ps) > 12 else ""}')
            ws = sorted({(e['w0'], e['w1'], e['w2'], e['w3']) for e in sub})
            print(f'    windows +0x92 {ws[:8]}{" ..." if len(ws) > 8 else ""}')
    if '--list' in opts:
        for e in r:
            print(f"  {e['ms']:7d} {'cb ' if e['kind'] == 1 else 'blk'} half {e['half']} mode {e['afmode']} area {e['area']} "
                  f"c ({e['x']},{e['y']}) p ({e['px']},{e['py']}) win ({e['w0']},{e['w1']},{e['w2']},{e['w3']})")


def load(path):
    d = open(path, 'rb').read()
    assert d[:8] == b'AFANCH1\0', d[:8]
    count, preset, rb = struct.unpack_from('<3I', d, 8)
    recs = [dict(zip(('ms', 'x', 'y', 'ax', 'ay', 'miss', 'event'), struct.unpack_from('<IhhhhBB', d, 32 + i * rb)))
            for i in range(count)]
    return dict(preset=preset, records=recs)


def main(path, *opts):
    d = open(path, 'rb').read()
    if d[:8] == b'AFANCH2\0':
        return diag(path, d, opts)
    s = load(path)
    r = s['records']
    print(f"{path}: preset {s['preset']}, {len(r)} AF-C cycles")
    counts = {k: sum(1 for e in r if e['event'] == k) for k in EVENTS}
    print('  ' + ', '.join(f'{EVENTS[k]} {v}' for k, v in counts.items()))
    raw = sum(1 for a, b in zip(r, r[1:]) if (a['x'], a['y']) != (b['x'], b['y']))
    anc = sum(1 for a, b in zip(r, r[1:]) if ((a['ax'] + 8) >> 4, (a['ay'] + 8) >> 4) != ((b['ax'] + 8) >> 4, (b['ay'] + 8) >> 4))
    print(f'  centre changed between cycles: stock {raw}, anchored {anc}')
    if '--list' in opts:
        for e in r:
            print(f"  {e['ms']:7d} main ({e['x']:3d},{e['y']:3d}) anchor ({e['ax'] / 16:5.2f},{e['ay'] / 16:5.2f}) miss {e['miss']} {EVENTS.get(e['event'])}")


if __name__ == '__main__':
    main(*sys.argv[1:])
