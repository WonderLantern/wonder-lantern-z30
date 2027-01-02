# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 everburstSun
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn check of the imu-embedding built-in payload on a real built EG image.

Usage: imu_embedding_emulate.py EG.bin [--keep DIR] [--real-clip CLIP.MOV]
EG.bin is a build with the imu-embedding preset (never together with gyro-evr).
--keep DIR saves the embedded clips of scenario 2 / 3 / 4 there (for telemetry-parser).
--real-clip: only this: a camera clip (1080p 29.97) is what the stock writer leaves,
the camera model delivers exactly its number of frames, and the firmware embeds into
it; with --keep the result is saved for ffprobe / telemetry-parser / Gyroflow.

The camera, as the module sees it:
  * the movie writer by its RAM state only (S[0] open files, S[1] newest id,
    ctx(id) + 0x64 path), the transitions of research/imu_embedding/imu_embedding_movfs.py;
    at the stop it finalises the clip (the file gets its content: a Z30-like
    ftyp / moov (mvhd, tmcd, vide and soun traks, udta with NCTG) / free / mdat)
    and renames DSC_nnnn.~OV to .MOV a little later;
  * the movie pipeline's frames, run through the patched site 0x1015E6E4 (the
    frame hook stub: the stock call, stubbed, then the module's imu_frame_hook). The
    stub does what 0x102872F8 does with the recorded-frame counter REC_COUNT
    (0xC18C9D80): +1 for each of the clip's frames, the first-frame metadata copy at
    count 1. As on the camera (2026-11-22) the routine runs at the display rate:
    one counted frame per 1 / 2 / 4 video frames (30p / 60p / 120p and slow motion),
    frames before and after the clip pass uncounted, and each frame has its time
    (+0x1758), exposure (+0x2B00, 192 * log2(1 / s): the next frame's, camera
    DSC_8239) and focal length (+0x2484 /
    +0x2488, 0.1 mm rational; +0x258A 0; the live one at LIVE_FOCAL);
    live-view frames between clips too;
  * the IMU model of research/evr/emulate_builtin.py (FIFO of 8-byte gyro packets)
    with the bias and start-up transient of the first camera clip (DSC_8129,
    2026-11-21: 15.5 / 29.6 / -19.6 deg/s, 4 odd samples after a FIFO flush);
  * the card: files behind the stock file service calls the module makes (open with
    flags 0 / 2 / 0x301, read, write, 64-bit seek, close, remove) and the settings
    wrappers WL-GYROZ.CFG goes through;
  * the data cache over the pool (where the module's buffers are), write-back and
    without evictions: the emulator's memory is what the CPU sees, a shadow is RAM.
    Card writes (DMA) take RAM; op 1 of 0x10035AAC (clean) puts the CPU's lines in
    RAM, op 2 (invalidate) drops them. A card read (DMA) puts the data in RAM only:
    the CPU keeps seeing its lines until it invalidates them, and lines it writes
    afterwards are dirty and go back over the data at the next clean. A read into
    lines the CPU had written and not cleaned is recorded as a violation (they could
    be written back over it). The first build failed this way on the camera
    (DSC_8157: the first sample of every 32 KB copy chunk). (Unicorn memory hooks are
    not used: with them, Thumb IT blocks went wrong.)
Every embedded clip is parsed back: the stock file byte for byte, then an mdat
and a second moov holding only the new trak (meta handler, "GyroflowTelemetry",
gpmd, one sample per video frame, constant size, co64 to the new mdat); the
camera's own MOV reader (0x10301510, imu_embedding_camreader.py) still takes the
clip; every sample decoded as gyroflow.proto: Main magic / version,
Header in the first, frame number, first / last row readout = frame k's capture
time + one capture period + a delay per frame size (11 ms 1080p, 18.6 ms 4K) -/+
readout / 2 (microseconds from the clip's first frame), exposure time (the previous
frame's +0x2B00, else the clip's ExposureTime tag), crop, focal length, and IMU samples
(same time line, gyro deg/s minus the clip bias, accel m/s^2) inside the frame's interval.

 1. No clip: never started, no I2C; live-view frames pass the patched site to the
    stock call only; a block published in AUTO_CELL whose module has not been
    entered (run handler slot 0) is not called.
 2. A clip (1080p 29.97, 12 mm, e-VR off, no WL-GYROZ.CFG) starts the module:
    every frame has its sample, still start -> clip bias, yaw 8 deg/s; the temp
    file DSC_0001.~GY goes once the track is in; WL-GLOG-DSC_0001.TXT (WL-GLOG 3); the gyro
    goes idle, the bias is kept in WL-GYROZ.CFG. 2b: frames before the module ran
    are put back from the stock first-frame copy.
 3. 4K 25p with a zoom (12 -> 28 mm per frame), the shutter 1/25 -> 1/100 s per frame and
    a roll; 3b hand-held start (stillest window), with WL-GYROZ.CFG (card bias); 3c focal
    length and 3e exposure from the clip's tags (no live value, or one that is not the
    tag's), or none.
 4. 1080p 59.94, 119.88, and slow motion (119.88 captured, 29.97 file).
 5. The next clip starts while the last one is embedded on a slow card: its frames
    wait in the ring, sample k is still frame k.
 6. A 4 GB split: both parts get their track after the stop (part 1 waits).
 7. A stale path in a reused writer slot for one tick opens nothing.
 8. Failures: temp file refused, a temp write failing mid-clip (the rest gets
    samples without IMU data, at the right times), a clip that never appears
    (clip_not_found after 20 s, temp kept), a free box too small and a moov at the
    end (embedded), a second moov already there and a box past the file's end
    (clip untouched, temp kept); a 4K MP4, the e-VR sites stock. 8g: a write to the
    clip failing part way (the card full at points from the mdat header to the
    second moov, or a write that writes nothing): what went in behind the stock
    part is one free box to the end of the file, the stock part is untouched.
 11. Power cut during the embed, at each of its writes to the clip in turn, on a
    card that (like the camera's, v6 battery test 2026-11-22) records a file's size
    only when it is closed: the embed writes only behind the stock file and closes once,
    so the clip left behind is the stock one.
 9. Stalls (camera DSC_8132 / DSC_8140): a temp write blocking 0.6 s loses nothing,
    1.6 s overflows the FIFO (newest 1.275 s kept); failed FIFO / count / stock
    reads lose nothing; a rewritten gyro set-up is redone; a stock-side pause and a
    1000 ms I2C transfer are reported.
 12. Lens VR state (features/gyro/lens_vr.py): the model's lens sends a status every 8 ms in
    every scenario here, and every clip's track must hold what it sent, in time order, in the
    right frame. 12 itself: a status per 33 ms (each once), no lens or a kind without it (nothing
    written), a status that changes while it is read (read again), 24p to 120p.
The deepest IMU-task stack the module used is printed (the embed runs there).
Nothing is a camera result.
"""
import bisect, importlib.util, math, struct, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'src'))
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm_const import *
from z30_extensions.features.gyro import builtin as evr_builtin, imu_embedding, lens_vr
from z30_extensions.features.modules import evr_hook, imu_hook
from z30_extensions.features.gyro.payload import CODE, FRAME_HOOK

sys.path.insert(0, str(Path(__file__).resolve().parent))
import imu_embedding_camreader as CAM                     # noqa: E402  (the stock MOV reader, 0x10301510)
_spec = importlib.util.spec_from_file_location('emulate_builtin', ROOT / 'research' / 'evr' / 'emulate_builtin.py')
EB = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(EB)
Imu, STOCK_REGS, BASE = EB.Imu, EB.STOCK_REGS, EB.BASE
STACK, POOL = 0x2000F000, 0xC4000000
LIVE_FOCAL = 0xC2016DE4        # the focal length the screen shows (0.1 mm): 0xC2016A68 + 0x37C
FRAME_CTX, FRAME_META, FRAME_SP = 0x20013000, 0x20014000, 0x2001F000
PAINT_LO, PAINT_HI = 0x20005000, STACK - 0x1000   # the IMU task's stack, painted
S = 0xC1F4A178                 # stock: event object 0xC1F4A138 + 0x40 (0x102CAFD8)
OK = 0x04370080                 # settings wrapper success code
GZ = 'A:\\WL-GYROZ.CFG'
DIAG_ON = 'A:\\WL-GLOG.ON'
CHOICE_FN = [None]


def glog_path(rig, name=None):
    """A:\\WL-GLOG-DSC_nnnn.TXT of that clip (one per clip), else the newest one"""
    assert 'A:\\WL-GLOG.TXT' not in rig.card, 'one report per clip'
    if name:
        return 'A:\\WL-GLOG-%s.TXT' % name
    return [k for k in rig.card if k.startswith('A:\\WL-GLOG-')][-1]
FOLDER = 'A:\\DCIM\\100NZ30\\'
CAM_BIAS = (1015, 1939, -1284)  # LSB = 15.5 / 29.6 / -19.6 deg/s (DSC_8129 still part)
CAM_TRANSIENT = ((-144, -2161, -635), (-85, -1356, -65), (26, 177, -39), (0, -7, 85))   # its first 4 rows
PERIODIC = 0xC1D412A8           # stock IMU task periodic callbacks: 3 x {fn, interval, counter}
FF_COPY = 0xC2908B40            # 0x102872F8's copy of the first recorded frame's metadata
REC_COUNT = 0xC18C9D80          # 0x102872F8's count of the clip's frames
ZF_OPEN, ZF_READ, ZF_WRITE, ZF_SEEK, ZF_CLOSE, ZF_REMOVE = (0x102C89C4, 0x102C8A3A, 0x102C8A6A, 0x102C8AC6,
                                                            0x102C89EE, 0x102C8B4A)
SITE, RESUME, THUNK = imu_embedding.FRAME_SITE, imu_embedding.FRAME_RESUME, imu_embedding.FRAME_ROUTINE
LIVE_US = 33367                 # live-view frames between clips
PRE_FRAMES, POST_FRAMES = 4, 19 # recorded frames before / after the file's (camera, DSC_8157)
POOL_SIZE = 0x800000
JITTER = (0, 37, -21, 12, -40, 25, -8, 31, -33, 4)   # us on the frame times
ACC_SCALE = 9.80665 / 8192      # the model's ACCEL_CONFIG0 0x46: +-4 g
SRC = dict(none=0, session=1, card=2, clip_still=3, clip_moving=4)


class PowerCut(Exception):
    """The battery came out (scenario 11)."""


def lens_packet(n, active=True):
    """the model lens's n-th status: active VR (0xDF=0x31, valid positions) or VR off (0xDF=0x70, tx/ty invalid)"""
    p = bytearray((n * 3 + k) & 0xFF for k in range(lens_vr.STATUS_LENGTH))
    p[0xDF] = 0x31 if active else 0x70
    p[0xF1] = n // 50 & 0xFF; p[0xF2] = 0x10 * (1 + n // 40 % 3) + n // 30 % 4; p[0xF3] = 0x21
    if active:
        struct.pack_into('<6h', p, 0xF5, *(int(a * math.sin(n / b)) for a, b in
                                           ((900, 9), (-700, 7), (30, 5), (40, 6), (20000, 11), (-20000, 13))))
    else:
        struct.pack_into('<6h', p, 0xF5, 0, 0, 30, 40, -32768, -32768)
    return bytes(p)


def expected_ois(p):
    """(shift_x_nm, shift_y_nm) that build_slot emits for an active lens status packet."""
    x, y = struct.unpack_from('<2h', p, 0xF5)
    return (float(-x * 1000) if x else 0.0, float(y * 1000))


class CamImu(Imu):
    """emulate_builtin's IMU with the camera's bias and start-up transient."""
    def __init__(s):
        super().__init__(); s.bias = CAM_BIAS; s.transient = 0; s.wobble = 0; s.ms = 0; s.rem = 0
    def write(s, reg, v):
        if reg == 0x4B and v & 2: s.transient = len(CAM_TRANSIENT)
        super().write(reg, v)
    def tick(s, ms):
        if not (s.r[0x4E] & 0x0C and s.r[0x5F] & 2 and s.r[0x16] == 0x40): s.rem = 0; return
        step = {0x07: 5, 0x08: 10}.get(s.r[0x4F] & 0x0F, 2)
        s.rem += ms                            # keep the remainder: I2C time arrives 1 ms at a time
        n, s.rem = divmod(s.rem, step)
        for _ in range(n):
            s.ms += step
            rate = s.rate
            if s.wobble:                       # hand-held: +-wobble deg/s, sign flips every 100 ms
                w = int(s.wobble * 65.5) * (1 if (s.ms // 100) % 2 else -1)
                rate = (rate[0] + w, rate[1] - w, rate[2] + w)
            v = [a + b for a, b in zip(rate, s.bias)]
            if s.transient:
                v = [a + b for a, b in zip(v, CAM_TRANSIENT[len(CAM_TRANSIENT) - s.transient])]
                s.transient -= 1
            s.fifo += bytes([0x20]) + struct.pack('<3h', *v) + b'\x19'
        del s.fifo[:max(0, len(s.fifo) - 2048)]


def card_bias(b):
    return {GZ: struct.pack('<I3iI', 0x315A4757, *b, ~(0x315A4757 ^ (b[0] & 0xFFFFFFFF) ^ (b[1] & 0xFFFFFFFF)
                                                         ^ (b[2] & 0xFFFFFFFF)) & 0xFFFFFFFF)}


CAM_BIAS_MDPS = tuple(round(v * 2000 / 131) for v in CAM_BIAS)


# ---- clips as the Z30 writes them ---------------------------------------------------
def box(typ, body): return struct.pack('>I4s', 8 + len(body), typ) + body
def fullbox(typ, ver, flags, body): return box(typ, struct.pack('>I', ver << 24 | flags) + body)


def file_rate(fps):
    """(timescale, frame duration) of the file's video track"""
    n = fps * 1.001
    if abs(n - round(n)) < 0.01:
        return round(n) * 1000, 1001
    return round(fps) * 1000, 1000


def tv_us(tv):
    """the frame metadata's exposure (+0x2B00, 192 * log2(1 / s)) in us; 0 for 0"""
    return round(1e6 * 2 ** (-tv / 192)) if tv else 0


def tv_tag(tv):
    """the ExposureTime tag the camera would write for it (rational seconds)"""
    return (1, round(2 ** (tv / 192))) if tv else None


def nctg(focal_mm, exposure=(10, 500)):
    """udta / NCDT / NCHD, NCTG as the camera writes them: tagged entries (tag, type, count, data),
    the ExposureTime 0x0110829A and FocalLength 0x0110920A (rational, the first frame's) among them"""
    ents = struct.pack('>IHH', 1, 2, 18) + b'Nikon'.ljust(18, b'\0') + struct.pack('>IHH', 2, 2, 16) + b'NIKON Z 30'.ljust(16, b'\0')
    ents += struct.pack('>IHH', 0x13, 4, 2) + struct.pack('>II', 1, 2)
    if exposure is not None:
        ents += struct.pack('>IHHII', 0x0110829A, 5, 1, *exposure)
    if focal_mm is not None:
        ents += struct.pack('>IHHII', 0x0110920A, 5, 1, round(focal_mm * 10), 10)
    ents += struct.pack('>IHH', 0x0110A434, 2, 6) + b'Lens\0\0'
    return box(b'udta', box(b'NCDT', box(b'NCHD', bytes(10)) + box(b'NCTG', ents)))


def nctg_exposure(data):
    """(num, den) of a clip's ExposureTime tag, or None"""
    i = data.find(b'NCTG')
    if i < 0: return None
    end = i - 4 + struct.unpack('>I', data[i - 4:i])[0]; at = i + 4
    while at + 8 <= end:
        tag, typ, cnt = struct.unpack('>IHH', data[at:at + 8])
        unit = 2 if typ in (3, 8) else 4 if typ in (4, 9) else 8 if typ in (5, 10) else 1
        if tag == 0x0110829A and typ == 5:
            return struct.unpack('>II', data[at + 8:at + 16])
        at += 8 + unit * cnt
    return None


def frame_height(width): return {3840: 2160, 3072: 2048}.get(width, 1080)


def z30_mov(nf, fps, width, free=0x10000, moov_last=False, focal=12.0, exposure=(10, 500)):
    """ftyp, moov (mvhd, tmcd / vide / soun traks, udta / NCDT / NCTG), free, mdat of nf 64-byte frames"""
    vts, vd = file_rate(fps)
    height = frame_height(width)
    dur = nf * vd
    matrix = struct.pack('>9I', 0x10000, 0, 0, 0, 0x10000, 0, 0, 0, 0x40000000)
    ftyp = box(b'ftyp', b'qt  ' + bytes(4) + b'qt  niko')

    def trak(tid, kind, sub, n, delta, sizes, off, w=0, h=0):
        tkhd = fullbox(b'tkhd', 0, 0xF, struct.pack('>5I', 0, 0, tid, 0, dur) + bytes(8) + bytes(8) + matrix
                       + struct.pack('>II', w << 16, h << 16))
        mdhd = fullbox(b'mdhd', 0, 0, struct.pack('>4IHH', 0, 0, vts, n * delta, 0, 0))
        hdlr = fullbox(b'hdlr', 0, 0, b'mhlr' + kind + bytes(12) + bytes([len(sub)]) + sub)
        head = {b'vide': fullbox(b'vmhd', 0, 1, bytes(8)), b'soun': fullbox(b'smhd', 0, 0, bytes(4)),
                b'tmcd': box(b'gmhd', b'')}[kind]
        dinf = box(b'dinf', fullbox(b'dref', 0, 0, struct.pack('>I', 1) + fullbox(b'alis', 0, 1, b'')))
        stsd = fullbox(b'stsd', 0, 0, struct.pack('>I', 1) + box({b'vide': b'avc1', b'soun': b'lpcm', b'tmcd': b'tmcd'}[kind],
                                                                bytes(6) + struct.pack('>H', 1) + bytes(24)))
        stts = fullbox(b'stts', 0, 0, struct.pack('>3I', 1, n, delta))
        stsc = fullbox(b'stsc', 0, 0, struct.pack('>4I', 1, 1, n, 1))
        stsz = fullbox(b'stsz', 0, 0, struct.pack('>II', 0, n) + b''.join(struct.pack('>I', z) for z in sizes))
        co64 = fullbox(b'co64', 0, 0, struct.pack('>IQ', 1, off))
        minf = box(b'minf', head + box(b'hdlr', bytes(4) + b'dhlralis' + bytes(13)) + dinf
                   + box(b'stbl', stsd + stts + stsc + stsz + co64))
        return box(b'trak', tkhd + box(b'mdia', mdhd + hdlr + minf))

    def moov(off):
        mvhd = fullbox(b'mvhd', 0, 0, struct.pack('>4IIH', 0, 0, vts, dur, 0x10000, 0x100) + bytes(10) + matrix
                       + bytes(24) + struct.pack('>I', 4))
        assert len(mvhd) == 108
        udta = nctg(focal, exposure)
        return box(b'moov', mvhd + trak(1, b'tmcd', b'TimeCodeHandler', 1, dur, [4], off)
                   + trak(2, b'vide', b'VideoHandler', nf, vd, [64] * nf, off + 4, width, height)
                   + trak(3, b'soun', b'SoundHandler', nf, vd, [8] * nf, off + 4 + 64 * nf) + udta)

    body = bytes(4) + b''.join(bytes([k & 0xFF]) * 64 for k in range(nf)) + bytes(8 * nf)
    mdat_len = 8 + len(body)
    fr = box(b'free', bytes(free - 8))
    if moov_last:
        off = len(ftyp) + len(fr) + 8
        return ftyp + fr + box(b'mdat', body) + moov(off)
    off = len(ftyp) + len(moov(0)) + len(fr) + 8
    out = ftyp + moov(off) + fr + box(b'mdat', body)
    assert len(out) == off - 8 + mdat_len
    return out


def boxes(data, start, end):
    out, at = [], start
    while at + 8 <= end:
        size, typ = struct.unpack_from('>I4s', data, at); hs = 8
        if size == 1:
            size = struct.unpack_from('>Q', data, at + 8)[0]; hs = 16
        assert size >= hs and at + size <= end, (typ, at, size, end)
        out.append((typ, at, size, hs)); at += size
    assert at == end, (at, end)
    return out


def child(data, parent, typ, skip=0):
    _, at, size, hs = parent
    kids = boxes(data, at + hs + skip, at + size)
    found = [b for b in kids if b[0] == typ]
    assert len(found) == 1, (typ, [b[0] for b in kids])
    return found[0]


def body(data, b): return data[b[1] + b[3]:b[1] + b[2]]


# ---- gyroflow.proto, decoded by hand ------------------------------------------------
def pb(buf):
    """proto3 wire format -> [(field, value)] (varint int, fixed64 double, fixed32 float, bytes)"""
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
            n = var(); out.append((f, bytes(buf[i:i + n]))); i += n
        else:
            raise AssertionError(('wire type', w))
    assert i == len(buf), (i, len(buf))
    return out


def decode_sample(buf):
    """Main, as the camera writes it: Header (frame 0), FrameMetadata, lens VR rows, padding"""
    m = pb(buf)
    assert m[0] == (1, b'GyroflowProtobuf') and m[1] == (2, 1), m[:2]
    assert m[-1][0] == 100 and not any(m[-1][1]), 'padding: an unknown bytes field of zeros, last'
    out = dict(header=None, vr=[])
    for f, v in m[2:-1]:
        if f == 3:
            out['header'] = {k: dict(pb(x)) for k, x in pb(v)}
        elif f == 4:
            fr = dict(imu=[], ois=[])
            for g, x in pb(v):
                if g == 16: fr['focal'] = dict(pb(x))[2]
                elif g == 17:
                    smp = dict(pb(x)); fr['imu'].append((smp[1], (smp[2], smp[3], smp[4]), (smp[5], smp[6], smp[7])))
                elif g == 19:
                    o = dict(pb(x)); fr['ois'].append((o[1], o[2], o[3]))
                else: fr[g] = x
            out['frame'] = fr
        elif f == 101:
            assert len(v) == 16
            out['vr'].append((struct.unpack_from('<i', v)[0], v[7], v[4:7] + v[8:]))   # us from start, count, bytes
        else:
            raise AssertionError(('field', f))
    return out


class Track:
    """The embedded clip: the original file byte for byte, then an mdat of the
    samples and a second moov (the clip's boxes up to udta, then the new trak); the track, its samples."""
    def __init__(s, data, orig):
        data = bytes(data)
        assert data[:len(orig)] == bytes(orig), 'every byte of the stock file is kept'
        top = boxes(data, len(orig), len(data))
        assert [b[0] for b in top] == [b'mdat', b'moov'], [b[0] for b in top]
        mdat, moov2 = top
        otop = boxes(orig, 0, len(orig))
        omoov = [b for b in otop if b[0] == b'moov'][0]
        nid = omoov[1] + 8 + 104
        s.next_id = struct.unpack_from('>I', orig, nid)[0]
        kids = boxes(data, moov2[1] + 8, moov2[1] + moov2[2])
        own = []
        for b in boxes(orig, omoov[1] + 8, omoov[1] + omoov[2]):
            if b[0] == b'udta': break
            own.append(b)
        same = bytearray(orig[omoov[1] + 8:own[-1][1] + own[-1][2]])
        struct.pack_into('>I', same, 104, s.next_id + 1)
        assert [b[0] for b in kids] == [b[0] for b in own] + [b'trak'], kids
        t = kids[-1]
        s.trak_len = t[2]
        assert data[moov2[1] + 8:t[1]] == same, 'the clip\'s own tracks, for players that take the last moov'
        assert moov2[2] == 8 + len(same) + t[2] and moov2[1] + moov2[2] == len(data)
        tkhd = body(data, child(data, t, b'tkhd'))
        assert struct.unpack_from('>I', tkhd, 12)[0] == s.next_id
        mdia = child(data, t, b'mdia')
        s.vts, mdur = struct.unpack_from('>II', body(data, child(data, mdia, b'mdhd')), 12)
        hd = body(data, child(data, mdia, b'hdlr'))
        assert hd[8:12] == b'meta' and hd[24:] == b'GyroflowTelemetry\0', hd
        minf = child(data, mdia, b'minf')
        assert body(data, child(data, minf, b'nmhd')) == bytes(4)
        assert body(data, child(data, minf, b'dinf')) == fullbox(b'dref', 0, 0, struct.pack('>I', 1) + fullbox(b'url ', 0, 1, b''))
        stbl = child(data, minf, b'stbl')
        assert body(data, child(data, stbl, b'stsd')) == struct.pack('>II', 0, 1) + box(b'gpmd', bytes(6) + struct.pack('>H', 1))
        n1, s.nf, s.vdelta = struct.unpack('>3I', body(data, child(data, stbl, b'stts'))[4:])
        assert n1 == 1 and mdur == s.nf * s.vdelta
        assert body(data, child(data, stbl, b'stsc'))[4:] == struct.pack('>4I', 1, 1, s.nf, 1)
        s.slot, n = struct.unpack('>II', body(data, child(data, stbl, b'stsz'))[4:])
        assert n == s.nf
        n, off = struct.unpack('>IQ', body(data, child(data, stbl, b'co64'))[4:])
        assert n == 1 and off == len(orig) + 16 and mdat[1] == len(orig) and mdat[3] == 16
        assert mdat[2] == 16 + s.nf * s.slot, (mdat[2], s.nf, s.slot)
        s.samples = [decode_sample(data[off + k * s.slot:off + (k + 1) * s.slot]) for k in range(s.nf)]
        assert s.samples[0]['header'] and not any(x['header'] for x in s.samples[1:])
        assert [x['frame'][3] for x in s.samples] == list(range(1, s.nf + 1))
        s.header = s.samples[0]['header']
        s.frames = [x['frame'] for x in s.samples]
        s.ois = [x['frame']['ois'] for x in s.samples]
        s.vr = [[(x['frame'][1] + dt, n, b) for dt, n, b in x['vr']] for x in s.samples]


# ---- the rig ----------------------------------------------------------------------
class Rig:
    def __init__(s, img, card=None, refuse=(), fail_write=None, write_stall=None, diag=True, full=None,
                 choice_fn=None, choice=0x103):
        s.img = img
        s.choice_fn = (CHOICE_FN[0] if choice_fn is None else choice_fn)
        s.choice = [choice]
        u = s.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(BASE, (len(img) + 0xFFFF) & ~0xFFFF); u.mem_write(BASE, img)
        for a, n in ((0xC1807000, 0x1000), (0xC1810000, 0x1000), (0xC1832000, 0x1000), (0xC2A01000, 0x1000),
                     (0xC2ABC000, 0x1000), (0xC18EB000, 0x1000), (0xC2A1C000, 0x1000), (0xC8759000, 0x1000),
                     (0xC1F4A000, 0x2000), (0xC1F69000, 0x1000), (0xC1D41000, 0x1000), (0xC18C9000, 0x1000),
                     (0xC2908000, 0x4000), (0xC2016000, 0x1000), (0xC28E0000, 0x5000), (0x20000000, 0x20000), (POOL, 0x800000)):
            u.mem_map(a, n)
        u.mem_write(0xC1807DDC + 0x2C, struct.pack('<I', 0x30001))
        u.mem_write(0xC1807DDC + 4, struct.pack('<I', 0xC1807100)); u.mem_write(0xC1807100 + 0x1A8, struct.pack('<I', 0xC8759400))
        u.mem_write(0xC8759420, struct.pack('<I', 50))
        u.mem_write(0xC2ABC8B8, struct.pack('<6I', 1, 1, 0, 0, 0, 3)); u.mem_write(0xC18EB038, struct.pack('<I', 2))
        u.mem_write(0xC2A1C7F0, struct.pack('<I', 0x100527A8))
        u.mem_write(PAINT_LO, b'\xA5' * (PAINT_HI - PAINT_LO))
        u.mem_write(FRAME_META, b'\x01'); u.mem_write(FRAME_CTX + 0x144, struct.pack('<I', FRAME_META))
        s.lens = (0, 8000)     # lens kind, us between its statuses
        s.lens_active = True   # 0xDF bit 0 set and tx/ty valid
        s.lens_dup = 1         # repeat each (x,y,tx,ty) for this many status packets
        s.lens_static = False  # constant active VR position (exercises heartbeat)
        s.rec_step = 1         # REC_COUNT increment per display VSYNC (real Z30: 1 at 24-30p, 2 at 60p, 4 at 120p)
        s.imu = CamImu(); s.t = [5_000_000]; s.st = dict(opened=0, xfers=0, allocs=[], cleans=0)
        s.other_fs = 0
        s.card = {k: bytearray(v) for k, v in (card or {}).items()}
        if diag: s.card[DIAG_ON] = bytearray()     # the card's switch for the diagnostics file
        s.paths = {}; s.fds = {}; s.next_fd = 100; s.closed = []; s.writes = 0; s.wrote = {}
        s.opens = []; s.removed = []
        s.refuse, s.fail_write, s.write_stall = tuple(refuse), fail_write, dict(write_stall or {})
        # (extension, n): the card fills up n bytes past the length a file of that extension had when it was
        # opened for update; a write past it is cut short (the bytes that fit, their count, a failure), one over
        # bytes already in the file needs no new cluster and goes in
        s.full = full
        s.fail_reads = {}             # I2C register -> number of reads that fail
        s.fail_writes = {}            # I2C register -> number of writes that fail (the register keeps its value)
        s.slow_reads = {}             # I2C register -> [ms, ...]: the stock 1000 ms completion timeout, then a good retry
        s.max_fifo_rx = 0             # longest FIFO data transfer
        s.acc = (130, -8190, 410)     # the stock accel read (LSB, ACCEL_CONFIG0 0x46: +-4 g)
        s.cleans = []; s.buf_of = {}  # cache cleans (addr, len); last write buffer of each file
        s.events = []; s.rec = None; s.live_next = s.t[0]; s.count_this = False; s.thunk = []; s.frames_seen = 0
        s.free_size = 0x10000; s.moov_last = False
        s.tail = b''                  # bytes after the stock file's boxes (failure scenarios)
        s.committed = {}              # path -> size the directory entry holds (set when a file is closed)
        s.ram = bytearray(POOL_SIZE)  # the pool as RAM holds it (what DMA sees)
        s.stale = {}                  # pool line -> what the CPU saw when a card read went under it
        s.dirty_reads = []            # card reads into lines the CPU had written and not cleaned
        s.cut = None                  # (extension, n): power goes at that write
        s.on_write = {}               # (extension, n): called at that write (the camera starts a clip)
        # stock IMU module RAM: periodic callback slot 2 (0x1022FCD6 registers 0x1022C4B9 every 200 ms),
        # orientation from 0x1021B5F6: [IMU_ROOT+0xC] != 1 -> switch on [0xC1D41550], 1 -> 0 (level)
        u.mem_write(PERIODIC + 24, struct.pack('<3I', 0x1022C4B9, 200, 0)); s.orient(1)
        heap = [POOL]
        def r(n): return u.reg_read((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)[n])
        def ret(uc, v): uc.reg_write(UC_ARM_REG_R0, v & 0xFFFFFFFF); uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
        def cstr(a): return bytes(u.mem_read(a, 64)).split(b'\0')[0].decode()
        st, imu, t = s.st, s.imu, s.t
        s.i2c_us = 0
        def i2c_time():                        # 0.2 ms per transfer; the sensor keeps sampling meanwhile
            t[0] += 200; s.i2c_us += 200
            while s.i2c_us >= 1000: s.i2c_us -= 1000; imu.tick(1)
        def stub(uc, addr, size, _):
            if addr == 0x101D8300: uc.mem_write(r(0), struct.pack('<Q', t[0])); t[0] += 1; ret(uc, 0)
            elif addr == 0x10211F4C:
                n = (r(0) + 63) & ~63
                if heap[0] + n > POOL + 0x800000: ret(uc, 0); return
                a = heap[0]; heap[0] += n; st['allocs'].append((a, r(0))); ret(uc, a)
            elif addr == 0x101DCFE4: assert not st['opened']; st['opened'] = 1; ret(uc, 0)
            elif addr == 0x101DD026: st['opened'] = 0; ret(uc, 0)
            elif addr == 0x101DD060:
                st['xfers'] += 1; assert st['opened']
                op, _, a, tx, rx, txn, rxn = struct.unpack('<BBHIIII', uc.mem_read(r(1), 20))
                d = bytes(uc.mem_read(tx, txn))
                if rxn and s.fail_reads.get(d[0]):
                    s.fail_reads[d[0]] -= 1; i2c_time(); ret(uc, 1); return
                if not rxn and s.fail_writes.get(d[0]):
                    s.fail_writes[d[0]] -= 1; i2c_time(); ret(uc, 1); return
                if rxn and s.slow_reads.get(d[0]):
                    ms = s.slow_reads[d[0]].pop(0); t[0] += ms * 1000; imu.tick(ms)
                if rxn and d[0] == 0x30: s.max_fifo_rx = max(s.max_fifo_rx, rxn)
                if rxn: uc.mem_write(rx, imu.read(d[0], rxn))
                else: imu.write(d[0], d[1])
                i2c_time(); ret(uc, 0)
            elif addr == 0x1021BC38:                    # stock accel read into [IMU_ROOT+4] + 0x22
                if st.get('stock', 1) == 1: uc.mem_write(0xC1807100 + 0x22, struct.pack('<3h', *s.acc))
                ret(uc, st.get('stock', 1))
            elif addr in (0x10204B0C, 0x10204B7C):      # native zero-drift record cache operations
                assert r(0) % 64 == 0 and r(1) == 64
                s.cache_op(r(0), r(1), 1)
                if addr == 0x10204B7C: s.cache_op(r(0), r(1), 2)
                ret(uc, 0)
            elif addr == 0x10035AAC:                    # shared cache service: op 1 clean, op 2 invalidate
                a, n, op = r(0), r(1), r(2)
                if op == 1: st['cleans'] += 1; s.cleans.append((a, n))
                s.cache_op(a, n, op)
                uc.reg_write(UC_ARM_REG_R0, 1); uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))
            elif addr == 0x100BD46A: ret(uc, 0)
            elif addr == THUNK:                         # the stock per-frame routine (0x102872F8)
                s.thunk.append(r(0))
                meta = s.cell(r(0) + 0x144)
                if s.count_this:                        # a frame of the clip: counted, the first one copied
                    prev = s.cell(REC_COUNT)
                    n = prev + (1 if prev == 0 else s.rec_step)
                    s.wr(REC_COUNT, n)
                    if n == 1: uc.mem_write(FF_COPY, bytes(uc.mem_read(meta, 0x2D48)))
                ret(uc, 0x5A5A)
            # ---- WL-GYROZ.CFG: the stock settings-file wrappers ----
            elif addr == 0x1033829E:                    # init(st, path): keeps the pointer
                s.paths[r(0)] = cstr(r(1)); ret(uc, 0)
            elif addr == 0x103382A2:                    # open(st, mode, 0)
                path, mode = s.paths.get(r(0)), r(1)
                if mode == 0:
                    if path not in s.card: ret(uc, 1); return
                    fd = s.new_fd(path, 'r')
                elif mode == 0x301:
                    s.card[path] = bytearray(); fd = s.new_fd(path, 'w')
                else: s.other_fs += 1; ret(uc, 1); return
                uc.mem_write(r(0) + 8, struct.pack('<I', fd)); ret(uc, OK)
            elif addr == 0x10338414:                    # read(st, buf, len, &n)
                fd = struct.unpack('<I', uc.mem_read(r(0) + 8, 4))[0]
                data = s.f_read(fd, r(2)); uc.mem_write(r(1), data)
                uc.mem_write(r(3), struct.pack('<I', len(data))); ret(uc, OK)
            elif addr == 0x1033832E:                    # close(st)
                fd = struct.unpack('<I', uc.mem_read(r(0) + 8, 4))[0]
                if fd in s.fds: s.closed.append(s.fds.pop(fd)['path'])
                ret(uc, OK)
            # ---- the stock file service (0x102C88D0 requests) ----
            elif addr == ZF_OPEN:                       # open(path, flags, attr) -> fd
                path, flags = cstr(r(0)), r(1); s.opens.append((path, flags, r(2)))
                if flags == 0x301:
                    if any(path.endswith(x) for x in s.refuse): ret(uc, -1); return
                    s.card[path] = bytearray(); ret(uc, s.new_fd(path, 'w'))
                elif flags in (0, 2):
                    if path not in s.card: ret(uc, -1); return
                    ret(uc, s.new_fd(path, 'r' if flags == 0 else 'rw'))
                else: s.other_fs += 1; ret(uc, -1)
            elif addr == ZF_READ:                       # read(fd, buf, len, &done)
                if r(0) not in s.fds: ret(uc, -1); return
                data = s.f_read(r(0), r(2)); s.dma_in(r(1), data)
                uc.mem_write(r(3), struct.pack('<I', len(data))); ret(uc, 0)
            elif addr == ZF_WRITE:                      # write(fd, buf, len, &done)
                f = s.fds.get(r(0))
                if not f or f['mode'] == 'r': ret(uc, -1); return
                path = f['path']; s.writes += 1; n = s.wrote[path] = s.wrote.get(path, 0) + 1
                s.buf_of[path] = (r(1), r(2)); kind = path.rsplit('.', 1)[-1]
                if s.cut == (kind, n): raise PowerCut(path)
                if (kind, n) in s.on_write: s.on_write.pop((kind, n))()
                if s.fail_write and kind == s.fail_write[0] and n > s.fail_write[1]:
                    uc.mem_write(r(3), struct.pack('<I', 0)); ret(uc, -1); return
                stall = s.write_stall.get((kind, n), 0)
                if stall:                              # the card keeps the IMU task waiting
                    t[0] += stall * 1000; imu.tick(stall)
                data = s.dma_out(r(1), r(2)); b = s.card[path]; pos = f['pos']
                fit = len(data)
                if s.full and kind == s.full[0] and f['mode'] == 'rw':
                    fit = max(0, min(fit, max(f['opened_len'] + s.full[1], len(b)) - pos))
                if pos > len(b): b.extend(bytes(pos - len(b)))
                b[pos:pos + fit] = data[:fit]; f['pos'] = pos + fit
                uc.mem_write(r(3), struct.pack('<I', fit)); ret(uc, 0 if fit == len(data) else -1)
            elif addr == ZF_SEEK:                       # seek(fd, 0, off64 r2:r3, whence [sp], &pos64 [sp+4]) != 0
                f = s.fds.get(r(0)); sp = uc.reg_read(UC_ARM_REG_SP)
                whence, pp = struct.unpack('<II', uc.mem_read(sp, 8))
                if not f or whence not in (0, 1, 2): ret(uc, 0); return
                off = r(2) | r(3) << 32
                f['pos'] = (0, f['pos'], len(s.card[f['path']]))[whence] + off
                uc.mem_write(pp, struct.pack('<Q', f['pos'])); ret(uc, 1)
            elif addr == ZF_CLOSE:
                f = s.fds.pop(r(0), None)
                if f: s.closed.append(f['path']); s.committed[f['path']] = len(s.card[f['path']])
                ret(uc, 0 if f else -1)
            elif addr == ZF_REMOVE:
                path = cstr(r(0)); s.removed.append(path)
                ret(uc, 0 if s.card.pop(path, None) is not None else -1)
            elif s.choice_fn is not None and addr == (s.choice_fn & ~1):
                ret(uc, s.choice[0])
            elif addr in (0x102C8AFC, 0x102C88D0): s.other_fs += 1; ret(uc, -1)
        hooks = [0x101D8300, 0x10211F4C, 0x101DCFE4, 0x101DD026, 0x101DD060, 0x1021BC38, 0x10035AAC, 0x100BD46A,
                 THUNK, 0x1033829E, 0x103382A2, 0x10338414, 0x1033832E, 0x10204B0C, 0x10204B7C,
                 ZF_OPEN, ZF_READ, ZF_WRITE, ZF_SEEK, ZF_CLOSE, ZF_REMOVE, 0x102C8AFC, 0x102C88D0]
        if s.choice_fn is not None:
            hooks.append(s.choice_fn & ~1)
        for a in hooks:
            u.hook_add(UC_HOOK_CODE, stub, begin=a, end=a + 1)
        s.stops = []
        def stop(uc, addr, size, _): s.stops.append(addr); uc.emu_stop()
        for a in (imu_hook.SUCCESS, imu_hook.FAILURE): u.hook_add(UC_HOOK_CODE, stop, begin=a, end=a + 1)

    # ---- the data cache over the pool --------------------------------------------------
    def in_pool(s, a, n): return POOL <= a and a + n <= POOL + POOL_SIZE
    def lines_of(s, a, n): return range((a - POOL) >> 6, ((a + n - 1 - POOL) >> 6) + 1)
    def cpu_line(s, ln): return bytes(s.u.mem_read(POOL + ln * 64, 64))
    def dirty(s, ln):
        """the CPU wrote this line since RAM last matched it"""
        cpu = s.cpu_line(ln)
        return cpu != s.stale[ln] if ln in s.stale else cpu != bytes(s.ram[ln * 64:ln * 64 + 64])
    def cache_op(s, a, n, op):
        if not n or not s.in_pool(a, n): return
        for ln in s.lines_of(a, n):
            lo = ln * 64
            if op == 1:                                # clean: dirty lines go to RAM
                if s.dirty(ln):
                    s.ram[lo:lo + 64] = s.cpu_line(ln); s.stale.pop(ln, None)
            elif op == 2:                              # invalidate: the CPU sees RAM
                s.u.mem_write(POOL + lo, bytes(s.ram[lo:lo + 64])); s.stale.pop(ln, None)
    def dma_in(s, a, data):
        """a card read: RAM gets it; the CPU keeps its lines until it invalidates them"""
        if not s.in_pool(a, len(data)):
            s.u.mem_write(a, data); return
        for ln in s.lines_of(a, len(data)):
            if s.dirty(ln): s.dirty_reads.append((hex(a), len(data), hex(POOL + ln * 64)))
            s.stale[ln] = s.cpu_line(ln)
        o = a - POOL; s.ram[o:o + len(data)] = data
    def dma_out(s, a, n):
        """a card write takes RAM"""
        if not s.in_pool(a, n): return bytes(s.u.mem_read(a, n))
        return bytes(s.ram[a - POOL:a - POOL + n])

    def new_fd(s, path, mode):
        s.next_fd += 1
        s.fds[s.next_fd] = dict(path=path, mode=mode, pos=0, opened_len=len(s.card.get(path, b''))); return s.next_fd
    def f_read(s, fd, n):
        f = s.fds[fd]; data = bytes(s.card[f['path']][f['pos']:f['pos'] + n]); f['pos'] += len(data); return data

    def cell(s, a): return struct.unpack('<I', s.u.mem_read(a, 4))[0]
    def orient(s, code): s.wr(0xC1D41550, code)
    def cleaned(s, path):
        a, n = s.buf_of[path]
        return any(c <= a and a + n <= c + m for c, m in s.cleans)
    def wr(s, a, v): s.u.mem_write(a, struct.pack('<I', v & 0xFFFFFFFF))
    def per(s): return s.cell(0xC8759420)
    def stack_used(s):
        data = bytes(s.u.mem_read(PAINT_LO, PAINT_HI - PAINT_LO))
        return len(data) - (len(data) - len(data.lstrip(b'\xA5')))

    # ---- the stock movie writer, by its RAM state (imu_embedding_movfs.py) ----
    def writer_init(s, width=1920):
        s.wr(imu_embedding.MOVFS_HOLDER, S); s.wr(S + 8, 10)
        s.wr(imu_embedding.RECORDER + 0x15C, width)
    def ctx(s, i): return S + i * imu_embedding.CTX_STRIDE + imu_embedding.CTX_BASE
    def set_path(s, i, name): s.u.mem_write(s.ctx(i) + imu_embedding.CTX_PATH, (FOLDER + name).encode().ljust(32, b'\0'))
    def writer(s, count, newest): s.wr(S, count); s.wr(S + 4, newest)

    # ---- the camera: clips, frames, events -----------------------------------------
    def at(s, when, fn):
        keys = [e[0] for e in s.events]
        s.events.insert(bisect.bisect_right(keys, when), (when, fn))

    def start(s, name, fps=30000 / 1001, width=1920, focal=12, ext='OV', file_fps=None, slot=1, first_ms=286,
              at=None, cont=None, count=None, pre=PRE_FRAMES, post=POST_FRAMES, ratio=None, tv=1083):
        """The writer opens DSC_nnnn.~OV (S[0]++, S[1] = slot, path). The pipeline's display frames
        follow first_ms later, each `ratio` video frames (60p 2, 100 / 120p and slow motion 4); the
        stock routine counts those that go into the file, and marks `pre` before and `post` after
        them as recorded too without counting them (cont: a split's next part, the count goes on)"""
        when = s.t[0] if at is None else at
        cap = 1e6 / fps
        r = ratio or (1 if fps < 40 else 2 if fps < 80 else 4)
        c = dict(name=name, ext=ext, slot=slot, fps=fps, file_fps=file_fps or fps, width=width, focal=focal, tv=tv,
                 tvs=[], cap=cap, r=r, disp=cap * r, t0=when + first_ms * 1000, frames=[], free=s.free_size,
                 moov_last=s.moov_last, k0=0, stop_i=None, post=post)
        if cont:
            c['t0'], c['k0'] = cont['t0'], cont['k0'] + cont['i']
            pre = 0
        else:
            s.wr(REC_COUNT, 0)                      # a new recording: the stock count starts again
        c['i'] = -min(pre, int(first_ms * 1000 // c['disp'])) if not cont else 0
        c['next'] = round(c['t0'] + (c['k0'] + c['i']) * c['disp'])
        s.wr(imu_embedding.RECORDER + 0x15C, width)
        s.set_path(slot, name + '.~' + ext); s.writer(s.cell(S) + 1 if count is None else count, slot)
        s.card[FOLDER + name + '.~' + ext] = bytearray()
        s.rec = c
        return c

    def stop(s, c, fin_ms=100, rename_ms=300, rename=True, also=()):
        """Recording stops: the file gets no more frames (the pipeline still marks `post` as
        recorded); then the writer finalises the file (content, S[0]--), and the file manager
        renames ~OV -> MOV (also the parts in `also`, a split)"""
        c['stop_i'] = max(c['i'], 0)
        if not c['post']:
            s.rec = None; s.live_next = s.t[0] + 20000
        last = max(s.t[0], c['t0'] + (c['k0'] + c['stop_i'] + c['post']) * c['disp'])
        s.at(last + fin_ms * 1000, lambda when: s.finalise(c))
        c['fin_at'] = last + fin_ms * 1000
        c['rename_at'] = last + (fin_ms + rename_ms) * 1000 if rename else None
        if rename:
            for x in (*also, c):
                s.at(last + (fin_ms + rename_ms) * 1000, lambda when, x=x: s.rename(x))

    def split(s, c1, name2, slot=2, fin_ms=300):
        """4 GB: the writer opens part 2 (S[0] = 2, S[1] = its id) and finalises part 1 later"""
        c1['stop_i'], c1['post'] = c1['i'], 0
        c2 = s.start(name2, fps=c1['fps'], width=c1['width'], focal=c1['focal'], ext=c1['ext'],
                     file_fps=c1['file_fps'], slot=slot, cont=c1, tv=c1['tv'])
        s.at(s.t[0] + fin_ms * 1000, lambda when: s.finalise(c1))
        return c2

    def finalise(s, c):
        nf = len(c['frames'])
        tag = c['tag'] if 'tag' in c else (c['focal'](0) if callable(c['focal']) else c['focal'])
        if 'exp_tag' not in c:
            c['exp_tag'] = tv_tag(c['tv'](0) if callable(c['tv']) else c['tv'])
        c['orig'] = (c.get('real') or z30_mov(nf, c['file_fps'], c['width'], free=c['free'], moov_last=c['moov_last'],
                                              focal=tag, exposure=c['exp_tag'])) + s.tail
        s.wr(imu_embedding.RECORDER + 0x15C, 1920)   # camera: 1920 at the clip's end even for 4K
        s.card[FOLDER + c['name'] + '.~' + c['ext']] = bytearray(c['orig'])
        s.committed[FOLDER + c['name'] + '.~' + c['ext']] = len(c['orig'])
        s.writer(s.cell(S) - 1, s.cell(S + 4))

    def mov(s, c): return FOLDER + c['name'] + ('.MOV' if c['ext'] == 'OV' else '.MP4')
    def rename(s, c):
        old = FOLDER + c['name'] + '.~' + c['ext']
        s.card[s.mov(c)] = s.card.pop(old); s.committed[s.mov(c)] = s.committed.pop(old)

    def after_power_cut(s, path):
        """What the card holds for path once the power went: its bytes up to the size the
        directory entry had (writes inside it are on the card, the rest is lost)"""
        return bytes(s.card[path][:s.committed[path]])

    def frame(s, ts, focal, rec, counted=False, live=None, tv=1083):
        """One frame through the patched site 0x1015E6E4 (r4 = the pipeline context); counted:
        the stock routine counts it as the clip's (and copies the first)"""
        u = s.u
        u.mem_write(FRAME_META + 0x480, bytes([rec])); u.mem_write(FRAME_META + 0x1758, struct.pack('<Q', ts))
        for at in (0x2B00, 0x2B40, 0x2BD8, 0x2C0C):            # the exposure, four times (camera dumps)
            u.mem_write(FRAME_META + at, struct.pack('<H', tv))
        u.mem_write(FRAME_META + 0x2484, bytes(8))              # camera: 0 in the frame metadata
        u.mem_write(LIVE_FOCAL, struct.pack('<I', round(focal * 10) if live is None else live))
        u.mem_write(FRAME_META + 0x258A, b'\0\0')
        s.count_this = counted
        u.reg_write(UC_ARM_REG_R4, FRAME_CTX); u.reg_write(UC_ARM_REG_SP, FRAME_SP); s.thunk = []
        u.emu_start(SITE | 1, RESUME, count=200_000)
        assert u.reg_read(UC_ARM_REG_PC) == RESUME and s.thunk == [FRAME_CTX], (hex(u.reg_read(UC_ARM_REG_PC)), s.thunk)
        assert u.reg_read(UC_ARM_REG_R4) == FRAME_CTX
        s.frames_seen += 1

    def lens_pkt(s, k):
        if s.lens_static:
            p = bytearray(lens_vr.STATUS_LENGTH)
            p[0xDF] = 0x31 if s.lens_active else 0x70
            p[0xF2] = 0x11
            p[0xF3] = 0x21
            if s.lens_active:
                struct.pack_into('<6h', p, 0xF5, 50, -30, 10, -10, 0, 0)
            else:
                struct.pack_into('<6h', p, 0xF5, 0, 0, 10, -10, -32768, -32768)
            return bytes(p)
        return lens_packet(k // s.lens_dup, active=s.lens_active)

    def lens_sync(s):
        """the lens's statuses up to now: the newest in the buffer the count picks"""
        kind, period = s.lens
        s.u.mem_write(lens_vr.LENS_KIND, bytes((kind,)))
        n = s.t[0] // period if period else 0
        if not n: return
        for k in (n - 1, n):
            s.u.mem_write(lens_vr.STATUS_BUFFERS[k & 1], s.lens_pkt(k))
        s.wr(lens_vr.STATUS_COUNTER, n)

    def advance(s):
        """What the camera did while the IMU task ran its tick, in time order"""
        while True:
            due = []
            if s.events and s.events[0][0] <= s.t[0]: due.append((s.events[0][0], 0))
            c = s.rec
            if c is not None and c['next'] <= s.t[0]: due.append((c['next'], 1))
            if c is None and s.live_next <= s.t[0]: due.append((s.live_next, 2))
            if not due: return
            when, kind = min(due)
            if kind == 0:
                s.events.pop(0)[1](when)
            elif kind == 1:
                i = c['i']; kk = c['k0'] + i
                ts = when + JITTER[kk % len(JITTER)]
                k = len(c['frames'])
                f = c['focal'](k) if callable(c['focal']) else c['focal']
                tv = c['tv'](k) if callable(c['tv']) else c['tv']
                in_file = i >= 0 and (c['stop_i'] is None or i < c['stop_i'])
                lv = c.get('live')
                s.frame(ts, f, 1, counted=in_file, live=lv(k) if callable(lv) else lv, tv=tv)
                if in_file:                          # its video frames: the capture times, no jitter
                    for j in range(c['r']):
                        c['frames'].append((c['t0'] + (kk * c['r'] + j) * c['cap'], f))
                        c['tvs'].append(tv)
                c['i'] = i + 1
                c['next'] = round(c['t0'] + (kk + 1) * c['disp'])
                if c['stop_i'] is not None and c['i'] >= c['stop_i'] + c['post'] and s.rec is c:
                    s.rec = None; s.live_next = c['next']
            else:
                s.frame(when, 12, 0); s.live_next = when + LIVE_US

    def imu_period(s, res=1, ms=10):
        u = s.u
        s.imu.tick(ms); s.t[0] += ms * 1000; s.st['stock'] = res
        u.reg_write(UC_ARM_REG_R0, 0x20004000); u.reg_write(UC_ARM_REG_R4, 0x20004444)
        u.reg_write(UC_ARM_REG_SP, PAINT_HI); s.stops.clear(); s.lens_sync()
        u.emu_start(imu_hook.SITE | 1, 0, count=200_000_000)
        assert s.stops == [imu_hook.SUCCESS if res == 1 else imu_hook.FAILURE], (s.stops, res)
        assert u.reg_read(UC_ARM_REG_R0) == res, 'stock result must be kept'
        for k in range(3):                    # the rest of the stock loop: 0x1021B5A8's periodic slots
            fn, interval, cnt = struct.unpack('<3I', u.mem_read(PERIODIC + 12 * k, 12))
            if fn:
                cnt += s.per(); s.wr(PERIODIC + 12 * k + 8, 0 if cnt >= interval else cnt)
        s.advance()

    def until(s, t, ms=10):
        while s.t[0] < t: s.imu_period(ms=ms)

    def settle(s, c, extra_ms=400):
        """run until the stopped clip is renamed and embedded"""
        s.until(c['rename_at'] + extra_ms * 1000)

    def stock_pause(s, ms, fire_slot=None, orient=None):
        """The IMU task held up ms outside our hook (stock callback, sleep): the FIFO fills;
        the frames go on (the pipeline's task) and wait in the frame ring."""
        if fire_slot is not None: s.wr(PERIODIC + 12 * fire_slot + 8, 0)
        if orient is not None: s.orient(orient)
        s.imu.tick(ms); s.t[0] += ms * 1000
        s.advance()

    def run(s, ms_total, ms=10):
        for k in range(ms_total // ms):
            s.imu_period(ms=ms)


# ---- checks ---------------------------------------------------------------------------
def mode_of(width, period):
    """(C: the centre row's readout after the stock frame time = one capture period + 18.6 ms (4K) /
    11 ms (1080p), readout R, slot size)"""
    c = int(period + (18600 if width > 1920 else 11000))
    return c, {3840: 21000, 3072: 23900}.get(width, 9000), (640 if period > 25000 else 512 if period > 12000 else 384)


def f32(v): return struct.unpack('<f', struct.pack('<f', v))[0]
def feq(a, b): return a is not None and abs(a - b) < 1e-3     # focal: the firmware writes 0.1 mm * 0.1f


def check_clip(rig, c, imu_hz=200, synthetic_from=None):
    """The clip's track against what the camera did; returns (track, rows, mode) with rows =
    (t ms from frame 0's centre, gx, gy, gz deg/s, ax, ay, az m/s2). Times are from the clip's
    first frame: frame k's first row is C - R/2 + k * T (T: the capture period the embed
    worked out), within 0.3 ms of the camera's frame times."""
    name = rig.mov(c)
    assert name in rig.card, (name, sorted(rig.card))
    tr = Track(rig.card[name], c['orig'])
    nf = len(c['frames'])
    assert tr.nf == nf and (tr.vts, tr.vdelta) == file_rate(c['file_fps']), (tr.nf, nf)
    cam, clip = tr.header[1], tr.header[2]
    assert cam == {1: b'Nikon', 2: b'Z 30', 4: b'C1.20 Wonder Lantern', 7: 4196, 8: 4196, 9: 5600, 10: 3728,
                   11: f32(1.53), 13: b'XYZ'}, cam
    T = clip[3] / nf
    assert abs(T - c['cap']) < 0.002 * c['cap'], (T, c['cap'])
    C, R, slot = mode_of(3840 if c.get('hq') else c['width'], T)
    assert tr.slot == slot, (tr.slot, slot)
    assert clip[1] == c['width'] and clip[2] == frame_height(c['width']) and clip[8] == imu_hz
    assert clip[4] == clip[5] == f32(1e6 / T) and clip[6] == f32(tr.vts / tr.vdelta) and clip[11] == R, clip
    t1 = c['frames'][0][0]
    end = nf if synthetic_from is None else synthetic_from
    focals = [f for _, f in c['frames']]
    tag_us = round(c['exp_tag'][0] * 1e6 / c['exp_tag'][1]) if c.get('exp_tag') else 0
    exp_mode = c.get('exp_mode', 'live')
    # the picture's exposure: the one in the previous frame's metadata (camera, DSC_8239)
    pic = c['tvs'][:1] + c['tvs'][:nf - 1]
    want = [(tv_us(tv) or tag_us) if exp_mode == 'live' else tag_us for tv in pic]
    for k, fr in enumerate(tr.frames):
        assert abs(fr[2] - fr[1] - R) < 0.01 and (fr[12], fr[13], fr[14], fr[15]) == (
            (112.0, 27.0, 5376.0, 3584.0) if c['width'] == 3072 else (0.0, 289.0, 5600.0, 3150.0))
        assert abs(fr[1] - (C - R / 2 + k * T)) < 2, (k, fr[1], C - R / 2 + k * T)
        assert abs(fr[1] - (c['frames'][k][0] - t1 + C - R / 2)) < 300, (k, fr[1], c['frames'][k][0] - t1)
        # focal: the frame's, or (a record comes at the tick's end) the one before a change
        assert feq(fr['focal'], focals[k]) or (k and feq(fr['focal'], focals[k - 1])), (k, fr['focal'], focals[k])
        # exposure (us): the frame's the same way; none: no field
        if want[k]:
            assert 5 in fr and (abs(fr[5] - want[k]) <= 1 or (k and abs(fr[5] - want[k - 1]) <= 1)), (k, fr.get(5), want[k])
        else:
            assert 5 not in fr, (k, fr[5])
        if k >= end:
            assert not fr['imu'], k
    rows, last = [], -1e18
    centre0 = tr.frames[0][1] + R / 2
    for k, fr in enumerate(tr.frames):
        lo = fr[1] + R / 2 - T / 2
        for t, g, a in fr['imu']:
            assert lo - 2 <= t < lo + T + 2, (k, t, lo)
            assert t > last, 'samples in time order'
            last = t
            rows.append(((t - centre0) / 1000, *g, *a))
    v_info = glog(rig, c['name'])[0].get('lens_vr') if glog_path(rig, c['name']) in rig.card else None
    check_lens(rig, tr, t1, R, T, v_info=v_info, disp_us=c.get('disp', T * c['r']))
    return tr, rows, dict(C=C, R=R, slot=slot, period=T)


def check_lens(rig, tr, t1, R, T, v_info=None, disp_us=0.0):
    """Every FrameMetadata.ois row is an active lens status the lens had sent by then
    (timestamped at ts = now when unlocked, or snapped onto the hardware display-frame
    grid E.t1 + idx * disp_us + phi_us when VSYNC-locked), deduplicated on (x, y, tx, ty)
    with a >=66 ms heartbeat when stationary, with (-1000*x, +1000*y) nm, and omitted
    when VR is off or unsupported."""
    kind, period = rig.lens
    locked = v_info is not None and v_info.get('locked') == '1'
    if locked:
        assert disp_us >= 20000.0 and disp_us <= 50000.0, disp_us
        phi_us = int(v_info['phi_us'])
        assert 0 <= phi_us < int(disp_us) + 1, (phi_us, disp_us)
    win = int(disp_us * 0.55) + 2000 if locked else 2000
    last, last_n, prev_v, used = -1e18, -1, None, set()
    for k, rows in enumerate(tr.ois):
        hi = tr.frames[k][1] + R / 2 + T / 2
        for t, sx, sy in rows:
            assert last < t < hi + 2 and (k or t >= hi - T - win - 2), (k, t, last, hi, locked)
            assert period and rig.lens_active and kind not in lens_vr.KINDS_WITHOUT, 'no active OIS expected'
            if locked and last > -1e17:
                dt = t - last
                grid_err = abs(dt - round(dt / disp_us) * disp_us)
                assert grid_err <= 2.0, ('OIS snapped dt off VSYNC grid', k, dt, disp_us, grid_err)
            n_lo = max(1, int(t + t1 - win) // period)
            n_hi = int(t + t1 + win) // period
            cands = []
            for n in range(n_lo, n_hi + 1):
                p = rig.lens_pkt(n)
                if expected_ois(p) == (sx, sy) and n >= last_n:
                    v = struct.unpack_from('<2h', p, 0xF5) + struct.unpack_from('<2h', p, 0xFD)
                    cands.append((n, v))
            assert cands, (k, t, n_lo, n_hi, sx, sy, locked)
            min_hb = disp_us - 2.0 if locked else 65000.0
            fresh = [(n, v) for n, v in cands if prev_v is None or v != prev_v or t - last >= min_hb]
            assert fresh, ('duplicate OIS emitted too soon', k, t - last, cands[0][1])
            n, v = fresh[0]
            last, last_n, prev_v = t, n, v
            used.add(n)
    return used

def mean(rows, k, t0=-1e12, t1=1e12):
    v = [r[k] for r in rows if t0 <= r[0] < t1]
    return sum(v) / len(v)


def check_clock(rows, step_ms):
    ts = [r[0] for r in rows]
    gaps = sorted(b - a for a, b in zip(ts, ts[1:]))
    med = gaps[len(gaps) // 2]
    assert abs(med - step_ms) < 0.05 * step_ms + 0.1, (med, step_ms)
    return med


def gaps_ms(rows):
    ts = [r[0] for r in rows]
    return [round(b - a, 1) for a, b in zip(ts, ts[1:]) if b - a > 20]


def kv(v):
    f = v.split(',')
    d = {} if len(f) % 2 == 0 else {'_': f[0]}
    f = f if len(f) % 2 == 0 else f[1:]
    d.update(zip(f[0::2], f[1::2]))
    return d


def glog(rig, name=None):
    path = glog_path(rig, name)
    text = rig.card[path].decode()
    head, events = {}, []
    lines = text.splitlines()
    assert lines[0] == 'WL-GLOG 3', lines[0]
    i = lines.index('t_ms,event,name,value,...')
    for line in lines[1:i]:
        k, v = line.split(',', 1); head.setdefault(k, v); head.setdefault('_all', []).append((k, v))
    for line in lines[i + 1:]:
        f = line.split(','); vals = dict(zip(f[2::2], f[3::2]))
        events.append((int(f[0]), f[1], f[3] if len(f) > 3 else None, f[5] if len(f) > 5 else None, vals))
    assert int(head['events']) == len(events) or int(head['events']) > 120, (head['events'], len(events))
    assert rig.cleaned(path), 'the report is cleaned from the cache before the write'
    assert path.endswith('-' + head_clip(lines) + '.TXT'), (path, lines[1])
    for k in ('embed', 'frames', 'focal', 'exposure', 'lens_vr', 'imu', 'temp', 'first_frame', 'i2c_slow', 'previous'):
        if k in head: head[k] = kv(head[k])
    return head, events


def head_clip(lines):
    """DSC_nnnn of the report's clip line"""
    return lines[1].split(',', 1)[1].rsplit('\\', 1)[1].split('.')[0]


def bias_of(h): return [int(v) for v in h['imu']['bias_mdps'].split()]


def check_embedded(rig, c, tr, h):
    """WL-GLOG says ok, the temp file is gone, the clip was opened only once renamed"""
    tmp = FOLDER + c['name'] + '.~GY'
    assert not rig.dirty_reads, ('card reads into dirty cache lines', rig.dirty_reads[:3])
    e = h['embed']
    rows = sum(len(fr['imu']) for fr in tr.frames)
    assert e['_'] == 'ok' and int(e['video_frames']) == tr.nf and int(e['per_counted']) == max(1, c['r'] // rig.rec_step), e
    assert int(e['slot_bytes']) == tr.slot and int(e['trak_bytes']) == tr.trak_len and int(e['clip_kb']) == len(c['orig']) >> 10
    assert int(e['imu_rows']) == rows and e['cut'] == '0', (e, rows)
    v = h['lens_vr']
    assert int(v['written']) == sum(map(len, tr.ois)) and v['cut'] == '0', (v, sum(map(len, tr.ois)))
    assert tmp not in rig.card and tmp in rig.removed, 'the temporary file goes once the track is in'
    assert not any(p.endswith('.~' + c['ext']) for p, *_ in rig.opens), 'the recording file is never touched'
    # opened read-write for the embed, read-only once to check the length it kept
    flags = [f for p, f, _ in rig.opens if p == rig.mov(c)]
    assert set(flags) == {0, 2} and flags[-1] == 0 and flags.count(0) == 1, flags
    assert glog_path(rig, c['name']) in rig.card, 'the clip has its own report'
    # the camera's own reader (0x10301510, the playback side) takes the clip as before
    assert CAM.accepts(rig.img, c['orig']) == 0 and CAM.accepts(rig.img, rig.card[rig.mov(c)]) == 0, 'camera playback'
    assert rig.cleaned(rig.mov(c)) and rig.cleaned(tmp)

def keep(dirpath, rig, c, label):
    if dirpath:
        out = Path(dirpath) / ('%s_%s%s' % (label, c['name'], Path(rig.mov(c).replace('\\', '/')).suffix))
        out.write_bytes(bytes(rig.card[rig.mov(c)]))


# ---- scenarios -------------------------------------------------------------------------
def main(eg_path, choice_fn=None, keep_dir=None):
    CHOICE_FN[0] = int(choice_fn, 0) if isinstance(choice_fn, str) else choice_fn
    img = Path(eg_path).read_bytes()
    AUTO = evr_builtin.AUTO_CELL
    variant = 'gyro-evr'
    print('build: gyro-evr (unified gyro backend + Gyroflow data)')
    assert img[SITE - BASE:SITE - BASE + 8] != imu_embedding.FRAME_STOCK, 'the frame hook site is patched'
    for site, stock in ((evr_hook.SITE, evr_hook.STOCK), (evr_hook.SITE2, evr_hook.STOCK2)):
        assert img[site - BASE:site - BASE + 8] != stock, 'e-VR hooks present in unified gyro-evr build'
    stack = []
    # ---- 1. no clip: never started ------------------------------------------------
    rig = Rig(img); rig.writer_init()
    rig.run(5000, ms=50)
    assert rig.cell(AUTO) == 0 and rig.st['xfers'] == 0 and not rig.st['allocs'] and rig.imu.r[0x4E] == 0x23 and rig.per() == 50
    live = rig.frames_seen
    # a block published but not entered yet (run handler slot 0): its code must not be called
    lay = evr_builtin.layout(len(CODE))
    fake = POOL + 0x400000
    rig.u.mem_write(fake + FRAME_HOOK, b'\xde\xde' * 8)
    rig.wr(AUTO, fake); rig.frame(rig.t[0], 12, 1)
    rig.wr(fake + lay['slot'], 0x12345); rig.wr(AUTO, evr_builtin.FAILED); rig.frame(rig.t[0], 12, 1)
    rig.wr(AUTO, evr_builtin.REQUESTED); rig.frame(rig.t[0], 12, 1); rig.wr(AUTO, 0)
    assert live >= 140 and not rig.st['allocs']
    print('1. no clip: 100 IMU ticks, never started, no I2C, period 50 ms; %d live-view frames through the '
          'patched site reach the stock call only; a published block with no run handler (and FAILED / '
          'REQUESTED) is not called' % live)
    # ---- 2. first clip, e-VR off, no saved bias ---------------------------------
    c = rig.start('DSC_0001')
    rig.imu_period(ms=50)
    assert rig.cell(AUTO) >= POOL, 'clip open: the IMU hook starts the module'
    rig.run(1000)                                 # still start: the clip bias
    t_yaw = rig.t[0]; rig.imu.rate = (int(8 * 65.5), 0, 0); rig.run(1000)
    assert FOLDER + 'DSC_0001.~GY' in rig.card
    rig.stop(c); rig.until(c['rename_at'] - 10_000)
    assert rig.mov(c) not in rig.card and FOLDER + 'DSC_0001.~GY' in rig.card, 'waits for the rename'
    rig.until(c['rename_at'] + 60_000)
    tr, rows, m = check_clip(rig, c)
    h, ev = glog(rig)
    check_embedded(rig, c, tr, h)
    # only the counted frames: not the 4 the pipeline marks before the file's first, nor the 19 after
    # its last (camera, DSC_8157); the first is the stock count's 1
    assert h['frames']['counted'] == str(tr.nf) and h['frames']['first_n'] == '1' and h['frames']['last_n'] == str(tr.nf), h['frames']
    assert h['frames']['first_time'] == 'frame1' and h['frames']['hook_drops'] == '0', h['frames']
    cap_us = int(h['frames']['capture_us'])
    assert abs(int(h['frames']['c_us']) - (cap_us + 11000)) <= 1 and h['frames']['width'] == '1920' and abs(cap_us - 33366) <= 2
    f = h['focal']
    assert f['live_first_mm'] == f['live_min_mm'] == f['live_max_mm'] == f['tag_mm'] == '12.0', f
    assert f['used'] == 'live' and f['live_changes'] == '0', f
    x = h['exposure']
    assert x['live_first_us'] == x['live_min_us'] == x['live_max_us'] == str(tv_us(1083)) == '20045', x
    assert x['tag_us'] == '20000' and x['used'] == 'live' and x['live_changes'] == '0', x
    assert not any(k.startswith('A:\\WL-META') for k in rig.card), 'no metadata dumps are written'
    assert h['imu']['rate_hz'] == '200' and h['imu']['raw_drops'] == '0'
    assert h['first_frame']['seen'] == '1', h['first_frame']
    noted = bias_of(h)
    assert all(abs(a - b) <= 2 for a, b in zip(noted, CAM_BIAS_MDPS)) and h['imu']['bias_source'] == str(SRC['clip_still']), h['imu']
    step = check_clock(rows, 5.0)
    rel_yaw = (t_yaw - c['frames'][0][0] - (tr.frames[0][1] + m['R'] / 2)) / 1000
    still = [mean(rows, k, -100, rel_yaw - 50) for k in (1, 2, 3)]
    assert all(abs(v) < 0.005 for v in still), still
    yaw = [mean(rows, k, rel_yaw + 30, 1e9) for k in (1, 2, 3)]
    assert abs(yaw[0] - 8.0) < 0.03 and abs(yaw[1]) < 0.03 and abs(yaw[2]) < 0.03, yaw
    onset = next(r[0] for r in rows if r[1] > 4)
    assert -5 < onset - rel_yaw < 15, (onset, rel_yaw)
    assert {r[4:] for r in rows} == {tuple(f32(v * f32(ACC_SCALE)) for v in rig.acc)}, {r[4:] for r in rows}
    per_frame = [len(fr['imu']) for fr in tr.frames]
    assert min(per_frame) >= 6 and max(per_frame) <= 7 and rows[0][0] < -11.6, (per_frame, rows[0])
    assert rig.max_fifo_rx == 16, rig.max_fifo_rx
    assert rig.imu.r[0x4E] == 0x23 and all(rig.imu.r[k] == v for k, v in STOCK_REGS.items()) and rig.per() == 50
    x0 = rig.st['xfers']; rig.run(500, ms=50); assert rig.st['xfers'] == x0, 'idle after the clip'
    assert GZ in rig.card, 'the still calibration of the clip is kept'
    stack.append(rig.stack_used())
    keep(keep_dir, rig, c, variant)
    print('2. DSC_0001 (1080p 29.97): %d frames -> %d samples of %d B (trak %d B), first row at %.1f ms (times from the first frame), step %.1f ms; '
          'bias %s mdps from its still start (true %s); still %.4f/%.4f/%.4f deg/s, yaw 8 deg/s -> %.3f, onset %.1f ms '
          '(injected %.1f); centre row read 44.4 ms after the stock frame time (period + 11 ms), readout 9 ms, '
          'exposure 20045 us (1/50 s) every frame, 12 mm; accel %s m/s2; %d..%d IMU samples per frame; '
          'embedded once renamed (%s), ~GY removed; gyro idle, bias kept in WL-GYROZ.CFG'
          % (len(c['frames']), tr.nf, tr.slot, tr.trak_len, tr.frames[0][1] / 1000, step,
             noted, list(CAM_BIAS_MDPS), *still, yaw[0], onset, rel_yaw, tuple(round(v, 3) for v in rows[0][4:]),
             min(per_frame), max(per_frame), h['embed']['ms'] + ' ms'))
    put_back(img)
    # ---- 3. 4K 25p, zoom and roll ---------------------------------------------------
    rig.imu.rate = (0, 0, 0)
    rig.writer_init(width=3840)
    c = rig.start('DSC_0002', fps=25.0, width=3840, focal=lambda k: 12 if k < 20 else 28,
                  tv=lambda k: 891 if k < 30 else 1275)
    rig.run(1000); t_roll = rig.t[0]; rig.imu.rate = (0, 0, int(-5 * 65.5)); rig.run(1000)
    rig.stop(c); rig.settle(c)
    tr, rows, m = check_clip(rig, c)
    h, _ = glog(rig); check_embedded(rig, c, tr, h)
    rel = (t_roll - c['frames'][0][0] - (tr.frames[0][1] + m['R'] / 2)) / 1000
    roll = [mean(rows, k, rel + 30, 1e9) for k in (1, 2, 3)]
    assert abs(roll[2] + 5.0) < 0.03 and abs(roll[0]) < 0.03 and abs(roll[1]) < 0.03, roll
    focals = [fr['focal'] for fr in tr.frames]
    assert all(feq(a, b) for a, b in zip(focals, [12.0] * 20 + [28.0] * (tr.nf - 20))) and m['C'] == 58600
    f = h['focal']
    assert (f['live_min_mm'], f['live_max_mm'], f['live_changes'], f['tag_mm'], f['used']) == ('12.0', '28.0', '1', '12.0', 'live'), f
    exps = [fr[5] for fr in tr.frames]
    assert exps == [tv_us(891)] * 31 + [tv_us(1275)] * (tr.nf - 31), exps[25:35]   # one frame after the metadata's
    x = h['exposure']
    assert (x['live_first_us'], x['live_min_us'], x['live_max_us'], x['live_changes'], x['tag_us'], x['used']) == \
        (str(tv_us(891)), str(tv_us(1275)), str(tv_us(891)), '1', '40000', 'live'), x
    # the frame size from the video track's tkhd: the recorder's field reads 1920 by now (camera)
    assert h['frames']['c_us'] == '58600' and h['frames']['width'] == '3840' and m['R'] == 21000 and m['slot'] == 640
    keep(keep_dir, rig, c, variant)
    print('3. DSC_0002 (4K 25p, the recorder\'s width field 1920 at the end): %d samples, width 3840 from tkhd, '
          'centre row read 58.6 ms after the stock frame time (period + 18.6 ms), readout 21 ms; live focal 12 mm x20 '
          'then 28 mm per frame; exposure %d us x31 then %d us per frame (1/25 -> 1/100 s in the metadata of frame 30, the '
          'picture from frame 31); roll -5 deg/s -> %.3f/%.3f/%.3f'
          % (tr.nf, tv_us(891), tv_us(1275), *roll))
    # 3c. no live focal: the clip's tag for every frame; a live value that is not the tag's: the tag
    out = []
    for name, true_mm, live in (('DSC_0012', 18.0, 0), ('DSC_0013', 12.0, 200)):
        r3 = Rig(img); r3.writer_init()
        c = r3.start(name, focal=true_mm); c['live'] = live; r3.run(1000); r3.stop(c); r3.settle(c)
        tr, _, _ = check_clip(r3, c)
        h, _ = glog(r3); check_embedded(r3, c, tr, h)
        assert all(feq(fr['focal'], true_mm) for fr in tr.frames) and h['focal']['used'] == 'tag', h['focal']
        assert h['focal']['tag_mm'] == '%.1f' % true_mm and h['focal']['live_first_mm'] == '%.1f' % (live / 10), h['focal']
        out.append('live %s -> tag %g mm' % (live / 10 or 'none', true_mm))
    print('3c. focal from the clip\'s FocalLength tag: %s, every frame' % '; '.join(out))
    # 3e. exposure: no live value -> the clip's ExposureTime tag; a live value that is not the tag's -> the tag;
    # neither -> no exposure field
    out = []
    for name, tv, tag, used in (('DSC_0014', 0, (1, 50), 'tag'), ('DSC_0015', 1275, (1, 50), 'tag'),
                                ('DSC_0018', 0, None, 'none')):
        r3 = Rig(img); r3.writer_init()
        c = r3.start(name, tv=tv); c['exp_tag'] = tag; c['exp_mode'] = 'tag'
        r3.run(1000); r3.stop(c); r3.settle(c)
        tr, _, _ = check_clip(r3, c)
        h, _ = glog(r3); check_embedded(r3, c, tr, h)
        x = h['exposure']
        assert x['used'] == used and x['tag_us'] == str(round(tag[0] * 1e6 / tag[1]) if tag else 0), x
        assert x['live_first_us'] == str(tv_us(tv)), x
        out.append('live %s, tag %s -> %s' % (tv_us(tv) or 'none', '%d/%d s' % tag if tag else 'none',
                                              '%d us every frame' % tr.frames[0][5] if tag else 'no field'))
    print('3e. exposure from the clip\'s ExposureTime tag: %s' % '; '.join(out))
    # 3d. diagnostics are off without A:\WL-GLOG.ON on the card (the track is made the same), on once it is there
    r3 = Rig(img, diag=False); r3.writer_init()
    c = r3.start('DSC_0016'); r3.run(1000); r3.stop(c); r3.settle(c)
    check_clip(r3, c)
    assert not any(k.startswith('A:\\WL-GLOG') and k != DIAG_ON for k in r3.card), 'no report while it is off'
    assert FOLDER + 'DSC_0016.~GY' not in r3.card and not r3.dirty_reads
    r3.card[DIAG_ON] = bytearray()
    c = r3.start('DSC_0017'); r3.run(1000); r3.stop(c); r3.settle(c)
    check_clip(r3, c)
    h, _ = glog(r3, 'DSC_0017')
    assert h['embed']['_'] == 'ok' and 'A:\\WL-GLOG-DSC_0016.TXT' not in r3.card
    print('3d. no A:\\WL-GLOG.ON: no report file, the track is the same; with it: DSC_0017 has its report')
    moving_start(img)
    # ---- 4. 59.94p, 119.88p, slow motion ----------------------------------------------
    rig.writer_init(width=1920)
    out = []
    for name, fps, ffps in (('DSC_0003', 60000 / 1001, None), ('DSC_0004', 120000 / 1001, None),
                            ('DSC_0005', 120000 / 1001, 30000 / 1001)):
        rig.imu.rate = (0, 0, 0)
        c = rig.start(name, fps=fps, file_fps=ffps); rig.run(800); t_on = rig.t[0]
        rig.imu.rate = (int(3 * 65.5), int(-2 * 65.5), 0); rig.run(800); rig.stop(c); rig.settle(c)
        tr, rows, m = check_clip(rig, c)
        h, _ = glog(rig); check_embedded(rig, c, tr, h)
        rel = (t_on - c['frames'][0][0] - (tr.frames[0][1] + m['R'] / 2)) / 1000
        g = [mean(rows, k, rel + 30, 1e9) for k in (1, 2, 3)]
        assert abs(g[0] - 3) < 0.03 and abs(g[1] + 2) < 0.03 and abs(g[2]) < 0.03, g
        per_frame = [len(fr['imu']) for fr in tr.frames]
        dur = tr.header[2][3]
        assert abs(dur - tr.nf * m['period']) < 1 and int(h['embed']['per_counted']) == c['r'], (dur, h['embed'])
        out.append('%s %.2f fps%s: %d video frames per counted frame, centre row read %.1f ms after, slot %d B, %.2f IMU samples per frame, duration %.3f s (%s)'
                   % (name, fps, ' in a %.2f fps file' % ffps if ffps else '', c['r'], m['C'] / 1000, m['slot'],
                      sum(per_frame) / len(per_frame), dur / 1e6,
                      'real time; file %.3f s' % (tr.nf * tr.vdelta / tr.vts) if ffps else 'file length'))
        keep(keep_dir, rig, c, variant)
    print('4. ' + '; '.join(out))
    rig.imu.rate = (0, 0, 0)
    # ---- 5. next clip while the last one is embedded on a slow card -----------------------
    rig = Rig(img, card=card_bias(CAM_BIAS_MDPS), write_stall={('MOV', 2): 1500}); rig.writer_init()
    c1 = rig.start('DSC_0006'); rig.run(1500); rig.stop(c1)
    holder = []
    rig.at(c1['rename_at'] + 200_000, lambda when: holder.append(rig.start('DSC_0007', at=when)))
    rig.until(c1['rename_at'] + 100_000)
    c2 = holder[0]
    h1, _ = glog(rig)                              # written as DSC_0007 opened: DSC_0006 is done (the stalled
    # write held its last but one frame; an embed never stops before its last frame)
    assert h1['clip'].endswith('DSC_0006.MOV') and h1['embed']['_'] == 'ok' and int(h1['embed']['ms']) >= 1500, h1['embed']
    early = len(c2['frames'])
    t_on = rig.t[0]; rig.imu.rate = (int(4 * 65.5), 0, 0); rig.run(1500); rig.stop(c2); rig.settle(c2)
    tr1, _, _ = check_clip(rig, c1)
    tr2, rows2, m2 = check_clip(rig, c2)
    h2, _ = glog(rig); check_embedded(rig, c2, tr2, h2)
    assert h2['previous'] == {FOLDER + 'DSC_0006.MOV': 'ok'}, h2
    n_empty = next(k for k, fr in enumerate(tr2.frames) if fr['imu'])
    assert h2['frames']['first_time'] == 'frame1' and h2['frames']['hook_drops'] == '0' and 0 < n_empty <= early, (h2['frames'], n_empty, early)
    assert all(fr['imu'] for fr in tr2.frames[n_empty + 1:])
    rel = (t_on - c2['frames'][0][0] - (tr2.frames[0][1] + m2['R'] / 2)) / 1000
    assert abs(mean(rows2, 1, rel + 30, 1e9) - 4) < 0.03 and h2['imu']['bias_source'] == str(SRC['card']), h2['imu']
    print('5. DSC_0007 opened while the embed of DSC_0006 was blocked 1.5 s in a card write: '
          '%d of its frames came before the IMU task was free, all kept (sample k is frame k); the first %d frames '
          'have no IMU samples (gyro not running yet); embed of DSC_0006 took %s ms' % (early, n_empty, h1['embed']['ms']))
    # 5b. a long clip's embed, the next clip started at its 2nd card write: the embed stops at the
    # next frame, the new clip gets its gyro from the start, the rest of the embed follows it
    rig = Rig(img, card=card_bias(CAM_BIAS_MDPS)); rig.writer_init()
    c1 = rig.start('DSC_0014'); rig.run(6000); rig.stop(c1)
    holder = []
    rig.on_write[('MOV', 2)] = lambda: holder.append(rig.start('DSC_0015'))
    rig.until(c1['rename_at'] + 100_000)
    assert holder, 'the second clip started during the embed'
    c2 = holder[0]
    h1, _ = glog(rig, 'DSC_0014')
    assert h1['embed']['_'] == 'pending' and h1['embed']['suspends'] == '1', h1['embed']
    done_before = len(rig.card[rig.mov(c1)]) - len(c1['orig'])
    rig.run(2000); rig.stop(c2); rig.settle(c2)
    tr1, _, _ = check_clip(rig, c1)
    tr2, _, _ = check_clip(rig, c2)
    h2, _ = glog(rig, 'DSC_0015'); check_embedded(rig, c2, tr2, h2)
    assert h2['previous'] == {FOLDER + 'DSC_0014.MOV': 'ok'}, h2
    empty = sum(1 for fr in tr2.frames if not fr['imu'])
    assert empty == 0, empty
    assert FOLDER + 'DSC_0014.~GY' not in rig.card
    print('5b. DSC_0015 started at the 2nd card write of the embed of DSC_0014 (%d frames): the embed stopped '
          '(%d bytes appended, uncommitted), DSC_0015 has IMU data in all %d frames, then DSC_0014 was finished; '
          'both tracks complete' % (tr1.nf, done_before, tr2.nf))
    # ---- 6. 4 GB split ------------------------------------------------------------------
    rig = Rig(img, card=card_bias(CAM_BIAS_MDPS)); rig.writer_init()
    c1 = rig.start('DSC_0008'); rig.run(1200)
    while rig.rec['next'] - rig.t[0] < 20_000: rig.imu_period()
    c2 = rig.split(c1, 'DSC_0009'); rig.run(1000)
    assert FOLDER + 'DSC_0008.MOV' not in rig.card, 'part 1 is renamed at the stop'
    rig.stop(c2, also=[c1]); rig.settle(c2)
    tr1, _, m1 = check_clip(rig, c1); tr2, rows2, m2 = check_clip(rig, c2)
    h, _ = glog(rig)
    assert h['clip'].endswith('DSC_0009.MOV') and h['embed']['_'] == 'ok' and h['previous'] == {FOLDER + 'DSC_0008.MOV': 'ok'}, h
    assert FOLDER + 'DSC_0008.~GY' not in rig.card and FOLDER + 'DSC_0009.~GY' not in rig.card
    assert h['frames']['first_time'] == 'split_part' and tr2.frames[0][1] == m2['C'] - m2['R'] / 2, h['frames']
    print('6. split: DSC_0008 (%d samples) finalised during DSC_0009, both renamed at the stop: DSC_0008 waited, '
          'both embedded; DSC_0009 (%d samples) starts at its own first frame' % (tr1.nf, tr2.nf))
    # ---- 7. stale path in a reused slot ----------------------------------------------------
    rig.writer(1, 1); rig.imu_period()            # ctx(1) still holds DSC_0008.~OV for one tick
    rig.card.pop(FOLDER + 'DSC_0008.~OV', None)
    c = rig.start('DSC_0010', slot=1, count=1); rig.run(600); rig.stop(c); rig.settle(c)
    assert FOLDER + 'DSC_0008.~GY' not in rig.card and [(p, f) for p, f, _ in rig.opens].count((FOLDER + 'DSC_0008.~GY', 0x301)) == 1
    check_clip(rig, c)
    print('7. stale DSC_0008 path for one tick: nothing opened; DSC_0010 embedded')
    assert rig.other_fs == 0, 'only the clips, their temp files, the reports and WL-GYROZ.CFG are touched'
    failures(img)
    power_cut(img)
    # ---- 8f. a 4K MP4 -----------------------------------------------------------------
    rig = Rig(img); rig.writer_init(width=3840)
    c = rig.start('DSC_0040', fps=30000 / 1001, width=3840, ext='P4'); rig.run(1500); rig.stop(c); rig.settle(c)
    tr, rows, m = check_clip(rig, c)
    print("8f. e-VR sites stock; DSC_0040.~P4 -> DSC_0040.MP4 (4K, centre row %.1f ms after, readout 21 ms), %d samples" % (m['C'] / 1000, tr.nf))
    stack.append(rig.stack_used())
    # ---- 8h. Open gate 3:2 ------------------------------------------------------------
    rig = Rig(img); rig.writer_init(width=3840)
    c = rig.start('DSC_0041', fps=30000 / 1001, width=3072); rig.run(1500); rig.stop(c); rig.settle(c)
    tr, rows, m = check_clip(rig, c)
    check_embedded(rig, c, tr, glog(rig)[0])
    print('8h. DSC_0041.MOV 3072x2048: 4K frame timing, the 3:2 area, readout %.1f ms, %d samples' % (m['R'] / 1000, tr.nf))
    stack.append(rig.stack_used())
    # The next clip uses the 4K sensor but has a 1080p video track. A menu
    # change after log_open must not affect its eventual embedded timestamps.
    hq = 0x2001F000
    rig.wr(rig.cell(AUTO) + lay['ctx'] + 56, hq)
    rig.wr(hq, 1); rig.writer_init(width=3840)
    c = rig.start('DSC_0042', width=1920); c['hq'] = True
    rig.run(1500); rig.wr(hq, 0); rig.stop(c); rig.settle(c)
    tr, rows, m = check_clip(rig, c)
    check_embedded(rig, c, tr, glog(rig)[0])
    stack.append(stalls_and_failures(img))
    stack.append(lens_state(img))
    print('IMU-task stack used by the module (hook + embed + report): %d bytes' % max(stack))
    print('imu-embedding OK')


def put_back(img):
    """2b: the clip that starts the module (the stock accel read fails for 0.3 s): its first
    frames came before the frame ring existed; the first-frame copy gives frame 0's time"""
    rig = Rig(img); rig.writer_init()
    c = rig.start('DSC_0011', first_ms=40)
    for _ in range(30): rig.imu_period(res=0)
    rig.run(1500); rig.stop(c); rig.settle(c)
    tr, rows, m = check_clip(rig, c)
    h, _ = glog(rig)
    missed = int(h['frames']['first_n']) - 1
    assert missed >= 5 and h['frames']['first_time'] == 'first_frame_copy' and h['first_frame']['seen'] == '1', h['frames']
    empty = next(k for k, fr in enumerate(tr.frames) if fr['imu'])
    print('2b. module started 0.3 s into DSC_0011: %d frames before its frame ring, timed from the stock '
          'first-frame copy (%d samples for %d frames, the first %d without IMU data)' % (missed, tr.nf, len(c['frames']), empty))

def moving_start(img):
    """Hand-held start (+-6 deg/s wobble), first clip after power-on."""
    rig = Rig(img); rig.writer_init(); rig.imu.wobble = 6
    c = rig.start('DSC_0012'); rig.run(2500); rig.stop(c); rig.settle(c)
    check_clip(rig, c); h, _ = glog(rig)
    assert h['imu']['bias_source'] == str(SRC['clip_moving']), h['imu']
    err = max(abs(a - b) for a, b in zip(bias_of(h), CAM_BIAS_MDPS))
    assert err < 1500, (bias_of(h), CAM_BIAS_MDPS)
    rig = Rig(img, card=card_bias(CAM_BIAS_MDPS)); rig.writer_init(); rig.imu.wobble = 6
    c = rig.start('DSC_0013'); rig.run(2500); rig.stop(c); rig.settle(c)
    check_clip(rig, c); h, _ = glog(rig)
    assert h['imu']['bias_source'] == str(SRC['card']) and bias_of(h) == list(CAM_BIAS_MDPS), h['imu']
    print('3b. hand-held start: no saved bias -> stillest of 3 windows, %d mdps off; with WL-GYROZ.CFG -> the card bias'
          % err)


def failures(img):
    # 8a. the temp file is refused: no track, the clip untouched
    rig = Rig(img, refuse=('.~GY',)); rig.writer_init()
    c = rig.start('DSC_0030'); rig.run(1000); rig.stop(c); rig.settle(c)
    h, _ = glog(rig)
    assert h['embed']['_'] == 'temp_file' and rig.card[rig.mov(c)] == c['orig'] and h['temp']['write_fails'] == '1', h['embed']
    # 8b. a temp write fails mid-clip: the slots written so far, then samples without IMU data at the right times
    rig = Rig(img, fail_write=('~GY', 1)); rig.writer_init()
    c = rig.start('DSC_0031'); rig.run(9000); rig.stop(c); rig.settle(c)   # raw records: 4 KB/s, 24 KB per write
    h, _ = glog(rig)
    tr0 = Track(rig.card[rig.mov(c)], c['orig'])
    n = next(k for k in range(len(tr0.frames) - 1, -1, -1) if tr0.frames[k]['imu']) + 1
    tr, rows, m = check_clip(rig, c, synthetic_from=n)
    assert h['embed']['_'] == 'ok' and h['temp']['write_fails'] == '1' and 0 < n < tr.nf
    assert all(fr['imu'] for fr in tr.frames[1:n]) and not any(fr['imu'] for fr in tr.frames[n:])
    nf31 = tr.nf
    assert FOLDER + 'DSC_0031.~GY' not in rig.card
    # 8c. the clip never appears under its final name: given up after 20 s, the temp file stays
    rig = Rig(img); rig.writer_init()
    c = rig.start('DSC_0032'); rig.run(1000); rig.stop(c, rename=False); rig.until(c['fin_at'] + 21_000_000, ms=50)
    h, _ = glog(rig)
    assert h['embed']['_'] == 'clip_not_found' and int(h['embed']['tries']) > 300 and FOLDER + 'DSC_0032.~GY' in rig.card
    # 8d. no room is needed in free and takes a moov at the end too: the track goes behind the file
    for name, free, last in (('DSC_0033', 200, False), ('DSC_0034', 0x10000, True)):
        rig = Rig(img); rig.writer_init(); rig.free_size, rig.moov_last = free, last
        c = rig.start(name); rig.run(1000); rig.stop(c); rig.settle(c)
        tr, _, _ = check_clip(rig, c)
        h, _ = glog(rig)
        check_embedded(rig, c, tr, h)
    # 8e. a second moov already there (a track from before), a box past the file's end: the clip
    # stays as it was, the temp file stays
    out = []
    for name, tail in (('DSC_0035', box(b'moov', box(b'trak', b''))), ('DSC_0036', struct.pack('>I4s', 4096, b'free'))):
        rig = Rig(img); rig.writer_init(); rig.tail = tail
        c = rig.start(name); rig.run(1000); rig.stop(c); rig.settle(c)
        h, _ = glog(rig)
        assert h['embed']['_'] == 'not_ftyp_moov_mdat' and rig.card[rig.mov(c)] == c['orig'] and FOLDER + name + '.~GY' in rig.card, h['embed']
        out.append(h['embed']['_'])
    print('8. temp file refused -> temp_file, clip untouched; a temp write failing after the first -> %d of %d samples '
          'with IMU data, the rest empty at their frame times; never renamed -> clip_not_found after 20 s, temp kept; '
          'a small free box / moov at the end -> embedded; a second moov / a box past the end -> '
          '%s, clip untouched, temp kept' % (n, nf31, out[0]))
    # 8g. a write to the clip fails part way: the card fills up (a write cut short: the bytes that fit, their count
    # and a failure) at the clip's end, within the first 8 bytes, inside the mdat header, right after it (the next
    # write writes nothing), inside the samples and inside the second moov. What reached the clip behind the stock
    # part is one free box (fewer than 8 bytes have no room for a box header and stay as they are); the stock part
    # is untouched, the top level ends with the file, the camera's reader takes it, the temp file stays. The limit:
    # a card that refuses every write after the header refuses that box's header too, and the mdat header stays
    rig = Rig(img); rig.writer_init()
    c = rig.start('DSC_0079'); rig.run(1000); rig.stop(c); rig.settle(c)
    whole = len(rig.card[rig.mov(c)]) - len(c['orig'])          # what the whole embed appends
    rooms = (0, 5, 12, 16, 16 + 3000, whole - 10)
    left = []
    for i, room in enumerate(rooms + (None,)):
        name = 'DSC_%04d' % (80 + i)
        rig = Rig(img, full=None if room is None else ('MOV', room), fail_write=('MOV', 1) if room is None else None)
        rig.writer_init()
        c = rig.start(name); rig.run(1000); rig.stop(c); rig.settle(c)
        h, _ = glog(rig)
        f, orig = bytes(rig.card[rig.mov(c)]), bytes(c['orig'])
        k = len(f) - len(orig)
        assert h['embed']['_'] == 'write_failed' and FOLDER + name + '.~GY' in rig.card, h['embed']
        assert rig.committed[rig.mov(c)] == len(f) and f[:len(orig)] == orig, 'closed, the stock part untouched'
        assert k == (16 if room is None else room), (k, room)
        assert CAM.accepts(img, f) == 0, 'camera playback'
        if room is not None and k >= 8:
            assert boxes(f, 0, len(f))[-1] == (b'free', len(orig), k, 8), 'one free box to the end of the file'
            assert (h['embed']['left_free'], h['embed']['left_raw']) == (str(k), '0'), h['embed']
        else:
            assert (h['embed']['left_free'], h['embed']['left_raw']) == ('0', str(k)), h['embed']
        left.append(k)
    print('8g. a write to the clip failing part way, the card full %s bytes past the stock file: write_failed, the '
          'stock part untouched, what went in behind it one free box to the end of the file (%s bytes; the %d bytes '
          'of the second case stay as they are, no room for a box header); the camera\'s reader takes every one; '
          'temp kept. A card that refuses every write after the mdat header (that box\'s header too): left_raw %d'
          % (' / '.join(str(x) for x in left[:len(rooms)]), ', '.join(str(x) for x in left[:len(rooms)] if x >= 8),
             left[1], left[-1]))


def real_clip(img, path, keep_dir=None, ratio=None):
    """the firmware's embed on a real camera clip (its frame count and rate; ratio: video frames
    per counted frame, default by the rate: give 4 for slow motion)"""
    data = Path(path).read_bytes()
    vt = [b for b in boxes(data, boxes(data, 0, len(data))[1][1] + 8, sum(boxes(data, 0, len(data))[1][1:3]))
          if b[0] == b'trak' and b'vide' in data[b[1]:b[1] + 400]][0]
    stbl = child(data, child(data, child(data, vt, b'mdia'), b'minf'), b'stbl')
    nf = struct.unpack('>II', body(data, child(data, stbl, b'stsz'))[4:12])[1]
    ts = struct.unpack('>I', body(data, child(data, child(data, vt, b'mdia'), b'mdhd'))[12:16])[0]
    delta = struct.unpack('>I', body(data, child(data, stbl, b'stts'))[12:16])[0]
    file_fps = ts / delta
    width = struct.unpack('>I', body(data, child(data, vt, b'tkhd'))[76:80])[0] >> 16
    r = ratio or (1 if file_fps < 40 else 2 if file_fps < 80 else 4)
    exp = nctg_exposure(data)
    tv = round(192 * math.log2(exp[1] / exp[0])) if exp else 0
    rig = Rig(img); rig.writer_init()
    c = rig.start(Path(path).stem, fps=file_fps * (ratio or 1) if ratio else file_fps, file_fps=file_fps, ratio=r,
                  width=width, tv=tv)
    c['real'] = data; c['exp_tag'] = exp
    rig.run(800); rig.imu.rate = (int(6 * 65.5), int(-3 * 65.5), int(2 * 65.5))
    while len(c['frames']) < nf: rig.imu_period()
    rig.stop(c); c['frames'] = c['frames'][:nf]; c['tvs'] = c['tvs'][:nf]; rig.settle(c)
    tr, rows, m = check_clip(rig, c)
    h, _ = glog(rig)
    assert h['embed']['_'] == 'ok' and tr.nf == nf and int(h['embed']['per_counted']) == r, h['embed']
    assert CAM.accepts(img, data) == 0 and CAM.accepts(img, rig.card[rig.mov(c)]) == 0, 'camera playback'
    print('real clip %s (%.3f fps file, %d video frames per counted frame): %d frames, %d bytes -> track of %d samples '
          '(%d B each, trak %d B), %d IMU samples; every stock byte kept, the camera\'s reader takes it'
          % (Path(path).name, file_fps, r, nf, len(data), tr.nf, tr.slot, tr.trak_len, len(rows)))
    if keep_dir:
        out = Path(keep_dir) / ('embedded_' + Path(path).name)
        out.write_bytes(bytes(rig.card[rig.mov(c)])); print('saved', out)

def power_cut(img):
    """11: the battery comes out at the n-th write of the embed to the clip"""
    seen, n = [], 1
    while True:
        rig = Rig(img); rig.writer_init(); rig.cut = ('MOV', n)
        c = rig.start('DSC_0070'); rig.run(1200); rig.stop(c)
        try:
            rig.settle(c)
        except PowerCut:
            pass
        else:
            assert n > 3, n
            check_clip(rig, c)
            break
        left = rig.after_power_cut(rig.mov(c))
        # every write is behind the stock file and the new length counts from the one close
        assert left == bytes(c['orig']), 'power lost before the close leaves the stock clip'
        seen.append('stock')
        n += 1
    assert seen and set(seen) == {'stock'}
    print('11. power cut before each of the %d writes of the embed: the clip left behind is the stock one every time; '
          'uncut: the whole track' % (n - 1))


def stalls_and_failures(img):
    deepest = 0
    # 9a. temp writes block the IMU task 0.6 s, then 1.6 s
    rig = Rig(img, write_stall={('~GY', 1): 600, ('~GY', 2): 1600}); rig.writer_init()
    c = rig.start('DSC_0060'); rig.run(13000); rig.stop(c); rig.settle(c)   # temp writes at ~6 s and ~12 s
    tr, rows, _ = check_clip(rig, c)
    g = gaps_ms(rows)
    h, ev = glog(rig)
    writes = [e for e in ev if e[1] == 'card_write']
    assert h['clip'].endswith('DSC_0060.MOV') and int(h['card_writes']) >= 2, h
    assert [int(e[2]) for e in writes][:2] == [600, 1600], writes
    stalls = [e[4] for e in ev if e[1] == 'stall']
    assert len(stalls) >= 2 and all(int(v['outside_ms']) < 50 for v in stalls), stalls   # our own time: the write
    big = [x for x in g if x > 100]
    assert h['fifo_overflow'] == '1' and len(big) == 1 and 250 < big[0] < 400, (h, g)
    assert all(x < 40 for x in g if x <= 100), g
    deepest = max(deepest, rig.stack_used())
    print('9a. temp write stalls 0.6 s: no gap; 1.6 s: FIFO overflow, newest 1.275 s kept, one %.0f ms gap; '
          'report: writes %s ms, overflow %s, gaps %s' % (big[0], [int(e[2]) for e in writes], h['fifo_overflow'], h['gaps'].split(',')[0]))
    # 9b. failed FIFO data and count reads, failed stock reads: nothing lost
    rig = Rig(img); rig.writer_init()
    c = rig.start('DSC_0061'); rig.run(1500)
    rig.fail_reads = {0x30: 1}; rig.run(300)
    rig.fail_reads = {0x2E: 2}; rig.run(300)
    for _ in range(20): rig.imu_period(res=0)                   # 200 ms of failed stock reads
    rig.run(1000); rig.stop(c); rig.settle(c)
    tr, rows, _ = check_clip(rig, c)
    h, ev = glog(rig)
    assert gaps_ms(rows) == [], gaps_ms(rows)
    assert h['data_read_fail'] == '1' and h['count_read_fail'] == '2' and h['stock_read_fail'] == '20' and h['gaps'].startswith('0,'), h
    check_clock(rows, 5.0)
    print('9b. failed FIFO data read, 2 failed count reads, 200 ms of failed stock reads: no gap; '
          'report: data %s, count %s, stock %s, max tick %s ms' % (h['data_read_fail'], h['count_read_fail'],
                                                                         h['stock_read_fail'], h['max_tick_ms']))
    # 9c. something else rewrites the gyro set-up while recording
    rig = Rig(img); rig.writer_init()
    c = rig.start('DSC_0062'); rig.run(1500)
    rig.imu.r[0x4E] = STOCK_REGS[0x4E]; rig.run(1000)             # gyro switched off by "stock"
    rig.imu.r[0x16] = 0x00; rig.run(1000)                         # FIFO back to bypass
    rig.imu.r[0x4F] = 0x48; rig.run(1500)                         # ODR changed to 100 Hz behind our back
    assert rig.imu.r[0x4E] & 0x0C == 0x0C and rig.imu.r[0x16] == 0x40 and rig.imu.r[0x4F] == 0x47, 'set-up redone'
    rig.stop(c); rig.settle(c)
    tr, rows, _ = check_clip(rig, c)
    h, ev = glog(rig)
    changed = [e for e in ev if e[1] == 'gyro_setup_changed']
    g = gaps_ms(rows)
    assert h['gyro_setup_changed'] == '3' and len(changed) == 3, (h, changed)
    assert len(g) == 3 and all(g_ < 100 for g_ in g), g       # off, bypass, and the re-set-up after the ODR check
    print('9c. gyro switched off, FIFO set to bypass, ODR changed: %s noticed and redone, gaps %s ms'
          % (h['gyro_setup_changed'], g))
    # 9f. a gyro set-up write fails once (a transient I2C error): at the clip's start the set-up goes in on a later
    # tick and the clip gets its track; at its end the stock registers are written again until all are back (a build
    # that took the failed restore for done left the gyro at 200 Hz with its FIFO on until the next clip)
    rig = Rig(img); rig.writer_init()
    rig.fail_writes = {0x4E: 1}                                  # the power write of the first set-up
    c = rig.start('DSC_0066'); rig.run(1500)
    assert rig.fail_writes[0x4E] == 0 and rig.imu.r[0x4E] & 0x0C == 0x0C and rig.imu.r[0x16] == 0x40, 'set up later'
    rig.fail_writes = {0x5F: 1}                                  # the first write of the restore
    rig.stop(c); rig.settle(c); rig.run(500, ms=50)
    h, _ = glog(rig)
    assert h['embed']['_'] == 'ok' and int(h['gyro_setup_write_fails']) >= 1, (h['embed'], h['gyro_setup_write_fails'])
    assert rig.fail_writes[0x5F] == 0 and all(rig.imu.r[k] == v for k, v in STOCK_REGS.items()) and rig.per() == 50, \
        ({k: hex(rig.imu.r[k]) for k in STOCK_REGS}, rig.per())
    x0 = rig.st['xfers']; rig.run(500, ms=50); assert rig.st['xfers'] == x0, 'idle once restored'
    tr, rows, _ = check_clip(rig, c, synthetic_from=None)
    print('9f. a failed gyro set-up write at the clip\'s start: set up on a later tick, the clip embedded (%d samples); '
          'a failed write of the restore at its end: written again, every stock register and the 50 ms period back, '
          'then idle' % tr.nf)
    # 9d. the stock side holds the IMU task 1.1 s (its 200 ms periodic callback ran, the
    # orientation changed and the camera turned to portrait): reported as outside our hook.
    # 59.94p, zoomed during the pause: the focal change still starts at its own frame
    # (check_clip; an earlier build applied it after the pause)
    rig = Rig(img); rig.writer_init()
    c = rig.start('DSC_0063', fps=60000 / 1001, focal=lambda k: 12 if k < 100 else 16); rig.run(1500)
    rig.acc = (-8150, 200, 600)
    rig.stock_pause(1100, fire_slot=2, orient=3)
    rig.run(1000); rig.stop(c); rig.settle(c)
    tr, rows, _ = check_clip(rig, c)
    h, ev = glog(rig)
    stall = [e[4] for e in ev if e[1] == 'stall']; after = [e[4] for e in ev if e[1] == 'after_stall']
    assert len(stall) == 1 and len(after) == 1, ev
    v, a = stall[0], after[0]
    assert 1100 <= int(v['tick_ms']) <= 1130 and int(v['outside_ms']) >= 1100, v
    assert abs(int(a['fifo_bytes']) - 1110 // 5 * 8) <= 16 and abs(int(a['clock_err_us'])) < 20000, a
    assert int(a['valid']) * 8 == int(a['fifo_bytes']) & ~7, a
    assert gaps_ms(rows) == [] and h['stalls'] == '1' and h['overlaps'] == '0', (gaps_ms(rows), h)
    assert rows[-1][4:] == tuple(f32(x * f32(ACC_SCALE)) for x in (-8150, 200, 600))
    # 9e. one FIFO data transfer hits the stock 1000 ms completion timeout (camera DSC_8140)
    rig2 = Rig(img); rig2.writer_init()
    c = rig2.start('DSC_0064', focal=lambda k: 12 if k < 50 else 16); rig2.run(1500)
    rig2.slow_reads = {0x30: [1000]}; rig2.run(1000); rig2.stop(c); rig2.settle(c)
    h2, ev2 = glog(rig2)
    tr2, rows2, _ = check_clip(rig2, c)
    zoom2 = [k for k, fr in enumerate(tr2.frames) if fr['focal'] and fr['focal'] > 14][0]
    assert zoom2 in (50, 51), zoom2
    slow = [e[4] for e in ev2 if e[1] == 'i2c_slow']; st2 = [e[4] for e in ev2 if e[1] == 'stall']
    assert len(slow) == 1 and slow[0]['reg'] == '48' and int(slow[0]['len']) <= 16 and slow[0]['ok'] == '1', slow
    assert 1000 <= int(slow[0]['ms']) <= 1010 and h2['i2c_slow']['_'] == '1' and h2['i2c_slow']['max_ms'].startswith('100'), (slow, h2['i2c_slow'])
    assert len(st2) == 1 and int(st2[0]['outside_ms']) < 50 and gaps_ms(rows2) == [], (st2, gaps_ms(rows2))
    assert rig2.max_fifo_rx == 16, rig2.max_fifo_rx
    zoom = [k for k, fr in enumerate(tr.frames) if fr['focal'] and fr['focal'] > 14][0]
    assert zoom in (100, 101), zoom
    print('9d. stock side holds the IMU task 1.1 s: stall %s ms, outside our hook %s ms; FIFO %s bytes, no gap; '
          'accel follows the portrait turn; 59.94p zoomed in the pause: 16 mm from video frame %d (zoom at 100)'
          % (v['tick_ms'], v['outside_ms'], a['fifo_bytes'], zoom))
    print('9e. a FIFO data transfer waits 1000 ms: i2c_slow reg 0x30, %s bytes, %s ms; the stall is inside our hook '
          '(outside %s ms); no gap; FIFO transfers <= 16 bytes; zoomed in the stall: 16 mm from frame %d (zoom at 50)'
          % (slow[0]['len'], slow[0]['ms'], st2[0]['outside_ms'], zoom2))
    return max(deepest, rig.stack_used(), rig2.stack_used())


def lens_state(img):
    """12. standard FrameMetadata.ois rows at several status/frame rates, dedup/heartbeat, VR off, and torn read retry"""
    def clip(name, lens, rig=None, active=True, dup=1, static=False, rec_step=1, **mode):
        rig = rig or Rig(img); rig.writer_init(width=mode.get('width', 1920))
        rig.lens = lens; rig.lens_active = active; rig.lens_dup = dup; rig.lens_static = static
        rig.rec_step = rec_step
        c = rig.start(name, **mode); rig.run(1500); rig.stop(c); rig.settle(c)
        tr, rows, m = check_clip(rig, c)
        h, _ = glog(rig); check_embedded(rig, c, tr, h)
        return rig, tr, h['lens_vr'], m, c
    out = []
    for name, lens, expect_locked, mode in (
            ('DSC_0050', (1, 12000), '0', dict(fps=24000 / 1001, width=3840)),
            ('DSC_0051', (0, 33000), None, dict(fps=30000 / 1001)),
            ('DSC_0052', (1, 1000), '0', dict(fps=60000 / 1001)),
            ('DSC_0053', (1, 8000), '0', dict(fps=120000 / 1001))):
        rig, tr, v, m, _ = clip(name, lens, **mode)
        per = sum(map(len, tr.ois)) / tr.nf
        want = min(m['period'] / 10000, m['period'] / lens[1])       # one a tick at most
        assert abs(per - want) < 0.15 * want + 0.05, (name, per, want)
        assert v['lens_kind'] == str(lens[0]) and v['torn'] == '0', v
        if expect_locked is not None:
            assert v['locked'] == expect_locked, (name, v)
        out.append('%.0fp, a status per %g ms: %.2f a frame' % (mode['fps'], lens[1] / 1000, per))
    for i, lens in enumerate(((2, 8000), (3, 8000), (0, 0))):           # two F kinds, no lens
        rig, tr, v, _, _ = clip('DSC_005%d' % (4 + i), lens)
        assert v['read'] == v['written'] == '0' and not any(tr.ois) and v['locked'] == '0', v
    # VR off (0xDF=0x70, tx/ty=0x8000): state tracked, zero OIS samples emitted
    rig, tr, v, _, _ = clip('DSC_0057', (1, 8000), active=False)
    assert v['read'] == v['written'] == '0' and not any(tr.ois) and v['locked'] == '0', v
    assert int(v['last_state'], 16) & 0xFF == 0x70, v
    # 60 Hz status packets with 30 Hz VR refresh (every 2 packets share x,y,tx,ty)
    rig, tr, v, m, _ = clip('DSC_0059', (1, 16000), dup=2)
    dup_rows = [(t, sx, sy) for fr in tr.ois for t, sx, sy in fr]
    dup_dur_s = (dup_rows[-1][0] - dup_rows[0][0]) / 1e6
    dup_hz = (len(dup_rows) - 1) / dup_dur_s
    assert 24.0 <= dup_hz <= 38.0, (len(dup_rows), dup_dur_s, dup_hz)
    # stationary active VR lens: emits heartbeat anchors (>=66 ms apart), not 60 Hz duplicates
    rig, tr, v, m, _ = clip('DSC_0060', (1, 16000), static=True)
    st_rows = [(t, sx, sy) for fr in tr.ois for t, sx, sy in fr]
    assert 12 <= len(st_rows) <= 28 and v['locked'] == '0', (len(st_rows), v)
    assert all(b[0] - a[0] >= 65000 for a, b in zip(st_rows, st_rows[1:])), st_rows[:5]
    # VSYNC-locked 29.97 Hz lens refresh inside 60 Hz packets (real Z30 REC_COUNT step: 1 at 30p, 2 at 60p)
    locked_out = []
    for name, rec_step, mode in (('DSC_0061', 1, dict(fps=30000 / 1001, width=3840)),
                                 ('DSC_0062', 2, dict(fps=60000 / 1001, width=1920))):
        rig, tr, v, m, c = clip(name, (1, 16683), dup=2, rec_step=rec_step, **mode)
        h_l = glog(rig, name)[0]
        counted_us = float(h_l['frames']['counted_us'])
        disp_us = float(c['disp'])
        if rec_step == 2:
            assert 15000.0 <= counted_us <= 18000.0, (name, counted_us)
        assert v['locked'] == '1' and 0 <= int(v['phi_us']) < int(disp_us) + 1, (name, v, disp_us)
        lk_rows = [t for fr in tr.ois for t, _, _ in fr]
        dts = [b - a for a, b in zip(lk_rows, lk_rows[1:])]
        max_err = max(abs(dt - round(dt / disp_us) * disp_us) for dt in dts)
        assert max_err <= 2.0, (name, max_err, disp_us, dts[:10])
        locked_out.append('%s locked phi=%sus err=%.2fus' % (name, v['phi_us'], max_err))
    # 1080p 119.88p with real REC_COUNT step=4 and unlocked/drifting lens cadence -> safely stays unlocked
    rig, tr, v, m, c = clip('DSC_0063', (1, 17200), dup=2, rec_step=4, fps=120000 / 1001, width=1920)
    h_l = glog(rig, 'DSC_0063')[0]
    assert 7500.0 <= float(h_l['frames']['counted_us']) <= 9500.0 and v['locked'] == '0', (h_l['frames'], v)
    locked_out.append('DSC_0063 120p unlocked')
    # the lens refills the buffer we are reading (two statuses later), once
    rig = Rig(img); hit = []
    def refill(uc, access, address, size, value, data):
        n = rig.cell(lens_vr.STATUS_COUNTER)
        if hit or rig.rec is None or address != lens_vr.STATUS_BUFFERS[n & 1] + 0xF7: return
        hit.append(n)
        for k in (n + 1, n + 2): uc.mem_write(lens_vr.STATUS_BUFFERS[k & 1], lens_packet(k, active=True))
        rig.wr(lens_vr.STATUS_COUNTER, n + 2)
    rig.u.hook_add(UC_HOOK_MEM_READ, refill, begin=lens_vr.STATUS_BUFFERS[0], end=lens_vr.STATUS_BUFFERS[1] + 0x102)
    rig.lens = (1, 8000); rig.writer_init()
    c = rig.start('DSC_0058'); rig.run(1000); rig.stop(c); rig.settle(c)
    v = glog(rig)[0]['lens_vr']
    tr = Track(rig.card[rig.mov(c)], c['orig'])
    valid = {expected_ois(lens_packet(k, active=True)) for k in range(hit[0] - 300, hit[0] + 300)}
    rows = [(sx, sy) for fr in tr.ois for _, sx, sy in fr]
    assert rows and all(pair in valid for pair in rows), 'an OIS row mixed from two statuses'
    assert hit and v['torn'] == '1', v
    print('12. lens OIS rows: ' + '; '.join(out) + '; dedup 60->%.1f Hz; static heartbeat %d rows; ' % (dup_hz, len(st_rows))
          + '; '.join(locked_out) + '; none when VR off / other kinds / no lens; a status refilled while read is read again')
    return rig.stack_used()


if __name__ == '__main__':
    args = sys.argv[1:]
    kd = real = None
    if '--keep' in args:
        i = args.index('--keep'); kd = args[i + 1]; del args[i:i + 2]
    if '--real-clip' in args:
        i = args.index('--real-clip'); real = args[i + 1]; del args[i:i + 2]
    if real:
        real_clip(Path(args[0]).read_bytes(), real, kd)
    else:
        main(*args, keep_dir=kd)
