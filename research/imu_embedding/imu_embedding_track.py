# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 everburstSun
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The IMU track imu-embedding puts into each Z30 clip (docs/imu-embedding.md).

Where it is: early internal builds put the trak into the camera's moov (the camera then
refuses to play the clip: "无法显示此文件。"); the release leaves the camera's file as it is and appends an
mdat and a second moov: since 2026-12-22 the clip's own tracks and the trak, before that the trak only
(PotPlayer takes the last moov and does not open those: --full-moov). All are read here.

Usage:
  imu_embedding_track.py CLIP.MOV                   what the track holds: frames, IMU samples, timing, focal
                                                     length, exposure, gaps, samples that do not decode;
                                                     checks it against the video track
  imu_embedding_track.py CLIP.MOV --hide-nctg OUT   deprecated: a copy with the Nikon NCTG box renamed
                                                     XCTG, for Gyroflow 1.7.1 and older only (see below)
  imu_embedding_track.py CLIP.MOV --gcsv OUT        the track as a v6-style gcsv: t = 0 is frame 0, the
                                                     first row is t = 0 (Gyroflow 1.7.1 takes the first row as
                                                     the first frame); readout and lens by hand in Gyroflow
  imu_embedding_track.py CLIP.MOV --repair OUT [--drop-first N] [--focal-mm F] [--chunk-starts] [--rebase]
                                                     a copy with the track written again: samples that do
                                                     not decode (or hold another frame) get the frame's time
                                                     at the period and no IMU data; --drop-first N moves the
                                                     track N frames earlier (an early internal build, 2026-11-22,
                                                     started N frames before the clip's first frame: WL-GLOG
                                                     first_frame hook_first_minus_copy_us / the period);
                                                     --focal-mm F where the camera wrote focal length 0;
                                                     a track without exposure times (builds before 2026-11-28:
                                                     their times hold half the exposure the constants were
                                                     measured at) gets the clip's ExposureTime tag and the
                                                     frame times of the readout, as the firmware writes now;
                                                     --chunk-starts: an early internal build may leave
                                                     stale bytes in the first sample of every 32 KB copy
                                                     chunk (k = 0, 51, 102, ... at 640 B): those get no IMU data;
                                                     --rebase: times from the clip's first frame instead of the
                                                     camera clock (early internal builds wrote the camera clock: Gyroflow
                                                     stabilizes, but its gyro graph is drawn tens of seconds off)
                                                     The copy always has the appended layout: an early build's clip's
                                                     moov and free box get back the camera's bytes and the
                                                     track moves behind the file, so the camera plays the
                                                     copy again (--repair OUT alone)
  imu_embedding_track.py CLIP.MOV --full-moov OUT   a copy whose second moov also holds the clip's own
                                                     tracks, as the firmware writes it now: PotPlayer opens
                                                     it. The track itself stays as it is
  imu_embedding_track.py CLIP.MOV --lens-vr OUT     the lens VR rows as CSV (docs/lens-vr-state.md): time in ms
                                                     from frame 0's first row, frame, the lens's count (low
                                                     byte), state bytes 0xDF, 0xF2, 0xF3, x, y, tx, ty as the lens
                                                     sent them (empty: no value)
  --hide-nctg and --gcsv work on the repaired copy when given with --repair.

--hide-nctg is deprecated: telemetry-parser tries GyroflowProtobuf first since
0c14d5e ("Move protobuf check first in the list", 2026-12-02), so a Gyroflow with it
reads the clip as the camera wrote it. Older telemetry-parser (0.4, Gyroflow 1.7.1)
tries its Nikon parser first, which claims every file with "Nikon" and "NCTG" in its
first / last 5 MB, i.e. every Z30 MOV, and reads no IMU track; for those the option
still writes a copy without NCTG (a test copy: its Nikon tags are hidden).

Only the boxes and the track are read (seeks), so clips of several GB are fine.
Nothing is written to the clip itself.
"""
import argparse
import math
import shutil
import statistics
import struct
import sys
from pathlib import Path


def box_at(f, at, end):
    f.seek(at)
    h = f.read(16)
    if len(h) < 8:
        raise ValueError(f'truncated box at {at}')
    size, typ = struct.unpack('>I4s', h[:8]); hs = 8
    if size == 1:
        size = struct.unpack('>Q', h[8:16])[0]; hs = 16
    elif size == 0:
        size = end - at
    if size < hs or at + size > end:
        raise ValueError(f'bad box {typ!r} at {at}: size {size}')
    return typ, size, hs


def boxes_in(buf, start, end):
    out, at = [], start
    while at + 8 <= end:
        size, typ = struct.unpack_from('>I4s', buf, at); hs = 8
        if size == 1:
            size = struct.unpack_from('>Q', buf, at + 8)[0]; hs = 16
        if size < hs or at + size > end:
            raise ValueError(f'bad box {typ!r} at moov+{at}')
        out.append((typ, at, size, hs)); at += size
    return out


def find(buf, parent, path):
    """the first box along path (types) under parent = (start, end) of its body"""
    start, end = parent
    for typ in path:
        hit = [b for b in boxes_in(buf, start, end) if b[0] == typ]
        if not hit:
            return None
        _, at, size, hs = hit[0]
        start, end = at + hs, at + size
    return start, end


# ---- gyroflow.proto -----------------------------------------------------------------
def pb(buf):
    out, i = [], 0

    def var():
        nonlocal i
        v = sh = 0
        while True:
            b = buf[i]; i += 1; v |= (b & 0x7F) << sh; sh += 7
            if b < 0x80:
                return v
    while i < len(buf):
        key = var(); f, w = key >> 3, key & 7
        if w == 0: out.append((f, var()))
        elif w == 1: out.append((f, struct.unpack_from('<d', buf, i)[0])); i += 8
        elif w == 5: out.append((f, struct.unpack_from('<f', buf, i)[0])); i += 4
        elif w == 2:
            n = var()
            if i + n > len(buf):
                raise ValueError('length past the end')
            out.append((f, bytes(buf[i:i + n]))); i += n
        else:
            raise ValueError(f'wire type {w}')
    if i != len(buf):
        raise ValueError('trailing bytes')
    return out


VR_FIELD = 101           # Main: a lens VR row, 16 bytes (modules/gyro_evr/gyroflow_embed.inc)


def vr_row(row):
    """(us from the frame's first row, count low byte, flags (0xDF), inf (0xF2), inf2 (0xF3), x, y, tx, ty); a position None: no value"""
    dt, flags, inf, inf2, count, *pos = struct.unpack('<i4B4h', row)
    return dt, count, flags, inf, inf2, *(None if v == -0x8000 else v for v in pos)


def sample(buf):
    m = pb(buf)
    if not m or m[0] != (1, b'GyroflowProtobuf'):
        raise ValueError('not a GyroflowProtobuf sample')
    out = dict(header=None, frame=None, vr=[])
    for f, v in m[1:]:
        if f == 3:
            out['header'] = {k: dict(pb(x)) for k, x in pb(v)}
        elif f == 4:
            fr = dict(imu=[], ois=[], focal=None, exposure=None)
            for g, x in pb(v):
                if g == 16: fr['focal'] = dict(pb(x)).get(2)
                elif g == 5: fr['exposure'] = x
                elif g == 17:
                    s = dict(pb(x))
                    fr['imu'].append((s.get(1, 0.0), tuple(s.get(k, 0.0) for k in (2, 3, 4)),
                                      tuple(s.get(k, 0.0) for k in (5, 6, 7))))
                elif g == 19:
                    o = dict(pb(x))
                    fr['ois'].append((o.get(1), o.get(2, 0.0), o.get(3, 0.0)))
                else: fr[g] = x
            out['frame'] = fr
        elif f == VR_FIELD and len(v) == 16:
            out['vr'].append(v)
    if not out['frame'] or 1 not in out['frame'] or 3 not in out['frame']:
        raise ValueError('no frame')
    return out


def varint(v):
    out = bytearray()
    while v >= 0x80:
        out.append(v & 0x7F | 0x80); v >>= 7
    out.append(v)
    return bytes(out)


def f_var(n, v): return varint(n << 3) + varint(v)
def f_dbl(n, v): return varint(n << 3 | 1) + struct.pack('<d', v)
def f_flt(n, v): return varint(n << 3 | 5) + struct.pack('<f', v)
def f_bytes(n, b): return varint(n << 3 | 2) + varint(len(b)) + b


def encode_slot(size, k, start, end, focal, imu, header, exposure=None, vr=(), ois=()):
    """one sample as the firmware lays it out (minimal varints), padded with field 100"""
    m = f_bytes(1, b'GyroflowProtobuf') + f_var(2, 1)
    if header is not None:
        m += f_bytes(3, header)
    while True:
        fr = f_dbl(1, start) + f_dbl(2, end) + f_var(3, k + 1)
        if exposure:
            fr += f_dbl(5, float(exposure))
        fr += f_flt(12, 0.0) + f_flt(13, 289.0) + f_flt(14, 5600.0) + f_flt(15, 3150.0)
        if focal and focal > 0:
            fr += f_bytes(16, f_flt(2, focal))
        for t, g, a in imu:
            fr += f_bytes(17, f_dbl(1, t) + b''.join(f_flt(2 + i, g[i]) for i in range(3))
                          + b''.join(f_flt(5 + i, a[i]) for i in range(3)))
        for t, sx, sy in ois:
            fr += f_bytes(19, f_dbl(1, t) + f_flt(2, sx) + f_flt(3, sy))
        body = m + f_bytes(4, fr)
        if len(body) + 3 <= size or not imu:
            break
        imu = imu[:-1]
    for row in vr:
        if len(body) + 19 + 3 <= size:
            body += f_bytes(VR_FIELD, row)
    pad = size - len(body)
    for n in range(pad, -1, -1):
        p = f_bytes(100, b'\0' * n)
        if len(p) == pad:
            return body + p
    raise ValueError('sample does not fit its slot')


def encode_header(cam, clip):
    def msg(d, kinds):
        out = b''
        for n in sorted(d):
            v = d[n]
            if isinstance(v, bytes): out += f_bytes(n, v)
            elif kinds.get(n) == 'd': out += f_dbl(n, v)
            elif isinstance(v, float): out += f_flt(n, v)
            else: out += f_var(n, v)
        return out
    return f_bytes(1, msg(cam, {})) + f_bytes(2, msg(clip, {3: 'd', 11: 'd'}))


class Clip:
    def __init__(s, path):
        s.path = Path(path)
        with open(s.path, 'rb') as f:
            f.seek(0, 2); s.size = f.tell()
            s.top, at = [], 0
            while at + 8 <= s.size:
                typ, size, hs = box_at(f, at, s.size)
                s.top.append((typ, at, size, hs)); at += size
            moovs = [b for b in s.top if b[0] == b'moov']
            if not moovs:
                raise ValueError('no moov')
            _, s.moov_at, size, hs = moovs[0]
            f.seek(s.moov_at); s.moov = f.read(size)      # the camera's
            s.video_frames = s.video_rate = None
            s.video_size = (1920, 1080)
            s.track = None
            for mi, (_, m_at, m_size, _) in enumerate(moovs):
                if mi:
                    f.seek(m_at); buf = f.read(m_size)
                else:
                    buf = s.moov
                for typ, at, sz, h in boxes_in(buf, 8, len(buf)):
                    if typ != b'trak':
                        continue
                    mdia = find(buf, (at + h, at + sz), [b'mdia'])
                    hd = find(buf, mdia, [b'hdlr'])
                    hd = buf[hd[0]:hd[1]]
                    st = find(buf, mdia, [b'minf', b'stbl'])
                    md = find(buf, mdia, [b'mdhd'])
                    ts = struct.unpack_from('>I', buf, md[0] + 12)[0]
                    stts = find(buf, st, [b'stts'])
                    delta = struct.unpack_from('>I', buf, stts[0] + 12)[0]
                    stsz = find(buf, st, [b'stsz'])
                    ssize, count = struct.unpack_from('>II', buf, stsz[0] + 4)
                    if mi == 0 and hd[8:12] == b'vide' and s.video_frames is None:
                        s.video_frames, s.video_rate = count, ts / delta
                        tk = find(buf, (at + h, at + sz), [b'tkhd'])
                        s.video_size = tuple(v >> 16 for v in struct.unpack_from('>II', buf, tk[1] - 8))
                    if hd[8:12] == b'meta' and b'GyroflowTelemetry' in hd:
                        co = find(buf, st, [b'co64'])
                        n, off = struct.unpack_from('>IQ', buf, co[0] + 4)
                        s.track = dict(n=count, slot=ssize, off=off, rate=ts / delta, chunks=n)
                        # in a moov of its own behind the file, or (early builds) in the camera's moov
                        s.layout = 'appended' if mi else 'in-moov'
                        s.trak = buf[at:at + sz]
                        s.trak_in_moov = at                # offset in its moov
            if not s.track:
                raise SystemExit(f'{s.path.name}: no GyroflowTelemetry track (not an imu-embedding clip, or the embed failed: '
                                 'see WL-GLOG.TXT)')
            t = s.track
            if t['slot'] == 0 or t['chunks'] != 1 or t['off'] + t['n'] * t['slot'] > s.size:
                raise ValueError(f'unexpected track layout {t}')
            f.seek(t['off'])
            data = f.read(t['n'] * t['slot'])
        s.samples, s.bad = [], {}
        for k in range(t['n']):
            try:
                x = sample(data[k * t['slot']:(k + 1) * t['slot']])
                if x['frame'][3] != k + 1:
                    raise ValueError('holds frame %d' % x['frame'][3])
                if k and x['header']:
                    raise ValueError('a second Header')
            except (ValueError, IndexError, struct.error) as e:
                s.bad[k] = str(e); x = None
            s.samples.append(x)
        s.frames = [x['frame'] if x else None for x in s.samples]
        s.vr = [x['vr'] if x else [] for x in s.samples]           # the lens VR rows, as written
        s.header = s.samples[0]['header'] if s.samples[0] else None
        good = [k for k, fr in enumerate(s.frames) if fr]
        if len(good) < 2:
            raise SystemExit('fewer than 2 samples decode')
        d = [(s.frames[b][1] - s.frames[a][1]) / (b - a) for a, b in zip(good, good[1:])]
        s.period = statistics.median(d)
        # IMU samples outside their frame's interval [centre - T/2, centre + T/2): stale bytes
        s.outside = {}
        for k in good:
            fr = s.frames[k]; centre = fr[1] + (fr[2] - fr[1]) / 2
            n = sum(1 for r in fr['imu'] if not centre - s.period / 2 - 50 <= r[0] < centre + s.period / 2 + 50)
            if n: s.outside[k] = n
        if s.header:
            clip = s.header[2]
            s.readout = clip.get(11, 0.0)
            s.width, s.height = clip.get(1), clip.get(2)
            s.record_fps, s.file_fps, s.imu_hz = clip.get(4), clip.get(6), clip.get(8)
        else:                                  # the first sample is lost: what the video track says
            s.width, s.height = s.video_size
            s.readout = readout_time(s.width, s.height)
            s.record_fps, s.file_fps, s.imu_hz = 1e6 / s.period, s.video_rate, 200
            fr = s.frames[good[0]]
            s.readout = fr[2] - fr[1] or s.readout
        s.nctg = b'NCTG' in s.moov
        s.tag_focal = nctg_focal(s.moov)
        s.tag_exposure = nctg_exposure(s.moov)
        s.has_exposure = any(fr and fr['exposure'] for fr in s.frames)

    def start_of(s, k):
        """frame k's first-row time: its own, or from the nearest good frame at the period"""
        if s.frames[k]:
            return s.frames[k][1]
        j = min((j for j, fr in enumerate(s.frames) if fr), key=lambda j: abs(j - k))
        return s.frames[j][1] + (k - j) * s.period

    def rows(s):
        """(t_us camera clock, gyro deg/s xyz, accel m/s2 xyz), in order"""
        return [r for fr in s.frames if fr for r in fr['imu']]

    def vr_rows(s):
        """(t_us, frame, count low byte, flags, inf, inf2, x, y, tx, ty), in order (legacy field 101)"""
        return [(s.start_of(k) + r[0], k, *r[1:]) for k, rows in enumerate(s.vr) for r in map(vr_row, rows)]

    def ois_rows(s):
        """(t_us camera clock, frame, shift_x_nm, shift_y_nm), in order (standard FrameMetadata.ois field 19)"""
        return [(t_us, k, sx, sy) for k, fr in enumerate(s.frames) if fr for t_us, sx, sy in fr['ois']]

    def centre0(s):
        """frame 0's centre as Gyroflow takes it: its centre row's readout - exposure / 2"""
        fr = s.frames[0]
        return s.start_of(0) + s.readout / 2 - ((fr['exposure'] or 0) / 2 if fr else 0)


def nctg_rational(moov, want):
    """an NCTG rational tag of the clip (the first frame's), or None"""
    i = moov.find(b'NCTG')
    if i < 4:
        return None
    size = struct.unpack_from('>I', moov, i - 4)[0]
    body, at = moov[i + 4:i - 4 + size], 0
    while at + 8 <= len(body):
        tag, typ, cnt = struct.unpack_from('>IHH', body, at)
        unit = {3: 2, 8: 2, 4: 4, 9: 4, 5: 8, 10: 8}.get(typ, 1)
        if tag == want and typ == 5 and cnt and at + 16 <= len(body):
            num, den = struct.unpack_from('>II', body, at + 8)
            return num / den if den else None
        at += 8 + unit * cnt
    return None


def nctg_focal(moov):
    """the clip's FocalLength tag (NCTG 0x0110920A) in mm, or None"""
    return nctg_rational(moov, 0x0110920A)


def nctg_exposure(moov):
    """the clip's ExposureTime tag (NCTG 0x0110829A) in us, or None"""
    e = nctg_rational(moov, 0x0110829A)
    return round(e * 1e6) if e else None


def layout_line(c):
    if c.layout == 'appended':
        return 'layout: the camera\'s file untouched, the track behind it (the camera plays the clip)'
    return ('layout: the track inside the camera\'s moov (the camera does not play the clip: '
            '"无法显示此文件。"); --repair OUT writes a copy it plays')


def summary(c):
    cam = c.header[1] if c.header else {}
    print('%s: %d bytes; top level %s' % (c.path.name, c.size, ' '.join(t.decode('latin1') for t, *_ in c.top)))
    print('  ' + layout_line(c))
    if c.header and c.width and c.video_size[0] and c.width != c.video_size[0]:
        print('  the track says %sx%s, the video is %dx%d (early 4K clips: C and readout of 1080p); --repair OUT fixes it'
              % (c.width, c.height, *c.video_size))
    if c.header:
        print('  camera %s %s, firmware %s, imu_orientation %s' % (cam.get(1, b'').decode(), cam.get(2, b'').decode(),
                                                                   cam.get(4, b'').decode(), cam.get(13, b'').decode()))
    else:
        print('  the first sample (with the Header) does not decode; clip values below are from the video track')
    print('  clip %sx%s, record %.3f fps, file %.3f fps, readout %.1f ms, IMU %s Hz%s'
          % (c.width, c.height, c.record_fps, c.file_fps, c.readout / 1000, c.imu_hz,
             ', duration %.3f s' % (c.header[2].get(3, 0) / 1e6) if c.header else ''))
    ok = c.video_frames == c.track['n']
    print('  track: %d samples of %d B (one per video frame: %s, video track %s frames at %.3f fps)'
          % (c.track['n'], c.track['slot'], 'yes' if ok else 'NO', c.video_frames, c.video_rate or 0))
    if c.bad:
        print('  %d samples do not decode or hold another frame: %s'
              % (len(c.bad), ', '.join('%d (%s)' % (k, v) for k, v in list(c.bad.items())[:8])))
    if c.outside:
        print('  %d samples hold IMU data from outside their frame: %s'
              % (len(c.outside), ', '.join('%d (%d)' % kv for kv in list(c.outside.items())[:8])))
    good = [k for k, fr in enumerate(c.frames) if fr]
    starts = [c.frames[k][1] for k in good]
    d = [(b - a) / (kb - ka) for a, b, ka, kb in zip(starts, starts[1:], good, good[1:])]
    s0 = c.start_of(0)
    print('  frame times: first row of frame 0 at %.3f s (%s), period %.1f us (min %.0f, max %.0f)'
          % (s0 / 1e6, 'from the first frame' if s0 < 1e6 else 'camera clock: see --rebase',
             statistics.median(d), min(d), max(d)))
    focal = [c.frames[k]['focal'] for k in good]
    known = [x for x in focal if x]
    if known:
        changes = sum(1 for a, b in zip(focal, focal[1:]) if a != b)
        print('  focal length %g..%g mm, %d changes' % (min(known), max(known), changes))
    else:
        print('  focal length: none written (or 0): Gyroflow uses the lens profile')
    exp = [c.frames[k]['exposure'] for k in good]
    known = [x for x in exp if x]
    if known:
        changes = sum(1 for a, b in zip(exp, exp[1:]) if a != b)
        print('  exposure %s..%s us (1/%.0f..1/%.0f s), %d changes; clip tag %s; frame times are readout times'
              % (round(min(known)), round(max(known)), 1e6 / max(known), 1e6 / min(known), changes,
                 '%d us' % c.tag_exposure if c.tag_exposure else 'none'))
    else:
        print('  exposure: none written (a build before 2026-11-28: the frame times hold half the exposure the '
              'constants were measured at); clip tag %s%s'
              % ('%d us (1/%.0f s)' % (c.tag_exposure, 1e6 / c.tag_exposure) if c.tag_exposure else 'none',
                 '; --repair OUT adds it and moves the times to the readout' if c.tag_exposure else ''))
    per = [len(c.frames[k]['imu']) for k in good]
    empty = [k for k in good if not c.frames[k]['imu']]
    rows = c.rows()
    print('  IMU: %d samples, %.2f per frame (%d..%d), %d frames without samples%s'
          % (len(rows), len(rows) / max(1, len(per)), min(per), max(per), len(empty),
             ' (first %s, last %s)' % (empty[0], empty[-1]) if empty else ''))
    if rows:
        ts = [r[0] for r in rows]
        back = sum(1 for a, b in zip(ts, ts[1:]) if b <= a)
        gaps = sorted(((b - a) / 1000, a) for a, b in zip(ts, ts[1:]) if b - a > 20000)
        g = [r[1] for r in rows]
        print('  gyro deg/s: mean %s, max |.| %s; gaps over 20 ms: %d%s%s'
              % ([round(statistics.fmean(v[i] for v in g), 3) for i in range(3)],
                 [round(max(abs(v[i]) for v in g), 1) for i in range(3)], len(gaps),
                 ' (longest %s ms)' % [round(x[0], 1) for x in gaps[::-1][:5]] if gaps else '',
                 '; %d steps back in time' % back if back else ''))
        a = [math.sqrt(sum(x * x for x in r[2])) / 9.80665 for r in rows if any(r[2])]
        if a:
            print('  accel |a| mean %.3f g' % statistics.fmean(a))
    ois = c.ois_rows()
    vr = c.vr_rows()
    if ois:
        span = (ois[-1][0] - ois[0][0]) / 1e6
        xs = [r[2] for r in ois]
        ys = [r[3] for r in ois]
        print('  lens OIS: %d rows, %.1f per frame, %.1f/s; shift_x %.0f..%.0f nm, shift_y %.0f..%.0f nm'
              % (len(ois), len(ois) / c.track['n'], (len(ois) - 1) / span if span > 0 else 0,
                 min(xs), max(xs), min(ys), max(ys)))
    elif vr:
        span = (vr[-1][0] - vr[0][0]) / 1e6
        states = sorted({r[3:6] for r in vr})
        def moves(i):
            known = [r[i] for r in vr if r[i] is not None]
            return '%d..%d' % (min(known), max(known)) if known else 'no value'
        print('  lens VR: %d rows, %.1f per frame, %.1f/s; states (flags inf inf2) %s%s; x %s, y %s, tx %s, ty %s'
              % (len(vr), len(vr) / c.track['n'], (len(vr) - 1) / span if span > 0 else 0,
                 ' '.join('%02X-%02X-%02X' % v for v in states[:8]), ' ...' if len(states) > 8 else '',
                 *(moves(i) for i in (6, 7, 8, 9))))
    else:
        print('  lens OIS: none (VR off, older build, or a lens without this status)')
    if c.nctg:
        print('  NCTG present: telemetry-parser from 0c14d5e (2026-12-02) reads the track; older ones '
              '(Gyroflow 1.7.1) read this clip with their Nikon parser (no IMU)')
    return ok and not c.bad and not c.outside


def hide_nctg(c, out):
    out = Path(out)
    if out.exists():
        raise SystemExit(f'{out} exists')
    shutil.copyfile(c.path, out)
    hits = 0
    with open(out, 'r+b') as f:
        i = c.moov.find(b'NCTG')
        while i >= 0:
            f.seek(c.moov_at + i); f.write(b'XCTG'); hits += 1
            i = c.moov.find(b'NCTG', i + 4)
        for at in (0, max(0, c.size - 5 * 1024 * 1024)):
            f.seek(at)
            if b'NCTG' in f.read(5 * 1024 * 1024):
                print('warning: another NCTG in the first / last 5 MB; telemetry-parser may still pick Nikon')
    print('%s: NCTG renamed in %d place(s); open this copy in Gyroflow (test only: Nikon tags are hidden)' % (out, hits))


def old_c(width, period):
    """builds before 2026-11-28: the per-mode C (us from the stock frame time to the frame's centre, half
    the exposure of the clips it was measured on included: 4K 1/50, 1080p 30p 1/50, 60p 1/100, 120p 1/200)"""
    if width >= 3840:
        return 42000
    return 35000 if period > 25000 else 22000 if period > 12000 else 17000


def readout_centre(width, period):
    """the firmware now: the centre row's readout after the stock frame time (us)"""
    return int(period + (18600 if width > 1920 else 11000))


def readout_time(width, height):
    """us; Open gate 3:2 is computed from the 4K line time, not measured"""
    return 9000.0 if width <= 1920 else 23900.0 if width * 2 == height * 3 else 21000.0


def repair(c, out, drop=0, focal_mm=None, chunk_starts=False, rebase=False):
    """write the track again into a copy: bad samples rebuilt without IMU data, the frames
    moved `drop` earlier (sample k takes old sample k + drop; the last ones have no IMU)"""
    out = Path(out)
    if out.exists():
        raise SystemExit(f'{out} exists')
    n, size = c.track['n'], c.track['slot']
    period = c.period
    if c.header:
        cam, clip = dict(c.header[1]), dict(c.header[2])
    else:
        cam = {1: b'Nikon', 2: b'Z 30', 4: b'C1.20 Wonder Lantern', 7: 4196, 8: 4196, 9: 5600, 10: 3728,
               11: 1.53, 13: b'XYZ'}
        clip = {1: c.width, 2: c.height, 4: c.record_fps, 5: c.record_fps, 6: c.file_fps, 8: c.imu_hz,
                11: float(c.readout)}
    clip[3] = float(n * round(period))
    # early 4K clips: the header said 1920x1080, so C and the readout were 1080p's: the video's
    # size, its readout, the frame times moved to its C, the IMU samples in the moved frames
    R = float(clip.get(11, c.readout))
    shift, resize = 0.0, False
    vw, vh = c.video_size
    old_w = clip.get(1) or vw
    if clip.get(1) and vw and clip[1] != vw:
        newR = readout_time(vw, vh)
        shift = (old_c(vw, period) - newR / 2) - (old_c(clip[1], period) - R / 2)
        clip[1], clip[2], clip[11] = vw, vh, newR
        R, resize = newR, True
    # no exposure times (builds before 2026-11-28): the clip's ExposureTime tag for every frame, and the
    # frame times of the readout (the firmware's now) in place of the constants that held half an exposure
    exposure, moved = None, 0.0
    if not c.has_exposure and c.tag_exposure:
        exposure = c.tag_exposure
        moved = readout_centre(vw or old_w, period) - old_c(vw or old_w, period)
        shift += moved
    # no focal length in the track: the clip's own FocalLength tag (its first frame's)
    tagged = False
    if focal_mm is None and c.tag_focal and not any(fr and fr['focal'] for fr in c.frames):
        focal_mm, tagged = c.tag_focal, True
    header = encode_header(cam, clip)
    slots, rebuilt = [], 0
    per = 32768 // size
    # rebase: the stock time of frame 0 (its first row - C + readout / 2) becomes 0
    base = 0.0
    if rebase:
        base = c.start_of(drop) - old_c(c.width, period) + c.readout / 2
    for k in range(n):
        j = k + drop
        suspect = j in c.outside or (chunk_starts and j % per == 0)
        if j < n and c.frames[j] and not suspect:
            fr = c.frames[j]; start, imu, focal = fr[1], fr['imu'], fr['focal']
        elif j < n and c.frames[j]:            # its time is right, its IMU data maybe not
            start, imu, focal = c.frames[j][1], [], c.frames[j]['focal']; rebuilt += 1
        else:
            start = c.start_of(min(j, n - 1)) + max(0, j - (n - 1)) * period
            imu, focal = [], None; rebuilt += 1
        if not focal and focal_mm:
            focal = focal_mm
        if base:
            start -= base
            imu = [(t - base, g, acc) for t, g, acc in imu]
        start += shift
        slots.append([start, focal, list(imu)])
    if shift:                                  # each IMU sample into the window of its moved frame
        rows = sorted(r for _, _, imu in slots for r in imu)
        j = 0
        for st, _, imu in slots:
            imu.clear()
        for k, (st, _, imu) in enumerate(slots):
            lo, hi = st + R / 2 - period / 2, st + R / 2 + period / 2
            while j < len(rows) and rows[j][0] < lo:
                j += 1
            while j < len(rows) and rows[j][0] < hi:
                imu.append(rows[j]); j += 1
    slots = [encode_slot(size, k, st, st + R, focal, imu, header if k == 0 else None,
                         exposure or (c.frames[min(k + drop, n - 1)] or {}).get('exposure'),
                         c.vr[k + drop] if k + drop < n and not shift else ())      # builds with VR rows need no shift
             for k, (st, focal, imu) in enumerate(slots)]
    shutil.copyfile(c.path, out)
    with open(out, 'r+b') as f:
        f.seek(c.track['off']); f.write(b''.join(slots))
        if c.layout != 'appended':
            to_appended(c, f)
        else:
            full_moov(c, f)
    print('%s: track written again (%d samples, %d without IMU data, frames moved %d earlier%s%s%s%s%s)%s'
          % (out, n, rebuilt, drop,
             ', focal %g mm where 0%s' % (focal_mm, ' (the clip\'s FocalLength tag)' if tagged else '') if focal_mm else '',
             ', exposure %d us from the clip\'s ExposureTime tag, frame times of the readout (%+.1f ms)'
             % (exposure, moved / 1000) if exposure else '',
             ', size %dx%d, readout %g ms, frame times %+.1f ms' % (vw, vh, R / 1000, (shift - moved) / 1000) if resize else '',
             ', chunk starts (every %d) dropped' % per if chunk_starts else '',
             ', times from frame 0 (camera clock - %.3f s)' % (base / 1e6) if base else '',
             '; moved behind the file (the camera plays it)' if c.layout != 'appended' else ''))
    return Clip(out)


def to_appended(c, f):
    """a clip with the track inside the moov (open copy f) to the appended layout: the camera's moov and free box as the camera
    wrote them, the trak in a second moov at the end (its co64 still points at the appended mdat)"""
    tl = len(c.trak)
    moov_size = len(c.moov)
    if c.trak_in_moov + tl != moov_size:
        raise SystemExit('the track is not the last box of the moov: not an early-build embed')
    nxt = [b for b in c.top if b[1] == c.moov_at + moov_size]
    if not nxt or nxt[0][0] != b'free' or nxt[0][3] != 8:
        raise SystemExit('no free box behind the moov: not an early-build embed')
    free_size = nxt[0][2]
    track_id = struct.unpack_from('>I', c.trak, find(c.trak, (8, tl), [b'tkhd'])[0] + 12)[0]
    nid_at = c.moov_at + 8 + 104
    nid = struct.unpack_from('>I', c.moov, 8 + 104)[0]
    f.seek(c.moov_at); f.write(struct.pack('>I', moov_size - tl))
    if nid == track_id + 1:
        f.seek(nid_at); f.write(struct.pack('>I', track_id))
    old_end = c.moov_at + moov_size - tl
    # the stock free box's header back where it was; zeros over the trak and the shrunk header
    f.seek(old_end); f.write(struct.pack('>I4s', free_size + tl, b'free') + bytes(tl))
    f.seek(c.moov_at); moov = f.read(moov_size - tl)
    f.seek(0, 2); f.write(second_moov(moov, c.trak))


def second_moov(moov, trak):
    """as the firmware writes it: the camera's boxes up to udta (chunk offsets are absolute), then the trak"""
    end = next((at for typ, at, _, _ in boxes_in(moov, 8, len(moov)) if typ == b'udta'), len(moov))
    own = bytearray(moov[8:end])
    if own[4:8] != b'mvhd' or own[8]:
        raise SystemExit('unexpected moov')
    track_id = struct.unpack_from('>I', trak, find(trak, (8, len(trak)), [b'tkhd'])[0] + 12)[0]
    struct.pack_into('>I', own, 104, track_id + 1)
    return struct.pack('>I4s', 8 + len(own) + len(trak), b'moov') + own + trak


def full_moov(c, f):
    """the trak-only second moov of a clip (open copy f) becomes a complete one; False: it is one already"""
    if c.layout != 'appended' or c.trak_in_moov != 8:
        return False
    typ, at, size, _ = c.top[-1]
    if typ != b'moov' or size != 8 + len(c.trak):
        raise SystemExit('the track\'s moov is not the last box of the file')
    f.seek(at); f.write(second_moov(c.moov, c.trak)); f.truncate()
    return True


def copy_full_moov(c, out):
    out = Path(out)
    if out.exists():
        raise SystemExit(f'{out} exists')
    if c.layout != 'appended':
        raise SystemExit('the track is inside the camera\'s moov: use --repair')
    if c.trak_in_moov != 8:
        raise SystemExit('the second moov already holds the clip\'s own tracks: nothing to do')
    shutil.copyfile(c.path, out)
    with open(out, 'r+b') as f:
        full_moov(c, f)
    print('%s: the second moov now holds the clip\'s own tracks too' % out)
    return Clip(out)


def gcsv(c, out):
    """v6-style: t in ms from frame 0's centre (its first row + readout / 2), the first row interpolated at t = 0"""
    rows = c.rows()
    t0 = c.centre0()
    after = [r for r in rows if r[0] >= t0]
    before = [r for r in rows if r[0] < t0]
    if not after:
        raise SystemExit('no IMU samples after frame 0')
    if before:
        a, b = before[-1], after[0]
        w = (t0 - a[0]) / (b[0] - a[0])
        first = (t0, tuple(x + (y - x) * w for x, y in zip(a[1], b[1])), b[2])
    else:
        first = (t0, after[0][1], after[0][2])
    lines = ['GYROFLOW IMU LOG', 'version,1.3', 'id,Nikon_Z30', 'orientation,XYZ', 'fwversion,C1.20 Wonder Lantern',
             'vendor,Nikon', 'videofilename,' + c.path.name, 'frame_readout_time,%g' % (c.readout / 1000),
             'frame_readout_direction,0', 'tscale,0.001', 'gscale,%.19g' % (math.pi / 180 / 1000), 'ascale,0.001',
             'note,exported from the embedded IMU track (imu_embedding_track.py); t = 0 is frame 0'
             + ('; slow motion: t is real time (record %.3f fps, file %.3f fps)' % (c.record_fps, c.file_fps)
                if abs(c.record_fps - c.file_fps) > 0.5 else ''),
             't,gx,gy,gz,ax,ay,az']
    for t, g, a in [first] + (after[1:] if after[0][0] == t0 else after):
        lines.append('%.3f,%d,%d,%d,%d,%d,%d' % ((t - t0) / 1000, *(round(v * 1000) for v in g),
                                                 *(round(v / 9.80665 * 1000) for v in a)))
    Path(out).write_text('\n'.join(lines) + '\n')
    print('%s: %d rows, t 0..%.1f ms' % (out, len(lines) - 14, (after[-1][0] - t0) / 1000))


def lens_vr(c, out):
    ois = c.ois_rows()
    if ois:
        lines = ['t_ms,frame,shift_x_nm,shift_y_nm']
        for t, k, sx, sy in ois:
            lines.append('%.3f,%d,%.1f,%.1f' % ((t - c.start_of(0)) / 1000, k, sx, sy))
        Path(out).write_text('\n'.join(lines) + '\n')
        print('%s: %d lens OIS rows' % (out, len(lines) - 1))
        return
    lines = ['t_ms,frame,count,flags,inf,inf2,x,y,tx,ty']
    for t, k, count, flags, inf, inf2, *pos in c.vr_rows():
        lines.append('%.3f,%d,%d,0x%02X,0x%02X,0x%02X,' % ((t - c.start_of(0)) / 1000, k, count, flags, inf, inf2)
                     + ','.join('' if v is None else str(v) for v in pos))
    Path(out).write_text('\n'.join(lines) + '\n')
    print('%s: %d lens VR rows' % (out, len(lines) - 1))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('clip')
    p.add_argument('--hide-nctg', metavar='OUT',
                   help='deprecated: a copy without NCTG, only for Gyroflow 1.7.1 and older (telemetry-parser '
                        'before 0c14d5e); newer ones read the clip itself')
    p.add_argument('--gcsv', metavar='OUT')
    p.add_argument('--lens-vr', metavar='OUT')
    p.add_argument('--repair', metavar='OUT')
    p.add_argument('--full-moov', metavar='OUT')
    p.add_argument('--drop-first', type=int, default=0, metavar='N')
    p.add_argument('--focal-mm', type=float)
    p.add_argument('--chunk-starts', action='store_true')
    p.add_argument('--rebase', action='store_true')
    a = p.parse_args()
    c = Clip(a.clip)
    ok = summary(c)
    if a.repair and a.full_moov:
        raise SystemExit('--repair writes the complete moov already')
    if a.full_moov:
        c = copy_full_moov(c, a.full_moov)
        ok = summary(c)
    if a.repair:
        c = repair(c, a.repair, a.drop_first, a.focal_mm, a.chunk_starts, a.rebase)
        ok = summary(c)
    elif a.drop_first or a.focal_mm or a.chunk_starts or a.rebase:
        raise SystemExit('--drop-first / --focal-mm / --chunk-starts / --rebase need --repair')
    if a.hide_nctg:
        print('warning: --hide-nctg is deprecated: telemetry-parser reads the embedded track first since 0c14d5e '
              '(2026-12-02); open the clip itself in a Gyroflow that has it. The copy is for Gyroflow 1.7.1 and '
              'older.', file=sys.stderr)
        hide_nctg(c, a.hide_nctg)
    if a.gcsv:
        gcsv(c, a.gcsv)
    if a.lens_vr:
        lens_vr(c, a.lens_vr)
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
