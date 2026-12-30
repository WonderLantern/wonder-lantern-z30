# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Prototype: the gyro data inside the clip, as a Gyroflow protobuf metadata track.

Usage:
  imu_embedding_proto.py CLIP.MOV CLIP.gcsv OUT.MOV [--mode-c MS] [--hide-nikon]
                          [--focal-mm F] [--exposure-s S] [--lens-profile ID]

Writes a copy of a Z30 clip with one more track: handler 'meta', sample entry
'gpmd', name 'GyroflowTelemetry', one sample per video frame holding a
`gyroflow.proto` `Main` message (telemetry-parser src/gyroflow/gyroflow.proto;
the layout of its gyroflow_proto_inject tool). The first sample also carries the
Header. The camera layout is kept: the original boxes are not moved (the Z30
writes ftyp, moov, a free box and then mdat, so moov is at the start with room
behind it); the samples go into a new mdat appended at the end and the trak is
inserted into moov, taking its bytes from the free box. That is what the firmware
would do after the stock writer has closed the clip.

Timing: the gcsv rows (t in ms from t0) are put on a camera clock
cam_us = t * 1000 + CLOCK_BASE. v6 wrote t0 = stock first frame + 44 ms, so the
stock first frame is at cam(-44 ms). Frame k's capture centre is put at
first + C(mode) + k / record_rate (C from the camera clips of 2026-11-22), and
start_timestamp_us = centre + exposure / 2 - readout / 2, which is what
telemetry-parser turns back into the centre (process_frame: lookup = PTS +
FirstFrameTimestamp - exposure / 2 + readout / 2).

--hide-nikon (deprecated) renames the NCTG box to XCTG in the copy (a test only):
telemetry-parser before 0c14d5e (2026-12-02; Gyroflow 1.7.1) tries its Nikon parser
before GyroflowProtobuf, and that parser claims any file with "Nikon" and "NCTG" in
its first / last 5 MB, so a Z30 clip never reaches the protobuf parser. Since 0c14d5e
GyroflowProtobuf is tried first and the copy needs no NCTG renamed.

Research aid only; the firmware is not changed by it.
"""
import argparse
import shutil
import struct
import subprocess
import sys

CLOCK_BASE = 10_000_000.0         # µs: an arbitrary camera-clock origin
V6_C_MS = 44.0                    # what the v6 gcsv's t0 already contains
SLOT = 1024                       # every sample padded to this size (constant stsz)


# ---- protobuf, by hand (proto3 wire format) --------------------------------------
def varint(v):
    out = bytearray()
    v &= (1 << 64) - 1
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def f_varint(n, v): return varint(n << 3 | 0) + varint(v)
def f_double(n, v): return varint(n << 3 | 1) + struct.pack('<d', v)
def f_float(n, v): return varint(n << 3 | 5) + struct.pack('<f', v)
def f_bytes(n, b): return varint(n << 3 | 2) + varint(len(b)) + b
def f_str(n, s): return f_bytes(n, s.encode())


def header_msg(a):
    cam = (f_str(1, 'Nikon') + f_str(2, 'Z 30') + f_str(4, 'C1.20 Wonder Lantern') + f_str(5, 'Nikon')
           + f_str(6, a['lens_model']) + f_varint(7, 4196) + f_varint(8, 4196)
           + f_varint(9, 5600) + f_varint(10, 3728) + f_float(11, 1.53) + f_str(13, 'XYZ'))
    if a.get('lens_profile'):
        cam += f_str(12, a['lens_profile'])
    clip = (f_varint(1, a['width']) + f_varint(2, a['height']) + f_double(3, a['duration_us'])
            + f_float(4, a['record_fps']) + f_float(5, a['record_fps']) + f_float(6, a['file_fps'])
            + f_varint(8, 200) + f_double(11, a['readout_us']) + f_varint(12, 0))
    return f_bytes(1, cam) + f_bytes(2, clip)


def frame_msg(k, start, end, exposure_us, focal_mm, imu):
    m = f_double(1, start) + f_double(2, end) + f_varint(3, k + 1) + f_double(5, exposure_us)
    # the 16:9 video area of the 5600 x 3728 sensor (EXIF CropHiSpeed: 5600 x 3144 at 0,292), square pixels
    m += f_float(12, 0.0) + f_float(13, 289.0) + f_float(14, 5600.0) + f_float(15, 3150.0)
    m += f_bytes(16, f_float(2, focal_mm))
    for t, g, acc in imu:
        s = f_double(1, t) + f_float(2, g[0]) + f_float(3, g[1]) + f_float(4, g[2])
        s += f_float(5, acc[0]) + f_float(6, acc[1]) + f_float(7, acc[2])
        m += f_bytes(17, s)
    return m


def main_msg(header, frame):
    m = f_str(1, 'GyroflowProtobuf') + f_varint(2, 1)
    if header is not None:
        m += f_bytes(3, header)
    return m + f_bytes(4, frame)


def padded(msg):
    """A message padded to SLOT bytes with an unknown bytes field (number 100), which readers skip."""
    if len(msg) > SLOT - 8:
        raise ValueError(f'sample of {len(msg)} bytes does not fit {SLOT}')
    pad = SLOT - len(msg)
    for n in range(pad, -1, -1):            # field 100 bytes: tag (2) + length varint + n bytes
        f = f_bytes(100, b'\0' * n)
        if len(f) == pad:
            return msg + f
    raise ValueError('cannot pad')


# ---- MOV boxes ----------------------------------------------------------------------
def box(typ, body): return struct.pack('>I4s', 8 + len(body), typ) + body
def fullbox(typ, ver, flags, body): return box(typ, struct.pack('>I', ver << 24 | flags) + body)


def top_boxes(f, size):
    out, pos = [], 0
    while pos + 8 <= size:
        f.seek(pos)
        sz, typ = struct.unpack('>I4s', f.read(8))
        hs = 8
        if sz == 1:
            sz = struct.unpack('>Q', f.read(8))[0]; hs = 16
        if sz == 0:
            sz = size - pos
        out.append((typ, pos, sz, hs))
        pos += sz
    return out


def meta_trak(track_id, timescale, n, delta, chunk_offset, movie_timescale, movie_duration):
    tkhd = fullbox(b'tkhd', 0, 0, struct.pack('>IIIII', 0, 0, track_id, 0, movie_duration) + bytes(8)
                   + struct.pack('>hhhH', 0, 0, 0, 0) + struct.pack('>9I', 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
                   + struct.pack('>II', 0, 0))
    mdhd = fullbox(b'mdhd', 0, 0, struct.pack('>IIII', 0, 0, timescale, n * delta) + struct.pack('>HH', 0x55C4, 0))
    hdlr = fullbox(b'hdlr', 0, 0, struct.pack('>I4s', 0, b'meta') + bytes(12) + b'GyroflowTelemetry\0')
    nmhd = fullbox(b'nmhd', 0, 0, b'')
    dref = fullbox(b'dref', 0, 0, struct.pack('>I', 1) + fullbox(b'url ', 0, 1, b''))
    dinf = box(b'dinf', dref)
    entry = box(b'gpmd', bytes(6) + struct.pack('>H', 1))
    stsd = fullbox(b'stsd', 0, 0, struct.pack('>I', 1) + entry)
    stts = fullbox(b'stts', 0, 0, struct.pack('>III', 1, n, delta))
    stsc = fullbox(b'stsc', 0, 0, struct.pack('>IIII', 1, 1, n, 1))
    stsz = fullbox(b'stsz', 0, 0, struct.pack('>II', SLOT, n))
    co64 = fullbox(b'co64', 0, 0, struct.pack('>IQ', 1, chunk_offset))
    stbl = box(b'stbl', stsd + stts + stsc + stsz + co64)
    minf = box(b'minf', nmhd + dinf + stbl)
    mdia = box(b'mdia', mdhd + hdlr + minf)
    return box(b'trak', tkhd + mdia)


def video_info(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries',
                          'stream=width,height,r_frame_rate,nb_frames,duration', '-of', 'default=nw=1', path],
                         capture_output=True, text=True, check=True).stdout
    kv = dict(line.split('=', 1) for line in out.split())
    num, den = kv['r_frame_rate'].split('/')
    return int(kv['width']), int(kv['height']), int(num) / int(den), int(kv['nb_frames'])


def mode_c(width, record_fps):
    """t0 constant C (ms after the stock first frame), camera clips of 2026-11-22"""
    if width >= 3840:
        return 42.0
    return 35.0 if record_fps < 40 else 22.0 if record_fps < 80 else 17.0


def read_gcsv(path):
    head, rows = {}, []
    for line in open(path, encoding='ascii'):
        line = line.strip()
        if line[:1].isdigit():
            rows.append([float(v) for v in line.split(',')])
        elif ',' in line:
            k, v = line.split(',', 1); head[k] = v
    return head, rows


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('video'); p.add_argument('gcsv'); p.add_argument('out')
    p.add_argument('--speed', type=float, default=1.0, help='slow motion factor (record rate / file rate)')
    p.add_argument('--mode-c', type=float, help='C in ms (default: by mode)')
    p.add_argument('--focal-mm', type=float, default=12.0)
    p.add_argument('--exposure-s', type=float, required=True)
    p.add_argument('--lens-model', default='NIKKOR Z DX 12-28mm f/3.5-5.6 PZ VR')
    p.add_argument('--lens-profile')
    p.add_argument('--hide-nikon', action='store_true',
                   help='deprecated: rename NCTG, only for telemetry-parser before 0c14d5e (Gyroflow 1.7.1)')
    a = p.parse_args()
    if a.hide_nikon:
        print('warning: --hide-nikon is deprecated: telemetry-parser tries GyroflowProtobuf first since 0c14d5e '
              '(2026-12-02)', file=sys.stderr)

    width, height, file_fps, nframes = video_info(a.video)
    record_fps = file_fps * a.speed
    head, rows = read_gcsv(a.gcsv)
    ascale = float(head.get('ascale', '0'))
    readout_us = 21000.0 if width >= 3840 else 9000.0
    exposure_us = a.exposure_s * 1e6
    c = a.mode_c if a.mode_c is not None else mode_c(width, record_fps)
    first_ms = -V6_C_MS                                   # the stock first frame in the gcsv's time
    period_us = 1e6 / record_fps
    imu = [(r[0] * 1000.0 + CLOCK_BASE, (r[1] / 1000.0, r[2] / 1000.0, r[3] / 1000.0),
            tuple(v * ascale * 9.80665 for v in r[4:7]) if len(r) >= 7 else (0.0, 0.0, 0.0)) for r in rows]
    header = header_msg(dict(lens_model=a.lens_model, lens_profile=a.lens_profile, width=width, height=height,
                             duration_us=nframes / file_fps * 1e6, record_fps=record_fps, file_fps=file_fps,
                             readout_us=readout_us))
    samples, j = [], 0
    for k in range(nframes):
        centre = CLOCK_BASE + (first_ms + c) * 1000.0 + k * period_us
        start = centre + exposure_us / 2 - readout_us / 2
        end = start + readout_us
        lo, hi = centre - period_us / 2, centre + period_us / 2
        while j < len(imu) and imu[j][0] < lo:
            j += 1
        mine, i = [], j
        while i < len(imu) and imu[i][0] < hi:
            mine.append(imu[i]); i += 1
        msg = main_msg(header if k == 0 else None, frame_msg(k, start, end, exposure_us, a.focal_mm, mine))
        samples.append(padded(msg))

    shutil.copyfile(a.video, a.out)
    with open(a.out, 'r+b') as f:
        f.seek(0, 2); size = f.tell()
        tops = top_boxes(f, size)
        names = [t for t, *_ in tops]
        im = names.index(b'moov'); typ, mpos, msz, mhs = tops[im]
        if im + 1 >= len(tops) or tops[im + 1][0] != b'free':
            raise SystemExit('expected moov followed by free (the Z30 layout)')
        _, fpos, fsz, _ = tops[im + 1]
        f.seek(mpos); moov = bytearray(f.read(msz))
        # mvhd: timescale, duration, next_track_ID
        i = moov.index(b'mvhd') - 4
        ver = moov[i + 8]
        if ver != 0:
            raise SystemExit('mvhd version 1 not handled')
        ts, dur = struct.unpack_from('>II', moov, i + 20)
        next_id = struct.unpack_from('>I', moov, i + 104)[0]
        data_off = size + 16                               # the new mdat (64-bit header) at the end
        trak = meta_trak(next_id, 1_000_000, nframes, round(1e6 / file_fps), data_off, ts, dur)
        if len(trak) + 8 > fsz:
            raise SystemExit(f'trak of {len(trak)} bytes does not fit the free box ({fsz})')
        struct.pack_into('>I', moov, i + 104, next_id + 1)
        new_moov = moov + trak
        struct.pack_into('>I', new_moov, 0, len(new_moov))
        new_free = box(b'free', bytes(fsz - len(trak) - 8))
        if a.hide_nikon:
            k = new_moov.find(b'NCTG')
            if k >= 0:
                new_moov[k:k + 4] = b'XCTG'
        f.seek(mpos); f.write(new_moov); f.write(new_free)
        f.seek(size)
        body = b''.join(samples)
        f.write(struct.pack('>I4sQ', 1, b'mdat', 16 + len(body))); f.write(body)
    sizes = [len(s) for s in samples]
    print('%s: %d frames %.3f fps (record %.3f), %d IMU rows, C %.1f ms, trak %d B, data %d B, slot %d B; hide_nikon %s'
          % (a.out, nframes, file_fps, record_fps, len(imu), c, len(trak), len(body), SLOT, a.hide_nikon))


if __name__ == '__main__':
    main()
