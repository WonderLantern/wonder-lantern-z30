# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Which change to a Z30 clip stops the camera from playing it ("无法显示此文件")?

Usage: imu_embedding_playtest.py STOCK.MOV OUTDIR [--first 9000] [--only 10,11,12]

From one clip the camera wrote and plays (no track added), writes copies that each
make part of what an embed into the camera's own moov does, named DSC_9000.MOV, DSC_9001.MOV, ... (copy
them into the card's DCIM\\1xxNZ_30 folder and try to play each in the camera):

  +0  the clip unchanged (does a copied-in file play at all?)
  +1  an mdat appended at the end of the file (moov untouched)
  +2  moov grown by a free box taken from the free padding behind it (file size, mdat
      and the rest unchanged)
  +3  +1 and +2, the free box holding the trak, mvhd next_track_ID + 1 (the embed's
      state just before its last write)
  +4  the full embed: the trak typed 'trak' at the end of moov (an embed into the camera's moov)
  +5  the full embed with the trak before udta (moov rewritten: mvhd, the camera's
      traks, ours, udta)
  +6  the full embed with the track's handler and sample entry typed 'tmcd' (the kind
      of the camera's own timecode track), in case the player rejects track kinds it
      does not know (Gyroflow would not read this one: a test only)

Camera, 2026-11-25 (copied into DCIM\\104NZ_30, made from DSC_8150): +0 and +1 play,
+2 .. +6 show "无法显示此文件。". The stock reader (0x10301510 -> moov 0x10301156,
box walk 0x10300F64, checks 0x103006AC) explains it:
  * it loads moov minus udta's content (0x103010BC), assuming udta is moov's last
    child: anything after udta (+2, +3, +4, +6) moves where it then looks;
  * a trak's kind is its first hdlr, in the trak or its mdia (0x10300B78): vide,
    soun or tmcd; any other handler is error 6 (+4, +5: meta);
  * each box class keeps its last occurrence (0x103006AC): a track of a kind that a
    later stock track has too is overridden by it.
Second round:
  +10 the full embed, the trak first in moov (right after mvhd), with an extra hdlr
      (vide) in the trak before mdia: the camera takes it for a video track that the
      stock video track overrides; mp4parse / telemetry-parser read only mdia's hdlr
      (meta); ffmpeg lists it as a video stream without a codec
  +11 the same with the extra hdlr tmcd: ffmpeg keeps it a data stream; without a
      stock timecode track the camera takes it for the timecode track
  +12 only a free box of the trak's size inserted before udta (moov grows, udta
      stays last): the control for the moov size
Third layout: the camera's file untouched. The stock reader stops at the first mdat
after moov (0x1030161A: moov and mdat both found), as with +1; ffmpeg skips a second
moov ("Found duplicated MOOV Atom"); mp4parse (telemetry-parser's fork) merges every
moov's traks ("we support reading and merging multiple moov boxes"):
  +20 +1 and a second moov at the end holding only our trak (handler meta)
  +21 +1 and a second moov at the end: mvhd, the camera's traks and ours (a complete
      movie for a reader that takes the last moov)

The samples are the firmware's layout (protobuf, one per video frame) without IMU
data: playback does not depend on their content. Nothing else is changed.
"""
import argparse
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import imu_embedding_track as T   # noqa: E402  (encode_slot, encode_header, box helpers)


def box(typ, body): return struct.pack('>I4s', 8 + len(body), typ) + body
def fullbox(typ, ver, flags, body): return box(typ, struct.pack('>I', ver << 24 | flags) + body)


def top_boxes(data):
    out, at = [], 0
    while at + 8 <= len(data):
        size, typ = struct.unpack_from('>I4s', data, at); hs = 8
        if size == 1:
            size = struct.unpack_from('>Q', data, at + 8)[0]; hs = 16
        out.append((typ, at, size, hs)); at += size
    return out


def video_track(moov):
    for typ, at, sz, h in T.boxes_in(moov, 8, len(moov)):
        if typ != b'trak':
            continue
        mdia = T.find(moov, (at + h, at + sz), [b'mdia'])
        hd = T.find(moov, mdia, [b'hdlr'])
        if moov[hd[0] + 8:hd[0] + 12] == b'vide':
            md = T.find(moov, mdia, [b'mdhd'])
            ts = struct.unpack_from('>I', moov, md[0] + 12)[0]
            st = T.find(moov, mdia, [b'minf', b'stbl'])
            delta = struct.unpack_from('>I', moov, T.find(moov, st, [b'stts'])[0] + 12)[0]
            n = struct.unpack_from('>I', moov, T.find(moov, st, [b'stsz'])[0] + 8)[0]
            return ts, delta, n
    raise SystemExit('no video track')


def meta_trak(track_id, ts, n, delta, slot, data_off, movie_dur, handler=b'meta', entry=b'gpmd', camera_kind=None):
    tkhd = fullbox(b'tkhd', 0, 0, struct.pack('>5I', 0, 0, track_id, 0, movie_dur) + bytes(8)
                   + struct.pack('>hhhH', 0, 0, 0, 0)
                   + struct.pack('>9I', 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000) + struct.pack('>II', 0, 0))
    mdhd = fullbox(b'mdhd', 0, 0, struct.pack('>IIIIHH', 0, 0, ts, n * delta, 0x55C4, 0))
    hdlr = fullbox(b'hdlr', 0, 0, struct.pack('>I4s', 0, handler) + bytes(12) + b'GyroflowTelemetry\0')
    nmhd = fullbox(b'nmhd', 0, 0, b'')
    dinf = box(b'dinf', fullbox(b'dref', 0, 0, struct.pack('>I', 1) + fullbox(b'url ', 0, 1, b'')))
    stsd = fullbox(b'stsd', 0, 0, struct.pack('>I', 1) + box(entry, bytes(6) + struct.pack('>H', 1)))
    stts = fullbox(b'stts', 0, 0, struct.pack('>III', 1, n, delta))
    stsc = fullbox(b'stsc', 0, 0, struct.pack('>IIII', 1, 1, n, 1))
    stsz = fullbox(b'stsz', 0, 0, struct.pack('>II', slot, n))
    co64 = fullbox(b'co64', 0, 0, struct.pack('>IQ', 1, data_off))
    stbl = box(b'stbl', stsd + stts + stsc + stsz + co64)
    kind = fullbox(b'hdlr', 0, 0, struct.pack('>I4s', 0, camera_kind) + bytes(12) + b'\0') if camera_kind else b''
    return box(b'trak', tkhd + kind + box(b'mdia', mdhd + hdlr + box(b'minf', nmhd + dinf + stbl)))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('stock'); p.add_argument('outdir'); p.add_argument('--first', type=int, default=9000)
    p.add_argument('--only', help='comma-separated variant numbers')
    a = p.parse_args()
    data = Path(a.stock).read_bytes()
    top = top_boxes(data)
    names = [t for t, *_ in top]
    if names != [b'ftyp', b'moov', b'free', b'mdat']:
        raise SystemExit(f'not a clip as the camera writes it: {names}')
    _, mo, msz, _ = top[1]; _, fo, fsz, _ = top[2]
    moov = data[mo:mo + msz]
    if b'GyroflowTelemetry' in moov:
        raise SystemExit('this clip already has the track: use one the camera wrote without it')
    ts, delta, nf = video_track(moov)
    mv = 8                                      # mvhd is moov's first child
    assert moov[mv + 4:mv + 8] == b'mvhd' and moov[mv + 8] == 0
    next_id = struct.unpack_from('>I', moov, mv + 104)[0]
    movie_dur = struct.unpack_from('>I', moov, mv + 24)[0]
    slot = 640
    period = 1e6 * delta / ts
    hdr = T.encode_header({1: b'Nikon', 2: b'Z 30', 4: b'C1.20 Wonder Lantern', 7: 4196, 8: 4196, 9: 5600, 10: 3728,
                           11: 1.53, 13: b'XYZ'},
                          {1: 1920, 2: 1080, 3: nf * period, 4: 1e6 / period, 5: 1e6 / period, 6: ts / delta,
                           8: 200, 11: 9000.0})
    samples = b''.join(T.encode_slot(slot, k, 30000.0 + k * period, 39000.0 + k * period, 12.0, [],
                                     hdr if k == 0 else None) for k in range(nf))
    data_off = len(data) + 16
    mdat = struct.pack('>I4sQ', 1, b'mdat', 16 + len(samples)) + samples
    trak = meta_trak(next_id, ts, nf, delta, slot, data_off, movie_dur)
    tl = len(trak)
    if fsz < tl + 8:
        raise SystemExit('the free box behind moov is too small')

    def with_moov(new_moov_body_tail, base=data, typ_free=False, next_inc=False, append=False):
        """moov grown by new_moov_body_tail (taken from the free box); optional mdat"""
        out = bytearray(base)
        m = bytearray(moov) + new_moov_body_tail
        struct.pack_into('>I', m, 0, len(m))
        if next_inc:
            struct.pack_into('>I', m, mv + 104, next_id + 1)
        grow = len(new_moov_body_tail)
        out[mo:mo + len(m)] = m
        out[mo + len(m):mo + len(m) + 8] = struct.pack('>I4s', fsz - grow, b'free')
        if append:
            out += mdat
        return bytes(out)

    free_child = box(b'free', bytes(tl - 8))
    trak_as_free = trak[:4] + b'free' + trak[8:]                  # same bytes, type 'free'
    # +5: trak before udta
    kids = T.boxes_in(moov, 8, len(moov))
    udta = [k for k in kids if k[0] == b'udta']
    variants = {
        0: ('unchanged', data),
        1: ('mdat appended', data + mdat),
        2: ('moov grown by a free child', with_moov(free_child)),
        3: ('mdat + trak typed free + next_track_ID', with_moov(trak_as_free, next_inc=True, append=True)),
        4: ('full embed into the moov', with_moov(trak, next_inc=True, append=True)),
    }
    if udta and udta[-1][1] + udta[-1][2] == len(moov):
        u = udta[-1]
        body = moov[8:u[1]] + trak + moov[u[1]:]
        m = bytearray(struct.pack('>I4s', 8 + len(body), b'moov') + body)
        struct.pack_into('>I', m, mv + 104, next_id + 1)
        out = bytearray(data)
        out[mo:mo + len(m)] = m
        out[mo + len(m):mo + len(m) + 8] = struct.pack('>I4s', fsz - tl, b'free')
        variants[5] = ('full embed, trak before udta', bytes(out) + mdat)
    tm_trak = meta_trak(next_id, ts, nf, delta, slot, data_off, movie_dur, handler=b'tmcd', entry=b'tmcd')
    variants[6] = ('full embed, handler / entry tmcd', with_moov(tm_trak, next_inc=True, append=True))

    def insert_at(at, blob, next_inc):
        """moov with blob inserted at moov offset at (from the free box behind it), mdat appended"""
        body = moov[8:at] + blob + moov[at:]
        m = bytearray(struct.pack('>I4s', 8 + len(body), b'moov') + body)
        if next_inc:
            struct.pack_into('>I', m, mv + 104, next_id + 1)
        out = bytearray(data)
        out[mo:mo + len(m)] = m
        out[mo + len(m):mo + len(m) + 8] = struct.pack('>I4s', fsz - len(blob), b'free')
        return bytes(out) + mdat
    after_mvhd = mv + struct.unpack_from('>I', moov, mv)[0]
    for k, kind in ((10, b'vide'), (11, b'tmcd')):
        t = meta_trak(next_id, ts, nf, delta, slot, data_off, movie_dur, camera_kind=kind)
        if fsz < len(t) + 8:
            raise SystemExit('the free box behind moov is too small')
        variants[k] = ('full embed, trak first, extra hdlr %s' % kind.decode(), insert_at(after_mvhd, t, True))
    tail_trak = meta_trak(next_id, ts, nf, delta, slot, data_off, movie_dur)
    variants[20] = ('mdat + a second moov (our trak) at the end', data + mdat + box(b'moov', tail_trak))
    stock_kids = b''.join(moov[at:at + sz] for typ, at, sz, h in kids if typ in (b'mvhd', b'trak'))
    variants[21] = ('mdat + a second moov (mvhd, all traks) at the end', data + mdat + box(b'moov', stock_kids + tail_trak))
    if udta and udta[-1][1] + udta[-1][2] == len(moov):
        variants[12] = ('free box before udta (control)', insert_at(udta[-1][1], free_child, False)[:len(data)])
    outdir = Path(a.outdir); outdir.mkdir(parents=True, exist_ok=True)
    only = {int(x) for x in a.only.split(',')} if a.only else None
    for k, (what, blob) in variants.items():
        if only is not None and k not in only:
            continue
        name = outdir / ('DSC_%04d.MOV' % (a.first + k))
        name.write_bytes(blob)
        print('%s  %-42s %d bytes' % (name.name, what, len(blob)))


if __name__ == '__main__':
    main()
