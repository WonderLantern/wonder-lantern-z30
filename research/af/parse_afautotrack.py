# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read an AF auto-tracking log (A:\\Z30\\ATnnnnnn.BIN from research/af/modules/af_autotrack).

Usage: parse_afautotrack.py ATnnnnnn.BIN [--all | --trk | --scan | --snap]
Prints one summary per half-press: when it came into focus, whether a touch
request was sent (point in screen pixels), how long until the stock tracking
started (0xC237F688), how far the tracking box moved, and how the press ended.
--all prints every record.
"""
import struct, sys

FIELDS = ('t', 'half', 'tracking', 'shown', 'result', 'afmode', 'area', 'subjects', 'nframes',
          'state', 'action', 'mailbox', 'px', 'py', 'box0', 'box1', 'ret')


def load(path):
    d = open(path, 'rb').read()
    assert d[:8] in (b'AFAUTO1\0', b'AFAUTO2\0', b'AFAUTO3\0'), d[:8]
    count, requests, exits, ticks, size = struct.unpack_from('<5I', d, 8)
    recs = []
    for i in range(count):
        o = 32 + i * size
        v = struct.unpack_from('<I12B2h3I', d, o)
        r = dict(zip(FIELDS, v[:12] + v[13:])); r['pad'] = v[12]
        if size >= 64:                                   # v2: the AF's choices while the stock tracker runs
            am, tm, tx, ty, n = struct.unpack_from('<2H2IB', d, o + 32)
            zs = [z for z in d[o + 45:o + 52] if z != 0xFF][:n]
            mp, wcx, wcy, wx0, wy0 = struct.unpack_from('<I4h', d, o + 52)
            r.update(af_mode=am, trk_mode=tm, trk_x=tx, trk_y=ty, ui_n=n, zones=zs, main_pt=mp, wc=(wcx, wcy), win=(wx0, wy0))
        if size >= 128:                                  # v3 (v84 autotrack-ui): the AF's focus flag grids, frames drawn
            grids = []
            for g in range(4):
                m = int.from_bytes(d[o + 64 + 11 * g:o + 75 + 11 * g], 'little')
                grids.append([b for b in range(81) if m >> b & 1])   # zone = row * 9 + column
            r.update(flags=grids, drawn=d[o + 108], filter=d[o + 109], dbg=struct.unpack_from('<iiII', d, o + 112))
        recs.append(r)
    out = dict(count=count, requests=requests, exits=exits, ticks=ticks, recs=recs)
    scan = struct.unpack_from('<I', d, 28)[0]
    if scan and d[scan:scan + 4] == b'SCAN':                 # v85: change counts of the AF state per word
        base, words, t = struct.unpack_from('<3I', d, scan + 4)
        chg = struct.unpack_from(f'<{2 * words}H', d, scan + 16)
        out['scan'] = dict(base=base, words=words, ticks=(t & 0xFFFF, t >> 16), trk=chg[:words], half=chg[words:])
    if scan and d[scan:scan + 4] == b'SNAP':                 # v86: selection block + point table snapshots while tracking
        base, nbytes, n = struct.unpack_from('<3I', d, scan + 4)
        snaps, o = [], scan + 16
        for _ in range(n):
            t, res, b0, b1 = struct.unpack_from('<4I', d, o)
            snaps.append(dict(t=t, result=res, box0=b0, box1=b1, block=d[o + 16:o + 16 + nbytes])); o += 16 + nbytes
        out['snap'] = dict(base=base, snaps=snaps)
    return out


def box_centre(b0, b1):
    return ((b0 >> 16) + (b0 & 0xFFFF)) // 2, ((b1 >> 16) + (b1 & 0xFFFF)) // 2


def presses(s):
    out, cur = [], None
    for r in s['recs']:
        if r['half'] and cur is None: cur = dict(start=r['t'], recs=[])
        if cur is not None: cur['recs'].append(r)
        if cur is not None and not r['half']:
            out.append(cur); cur = None
    if cur: out.append(cur)
    return out


def main(path, *opts):
    s = load(path)
    print(f"{path}: {s['count']} records, {s['ticks']} ticks, {s['requests']} requests, {s['exits']} exits")
    if '--all' in opts:
        for r in s['recs']: print(r)
        return
    if '--snap' in opts:                                 # v87: selection block head + candidate tables A / B
        for sn in s['snap']['snaps']:
            blk = sn['block']
            if len(blk) == 0x740:
                mx, my, md = struct.unpack_from('<2hi', blk, 0x50); mp, sel = struct.unpack_from('<2H', blk, 0x60)
                wc = struct.unpack_from('<2h', blk, 0x7E)
                print(f"{sn['t']:7d} ms result {sn['result']} main {mp} of {'A' if sel else 'B'} cell ({mx},{my}) defocus {md} wc {wc} [C1885218] {sn['box0']:#x} [C188522C] {sn['box1']:#x}")
                for t, off in (('A', 0x100), ('B', 0x420)):
                    ents = [struct.unpack_from('<HHiII', blk, off + 16 * i) for i in range(50)]
                    print(f"   {t}: " + ' '.join(f"({x},{y}){d}{'x' if ty == 3 else ''}" for x, y, d, ty, _ in ents if x or y or d))
                continue
            off = 0xC21A25CC - s['snap']['base']
            mp, = struct.unpack_from('<I', blk, 0x60); wc = struct.unpack_from('<2h', blk, 0x7E); wn = struct.unpack_from('<4h', blk, 0x92)
            print(f"{sn['t']:7d} ms result {sn['result']} box {box_centre(sn['box0'], sn['box1'])} main {mp:#x} wc {wc} win {wn}")
            for e in range(25):
                w = struct.unpack_from('<8i', blk, off + 0x74 * e)
                print(f"   {e:2d} " + ' '.join(f'{v:11d}' for v in w))
        return
    if '--scan' in opts:                                 # v85: words that change while the stock tracker runs
        sc = s['scan']; tt, th = sc['ticks']
        print(f"scan {sc['base']:#x} {sc['words']} words; tracking ticks {tt}, half-press ticks {th}")
        rows = [(sc['trk'][i] / max(tt, 1), sc['half'][i] / max(th, 1), sc['base'] + 4 * i) for i in range(sc['words']) if sc['trk'][i]]
        rows.sort(key=lambda r: -r[0])
        for ft, fh, a in rows[:200]:
            print(f"  {a:#x} tracking {ft:5.2f}  half-press {fh:5.2f}")
        return
    if '--trk' in opts:                                  # v2: one line a tick while the stock tracker runs
        for r in s['recs']:
            if r.get('af_mode') is None or not (r['tracking'] or r['action']): continue
            print(f"{r['t']:7d} ms mode {r['af_mode']:#x} trk {r['trk_mode']:#x} pos ({r['trk_x']},{r['trk_y']}) "
                  f"box {box_centre(r['box0'], r['box1'])} result {r['result']} zones {r['ui_n']} {r['zones']} "
                  f"main {r['main_pt']:#x} wc {r['wc']} win {r['win']}"
                  + (f" | ui kind {r['ret'] & 0xFF} msg61/62 {r['ret'] >> 12 & 15}/{r['ret'] >> 8 & 15} "
                     f"builds {r['ret'] >> 16 & 255} box moves {r['ret'] >> 24}"
                     if r['pad'] in (3, 4) and not r['action'] else '')
                  + (f" | drawn {r['drawn']} main defocus {r['dbg'][0]} thr {r['dbg'][1]} points {r['dbg'][2] & 0xFFFF}{' THR-FALLBACK' if r['dbg'][2] >> 17 & 1 else ''}{' CNT-FALLBACK' if r['dbg'][2] >> 18 & 1 else ''}{' table centre (%d,%d)' % (r['dbg'][2] >> 20 & 15, r['dbg'][2] >> 24 & 15) if r['dbg'][2] >> 19 & 1 else ''} 3x3 {r['dbg'][3]:09b}"
                     if 'dbg' in r and r['dbg'][1] else '')
                  + (f" | drawn {r['drawn']}{' (flags)' if r['filter'] else ''} flags C {r['flags'][0]} 6DA8 {len(r['flags'][1])} 6F8C {len(r['flags'][2])} S {len(r['flags'][3])}"
                     if 'flags' in r else '') + (' released' if r['pad'] == 4 else ''))   # v79..v81 autotrack-ui (v81+: zones = the AF's in-focus list +0xBC; v82: ret = frame list builds / box moves per tick)
        return
    for k, p in enumerate(presses(s)):
        rs = p['recs']
        mode = {1: 'AF-S', 2: 'AF-C'}.get(rs[0]['afmode'], rs[0]['afmode'])
        focus = next((r['t'] for r in rs if r['result'] == 2), None)
        req = next((r for r in rs if r['action'] == 1), None)
        trk = next((r['t'] for r in rs if r['tracking']), None)
        line = f"press {k}: {(rs[0]['t']) / 1000:.2f}-{rs[-1]['t'] / 1000:.2f} s {mode} area {rs[0]['area']}"
        line += f", focus {'+%d ms' % (focus - p['start']) if focus is not None else 'never'}"
        if req:
            line += f", request ({req['px']},{req['py']}) at +{req['t'] - p['start']} ms ret {req['ret']}"
            line += f", tracking {'+%d ms' % (trk - req['t']) if trk is not None else 'never'}"
            boxes = [box_centre(r['box0'], r['box1']) for r in rs if r['tracking']]
            if boxes:
                xs, ys = [b[0] for b in boxes], [b[1] for b in boxes]
                line += f", box moved x {min(xs)}..{max(xs)} y {min(ys)}..{max(ys)}"
        else:
            why = 'subject' if any(r['subjects'] for r in rs) else 'not AF-C auto' if rs[0]['afmode'] != 2 or rs[0]['area'] != 6 else 'no focus' if focus is None else 'screen 1' if any(r['shown'] for r in rs) else '?'
            line += f", no request ({why})"
        end = rs[-1]
        line += f"; end: exit {'yes' if end['action'] == 2 else 'no'}"
        # records after the release are kept only while tracking: the last one bounds the end
        after = [r for r in s['recs'] if r['t'] >= end['t'] and r['tracking']]
        nxt = [r for r in s['recs'] if r['t'] > end['t'] and r['half']]
        after = [r for r in after if not nxt or r['t'] < nxt[0]['t']]
        line += f", tracking ended {'<= %d ms after release' % (after[-1]['t'] - end['t'] + 110) if after else 'at release'}"
        print(line)


if __name__ == '__main__':
    main(*sys.argv[1:])
