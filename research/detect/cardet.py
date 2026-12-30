# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Car detector (Z30TinyDet v1) for the camera CPU: model packer, integer reference, Unicorn runner.

The C kernel in research/detect/modules/cardet/ and `reference()` here implement the same
integer arithmetic, so their outputs must be identical byte for byte:

  activations  uint8, zero point 0; scale 1/255 (input), 6/255 (ReLU6 outputs), 12/255 (FPN sum)
  conv         acc = sum(q_in * w_q)  (int32; w_q int8 per output channel)
  ReLU6 layer  q_out = clamp((acc * M[oc] + B[oc]) >> S, 0, 255)       (64-bit product)
               M = s_in * w_scale * 255/6 * 2^S,  B = bias * 255/6 * 2^S + 2^(S-1)
  head         y_q8 = (acc * M[oc] + B[oc]) >> S   (logits in Q8; M = s_in * w_scale * 256 * 2^S)
  FPN sum      q = round_half_even((p3 + up2x(lat)) / 2)   (scale 12/255)

The only differences from export_int8.FakeINT8Net are fixed-point rounding (round half up in
the requantization, M / B rounded to 2^-S) instead of float with round half to even; `compare` measures them.

Usage:
  cardet.py pack  car_int8.bin OUT.cdt
  cardet.py run   BUILD_DIR MODEL.cdt IMAGE.png [--region X Y W H]   (Unicorn; prints boxes, instructions)
  cardet.py eval  CKPT.pt car_int8.bin                    (AP50 on car/data/val.jsonl: fp32, FakeINT8Net, this)
  cardet.py log   CD.BIN [--model car_int8.bin] [--png DIR] (camera log from tools/read_cardet.py: timing,
                                                           boxes recomputed from the logged input images)
"""
import argparse
import math
import struct
import sys
from pathlib import Path

import numpy as np

MAGIC = b'CDT1'
IN_W, IN_H, GRID_W, GRID_H, STRIDE = 160, 112, 20, 14, 8
NLAYERS = 19
L_P3, L_LAT, L_FPN_IN, L_HEAD = 10, 15, 16, 18      # graph positions the C code hard-wires
HDR_WORDS = 8 + NLAYERS
SIG_N, SIG_LO, SIG_STEP = 256, -2048, 16             # sigmoid table over Q8 logits [-8, 8)
EXP_LO, EXP_HI, EXP_STEP = -640, 1024, 16            # exp table over clamp(-2.5, 4.0) in Q8
EXP_N = (EXP_HI - EXP_LO) // EXP_STEP + 1
SCORE_THR = 0.35
NMS_IOU_PCT = 45
BOX_BYTES = 12
MAX_CAND = 72                                        # local maxima kept, in grid order


# ---------------------------------------------------------------- model file (export_int8 'Z30D')

def read_z30d(path):
    b = Path(path).read_bytes()
    if b[:4] != b'Z30D':
        raise ValueError('not a Z30D file')
    ver, n, in_w, in_h = struct.unpack_from('<4I', b, 4)
    if ver != 1 or n != NLAYERS or (in_w, in_h) != (IN_W, IN_H):
        raise ValueError(f'need a v1 160x112 model with {NLAYERS} layers, got v{ver} {n} {in_w}x{in_h}')
    o, layers = 20, []
    for _ in range(n):
        oc, ic, kh, kw, stride, pad, flags = struct.unpack_from('<7I', b, o); o += 28
        ws = np.frombuffer(b, '<f4', oc, o).astype(np.float64); o += 4 * oc
        bias = np.frombuffer(b, '<f4', oc, o).astype(np.float64); o += 4 * oc
        wq = np.frombuffer(b, np.int8, oc * ic * kh * kw, o).reshape(oc, ic, kh, kw).copy(); o += oc * ic * kh * kw
        o = (o + 3) & ~3
        layers.append(dict(oc=oc, ic=ic, k=kh, stride=stride, pad=pad, groups=flags & 0xFFFF,
                           relu6=bool((flags >> 16) & 1), dil=(flags >> 24) or 1,   # older exports store 0
w_scale=ws, bias=bias, wq=wq))
    _check_graph(layers)
    return layers


def _check_graph(layers):
    for i, l in enumerate(layers):
        dw = l['groups'] > 1
        if l['dil'] != 1 or l['k'] not in (1, 3) or (dw and (l['ic'] != 1 or l['groups'] != l['oc'])):
            raise ValueError(f'layer {i}: unsupported shape {l["oc"]}x{l["ic"]}x{l["k"]} g{l["groups"]}')
        if l['pad'] != l['k'] // 2 or l['relu6'] != (i != L_HEAD):
            raise ValueError(f'layer {i}: unexpected padding or activation')


# (oc, ic, k, stride, depthwise) of Z30TinyDet(width=1.0), the graph the C code runs
V1_SHAPES = [(16, 1, 3, 2, 0),
             (16, 1, 3, 2, 1), (32, 16, 1, 1, 0), (32, 1, 3, 1, 1), (32, 32, 1, 1, 0),
             (32, 1, 3, 2, 1), (64, 32, 1, 1, 0), (64, 1, 3, 1, 1), (64, 64, 1, 1, 0),
             (64, 1, 3, 1, 1), (64, 64, 1, 1, 0),
             (64, 1, 3, 2, 1), (96, 64, 1, 1, 0), (96, 1, 3, 1, 1), (96, 96, 1, 1, 0),
             (64, 96, 1, 1, 0), (64, 1, 3, 1, 1), (64, 64, 1, 1, 0), (5, 64, 1, 1, 0)]


def synthetic_layers(seed=0, obj_bias=-0.5):
    """Random weights in the v1 graph (for tests without a trained model). Hidden-layer scales
    keep activations spread (some zeros, a few saturated); the head is calibrated on a random
    image to mean ~0 and spread ~2 per channel, then obj_bias shifts the objectness logit."""
    rng = np.random.default_rng(seed)
    layers = []
    for i, (oc, ic, k, stride, dw) in enumerate(V1_SHAPES):
        wq = rng.integers(-127, 128, (oc, ic, k, k)).astype(np.int8)
        fan = ic * k * k
        ws = rng.uniform(0.5, 1.5, oc) * (9.0 / (127 * math.sqrt(fan) * 255 * input_scale(i)))
        bias = rng.uniform(-0.5, 1.5, oc)
        layers.append(dict(oc=oc, ic=ic, k=k, stride=stride, pad=k // 2, groups=oc if dw else 1,
                           relu6=i != L_HEAD, dil=1, w_scale=ws, bias=bias, wq=wq))
    head = layers[L_HEAD]
    head['bias'] = np.zeros(head['oc'])
    img = rng.integers(0, 256, (IN_H, IN_W)).astype(np.uint8)
    y = reference(pack(layers), img).reshape(head['oc'], -1) / 256.0
    sd = np.maximum(y.std(axis=1), 1e-3)
    head['w_scale'] = head['w_scale'] * 2.0 / sd
    head['bias'] = -y.mean(axis=1) * 2.0 / sd + rng.uniform(-0.5, 0.5, head['oc'])
    head['bias'][0] += obj_bias
    _check_graph(layers)
    return layers


def input_scale(i):
    return 1 / 255 if i == 0 else 12 / 255 if i == L_FPN_IN else 6 / 255


def requant_params(layers):
    """Per layer (shift, M int64[oc], B int64[oc]) as described in the module docstring."""
    out = []
    for i, l in enumerate(layers):
        out_mul = 256.0 if i == L_HEAD else 255.0 / 6.0
        m = input_scale(i) * l['w_scale'] * out_mul
        b = l['bias'] * out_mul
        s = min(40, 30 - math.frexp(float(np.max(np.abs(m))))[1])      # largest |M| in [2^29, 2^30)
        M = np.round(m * 2.0 ** s).astype(np.int64)
        B = np.round(b * 2.0 ** s).astype(np.int64) + (1 << (s - 1))
        assert np.all(np.abs(M) < 2 ** 31) and np.all(np.abs(B) < 2 ** 62)
        out.append((s, M, B))
    return out


def tables():
    sig = [min(65535, round(65536 / (1 + math.exp(-(SIG_LO + i * SIG_STEP + SIG_STEP / 2) / 256))))
           for i in range(SIG_N)]
    ex = [round(STRIDE * 256 * math.exp((EXP_LO + i * EXP_STEP) / 256)) for i in range(EXP_N)]
    return np.array(sig, np.int64), np.array(ex, np.int64)


def score_thr_q8(thr=SCORE_THR):
    return math.ceil(256 * math.log(thr / (1 - thr)))


def pack(layers, thr=SCORE_THR):
    """CDT1 blob, little endian, offsets from the blob start:
      0  'CDT1', u32 nlayers, u16 in_w, u16 in_h, s32 obj threshold (Q8 logit),
         u32 sigmoid table off (u16[256]), u32 exp table off (u32[EXP_N]), u32 reserved x2,
         u32 layer record off[nlayers]
      layer record (8-aligned): u16 oc, u16 ic, u8 k, u8 stride, u8 dw, u8 shift,
         u32 w off (int8[oc][ic][k][k]), u32 M off (s32[oc]), u32 B off (s64[oc], 8-aligned)
    """
    rq = requant_params(layers)
    sig, ex = tables()
    blob = bytearray(HDR_WORDS * 4)

    def put(data, align=4):
        while len(blob) % align:
            blob.append(0)
        off = len(blob)
        blob.extend(data)
        return off

    sig_off = put(sig.astype('<u2').tobytes())
    exp_off = put(ex.astype('<u4').tobytes())
    rec = []
    for l, (s, M, B) in zip(layers, rq):
        b_off = put(B.astype('<i8').tobytes(), 8)
        m_off = put(M.astype('<i4').tobytes())
        w_off = put(l['wq'].astype(np.int8).tobytes())
        rec.append(put(struct.pack('<HHBBBBIII', l['oc'], l['ic'], l['k'], l['stride'],
                                   int(l['groups'] > 1), s, w_off, m_off, b_off), 8))
    put(b'', 8)
    struct.pack_into(f'<4sIHHiIIII{NLAYERS}I', blob, 0, MAGIC, NLAYERS, IN_W, IN_H, score_thr_q8(thr),
                     sig_off, exp_off, 0, 0, *rec)
    return bytes(blob)


def unpack(blob):
    """Read a CDT1 blob back into (layers, requant params, thr, sig, exp) for the reference."""
    magic, n, in_w, in_h, thr, sig_off, exp_off, _, _ = struct.unpack_from('<4sIHHiIIII', blob, 0)
    assert magic == MAGIC and n == NLAYERS and (in_w, in_h) == (IN_W, IN_H)
    recs = struct.unpack_from(f'<{n}I', blob, 32)
    layers, rq = [], []
    for r in recs:
        oc, ic, k, stride, dw, s, w_off, m_off, b_off = struct.unpack_from('<HHBBBBIII', blob, r)
        wq = np.frombuffer(blob, np.int8, oc * ic * k * k, w_off).reshape(oc, ic, k, k)
        layers.append(dict(oc=oc, ic=ic, k=k, stride=stride, pad=k // 2, groups=oc if dw else 1, wq=wq))
        rq.append((s, np.frombuffer(blob, '<i4', oc, m_off).astype(np.int64),
                   np.frombuffer(blob, '<i8', oc, b_off).astype(np.int64)))
    sig = np.frombuffer(blob, '<u2', SIG_N, sig_off).astype(np.int64)
    ex = np.frombuffer(blob, '<u4', EXP_N, exp_off).astype(np.int64)
    return layers, rq, thr, sig, ex


# ---------------------------------------------------------------- integer reference

def _conv_acc(x, l):
    """x: int64 (N, C, H, W) -> exact int64 accumulators via float64 conv (|values| < 2^53)."""
    import torch
    import torch.nn.functional as F
    w = torch.from_numpy(l['wq'].astype(np.float64))
    y = F.conv2d(torch.from_numpy(x.astype(np.float64)), w, stride=l['stride'], padding=l['pad'],
                 groups=l['groups'])
    return y.numpy().astype(np.int64)


def _requant(acc, s, M, B, relu6):
    v = (acc * M[None, :, None, None] + B[None, :, None, None]) >> s
    return np.clip(v, 0, 255) if relu6 else v


def reference(blob, img):
    """img: uint8 (N, 112, 160) or (112, 160). Returns head logits int64 (N, 5, 14, 20) in Q8."""
    layers, rq, *_ = unpack(blob) if isinstance(blob, (bytes, bytearray)) else blob
    x = np.asarray(img, np.int64)
    single = x.ndim == 2
    x = x.reshape(-1, 1, IN_H, IN_W)
    p3 = None
    for i, (l, (s, M, B)) in enumerate(zip(layers, rq)):
        if i == L_FPN_IN:       # x is the lateral projection of the stride-16 map
            up = x.repeat(2, axis=2).repeat(2, axis=3)[:, :, :p3.shape[2], :p3.shape[3]]
            t = p3 + up
            x = (t >> 1) + (t & (t >> 1) & 1)     # round half to even, as FakeINT8Net
        x = _requant(_conv_acc(x, l), s, M, B, i != L_HEAD)
        if i == L_P3:
            p3 = x
    return x[0] if single else x


def prep_reference(region, out_w=IN_W, out_h=IN_H):
    """Area average of a (rh, rw) uint8 region into (out_h, out_w), rounding half up."""
    r = np.asarray(region, np.int64)
    rh, rw = r.shape
    out = np.zeros((out_h, out_w), np.int64)
    xs = [(ox * rw) // out_w for ox in range(out_w + 1)]
    ys = [(oy * rh) // out_h for oy in range(out_h + 1)]
    for oy in range(out_h):
        for ox in range(out_w):
            blk = r[ys[oy]:ys[oy + 1], xs[ox]:xs[ox + 1]]
            n = blk.size
            out[oy, ox] = (int(blk.sum()) + n // 2) // n
    return out.astype(np.uint8)


def decode_reference(blob, head, rw, rh, max_det=8):
    """Boxes (x1, y1, x2, y2, score Q16) in region pixels, as the C decode produces them."""
    _, _, thr, sig, ex = unpack(blob)
    h = np.asarray(head, np.int64)
    obj = h[0]

    def sg(v): return int(sig[min(SIG_N - 1, max(0, (int(v) - SIG_LO) >> 4))])
    def ep(v): return int(ex[(min(EXP_HI, max(EXP_LO, int(v))) - EXP_LO) >> 4])

    cand = []
    for gy in range(GRID_H):
        for gx in range(GRID_W):
            v = obj[gy, gx]
            if v < thr:
                continue
            nb = obj[max(0, gy - 1):gy + 2, max(0, gx - 1):gx + 2]
            if v < nb.max() or len(cand) == MAX_CAND:
                continue
            cx = ((gx << 16) + sg(h[1, gy, gx])) >> 5            # Q8 input pixels
            cy = ((gy << 16) + sg(h[2, gy, gx])) >> 5
            bw, bh = ep(h[3, gy, gx]), ep(h[4, gy, gx])
            x1 = min(IN_W << 8, max(0, cx - (bw >> 1))); x2 = min(IN_W << 8, max(0, cx + (bw >> 1)))
            y1 = min(IN_H << 8, max(0, cy - (bh >> 1))); y2 = min(IN_H << 8, max(0, cy + (bh >> 1)))
            box = ((x1 * rw) // (IN_W << 8), (y1 * rh) // (IN_H << 8),
                   (x2 * rw) // (IN_W << 8), (y2 * rh) // (IN_H << 8))
            cand.append((sg(v), gy * GRID_W + gx, box))
    cand.sort(key=lambda c: (-c[0], c[1]))
    kept = []
    for score, _, b in cand:
        if len(kept) >= max_det:
            break
        ok = True
        for k in kept:
            iw = min(b[2], k[2]) - max(b[0], k[0]); ih = min(b[3], k[3]) - max(b[1], k[1])
            inter = max(0, iw) * max(0, ih)
            union = (b[2] - b[0]) * (b[3] - b[1]) + (k[2] - k[0]) * (k[3] - k[1]) - inter
            if inter * 100 >= NMS_IOU_PCT * union:
                ok = False
                break
        if ok:
            kept.append((*b, score))
    return kept


# ---------------------------------------------------------------- camera log (cardet_card.c)

LOG_MAGICS = (b'CARDET1\0', b'CARDET2\0')
LOG_MAGIC = LOG_MAGICS[-1]
LOG_HDR = ('magic0', 'magic1', 'slot_bytes', 'cap', 'nrec', 'runs', 'seen', 'every', 'last_t_us',
           't_sum_us', 't_max_us', 'work_bytes', 'hdr_bytes', 'rejects', 'overlaps', 'failures')
LOG_REC = ('seq', 't_us', 'seen', 'cmd', 'addr', 'w', 'h', 'stride', 't_prep', 't_infer', 't_decode',
           'nbox', 'obj_max', 'obj_arg')
REC_HDR = 0xA0


def parse_log(data):
    """(header dict, [record dict with 'boxes' and 'image']) from a log read off the camera."""
    if data[:8] not in LOG_MAGICS:
        raise ValueError(f'not a cardet log ({data[:8]!r})')
    h = dict(zip(LOG_HDR, struct.unpack_from('<16I', data, 0)))
    h['probes'] = []
    if data[:8] == b'CARDET2\0':
        h['nprobe'], h['stage'], h['t_load_us'], h['flags'] = struct.unpack_from('<4I', data, 0x40)
        for k in range((h['hdr_bytes'] - 0x50) // 32):
            t, kind, w0, cpsr, sp, fpexc, cpacr, _ = struct.unpack_from('<8I', data, 0x50 + 32 * k)
            if t:
                h['probes'].append(dict(slot=k, t_us=t, kind=kind, w0=w0, cpsr=cpsr, sp=sp, fpexc=fpexc,
                                        cpacr=cpacr))
    recs = []
    for i in range(h['nrec']):
        off = h['hdr_bytes'] + i * h['slot_bytes']
        if off + h['slot_bytes'] > len(data):
            break
        r = dict(zip(LOG_REC, struct.unpack_from('<14I', data, off)))
        r['nbox'] = struct.unpack('<i', struct.pack('<I', r['nbox']))[0]
        r['obj_max'] = struct.unpack('<i', struct.pack('<I', r['obj_max']))[0]
        r['boxes'] = [struct.unpack_from('<4hH', data, off + 0x40 + BOX_BYTES * k) for k in range(max(0, r['nbox']))]
        r['image'] = np.frombuffer(data, np.uint8, IN_W * IN_H, off + REC_HDR).reshape(IN_H, IN_W)
        recs.append(r)
    return h, recs


def check_log(data, blob, png_dir=None):
    """Recompute every logged run from its input image; returns (header, records, mismatches)."""
    h, recs = parse_log(data)
    bad = []
    for r in recs:
        head = reference(blob, r['image'])
        want = decode_reference(blob, head, r['w'], r['h'])
        r['match'] = want == r['boxes'] and int(head[0].max()) == r['obj_max']
        if not r['match']:
            bad.append((r['seq'], want, r['boxes']))
    if png_dir:
        from PIL import Image, ImageDraw
        png_dir = Path(png_dir)
        png_dir.mkdir(parents=True, exist_ok=True)
        for r in recs:
            im = Image.fromarray(r['image']).resize((r['w'], r['h']), Image.NEAREST).convert('RGB')
            d = ImageDraw.Draw(im)
            for b in r['boxes']:
                d.rectangle(b[:4], outline=(0, 255, 0), width=2)
                d.text((b[0] + 2, b[1] + 1), f'{b[4] / 65536:.2f}', fill=(0, 255, 0))
            im.save(png_dir / f'r{r["seq"]:05d}_{r["t_us"] // 1000:08d}ms_{len(r["boxes"])}box.png')
    return h, recs, bad


CPU_MODES = {0x10: 'USR', 0x11: 'FIQ', 0x12: 'IRQ', 0x13: 'SVC', 0x16: 'MON', 0x17: 'ABT', 0x1A: 'HYP',
             0x1B: 'UND', 0x1F: 'SYS'}


def probe_report(h):
    """One line per distinct hook context: mode, interrupt masks, VFP state, SP range, commands."""
    groups = {}
    for p in h['probes']:
        key = (p['kind'], p['cpsr'] & 0x1F, (p['cpsr'] >> 6) & 3, p['fpexc'], p['cpacr'])
        groups.setdefault(key, []).append(p)
    lines = []
    for (kind, mode, masks, fpexc, cpacr), ps in sorted(groups.items()):
        cmds = sorted({p['w0'] for p in ps})
        sps = [p['sp'] for p in ps]
        vfp = ('user mode' if fpexc == 0xFFFFFFFF else 'CPACR denies cp10' if fpexc == 0xFFFFFFFE
               else f'FPEXC.EN={fpexc >> 30 & 1}')
        lines.append(f'  kind {kind} {CPU_MODES.get(mode, hex(mode))} IRQ{"off" if masks & 2 else "on"} '
                     f'FIQ{"off" if masks & 1 else "on"} {vfp} (FPEXC {fpexc:#010x} CPACR {cpacr:#010x}) '
                     f'SP {min(sps):#010x}..{max(sps):#010x} x{len(ps)} cmds ' + ' '.join(f'{c:#x}' for c in cmds[:8]))
    return lines


def log_report(h, recs, bad):
    lines = []
    if 'nprobe' in h:
        lines.append(f'kernel {"NEON" if h["flags"] & 1 else "scalar"}; hook calls probed {h["nprobe"]}, '
                     f'stage {h["stage"]}')
        lines += probe_report(h)
    lines += [f'runs {h["runs"]} (stored {h["nrec"]} of cap {h["cap"]}), detections seen {h["seen"]}, '
             f'one in {h["every"]}; rejects {h["rejects"]}, overlaps {h["overlaps"]}, failures {h["failures"]}']
    if h['runs']:
        lines.append(f'total time per run: mean {h["t_sum_us"] / h["runs"] / 1000:.2f} ms, '
                     f'max {h["t_max_us"] / 1000:.2f} ms')
    if recs:
        for k in ('t_prep', 't_infer', 't_decode'):
            v = np.array([r[k] for r in recs]) / 1000
            lines.append(f'  {k:9s} median {np.median(v):.2f} ms  p90 {np.percentile(v, 90):.2f}  max {v.max():.2f}')
        regions = sorted({(r['cmd'], r['w'], r['h'], r['stride']) for r in recs})
        lines.append('regions: ' + ', '.join(f'{c:#06x} {w}x{hh}/{s}' for c, w, hh, s in regions))
        nb = [len(r['boxes']) for r in recs]
        lines.append(f'boxes: {sum(nb)} in {sum(1 for n in nb if n)} of {len(recs)} runs')
        lines.append(f'recomputed from the logged images: {len(recs) - len(bad)} match, {len(bad)} differ')
    return '\n'.join(lines)


# ---------------------------------------------------------------- Unicorn

def symbols(elf):
    import subprocess
    out = subprocess.run(['arm-none-eabi-nm', str(elf)], capture_output=True, text=True, check=True).stdout
    return {p[2]: int(p[0], 16) for p in (ln.split() for ln in out.splitlines()) if len(p) == 3}


class Emu:
    """Runs the cardet payload in Unicorn and counts executed instructions."""
    CODE, MODEL, IMG, WORK, OUT, STACK, RET = 0x30000000, 0x31000000, 0x8B000000, 0x8C000000, 0x8D000000, 0x20010000, 0x20020000

    def __init__(self, payload, syms):
        from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_BLOCK
        from unicorn.arm_const import UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.syms = syms
        for a, n in ((self.CODE, 0x100000), (self.MODEL, 0x100000), (self.IMG, 0x100000),
                     (self.WORK, 0x100000), (self.OUT, 0x1000), (0x20000000, 0x30000)):
            u.mem_map(a, n)
        u.mem_write(self.CODE, payload)
        u.reg_write(UC_ARM_REG_C1_C0_2, u.reg_read(UC_ARM_REG_C1_C0_2) | (0xF << 20))   # CPACR: VFP/NEON
        u.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
        self.count = 0
        self._ninsn = {}

        def blk(uc, addr, size, _):
            n = self._ninsn.get((addr, size))
            if n is None:
                n = self._ninsn[(addr, size)] = _count_thumb(bytes(uc.mem_read(addr, size)))
            self.count += n
        u.hook_add(UC_HOOK_BLOCK, blk)

    def call(self, name, *args):
        from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
                                       UC_ARM_REG_SP, UC_ARM_REG_LR)
        u = self.u
        regs = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
        sp = self.STACK - 4 * max(0, len(args) - 4)
        for i, v in enumerate(args):
            if i < 4:
                u.reg_write(regs[i], v & 0xFFFFFFFF)
            else:
                u.mem_write(sp + 4 * (i - 4), struct.pack('<I', v & 0xFFFFFFFF))
        u.reg_write(UC_ARM_REG_SP, sp)
        u.reg_write(UC_ARM_REG_LR, self.RET | 1)
        start = self.count
        u.emu_start((self.CODE + self.syms[name]) | 1, self.RET, count=2_000_000_000)
        return u.reg_read(UC_ARM_REG_R0), self.count - start

    def run(self, blob, frame, stride, rw, rh, max_det=8):
        """frame: bytes of the region (rh rows of `stride` bytes). Returns (boxes, head, prep, counts)."""
        u = self.u
        u.mem_write(self.MODEL, blob)
        u.mem_write(self.IMG, bytes(frame))
        wsz, _ = self.call('cardet_work_size', self.MODEL)
        assert 0 < wsz <= 0x100000, wsz
        u.mem_write(self.WORK, bytes(wsz))
        counts = {}
        r, counts['prep'] = self.call('cardet_prep', self.MODEL, self.IMG, stride, rw, rh, self.WORK)
        assert r == 0, r
        prep = np.frombuffer(bytes(u.mem_read(self.WORK, IN_W * IN_H)), np.uint8).reshape(IN_H, IN_W)
        head_ptr, counts['infer'] = self.call('cardet_infer', self.MODEL, self.WORK)
        assert head_ptr, 'cardet_infer failed'
        head = np.frombuffer(bytes(u.mem_read(head_ptr, 5 * GRID_H * GRID_W * 4)), '<i4')
        head = head.reshape(5, GRID_H, GRID_W).astype(np.int64)
        n, counts['decode'] = self.call('cardet_decode', self.MODEL, head_ptr, rw, rh, self.OUT, max_det)
        raw = bytes(u.mem_read(self.OUT, BOX_BYTES * n))
        boxes = [struct.unpack_from('<4hH', raw, BOX_BYTES * i) for i in range(n)]
        return boxes, head, prep, counts


def _count_thumb(code):
    n = i = 0
    while i + 1 < len(code):
        hw = code[i] | code[i + 1] << 8
        i += 4 if (hw >> 11) in (0x1D, 0x1E, 0x1F) else 2
        n += 1
    return n


def load_payload(build_dir):
    build_dir = Path(build_dir)
    return (build_dir / 'cardet.bin').read_bytes(), symbols(build_dir / 'cardet.elf')


def build(out_dir, extra=()):
    import subprocess
    here = Path(__file__).resolve().parent / 'modules' / 'cardet'
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(['sh', str(here / 'build.sh'), str(out_dir), *extra], check=True)
    return load_payload(out_dir)


def evaluate_val(ckpt, z30d, data_dir=None):
    """Validation metrics of the fp32 model, export_int8.FakeINT8Net and this integer pipeline."""
    import torch
    car = Path(__file__).resolve().parent / 'car'
    sys.path.insert(0, str(car))
    from dataset import CarDataset, collate_fn
    from export_int8 import FakeINT8Net, extract_folded_layers
    from model import Z30TinyDet
    from torch.utils.data import DataLoader
    from train import evaluate
    data_dir = Path(data_dir or car / 'data')
    ck = torch.load(ckpt, map_location='cpu', weights_only=False)
    if ck.get('arch', 'v1') != 'v1':
        raise ValueError('cardet runs the v1 architecture only')
    model = Z30TinyDet(width=ck.get('width', 1.0))
    model.load_state_dict(ck.get('ema', ck['model']))
    model.eval()
    blob = pack(read_z30d(z30d))

    class Integer(torch.nn.Module):
        def forward(self, x):
            q = torch.round(x * 255).clamp(0, 255).to(torch.uint8).numpy()[:, 0]
            return torch.from_numpy(reference(blob, q).astype(np.float32) / 256)

    loader = DataLoader(CarDataset(data_dir, data_dir / 'val.jsonl', train=False), batch_size=64,
                        shuffle=False, collate_fn=collate_fn)
    dev = torch.device('cpu')
    nets = dict(fp32=model, fake_int8=FakeINT8Net(extract_folded_layers(model, 'v1'), 'v1').eval(),
                cardet=Integer())
    with torch.no_grad():
        return {k: evaluate(m, loader, dev) for k, m in nets.items()}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('pack'); p.add_argument('z30d'); p.add_argument('out')
    p.add_argument('--thr', type=float, default=SCORE_THR)
    r = sub.add_parser('run'); r.add_argument('build_dir'); r.add_argument('model'); r.add_argument('image')
    r.add_argument('--region', type=int, nargs=4, metavar=('X', 'Y', 'W', 'H'))
    e = sub.add_parser('eval'); e.add_argument('ckpt'); e.add_argument('z30d'); e.add_argument('--data-dir')
    g = sub.add_parser('log'); g.add_argument('log'); g.add_argument('--png')
    g.add_argument('--model', default=str(Path(__file__).resolve().parent / 'car' / 'runs' / 'car_w100' / 'car_int8.bin'))
    a = ap.parse_args(argv)
    if a.cmd == 'log':
        h, recs, bad = check_log(Path(a.log).read_bytes(), pack(read_z30d(a.model)), a.png)
        print(log_report(h, recs, bad))
        for seq, want, got in bad[:5]:
            print(f'  run {seq}: reference {want} camera {got}')
        return 0 if not bad else 1
    if a.cmd == 'eval':
        for k, m in evaluate_val(a.ckpt, a.z30d, a.data_dir).items():
            print(f'{k:10s} AP50={m["ap50"]:.4f} P={m["prec"]:.3f} R={m["rec"]:.3f} '
                  f'F1={m["f1"]:.3f} NegFPR={m["neg_fpr"]:.3f} GT={m["total_gt"]}')
        return 0
    if a.cmd == 'pack':
        blob = pack(read_z30d(a.z30d), a.thr)
        Path(a.out).write_bytes(blob)
        print(f'{a.out}: {len(blob)} bytes')
        return 0
    from PIL import Image
    im = np.asarray(Image.open(a.image).convert('L'))
    x, y, w, h = a.region or (0, 0, im.shape[1], im.shape[0])
    region = np.ascontiguousarray(im[y:y + h, x:x + w])
    blob = Path(a.model).read_bytes()
    emu = Emu(*load_payload(a.build_dir))
    boxes, head, prep, counts = emu.run(blob, region.tobytes(), w, w, h)
    ok_prep = np.array_equal(prep, prep_reference(region))
    ok_head = np.array_equal(head, reference(blob, prep))
    ok_box = boxes == decode_reference(blob, head, w, h)
    for b in boxes:
        print(f'box x1={b[0]} y1={b[1]} x2={b[2]} y2={b[3]} score={b[4] / 65536:.3f}')
    print('instructions:', counts, 'match prep/head/boxes:', ok_prep, ok_head, ok_box)
    return 0 if ok_prep and ok_head and ok_box else 1


if __name__ == '__main__':
    sys.exit(main())
