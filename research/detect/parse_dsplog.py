# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read a DSP mailbox log: A:\\Z30\\DSnnnnnn.BIN from the SD module, or the file
tools/read_dsp_log.py writes from the card patch ("DSPLOG2", or "DSPLOG3" with frames).

Usage:
  parse_dsplog.py DS.BIN                    keys (command / reply words), rates, when each was seen
                                            with and without a detected subject, one sample per key
  parse_dsplog.py DS.BIN --timeline         per second: events per key and the subject count
  parse_dsplog.py DS.BIN --key 0x9100       every full record of one key (kind 0 = command, 1 = reply)
  parse_dsplog.py DS.BIN --vary             words of each key's block that change between records
  parse_dsplog.py DS.BIN --png DIR          DSPLOG3: every captured frame as DIR/fNNN_*.png (grey, with
                                            the last refine box in red) and DIR/frames.csv
"""
import argparse
import binascii
import struct
import zlib
from collections import Counter, defaultdict
from pathlib import Path

MAGICS = {b'DSPLOG2\0': 16, b'DSPLOG3\0': 24, b'DSPLOG4\0': 24}
NKEYS = 64
BLK, NPTR, PTR_BYTES = 0x80, 8, 0x40
WINDOWS = ('arm', 'data', 'prog')
FRAME_HDR = 0x60
FRAME_BYTES = 0x18000           # one 384 x 256 detector frame
PUB_HDR, PUB_LIST = 0x20, 0x544
PUB_ITEM = 0x38
REFINE_NAMES = {0x9140: 'person refine', 0x9340: 'animal refine', 0x9180: 'refine 0x9180'}


def frame_of(data, e, pub_off, pub_bytes):
    """One frame slot at offset E of DATA, or None while the camera was writing it."""
    h = struct.unpack_from('<24I', data, e)
    w, hgt = h[4], h[5]
    pix = data[e + FRAME_HDR:e + FRAME_HDR + w * hgt]
    if h[0] == 0xFFFFFFFF or len(pix) < w * hgt:
        return None
    box = [v - (1 << 32) if v >> 31 else v for v in h[8:12]]
    pub = None
    if pub_off and pub_bytes >= PUB_HDR + PUB_LIST and e + pub_off + pub_bytes <= len(data):
        ph = struct.unpack_from('<8I', data, e + pub_off)
        if ph[0]:
            raw_list = data[e + pub_off + PUB_HDR:e + pub_off + PUB_HDR + PUB_LIST]
            cnt, = struct.unpack_from('<I', raw_list, 0)
            items = []
            for j in range(min(cnt, 24)):
                it = raw_list[4 + j * PUB_ITEM:4 + (j + 1) * PUB_ITEM]
                h9 = struct.unpack_from('<9h', it, 0)
                u9 = struct.unpack_from('<9H', it, 0)
                items.append(dict(cx=h9[0], cy=h9[1], size=h9[2], score=u9[6],
                                  idx1=h9[7], idx2=h9[8], h9=h9, raw=it))
            pub = dict(ctx=ph[0], t_us=ph[1], frame_id=ph[2], skip1=ph[3], skip2=ph[4],
                       flags=ph[5] & 0xFF, flags_word=ph[5], mode=ph[6], extra=ph[7],
                       count=cnt, items=items, raw=raw_list)
    return dict(event=h[0], t_us=h[1], cmd=h[2], addr=h[3], w=w, h=hgt, stride=h[6],
                       subjects=h[7] & 0xFFFF, face=h[7] >> 16, af_face_box=box,
                       refine=dict(cmd=h[12], t_us=h[13], base=h[14], size=h[15],
                                   x=h[16] & 0xFFFF, y=h[16] >> 16, extra=h[17]),
                       publish=pub, pixels=pix)


def load(path):
    with open(path, 'rb') as f:
        data = f.read()
    words = MAGICS.get(data[:8])
    if words is None:
        raise ValueError('not a DSPLOG2/3/4 file')
    hw = struct.unpack_from(f'<{words}I', data, 0)
    (rec_bytes, nfull, nev, events, last_t, prog, dram, nkeys, ev_off, full_off,
     ev_cap, full_cap, ev_bytes) = hw[2:15]
    keys = [struct.unpack_from('<2I', data, words * 4 + i * 8) for i in range(nkeys)]
    fulls = []
    for i in range(nfull):
        e = full_off + i * rec_bytes
        if e + rec_bytes > len(data):
            break
        ev, flags, src = struct.unpack_from('<3I', data, e)
        ok, nptr = flags & 0xFF, (flags >> 8) & 0xFF
        ptrs = []
        for k in range(min(nptr, NPTR)):
            p = e + 0x0C + BLK + k * (8 + PTR_BYTES)
            tag, addr = struct.unpack_from('<2I', data, p)
            ptrs.append(dict(word=tag & 0xFF, window=WINDOWS[min((tag >> 8) & 3, 2)], addr=addr,
                             data=data[p + 8:p + 8 + PTR_BYTES]))
        fulls.append(dict(event=ev, src=src, block=data[e + 0x0C:e + 0x0C + BLK] if ok else None, ptrs=ptrs))
    evs = []
    for i in range(nev):
        e = ev_off + i * ev_bytes
        if e + ev_bytes > len(data):
            break
        t, flags, w0, w1, w2, fi, subj = struct.unpack_from('<7I', data, e)
        evs.append(dict(i=i, t_us=t, kind=flags & 0xFF, w=(w0, w1, w2), subjects=subj & 0xFFFF, face=subj >> 16,
                        full=fulls[fi] if flags & 0x100 and fi < len(fulls) else None))
    frames = []
    if words >= 24:
        nframe, frame_off, _, slot, every = hw[15:20]
        pub_off, pub_bytes = hw[21], hw[22]
        for i in range(nframe):
            e = frame_off + i * slot
            if e + FRAME_HDR > len(data):
                break
            fr = frame_of(data, e, pub_off, pub_bytes)
            if fr:
                frames.append(fr)
        frames.sort(key=lambda fr: fr['t_us'])        # a ring log starts anywhere
    head = dict(rec_bytes=rec_bytes, nfull=nfull, nev=nev, events=events, last_t=last_t, prog_region=prog,
                data_region=dram, keys=keys, ev_cap=ev_cap, full_cap=full_cap, frames=len(frames))
    return head, evs, frames


def key_of(r):
    k = (r['kind'] & 1) << 31 | (r['w'][0] & 0x7FFFFFFF)
    return k or 0x7FFFFFFF


def words(b):
    return struct.unpack(f'<{len(b) // 4}I', b)


def refine_box(fr, max_age_us=200_000):
    """The last refine box in this frame's window coordinates, or None.

    The refine block gives x, y and a size in the 384 x 256 frame that starts at
    its +0x00; the window starts (addr - base) mod one frame into it. Whether x, y
    is the corner or the centre is not known yet: the box is drawn from the corner."""
    r = fr['refine']
    if not r['cmd'] or not r['base'] or fr['t_us'] - r['t_us'] > max_age_us:
        return None
    off = (fr['addr'] - r['base']) % FRAME_BYTES
    row, col = divmod(off, fr['stride'])
    return r['x'] - col, r['y'] - row, r['size']


def png(path, w, h, rgb):
    raw = b''.join(b'\0' + rgb[y * w * 3:(y + 1) * w * 3] for y in range(h))

    def chunk(kind, body):
        return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', binascii.crc32(kind + body) & 0xFFFFFFFF)
    Path(path).write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>2I5B', w, h, 8, 2, 0, 0, 0)) +
                           chunk(b'IDAT', zlib.compress(raw, 6)) + chunk(b'IEND', b''))


def _draw_box(rgb, w, h, x0, y0, s, color):
    for i in range(max(s, 1)):
        for (x, y) in ((x0 + i, y0), (x0 + i, y0 + s - 1), (x0, y0 + i), (x0 + s - 1, y0 + i)):
            if 0 <= x < w and 0 <= y < h:
                rgb[(y * w + x) * 3:(y * w + x) * 3 + 3] = color


def write_pngs(frames, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rows = ['index,t_s,cmd,width,height,stride,address,subjects,face_state,af_x,af_y,af_w,af_h,'
            'refine_cmd,refine_age_ms,box_x,box_y,box_size,pub_flags,pub_mode,pub_count,file']
    for n, fr in enumerate(frames):
        w, h = fr['w'], fr['h']
        rgb = bytearray(b for p in fr['pixels'] for b in (p, p, p))
        box = refine_box(fr)
        if box:
            _draw_box(rgb, w, h, *box, b'\xff\x30\x30')
        pub = fr.get('publish')
        if pub and pub['items']:
            col = 32
            row = (256 - h) // 2 if h in (228, 208) else 0
            for it in pub['items']:
                s = max(it['size'], 1)
                _draw_box(rgb, w, h, it['cx'] - s // 2 - col, it['cy'] - s // 2 - row, s, b'\x30\xff\x30')
        kind = {0x9100: 'person', 0x92C0: 'animal'}.get(fr['cmd'], f"{fr['cmd']:x}")
        name = f"f{n:03d}_{fr['t_us'] / 1e6:07.2f}s_{kind}_s{fr['subjects']}.png"
        png(out / name, w, h, bytes(rgb))
        r = fr['refine']
        age = (fr['t_us'] - r['t_us']) / 1000 if r['cmd'] else ''
        pub_cols = (hex(pub['flags']), hex(pub['mode']), pub['count']) if pub else ('', '', '')
        rows.append(','.join(str(v) for v in (
            n, f"{fr['t_us'] / 1e6:.3f}", hex(fr['cmd']), w, h, fr['stride'], hex(fr['addr']), fr['subjects'],
            hex(fr['face']), *fr['af_face_box'], hex(r['cmd']) if r['cmd'] else '', age,
            *(box if box else ('', '', '')), *pub_cols, name)))
    (out / 'frames.csv').write_text('\n'.join(rows) + '\n', encoding='utf-8')
    return len(frames)


def show_publish(frames):
    for n, fr in enumerate(frames):
        pub = fr.get('publish')
        kind = {0x9100: 'person', 0x92C0: 'animal'}.get(fr['cmd'], hex(fr['cmd']))
        if not pub:
            print(f"f{n:03d} t={fr['t_us'] / 1e6:7.3f}s {kind:6s} subj={fr['subjects']}  (no publish)")
            continue
        dt = (pub['t_us'] - fr['t_us']) / 1000
        print(f"f{n:03d} t={fr['t_us'] / 1e6:7.3f}s {kind:6s} subj={fr['subjects']}  dt={dt:5.1f}ms "
              f"ctx={pub['ctx']:#010x} id={pub['frame_id']} flags={pub['flags']:#04x} "
              f"skip=({pub['skip1']},{pub['skip2']}) mode={pub['mode']:#x} count={pub['count']}")
        for j, it in enumerate(pub['items']):
            tail = struct.unpack_from('<8I', it['raw'], 0x18)
            nz = ' '.join(f'+{0x18 + k * 4:02x}={v:#x}' for k, v in enumerate(tail) if v)
            print(f"    [{j}] cx={it['cx']} cy={it['cy']} size={it['size']} "
                  f"score={it['score']} idx=({it['idx1']},{it['idx2']}) h9={it['h9']}"
                  + (f"  tail: {nz}" if nz else ''))


def show(r):
    w0, w1, w2 = r['w']
    f = r['full']
    kind_s = {0: 'cmd', 1: 'rep', 2: 'pub'}.get(r['kind'], str(r['kind']))
    print(f"  t={r['t_us'] / 1e6:9.3f}s {kind_s} {w0:#010x} {w1:#010x} {w2:#010x}"
          f"  subjects={r['subjects']} face={r['face']:#x}" + (f"  block@{f['src']:#010x}" if f and f['block'] else ''))
    if not f:
        return
    if f['block']:
        ws = words(f['block'])
        for i in range(0, len(ws), 8):
            print('    +%02x ' % (i * 4) + ' '.join('%08x' % v for v in ws[i:i + 8]))
    for p in f['ptrs']:
        ws = words(p['data'])
        print(f"    [{p['word'] * 4:#04x}] -> {p['addr']:#010x} ({p['window']}): " + ' '.join('%08x' % v for v in ws[:8]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('file')
    ap.add_argument('--key', type=lambda s: int(s, 0))
    ap.add_argument('--vary', action='store_true')
    ap.add_argument('--timeline', action='store_true')
    ap.add_argument('--png', type=Path, help='write the captured frames (DSPLOG3/4) to this folder')
    ap.add_argument('--publish', action='store_true', help='dump the 0x100AD3F0 publish metadata and detection lists (DSPLOG4)')
    a = ap.parse_args()
    h, evs, frames = load(a.file)
    span = max(h['last_t'] / 1e6, 1e-3)
    print(f"{a.file}: {h['nev']} events stored of {h['events']} seen, {h['nfull']} full records, "
          f"{len(frames)} frames, {span:.1f} s; coprocessor program region {h['prog_region']:#010x}, "
          f"data region {h['data_region']:#010x}")
    if a.publish:
        show_publish(frames)
        return
    if a.png:
        n = write_pngs(frames, a.png)
        print(f'Wrote {n} frames and frames.csv to {a.png}')
        return
    by = defaultdict(list)
    for r in evs:
        by[key_of(r)].append(r)
    if a.key is not None:
        for r in by.get(a.key, []):
            if r['full']:
                show(r)
        return
    if a.timeline:
        keys = [k for k, _ in sorted(h['keys'], key=lambda kv: -kv[1])][:8]
        print('   s  subj ' + ' '.join(f'{k:>10x}' for k in keys))
        per = defaultdict(Counter)
        subj = {}
        for r in evs:
            s = int(r['t_us'] / 1e6)
            per[s][key_of(r)] += 1
            subj[s] = max(subj.get(s, 0), r['subjects'])
        for s in sorted(per):
            print(f'{s:4d} {subj[s]:5d} ' + ' '.join(f'{per[s][k]:10d}' for k in keys))
        return
    print('key         kind    seen  stored  rate/s  with-subject  without')
    for k, n in sorted(h['keys'], key=lambda kv: -kv[1]):
        rs = by.get(k, [])
        w = sum(1 for r in rs if r['subjects'])
        print(f"{k:#010x}  {'rep' if k >> 31 else 'cmd'}  {n:7d} {len(rs):7d} {n / span:7.1f} {w:13d} {len(rs) - w:8d}")
    for k in sorted(by, key=lambda k: -len(by[k])):
        rs = [r for r in by[k] if r['full']]
        print(f'\n== {k:#010x} ({len(by[k])} events, {len(rs)} full)')
        if not rs:
            show(by[k][0])
        elif a.vary:
            blocks = [words(r['full']['block']) for r in rs if r['full']['block']]
            for i in range(len(blocks[0]) if blocks else 0):
                vals = sorted({b[i] for b in blocks})
                if len(vals) > 1:
                    print(f'    +{i * 4:02x}: {len(vals)} values, ' + ' '.join('%08x' % v for v in vals[:6]))
        else:
            show(rs[0])


if __name__ == '__main__':
    main()
