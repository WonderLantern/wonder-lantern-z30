# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read a level log (A:\\Z30\\LVnnnnnn.BIN from research/level/modules/level_log).

Usage: parse_levellog.py LVnnnnnn.BIN [--top N] [--csv OUT.csv]
Prints the scan summary, the accelerometer timeline (raw ICM-42605, little-endian as stored,
int16 x / y / z; at rest gravity is on X) and, for every watched word, how well
its value follows the accelerometer roll atan2(y, x) and pitch
atan2(z, sqrt(x^2 + y^2)) (|Pearson r|, as int32, int16 low / high and float).
The stock level's angle should be at the top. load() returns everything.
"""
import math, struct, sys
from collections import defaultdict


def load(data):
    d = data if isinstance(data, (bytes, bytearray)) else open(data, 'rb').read()
    assert d[:8] == b'LEVELOG1', d[:8]
    (nwin, nrec, ticks, dropped, cand, b_still, b_tilt, sw_still, sw_tilt, ms0, acc, pool) = struct.unpack_from('<12I', d, 8)
    wins = [struct.unpack_from('<2I', d, 64 + 8 * i) for i in range(nwin)]
    off = (64 + 8 * nwin + 15) & ~15
    init = {}
    for a, n in wins:
        for k in range(n // 4):
            init[a + 4 * k] = struct.unpack_from('<I', d, off + 4 * k)[0]
        off += n
    recs = [struct.unpack_from('<3I', d, off + 12 * i) for i in range(nrec)]
    accel, changes = [], []
    pend = {}
    for ms, a, v in recs:
        if a == 0: pend = dict(ms=ms, b=struct.pack('<I', v))
        elif a == 1 and pend.get('ms') == ms:
            x, y, z = struct.unpack('<3h', pend['b'] + struct.pack('<H', v & 0xFFFF))
            accel.append((ms, x, y, z))
        else: changes.append((ms, a, v))
    return dict(windows=wins, init=init, accel=accel, changes=changes, ticks=ticks, dropped=dropped,
                candidates=cand, blocks_still=b_still, blocks_tilt=b_tilt, sweeps_still=sw_still,
                sweeps_tilt=sw_tilt, watch_ms0=ms0, accel_ptr=acc)


def angles(x, y, z):
    return math.degrees(math.atan2(y, x)), math.degrees(math.atan2(z, math.hypot(x, y)))


def _r(a, b):
    n = len(a)
    if n < 3: return 0.0
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((p - ma) ** 2 for p in a); vb = sum((q - mb) ** 2 for q in b)
    if va == 0 or vb == 0: return 0.0
    return sum((p - ma) * (q - mb) for p, q in zip(a, b)) / math.sqrt(va * vb)


def views(v):
    s = v - (1 << 32) if v & 0x80000000 else v
    lo = v & 0xFFFF; lo = lo - 65536 if lo & 0x8000 else lo
    hi = v >> 16; hi = hi - 65536 if hi & 0x8000 else hi
    f = struct.unpack('<f', struct.pack('<I', v))[0]
    if not math.isfinite(f) or abs(f) > 1e6: f = 0.0
    return dict(i32=s, lo16=lo, hi16=hi, f32=f)


def rank(log):
    acc = log['accel']
    if not acc: return []
    cur = dict(log['init'])
    by_ms = defaultdict(list)
    for ms, a, v in log['changes']: by_ms[ms].append((a, v))
    roll, pitch, values = [], [], defaultdict(list)
    changed = {a for _, a, _ in log['changes'] if a in cur}
    for ms, x, y, z in acc:
        for a, v in by_ms.get(ms, ()): cur[a] = v
        r_, p_ = angles(x, y, z); roll.append(r_); pitch.append(p_)
        for a in changed:
            values[a].append(cur[a])
    out = []
    for a, vals in values.items():
        if len(set(vals)) < 3: continue
        best = None
        for kind in ('i32', 'lo16', 'hi16', 'f32'):
            s = [views(v)[kind] for v in vals]
            for name, ref in (('roll', roll), ('pitch', pitch)):
                c = abs(_r(s, ref))
                if best is None or c > best[0]: best = (c, kind, name, min(s), max(s))
        out.append((best[0], a, best[1], best[2], best[3], best[4], len(set(vals))))
    out.sort(reverse=True)
    return out


def main(argv):
    top, csv = 40, None
    args = list(argv)
    if '--top' in args: i = args.index('--top'); top = int(args[i + 1]); del args[i:i + 2]
    if '--csv' in args: i = args.index('--csv'); csv = args[i + 1]; del args[i:i + 2]
    log = load(args[0])
    print(f"ticks {log['ticks']} dropped {log['dropped']} sweeps still {log['sweeps_still']} tilt {log['sweeps_tilt']}")
    print(f"blocks changed: still {log['blocks_still']} tilt {log['blocks_tilt']} candidates {log['candidates']} "
          f"windows {len(log['windows'])}, WATCH from {log['watch_ms0']} ms, accel at 0x{log['accel_ptr']:08X}")
    acc = log['accel']
    if acc:
        rs = [angles(x, y, z) for _, x, y, z in acc]
        print(f"accel samples {len(acc)}: roll {min(r for r, _ in rs):.1f}..{max(r for r, _ in rs):.1f} deg, "
              f"pitch {min(p for _, p in rs):.1f}..{max(p for _, p in rs):.1f} deg")
    print(' |r|   address     view  vs     min .. max   distinct')
    for c, a, kind, name, lo, hi, n in rank(log)[:top]:
        print(f"{c:5.3f}  0x{a:08X}  {kind:4s}  {name:5s} {lo:>10.4g} .. {hi:<10.4g} {n}")
    if csv:
        with open(csv, 'w') as f:
            f.write('ms,addr,value\n')
            for ms, x, y, z in acc: f.write(f'{ms},accel,{x} {y} {z}\n')
            for ms, a, v in log['changes']: f.write(f'{ms},0x{a:08X},0x{v:08X}\n')


if __name__ == '__main__':
    main(sys.argv[1:])
