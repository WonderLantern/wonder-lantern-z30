# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Print the AF point selection block per tick (A:\\Z30\\CQnnnnnn.BIN from af_cseq -DSEL).

Usage: parse_afsel.py CQnnnnnn.BIN [--raw]
Block 0xC21A23C0 (AF engine context 0xC2192380 + 0x10040): +0x60 main point,
+0x7C kind, +0x92 / +0x9A search windows (4 x s16 each), +0xBC point list
(u16 count, u16 zone indices), +0x160..+0x165 (u16 x3). Main-point jumps between
consecutive AF-C ticks are counted at the end. Also reads af_tune -DLOG files
(header word 7 = preset index). --raw also prints the changed
words of the block between ticks.
"""
import struct, sys

REC = 128
FIELDS = (('main', 0x60, '<H'), ('kind', 0x7C, '<H'), ('win92', 0x92, '<4h'), ('win9a', 0x9A, '<4h'),
          ('p160', 0x160, '<3H'))


def load(path):
    d = open(path, 'rb').read()
    assert d[:8] == b'AFCSEQ3\0', d[:8]
    count, ticks, rec, off, nbytes, preset = struct.unpack_from('<6I', d, 8)
    out = []
    for i in range(count):
        b = 32 + i * (rec + nbytes)
        t, res, afmode, area, nfr = struct.unpack_from('<I4B', d, b)
        blk = d[b + rec: b + rec + nbytes]
        e = dict(t=t, result=res, afmode=afmode, nframes=nfr, block=blk)
        for name, o, f in FIELDS:
            v = struct.unpack_from(f, blk, o)
            e[name] = v[0] if len(v) == 1 else v
        n = struct.unpack_from('<H', blk, 0xBC)[0]
        e['points'] = list(struct.unpack_from('<%dH' % min(n, 81), blk, 0xBE)) if n <= 81 else None
        e['npoints'] = n
        out.append(e)
    return dict(ticks=ticks, preset=preset, records=out)


def main(path, *opts):
    s = load(path)
    recs = s['records']
    print(f"{path}: {len(recs)} half-press ticks of {s['ticks']}, af_tune preset {s['preset']} (af_cseq: 0)")
    prev = None
    jumps = steps = 0
    for e in recs:
        mode = {1: 'AF-S', 2: 'AF-C'}.get(e['afmode'], str(e['afmode']))
        rc = lambda z: f"{z // 9},{z % 9}" if z < 81 else str(z)
        pts = ' '.join(rc(z) for z in (e['points'] or [])[:12])
        print(f"{e['t']:7d} {mode} res {e['result']} main {e['main']:5d} kind {e['kind']:5d} "
              f"w92 {e['win92']} w9a {e['win9a']} p160 {e['p160']} n {e['npoints']} [{pts}]")
        if '--raw' in opts and prev is not None:
            a, b = prev['block'], e['block']
            ch = [o for o in range(0, len(b), 4) if a[o:o + 4] != b[o:o + 4]]
            print('        changed:', ' '.join(f"+{o:03x}={b[o:o + 4].hex()}" for o in ch[:24]))
        if prev is not None and prev['afmode'] == e['afmode'] == 2 and e['main'] < 0xFFFF and prev['main'] < 0xFFFF:
            steps += 1
            if e['main'] != prev['main']: jumps += 1
        prev = e
    if steps: print(f"AF-C main point changed in {jumps} of {steps} consecutive ticks")


if __name__ == '__main__':
    main(*sys.argv[1:])
