# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read a lens log (A:\\Z30\\LNnnnnnn.BIN from research/af/modules/lens_log).

Usage: parse_lenslog.py LNnnnnnn.BIN [--top N] [--csv OUT.csv]
Prints the lens-name hits, the watched windows, the status timeline and, per
watched word, how often it changed, its range and whether it moved with the
manual-focus phases (no half-press) or the AF phases (half-press). load()
returns everything for further analysis; --csv writes every change.
"""
import struct, sys
from collections import defaultdict


def load(data):
    d = data if isinstance(data, (bytes, bytearray)) else open(data, 'rb').read()
    assert d[:8] == b'LENSLOG1', d[:8]
    nwin, nrec, nhits, ticks, dropped, pool = struct.unpack_from('<6I', d, 8)
    hits = list(struct.unpack_from('<16I', d, 32))[:nhits]
    names = [d[96 + 32 * i:96 + 32 * i + 32].split(b'\0')[0].decode('latin1') for i in range(nhits)]
    off = 32 + 64 + 512
    wins = [struct.unpack_from('<2I', d, off + 8 * i) for i in range(nwin)]
    off += 8 * nwin
    final = {}
    for a, n in wins:
        for k in range(n // 4):
            final[a + 4 * k] = struct.unpack_from('<I', d, off + 4 * k)[0]
        off += n
    recs4 = [struct.unpack_from('<4I', d, off + 16 * i) for i in range(nrec)]
    init = dict(final)
    for ms, a, old, new in reversed(recs4):      # roll back to the values when logging started
        if a > 4: init[a] = old
    # -DDRIVE: drive commands (records 2, 3, 4 = {cmd, p0}, {p1, p2}, {p3, 0})
    drives = []
    for i, (ms, a, old, new) in enumerate(recs4):
        if a == 2 and i + 2 < len(recs4) and recs4[i + 1][1] == 3 and recs4[i + 2][1] == 4:
            drives.append(dict(ms=ms, cmd=old, p=(new, recs4[i + 1][2], recs4[i + 1][3], recs4[i + 2][2])))
    recs = [(ms, a, new) for ms, a, old, new in recs4 if a < 2 or a > 4]
    return dict(drives=drives, windows=wins, hits=list(zip(hits, names)), records=recs, init=init, final=final, ticks=ticks, dropped=dropped)


def summary(log, top=40):
    status = [(ms, v) for ms, a, v in log['records'] if a == 0]
    focal = [(ms, v) for ms, a, v in log['records'] if a == 1]
    def half_at(ms):
        h = 0
        for t, v in status:
            if t > ms: break
            h = v & 0xFF
        return h
    words = defaultdict(list)
    for ms, a, v in log['records']:
        if a > 1: words[a].append((ms, v))
    rows = []
    for a, ch in words.items():
        vals = [log['init'].get(a, 0)] + [v for _, v in ch]
        mf = sum(1 for ms, _ in ch if not half_at(ms)); af = len(ch) - mf
        rows.append((len(ch), a, min(vals), max(vals), mf, af))
    rows.sort(key=lambda r: (-r[0], r[1]))
    return status, focal, rows[:top]


def main(path, *args):
    top = int(args[args.index('--top') + 1]) if '--top' in args else 40
    log = load(path)
    print(f"{path}: {log['ticks']} ticks, {len(log['records'])} records, dropped {log['dropped']}")
    for a, n in log['hits']:
        print(f'  name at {a:#010x}: {n!r}')
    for a, n in log['windows']:
        print(f'  window {a:#010x} +{n:#x}')
    status, focal, rows = summary(log, top)
    print('status (half | mode << 8 | result << 16):', [(ms, hex(v)) for ms, v in status][:40])
    print('focal 0.1 mm:', focal[:40])
    print(' changes  address     min        max        MF   AF')
    for n, a, lo, hi, mf, af in rows:
        print(f' {n:7d}  {a:#010x}  {lo:#010x} {hi:#010x} {mf:4d} {af:4d}')
    if '--csv' in args:
        with open(args[args.index('--csv') + 1], 'w') as f:
            f.write('ms,address,value\n')
            for ms, a, v in log['records']:
                f.write(f'{ms},{a:#x},{v}\n')


if __name__ == '__main__':
    main(*sys.argv[1:])
