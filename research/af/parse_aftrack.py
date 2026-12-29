# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Summarise an AF-C background tracker log (A:\\Z30\\TKnnnnnn.BIN from research/af/modules/af_track).

Usage: parse_aftrack.py TKnnnnnn.BIN [--list]
AFTRAK1 (v41): pick records only. AFTRAK2 (v42, v43): pick records (call A in
window +0x92 or B in another window), screen records (the zone list shown on
screen, zone = row * 9 + column, whenever it changed in AF-C half-press) and,
from v43, group records (stock zone-group centre and the centre used).
Reports how often the stock pick, the returned point and the track jumped by
more than one cell between A picks, and how often the on-screen group centre
jumped by more than one zone between screen samples (what the user sees).
"""
import struct, sys

EVENTS = {1: 'start', 2: 'kept stock', 3: 'moved', 4: 'coast', 5: 'restart', 6: 'unmapped', 7: 'B call'}
PRESETS = {0: 'shadow (stock)', 1: 'track radius 2', 2: 'track radius 3'}


def load(data):
    d = data if isinstance(data, (bytes, bytearray)) else open(data, 'rb').read()
    assert d[:8] in (b'AFTRAK1\0', b'AFTRAK2\0'), d[:8]
    v2 = d[:8] == b'AFTRAK2\0'
    count, preset, rb, picks, changed, unmapped = struct.unpack_from('<6I', d, 8)
    assert rb == 24, rb
    recs = []
    for i in range(count):
        o = 32 + 24 * i
        if not v2:
            keys = ('ms', 'n', 'picked', 'result', 'event', 'preset', 'sx', 'sy', 'rx', 'ry', 'tx', 'ty')
            e = dict(zip(keys, struct.unpack_from('<I3H2B6h', d, o))); e.update(kind=1, call=0)
        elif d[o + 4] == 3:
            ms, kind, steer, zx, zy, ox, oy, fx, fy = struct.unpack_from('<IBB4b2h', d, o)
            e = dict(ms=ms, kind=3, steer=steer, zx=zx, zy=zy, ox=ox, oy=oy, fx=fx, fy=fy)
        elif d[o + 4] == 2:
            ms, kind, cnt, main = struct.unpack_from('<IBBH', d, o)
            zones = [z for z in struct.unpack_from('<8H', d, o + 8) if z != 0xFFFF]
            e = dict(ms=ms, kind=2, count=cnt, main=main, zones=zones)
        else:
            keys = ('ms', 'kind', 'event', 'n', 'picked', 'result', 'sx', 'sy', 'rx', 'ry', 'tx', 'ty', 'call', 'preset')
            e = dict(zip(keys, struct.unpack_from('<IBB3H4b2h2B', d, o)))
        recs.append(e)
    return dict(version=2 if v2 else 1, preset=preset, picks=picks, changed=changed, unmapped=unmapped, records=recs)


def jumps(cells):
    pairs = [(a, b) for a, b in zip(cells, cells[1:]) if a[0] >= 0 and b[0] >= 0]
    big = sum(1 for a, b in pairs if max(abs(a[0] - b[0]), abs(a[1] - b[1])) > 1)
    return big, len(pairs)


def centre(zones):
    if not zones:
        return (-1, -1)
    return (sum(z % 9 for z in zones) / len(zones), sum(z // 9 for z in zones) / len(zones))


def main(path, *opts):
    s = load(path)
    r = s['records']
    picks = [e for e in r if e['kind'] == 1]
    a = [e for e in picks if e['call'] == 0]
    scr = [e for e in r if e['kind'] == 2]
    print(f"{path}: v{s['version']} preset {s['preset']} ({PRESETS.get(s['preset'], '?')}), {s['picks']} AF-C picks "
          f"({len(a)} A, {len(picks) - len(a)} B), {s['changed']} changed, {s['unmapped']} unmapped; {len(scr)} screen samples")
    ev = {}
    for e in picks:
        ev[e['event']] = ev.get(e['event'], 0) + 1
    print('  events: ' + ', '.join(f'{EVENTS.get(k, k)} {v}' for k, v in sorted(ev.items())))
    sb, sn = jumps([(e['sx'], e['sy']) for e in a])
    rb, rn = jumps([(e['rx'], e['ry']) for e in a])
    tb, tn = jumps([((e['tx'] + 8) >> 4, (e['ty'] + 8) >> 4) for e in a])
    print(f'  A picks, jumps > 1 cell: stock {sb}/{sn}, returned {rb}/{rn}, track {tb}/{tn}')
    if scr:
        cs = [centre(e['zones']) for e in scr if e['zones']]
        big = sum(1 for p, q in zip(cs, cs[1:]) if max(abs(p[0] - q[0]), abs(p[1] - q[1])) > 1)
        sizes = {}
        for e in scr:
            sizes[e['count']] = sizes.get(e['count'], 0) + 1
        print(f'  screen: group centre jumps > 1 zone {big}/{max(len(cs) - 1, 0)}; zones shown {sorted(sizes.items())}')
    grp = [e for e in r if e['kind'] == 3]
    if grp:
        sm = sum(1 for p_, q in zip(grp, grp[1:]) if (p_['zx'], p_['zy']) != (q['zx'], q['zy']))
        sb = sum(1 for p_, q in zip(grp, grp[1:]) if max(abs(p_['zx'] - q['zx']), abs(p_['zy'] - q['zy'])) > 1)
        om = sum(1 for p_, q in zip(grp, grp[1:]) if (p_['ox'], p_['oy']) != (q['ox'], q['oy']))
        ob = sum(1 for p_, q in zip(grp, grp[1:]) if max(abs(p_['ox'] - q['ox']), abs(p_['oy'] - q['oy'])) > 1)
        print(f'  group centre ({len(grp)} builds): stock moved {sm} (> 1 zone {sb}), shown moved {om} (> 1 zone {ob})')
    if '--list' in opts:
        for e in r:
            if e['kind'] == 3:
                print(f"  {e['ms']:7d} group stock ({e['zx']},{e['zy']}) shown ({e['ox']},{e['oy']}) filter ({e['fx'] / 16:4.2f},{e['fy'] / 16:4.2f})")
            elif e['kind'] == 2:
                print(f"  {e['ms']:7d} screen {e['count']} zones {e['zones']} main {e['main']}")
            else:
                print(f"  {e['ms']:7d} {'AB'[e['call']]} n {e['n']:3d} stock {e['picked']:5d} ({e['sx']:3d},{e['sy']:3d}) -> "
                      f"{e['result']:5d} ({e['rx']:3d},{e['ry']:3d}) track ({e['tx'] / 16:5.2f},{e['ty'] / 16:5.2f}) "
                      f"{EVENTS.get(e['event'], e['event'])}")


if __name__ == '__main__':
    main(*sys.argv[1:])
