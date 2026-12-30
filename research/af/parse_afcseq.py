# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Line up the AF-C zone group with the AF state (A:\\Z30\\CQnnnnnn.BIN, research/af/modules/af_cseq).

Usage: parse_afcseq.py CQnnnnnn.BIN [--show N]
For every record with displayed frames the group centre (mean of the frame
centres, tracking units 5568 x 3712) is computed. Every int16 of the copied AF
state is then compared with the centre X and Y (Pearson correlation over the
records); the best-correlated offsets are listed with their value ranges. A
group-selection word moves with the group: |r| close to 1 and several values.
Also prints how far the group jumps between consecutive ticks.
"""
import struct, sys

REC = 128


def load(path):
    d = open(path, 'rb').read()
    assert d[:8] in (b'AFCSEQ1\0', b'AFCSEQ2\0'), d[:8]
    count, ticks, rec, off, nbytes = struct.unpack_from('<5I', d, 8)
    assert rec == REC
    out = []
    for i in range(count):
        base = 32 + i * (REC + nbytes)
        t, res, mode, area, nfr, obj, state, valid = struct.unpack_from('<I4B3I', d, base)
        frames = [struct.unpack_from('<4h', d, base + 24 + 8 * j) for j in range(min(nfr, 12))]
        out.append(dict(t=t, result=res, nframes=nfr, object=obj, state=state, valid=valid, frames=frames,
                        raw=d[base + REC: base + REC + nbytes]))
    return dict(count=count, ticks=ticks, off=off, nbytes=nbytes, recs=out)


def rects(r):
    """The displayed list can be read shifted (camera CQ000053: 4 bytes): realign on
    zone-sized rectangles (484 x 314 tracking units)."""
    flat = [v for f in r['frames'] for v in f]
    best = []
    for k in range(4):
        rs = [tuple(flat[i:i + 4]) for i in range(k, len(flat) - 3, 4)]
        ok = [q for q in rs if 400 <= q[2] - q[0] <= 600 and 250 <= q[3] - q[1] <= 400]
        if len(ok) > len(best): best = ok
    return best


def centre(r):
    f = rects(r)
    if not f: return None
    return (sum(a + c for a, b, c, e in f) / (2 * len(f)), sum(b + e for a, b, c, e in f) / (2 * len(f)))


def corr(xs, ys):
    n = len(xs); mx, my = sum(xs) / n, sum(ys) / n
    sx = sum((x - mx) ** 2 for x in xs); sy = sum((y - my) ** 2 for y in ys)
    if sx == 0 or sy == 0: return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy) ** .5


def candidates(s, min_r=0.9, lag=0):
    """lag: compare the state of record i with the group shown at record i + lag."""
    recs = s['recs']
    pairs = [(recs[i], recs[i + lag]) for i in range(max(0, -lag), len(recs) - max(0, lag))]
    pairs = [(a, b) for a, b in pairs if a['valid'] and centre(b) and 1 <= b['nframes'] <= 12]
    if len(pairs) < 3: return []
    cx = [centre(b)[0] for a, b in pairs]; cy = [centre(b)[1] for a, b in pairs]
    out = []
    for o in range(0, s['nbytes'] - 1, 2):
        vals = [struct.unpack_from('<h', a['raw'], o)[0] for a, b in pairs]
        if len(set(vals)) < 3: continue
        for axis, c in (('X', cx), ('Y', cy)):
            k = corr(vals, c)
            if abs(k) >= min_r: out.append((abs(k), s['off'] + o, axis, k, min(vals), max(vals), len(set(vals))))
    return sorted(out, reverse=True)


def main(path, *opts):
    s = load(path)
    rs = s['recs']
    print(f"{path}: {s['count']} AF-C ticks of {s['ticks']}, state +{s['off']:#x} {s['nbytes']:#x} bytes, "
          f"objects {sorted({hex(r['object']) for r in rs})}, states {sorted({hex(r['state']) for r in rs})}")
    cs = [centre(r) for r in rs]
    jumps = [((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** .5 for a, b in zip(cs, cs[1:]) if a and b]
    if jumps:
        big = sum(1 for j in jumps if j > 600)
        print(f"group moves per tick: median {sorted(jumps)[len(jumps) // 2]:.0f}, max {max(jumps):.0f}, jumps > 600 units: {big} of {len(jumps)}")
    show = int(opts[opts.index('--show') + 1]) if '--show' in opts else 30
    min_r = float(opts[opts.index('--min-r') + 1]) if '--min-r' in opts else 0.9
    for lag in (0, 1, -1):
        cand = candidates(s, min_r, lag)
        print(f"lag {lag:+d}: {len(cand)} candidates")
        for k, o, axis, r, lo, hi, n in cand[:show]:
            print(f"  state+{o:#06x}  {axis}  r={r:+.3f}  range {lo}..{hi}  ({n} values)")


if __name__ == '__main__':
    main(*sys.argv[1:])
