# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0 AND MIT
# Copyright (c) 2026 Mikuder
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# From Miku-Z/z30-direct-isp-tool (see licenses/Z30-Direct-ISP-Tool-MIT.txt).
# https://github.com/WonderLantern/wonder-lantern-z30
"""Standalone EXPEED 6 Direct-ISP RGB65 compiler for Nikon Z30 (C 1.20).

Compiles any 3D .cube LUT (16/17/33/65) into a 1,024-byte hardware Direct-ISP .YF4
containing:
  - MP01 (144 B): 3x3 linear CMAT + 17-pt fallback tone curves + 5-anchor Y2C_GAIN
  - HS01 (264 B): 32-sector YCbCr HSL matrix (hue/saturation/luminance)
  - RG01 (400 B): 3x65-point 12-bit RGB curves (param+0x64: 65-pt Live View / 129-pt Still)

Calibrated against real Nikon Z30 C 1.20 Standard Picture Control ROM tables
(B16_0 @ 0x116C8164, A6_0 @ 0x116C869C) and on-camera hardware captures.
Zero external dependencies beyond NumPy.
"""
import hashlib
import struct
from pathlib import Path

import numpy as np

YF4_HEADER_BYTES = 512
YF4_MAGIC = 0x3446595A          # 'ZYF4'
MIPU_BLOCK_OFFSET = 0x60
MIPU_BLOCK_BYTES = 144
MIPU_MAGIC = 0x3130504D         # 'MP01'
MIPU_FLAG_VALID = 1
MIPU_FLAG_BW = 2
MIPU_FLAG_DIRECT_ISP = 4
MIPU_FLAG_RGB65 = 8
HSL_BLOCK_OFFSET = MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES  # 0xF0 (240)
HSL_SECTORS = 32
HSL_BLOCK_BYTES = 8 + HSL_SECTORS * 8                    # 264 bytes
HSL_MAGIC = 0x31305348          # 'HS01'
HSL_FLAG_VALID = 1
RGB65_MAGIC = 0x31304752        # 'RG01'
RGB65_FLAG_VALID = 1
RGB65_POINTS = 65
RGB65_BLOCK_BYTES = 8 + 3 * RGB65_POINTS * 2 + 2         # 400 bytes
RGB65_FILE_BYTES = YF4_HEADER_BYTES + 512                # 1024 bytes

# Verified Z30 C 1.20 Standard Picture Control downstream ROM tables:
# B16_0 (0x116C8164, 257-pt / 32767 -> 33-pt) late luma S-curve & A6_0 (0x116C869C, Q11 / 2048).
Z30_STD_B16_33 = (
    0.00000, 0.00467, 0.01996, 0.04266, 0.07581, 0.11728, 0.16645, 0.22379, 0.28755,
    0.35426, 0.42073, 0.48531, 0.54707, 0.60497, 0.65804, 0.70595, 0.74850, 0.78619,
    0.81954, 0.84927, 0.87640, 0.90002, 0.92056, 0.93854, 0.95444, 0.96844, 0.98038,
    0.99069, 0.99939, 1.00000, 1.00000, 1.00000, 1.00000,
)
Z30_STD_A6_33 = (
    0.2999, 0.9139, 1.5030, 2.0410, 2.5034, 2.8751, 3.1573, 3.3511, 3.4585,
    3.4843, 3.4493, 3.3760, 3.2890, 3.2071, 3.1294, 3.0503, 2.9663, 2.8818,
    2.8046, 2.7363, 2.6752, 2.6197, 2.5679, 2.5179, 2.4697, 2.4223, 2.3750,
    2.3277, 2.2808, 2.2343, 2.1885, 2.1426, 2.0973,
)
Z30_STD_Y_SCALE_IN = 1.00
Z30_STD_Y_SCALE_OUT = 1.00
Z30_STD_Y_SCALE = Z30_STD_Y_SCALE_OUT

# EXPEED 6 32-sector HSL hardware quadrant indexing: CCW hue index h=0..31 -> hw sector k=0..31.
HSL_HUE_TO_HW = (
    24, 25, 26, 27, 28, 29, 30, 31,   # Q0:   0.. 90 deg (Cb >= 0, Cr >= 0)
    23, 22, 21, 20, 19, 18, 17, 16,   # Q1:  90..180 deg (Cb <  0, Cr >= 0)
     0,  1,  2,  3,  4,  5,  6,  7,   # Q2: 180..270 deg (Cb <  0, Cr <  0)
    15, 14, 13, 12, 11, 10,  9,  8,   # Q3: 270..360 deg (Cb >= 0, Cr <  0)
)
HSL_EF_GAIN = 1.18
HSL_PHASE_OFFSET = -0.75
HSL_MAX_NORM = 1.50


def parse_cube_text(text: str):
    """Parse a standard 3D .cube document (size 2..65) into (size, rows)."""
    rows = []
    size = None
    domain_min = [0.0, 0.0, 0.0]
    domain_max = [1.0, 1.0, 1.0]
    for raw_line in text.splitlines():
        line = raw_line.split('#', 1)[0].strip()
        if not line:
            continue
        parts = line.split()
        key = parts[0]
        if key == 'TITLE':
            continue
        if key == 'LUT_3D_SIZE':
            if size is not None:
                raise ValueError('Duplicate LUT_3D_SIZE')
            size = int(parts[1])
            continue
        if key == 'DOMAIN_MIN':
            domain_min = [float(x) for x in parts[1:4]]
            continue
        if key == 'DOMAIN_MAX':
            domain_max = [float(x) for x in parts[1:4]]
            continue
        if len(parts) != 3 or key.startswith('LUT_'):
            raise ValueError(f'Unsupported .cube line: {line}')
        rows.append((float(parts[0]), float(parts[1]), float(parts[2])))
    if size is None or not (2 <= size <= 65):
        raise ValueError(f'Unsupported LUT_3D_SIZE: {size} (expected 2..65)')
    if len(rows) != size ** 3:
        raise ValueError(f'Expected {size ** 3} entries, got {len(rows)}')
    if domain_min != [0.0, 0.0, 0.0] or domain_max != [1.0, 1.0, 1.0]:
        raise ValueError(f'Unsupported domain [{domain_min}, {domain_max}] (expected [0,1]^3)')
    return size, rows


def trilinear_cube_numpy(cube_4d: np.ndarray, coords: np.ndarray) -> np.ndarray:
    """Evaluate a (N, N, N, 3) float64 cube (indexed [b, g, r, c]) at coords (..., 3) in [0, 1]."""
    n = cube_4d.shape[0]
    v = np.clip(coords, 0.0, 1.0) * (n - 1)
    a = np.minimum(v.astype(np.int32), n - 2)
    f = v - a
    out = np.zeros_like(v, dtype=np.float64)
    for dz in (0, 1):
        wz = f[..., 2] if dz else (1.0 - f[..., 2])
        iz = a[..., 2] + dz
        for dy in (0, 1):
            wy = f[..., 1] if dy else (1.0 - f[..., 1])
            iy = a[..., 1] + dy
            wyz = wy * wz
            for dx in (0, 1):
                wx = f[..., 0] if dx else (1.0 - f[..., 0])
                out += cube_4d[iz, iy, a[..., 0] + dx] * (wx * wyz)[..., None]
    return out


def resample_to_65_u16(size: int, rows) -> np.ndarray:
    """Resample a 3D .cube to a (65, 65, 65, 3) uint16 grid."""
    t = np.asarray(rows, dtype=np.float64).reshape(size, size, size, 3)
    if size != 65:
        z, y, x = np.meshgrid(np.linspace(0.0, 1.0, 65),
                              np.linspace(0.0, 1.0, 65),
                              np.linspace(0.0, 1.0, 65), indexing='ij')
        t = trilinear_cube_numpy(t, np.stack((x, y, z), axis=-1))
    return np.floor(np.clip(t, 0.0, 1.0) * 65535.0 + 0.5).astype(np.uint16)


def srgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    rgb = np.clip(rgb, 0.0, 1.0)
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124564, 0.3575761, 0.1804375],
                  [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack((116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])), axis=-1)


def _delta_e2000_lab(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray:
    """Exact CIEDE2000 color difference between two (..., 3) CIE Lab arrays."""
    L1, a1, b1 = lab1[..., 0], lab1[..., 1], lab1[..., 2]
    L2, a2, b2 = lab2[..., 0], lab2[..., 1], lab2[..., 2]
    C1 = np.sqrt(a1 * a1 + b1 * b1)
    C2 = np.sqrt(a2 * a2 + b2 * b2)
    C_bar = 0.5 * (C1 + C2)
    C_bar7 = C_bar ** 7
    G = 0.5 * (1.0 - np.sqrt(C_bar7 / (C_bar7 + 25.0 ** 7)))
    a1p, a2p = (1.0 + G) * a1, (1.0 + G) * a2
    C1p = np.sqrt(a1p * a1p + b1 * b1)
    C2p = np.sqrt(a2p * a2p + b2 * b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360.0
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360.0
    dLp = L2 - L1
    dCp = C2p - C1p
    dh = h2p - h1p
    dhp = np.where(C1p * C2p == 0.0, 0.0, np.where(np.abs(dh) <= 180.0, dh, np.where(dh > 180.0, dh - 360.0, dh + 360.0)))
    dHp = 2.0 * np.sqrt(np.maximum(0.0, C1p * C2p)) * np.sin(np.radians(0.5 * dhp))
    Lbp = 0.5 * (L1 + L2)
    Cbp = 0.5 * (C1p + C2p)
    hsum = h1p + h2p
    hbp = np.where(
        C1p * C2p == 0.0, hsum,
        np.where(np.abs(h1p - h2p) <= 180.0, 0.5 * hsum,
                 np.where(hsum < 360.0, 0.5 * (hsum + 360.0), 0.5 * (hsum - 360.0))),
    )
    T = (1.0 - 0.17 * np.cos(np.radians(hbp - 30.0)) + 0.24 * np.cos(np.radians(2.0 * hbp))
         + 0.32 * np.cos(np.radians(3.0 * hbp + 6.0)) - 0.20 * np.cos(np.radians(4.0 * hbp - 63.0)))
    dtheta = 30.0 * np.exp(-(((hbp - 275.0) / 25.0) ** 2))
    Cbp7 = Cbp ** 7
    RC = 2.0 * np.sqrt(Cbp7 / (Cbp7 + 25.0 ** 7))
    L50 = (Lbp - 50.0) ** 2
    SL = 1.0 + 0.015 * L50 / np.sqrt(20.0 + L50)
    SC = 1.0 + 0.045 * Cbp
    SH = 1.0 + 0.015 * Cbp * T
    RT = -np.sin(np.radians(2.0 * dtheta)) * RC
    tL, tC, tH = dLp / SL, dCp / SC, dHp / SH
    return np.sqrt(np.maximum(0.0, tL * tL + tC * tC + tH * tH + RT * tC * tH))


def photo_weight(rgb_in: np.ndarray) -> np.ndarray:
    """Photo-statistics weight prioritizing natural chroma and mid-tones over extreme neon corners."""
    in_chroma = np.max(rgb_in, axis=-1) - np.min(rgb_in, axis=-1)
    in_luma = 0.299 * rgb_in[..., 0] + 0.587 * rgb_in[..., 1] + 0.114 * rgb_in[..., 2]
    return (1.0 / (0.20 + in_chroma * in_chroma)) * (0.4 + 0.6 * np.sin(np.pi * np.clip(in_luma, 0.05, 0.95)))


def _mipu_quantize(params: np.ndarray) -> dict:
    a01, a02, a10, a12, a20, a21 = params[:6]
    rows_f = [[1.0 - a01 - a02, a01, a02], [a10, 1.0 - a10 - a12, a12], [a20, a21, 1.0 - a20 - a21]]
    cmat = []
    for r in range(3):
        row = [max(-4096, min(4095, int(round(v * 1024.0)))) for v in rows_f[r]]
        row[r] = max(-4096, min(4095, row[r] + (1024 - sum(row))))
        cmat.extend(row)
    tones = []
    for ch in range(3):
        curve, prev = [], 0
        for v in params[6 + 17 * ch:6 + 17 * (ch + 1)]:
            q = min(4096, max(prev, int(round(float(v) * 4096.0))))
            curve.append(q)
            prev = q
        tones.append(curve)
    y2c = [max(0, min(2560, int(round(float(v) * 1024.0)))) for v in params[57:62]]
    return dict(flags=MIPU_FLAG_VALID, cmat=cmat, tone_r=tones[0], tone_g=tones[1], tone_b=tones[2], y2c=y2c)


def pack_mipu_block(compiled: dict) -> bytes:
    buf = struct.pack(
        '<2I9hh17H17H17H5H2H',
        MIPU_MAGIC, compiled['flags'],
        *compiled['cmat'], 0,
        *compiled['tone_r'], *compiled['tone_g'], *compiled['tone_b'],
        *compiled['y2c'], 0, 0,
    )
    assert len(buf) == MIPU_BLOCK_BYTES
    return buf


def pack_hs01_block(hs01: dict) -> bytes:
    if not hs01 or not (hs01.get('flags', 0) & HSL_FLAG_VALID):
        return b'\0' * HSL_BLOCK_BYTES
    vals = []
    for a, b, e, f in hs01['sectors']:
        vals.extend((int(a), int(b), int(e), int(f)))
    buf = struct.pack('<2I128h', HSL_MAGIC, int(hs01['flags']), *vals)
    assert len(buf) == HSL_BLOCK_BYTES
    return buf


def pack_rg01_block(rg01: dict) -> bytes:
    if not rg01 or not (rg01.get('flags', 0) & RGB65_FLAG_VALID):
        return b'\0' * RGB65_BLOCK_BYTES
    curves = []
    for key in ('rgb_r', 'rgb_g', 'rgb_b'):
        seq = rg01[key]
        if len(seq) != RGB65_POINTS:
            raise ValueError(f'{key} expected {RGB65_POINTS} entries, got {len(seq)}')
        prev, out = 0, []
        for v in seq:
            q = max(prev, min(4095, int(v)))
            out.append(q)
            prev = q
        curves.append(out)
    buf = struct.pack('<2I65H65H65HH', RGB65_MAGIC, int(rg01['flags']),
                      *curves[0], *curves[1], *curves[2], 0)
    assert len(buf) == RGB65_BLOCK_BYTES
    return buf


def invert_stock_to_pre_lin(rgb_stock: np.ndarray, y_scale: float = Z30_STD_Y_SCALE_IN) -> np.ndarray:
    """Algebraically invert stock Z30 Standard (B16_0, A6_0) from sRGB to pre-RGB65 linear RGB."""
    b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
    b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
    a6_g = np.asarray(Z30_STD_A6_33, dtype=np.float64)
    idx_max = int(np.argmax(b16_y >= 1.0)) + 1
    yp = 0.299 * rgb_stock[..., 0] + 0.587 * rgb_stock[..., 1] + 0.114 * rgb_stock[..., 2]
    cbp = -0.168736 * rgb_stock[..., 0] - 0.331264 * rgb_stock[..., 1] + 0.5 * rgb_stock[..., 2]
    crp = 0.5 * rgb_stock[..., 0] - 0.418688 * rgb_stock[..., 1] - 0.081312 * rgb_stock[..., 2]
    yr = np.interp(np.clip(yp, 0.0, 1.0), b16_y[:idx_max], b16_x[:idx_max]) * y_scale
    gp = np.maximum(0.2, np.interp(np.clip(yr, 0.0, 1.0), b16_x, a6_g))
    cbr, crr = cbp / gp, crp / gp
    r_pre = np.stack((yr + 1.402 * crr, yr - 0.344136 * cbr - 0.714136 * crr, yr + 1.772 * cbr), axis=-1)
    return np.power(np.clip(r_pre, 0.0, 1.0), 2.2)


def b16_stage12_ycc(rgb_pre_lin, curve65, cmat_6, y_scale=Z30_STD_Y_SCALE, return_y_raw: bool = False):
    """EXPEED 6 early RGB stage (CMAT -> param+0x64 RGB65) + downstream B16_0 luma & A6_0 chroma."""
    b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
    b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
    a6_g = np.asarray(Z30_STD_A6_33, dtype=np.float64)
    u65 = np.linspace(0.0, 1.0, RGB65_POINTS)

    a01, a02, a10, a12, a20, a21 = cmat_6
    M = np.array([
        [1.0 - a01 - a02, a01, a02],
        [a10, 1.0 - a10 - a12, a12],
        [a20, a21, 1.0 - a20 - a21],
    ], dtype=np.float64)
    cm = np.clip(np.einsum('ij,...j->...i', M, rgb_pre_lin), 0.0, 1.0)
    x = np.power(cm, 1.0 / 2.2)
    out = np.stack([np.interp(x[..., ch], u65, curve65[ch]) for ch in range(3)], axis=-1)
    y_raw = 0.299 * out[..., 0] + 0.587 * out[..., 1] + 0.114 * out[..., 2]
    cb_raw = -0.168736 * out[..., 0] - 0.331264 * out[..., 1] + 0.5 * out[..., 2]
    cr_raw = 0.5 * out[..., 0] - 0.418688 * out[..., 1] - 0.081312 * out[..., 2]
    y_post = np.interp(np.clip(y_raw / y_scale, 0.0, 1.0), b16_x, b16_y)
    g_post = np.interp(np.clip(y_raw, 0.0, 1.0), b16_x, a6_g)
    if return_y_raw:
        return y_post, cb_raw * g_post, cr_raw * g_post, y_raw
    return y_post, cb_raw * g_post, cr_raw * g_post


def b16_forward_rgb65_hsl(rgb_pre_lin, curve65, cmat_6, y2c_5, sectors_q8=None, y_scale=Z30_STD_Y_SCALE):
    """Forward simulation of EXPEED 6 RGB65 Direct-ISP: CMAT -> RGB65 -> B16/A6 -> HS01 -> Y2C(Y_raw)."""
    y, cb, cr, y_raw = b16_stage12_ycc(rgb_pre_lin, curve65, cmat_6, y_scale=y_scale, return_y_raw=True)
    b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
    b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
    a6_g = np.asarray(Z30_STD_A6_33, dtype=np.float64)
    g0 = np.interp(np.clip(y_raw, 0.0, 1.0), b16_x, a6_g)
    if sectors_q8 is not None:
        sec = np.asarray(sectors_q8, dtype=np.float64) / 256.0
        hw_map = np.asarray(HSL_HUE_TO_HW, dtype=np.int32)
        ang = np.arctan2(cr, cb) % (2.0 * np.pi)
        hf = (ang * (HSL_SECTORS / (2.0 * np.pi)) + HSL_PHASE_OFFSET) % HSL_SECTORS
        h0 = np.floor(hf).astype(np.int32) % HSL_SECTORS
        h1 = (h0 + 1) % HSL_SECTORS
        fr = hf - np.floor(hf)
        k0, k1 = hw_map[h0], hw_map[h1]
        a = sec[k0, 0] * (1.0 - fr) + sec[k1, 0] * fr
        b = sec[k0, 1] * (1.0 - fr) + sec[k1, 1] * fr
        e = sec[k0, 2] * (1.0 - fr) + sec[k1, 2] * fr
        f = sec[k0, 3] * (1.0 - fr) + sec[k1, 3] * fr
        y = y + HSL_EF_GAIN * (e * cb + f * cr)
        g_eff = np.interp(np.clip(y, 0.0, 1.0), b16_y, a6_g)
        ratio = np.where(g0 > 1e-4, g_eff / g0, 1.0)
        cb, cr = (a * cb + b * cr) * ratio, (-b * cb + a * cr) * ratio
        y = np.clip(y, 0.0, 1.0)
    ax = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
    ay = np.array([y2c_5[0], y2c_5[0], y2c_5[1], y2c_5[2], y2c_5[3], y2c_5[4], y2c_5[4]])
    scale = np.interp(np.clip(y_raw, 0.0, 1.0), ax, ay)
    cb = cb * scale
    cr = cr * scale
    return np.clip(np.stack((y + 1.402 * cr, y - 0.344136 * cb - 0.714136 * cr, y + 1.772 * cb), axis=-1), 0.0, 1.0)


MONO_SPREAD = 1.0 / 255.0


def is_pure_mono(grid65_u16: np.ndarray) -> bool:
    """True when every node of the 65^3 grid is neutral within MONO_SPREAD."""
    g = np.asarray(grid65_u16)
    return int((g.max(axis=-1).astype(np.int32) - g.min(axis=-1)).max()) <= MONO_SPREAD * 65535


def compile_grid65_to_rgb65_isp(grid65_u16: np.ndarray, y_scale: float = Z30_STD_Y_SCALE_OUT, y_scale_in: float = Z30_STD_Y_SCALE_IN):
    """Compile a 65^3 uint16 LUT into EXPEED 6 Direct-ISP RGB65 tables (MP01 + HS01 + 3x65 RG01)."""
    identity_hs = dict(flags=0, sectors=[(256, 0, 0, 0)] * HSL_SECTORS)
    cube65_f = grid65_u16.astype(np.float64) / 65535.0
    b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
    b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
    a6_g = np.asarray(Z30_STD_A6_33, dtype=np.float64)
    idx_max = int(np.argmax(b16_y >= 1.0)) + 1
    u65 = np.linspace(0.0, 1.0, RGB65_POINTS)
    u33 = np.linspace(0.0, 1.0, 33)

    is_bw = is_pure_mono(grid65_u16)

    s65 = np.interp(np.clip(u65 / y_scale_in, 0.0, 1.0), b16_x, b16_y)
    tgt_diag65 = trilinear_cube_numpy(cube65_f, np.stack((s65, s65, s65), axis=-1))
    yt65 = 0.299 * tgt_diag65[:, 0] + 0.587 * tgt_diag65[:, 1] + 0.114 * tgt_diag65[:, 2]
    y_pre65 = np.interp(np.clip(yt65, 0.0, 1.0), b16_y[:idx_max], b16_x[:idx_max]) * y_scale
    # Above the stock highlight shoulder the target says almost nothing (every input brighter than
    # stock white is one sample), so the curve gets a floor there. The floor continues the curve's
    # own slope from just below 0.875, never above the identity. A hard identity floor put a cliff
    # into RG01 at 0.875 for looks whose highlights stop short of white (a faded top), which shows
    # as a band in bright areas on the camera; looks that reach white keep a slope near 1.
    k0 = int(np.searchsorted(u65, 0.875 * y_scale_in, side='right')) - 1
    k1 = max(0, k0 - 4)
    slope = (y_pre65[k0] - y_pre65[k1]) / max(u65[k0] - u65[k1], 1e-9)
    slope = min(max(slope, 0.0), y_scale / y_scale_in)
    for k in range(k0 + 1, RGB65_POINTS):
        follow = y_pre65[k0] + slope * (u65[k] - u65[k0])
        y_pre65[k] = max(y_pre65[k], min(follow, u65[k] * (y_scale / y_scale_in)))
    if is_bw:
        c65_bw = np.maximum.accumulate(np.clip(y_pre65, 0.0, 1.0))
        q65 = [max(0, min(4095, int(round(float(v) * 4095.0)))) for v in c65_bw]
        q17 = [max(0, min(4096, int(round(float(v) * 4096.0)))) for v in c65_bw[::4]]
        mp_bw = dict(
            flags=MIPU_FLAG_VALID | MIPU_FLAG_BW | MIPU_FLAG_DIRECT_ISP | MIPU_FLAG_RGB65,
            cmat=[1024, 0, 0, 0, 1024, 0, 0, 0, 1024],
            tone_r=q17, tone_g=q17, tone_b=q17,
            y2c=[0, 0, 0, 0, 0],
        )
        rg_bw = dict(flags=RGB65_FLAG_VALID, rgb_r=q65, rgb_g=q65, rgb_b=q65)
        return mp_bw, identity_hs, rg_bw

    g65 = np.maximum(0.8, np.interp(np.clip(y_pre65, 0.0, 1.0), b16_x, a6_g))
    shadow_damp = np.clip((u65 - 0.03) / 0.10, 0.0, 1.0)
    cb65 = shadow_damp * (-0.168736 * tgt_diag65[:, 0] - 0.331264 * tgt_diag65[:, 1] + 0.5 * tgt_diag65[:, 2]) / g65
    cr65 = shadow_damp * (0.5 * tgt_diag65[:, 0] - 0.418688 * tgt_diag65[:, 1] - 0.081312 * tgt_diag65[:, 2]) / g65
    init_c65 = np.clip(np.stack([
        y_pre65 + 1.402 * cr65,
        y_pre65 - 0.344136 * cb65 - 0.714136 * cr65,
        y_pre65 + 1.772 * cb65,
    ], axis=0), 0.0, 1.0)
    for ch in range(3):
        init_c65[ch] = np.maximum.accumulate(init_c65[ch])
    init_c33 = init_c65[:, ::2]
    y_pre65_mono = np.maximum.accumulate(np.clip(y_pre65, 0.0, 1.0))
    fine_luma65 = y_pre65_mono - np.interp(u65, u33, y_pre65_mono[::2])
    fine_res65 = np.tile(fine_luma65, (3, 1))

    # Sample uniformly in post-stock sRGB space (15^3 = 3,375 points) and invert algebraically
    # through (B16_0, A6_0) so 100% of chromatic samples survive unclipped across the full gamut.
    us = np.linspace(0.015, 0.985, 15)
    Bs, Gs, Rs = np.meshgrid(us, us, us, indexing='ij')
    rgb_stock = np.stack((Rs, Gs, Bs), axis=-1).reshape(-1, 3)
    rgb_pre_lin = invert_stock_to_pre_lin(rgb_stock, y_scale=y_scale_in)

    tgt = trilinear_cube_numpy(cube65_f, rgb_stock)
    tgt_lab = srgb_to_lab(tgt)
    w = photo_weight(rgb_stock)
    sw = np.sqrt(w / np.mean(w))

    # CIEDE2000 perceptual scaling weights (1/SL, 1/SC, 1/SH) anchored at target Lab so LM optimizes DE2000 directly.
    def _de2000_weights(lab_ref):
        Lr = lab_ref[:, 0]
        Cr = np.sqrt(lab_ref[:, 1] ** 2 + lab_ref[:, 2] ** 2)
        SL = 1.0 + 0.015 * (Lr - 50.0) ** 2 / np.sqrt(20.0 + (Lr - 50.0) ** 2)
        SC = 1.0 + 0.045 * Cr
        SH = 1.0 + 0.015 * Cr
        cos_h = np.where(Cr > 1e-4, lab_ref[:, 1] / np.maximum(Cr, 1e-4), 1.0)
        sin_h = np.where(Cr > 1e-4, lab_ref[:, 2] / np.maximum(Cr, 1e-4), 0.0)
        return 1.0 / SL, 1.0 / SC, 1.0 / SH, cos_h, sin_h

    wL, wC, wH, ch_r, sh_r = _de2000_weights(tgt_lab)

    s33 = np.interp(np.clip(u33 / y_scale_in, 0.0, 1.0), b16_x, b16_y)
    neut_pre_lin = np.power(np.stack((u33, u33, u33), axis=-1), 2.2)
    neut_tgt = trilinear_cube_numpy(cube65_f, np.stack((s33, s33, s33), axis=-1))
    neut_tgt_lab = srgb_to_lab(neut_tgt)
    nwL, nwC, nwH, nch_r, nsh_r = _de2000_weights(neut_tgt_lab)

    blk_y = float(0.299 * cube65_f[0, 0, 0, 0] + 0.587 * cube65_f[0, 0, 0, 1] + 0.114 * cube65_f[0, 0, 0, 2])
    blk_pre = float(np.interp(blk_y, b16_y[:idx_max], b16_x[:idx_max]) * y_scale)

    def params_to_c65(p):
        c33 = p[6:105].reshape(3, 33)
        c65 = np.stack([np.interp(u65, u33, c33[ch]) for ch in range(3)], axis=0) + fine_res65
        c65 = np.clip(c65, 0.0, 1.0)
        for ch in range(3):
            c65[ch] = np.maximum.accumulate(c65[ch])
        return c65

    def project_clean(p):
        q = p.copy()
        q[:6] = np.clip(q[:6], -0.30, 0.30)
        t = np.clip(q[6:105].reshape(3, 33), 0.0, 1.0)
        for ch in range(3):
            t[ch, 0] = min(t[ch, 0], blk_pre + 0.015)
            t[ch] = np.maximum.accumulate(t[ch])
        q[6:105] = t.ravel()
        q[105] = np.clip(q[105], 0.65, 1.05)
        q[106:110] = np.clip(q[106:110], 0.60, 1.25)
        return q

    def solve_hs(p):
        c65 = params_to_c65(p)
        y2c_5 = list(p[105:110])
        y, cb, cr, y_raw = b16_stage12_ycc(rgb_pre_lin, c65, list(p[:6]), y_scale=y_scale, return_y_raw=True)
        ax = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
        ay = np.array([y2c_5[0], y2c_5[0], y2c_5[1], y2c_5[2], y2c_5[3], y2c_5[4], y2c_5[4]])
        y2c_s = np.interp(np.clip(y_raw, 0.0, 1.0), ax, ay)
        cbt = -0.168736 * tgt[:, 0] - 0.331264 * tgt[:, 1] + 0.5 * tgt[:, 2]
        crt = 0.5 * tgt[:, 0] - 0.418688 * tgt[:, 1] - 0.081312 * tgt[:, 2]
        ang = np.arctan2(cr, cb) % (2.0 * np.pi)
        hf = (ang * (HSL_SECTORS / (2.0 * np.pi)) + HSL_PHASE_OFFSET) % HSL_SECTORS
        h0 = np.floor(hf).astype(np.int32) % HSL_SECTORS
        h1 = (h0 + 1) % HSL_SECTORS
        fr = hf - np.floor(hf)
        Phi = np.zeros((len(y), HSL_SECTORS), dtype=np.float64)
        idx_n = np.arange(len(y))
        Phi[idx_n, h0] += (1.0 - fr)
        Phi[idx_n, h1] += fr
        D1 = np.zeros((HSL_SECTORS, HSL_SECTORS), dtype=np.float64)
        for k in range(HSL_SECTORS):
            D1[k, k] = -1.0
            D1[k, (k + 1) % HSL_SECTORS] = 1.0
        S = D1.T @ D1
        I32 = np.eye(HSL_SECTORS)
        Z32 = np.zeros((HSL_SECTORS, HSL_SECTORS))
        A_ab = np.vstack([
            np.hstack([Phi * (y2c_s * cb * sw)[:, None], Phi * (y2c_s * cr * sw)[:, None]]),
            np.hstack([Phi * (y2c_s * cr * sw)[:, None], Phi * (-y2c_s * cb * sw)[:, None]]),
        ])
        b_ab = np.concatenate([cbt * sw, crt * sw])
        H_ab = A_ab.T @ A_ab + np.block([[0.20 * S + 0.02 * I32, Z32], [Z32, 0.20 * S + 0.02 * I32]])
        rhs_ab = A_ab.T @ b_ab + np.concatenate([np.full(HSL_SECTORS, 0.02), np.zeros(HSL_SECTORS)])
        sol_ab = np.linalg.solve(H_ab, rhs_ab)
        a32 = np.clip(sol_ab[:HSL_SECTORS], 0.25, HSL_MAX_NORM)
        b32 = np.clip(sol_ab[HSL_SECTORS:], -1.0, 1.0)
        ab_norm = np.hypot(a32, b32)
        over = ab_norm > HSL_MAX_NORM
        if np.any(over):
            ab_scale = HSL_MAX_NORM / ab_norm[over]
            a32[over] *= ab_scale
            b32[over] *= ab_scale

        # Solve (E, F) via 3-step Gauss-Newton directly minimizing weighted post-HS01/Y2C CIE L* error.
        cb_rot = (Phi @ a32 * cb + Phi @ b32 * cr) * y2c_s
        cr_rot = (-Phi @ b32 * cb + Phi @ a32 * cr) * y2c_s
        e32 = np.zeros(HSL_SECTORS, dtype=np.float64)
        f32 = np.zeros(HSL_SECTORS, dtype=np.float64)
        reg_ef = np.block([[0.12 * S + 0.008 * I32, Z32], [Z32, 0.12 * S + 0.008 * I32]]) * 1500.0
        base_ef = np.hstack([Phi * (HSL_EF_GAIN * cb)[:, None], Phi * (HSL_EF_GAIN * cr)[:, None]])
        wt = sw * wL
        for _ in range(3):
            y_cur = y + base_ef[:, :HSL_SECTORS] @ e32 + base_ef[:, HSL_SECTORS:] @ f32
            rgb_cur = np.clip(np.stack((
                y_cur + 1.402 * cr_rot,
                y_cur - 0.344136 * cb_rot - 0.714136 * cr_rot,
                y_cur + 1.772 * cb_rot,
            ), axis=-1), 0.0, 1.0)
            L_cur = srgb_to_lab(rgb_cur)[:, 0]
            rgb_eps = np.clip(np.stack((
                y_cur + 1e-3 + 1.402 * cr_rot,
                y_cur + 1e-3 - 0.344136 * cb_rot - 0.714136 * cr_rot,
                y_cur + 1e-3 + 1.772 * cb_rot,
            ), axis=-1), 0.0, 1.0)
            dL_dy = np.maximum(10.0, (srgb_to_lab(rgb_eps)[:, 0] - L_cur) / 1e-3)
            J_ef = base_ef * (dL_dy * wt)[:, None]
            r_L = (tgt_lab[:, 0] - L_cur) * wt
            delta = np.linalg.solve(J_ef.T @ J_ef + reg_ef, J_ef.T @ r_L)
            e32 = np.clip(e32 + delta[:HSL_SECTORS], -1.85, 1.85)
            f32 = np.clip(f32 + delta[HSL_SECTORS:], -1.85, 1.85)

        max_q8 = int(round(HSL_MAX_NORM * 256.0))
        hw_s = [(256, 0, 0, 0)] * HSL_SECTORS
        for h in range(HSL_SECTORS):
            aq = max(64, min(max_q8, int(round(float(a32[h]) * 256.0))))
            bq = max(-256, min(256, int(round(float(b32[h]) * 256.0))))
            mag_q = float(np.hypot(aq, bq))
            if mag_q > max_q8:
                s_q = max_q8 / mag_q
                aq = max(64, min(max_q8, int(np.floor(aq * s_q))))
                bq = max(-256, min(256, int(round(bq * s_q))))
                while aq * aq + bq * bq > max_q8 * max_q8 and aq > 64:
                    aq -= 1
            hw_s[HSL_HUE_TO_HW[h]] = (
                aq,
                bq,
                max(-475, min(475, int(round(float(e32[h]) * 256.0)))),
                max(-475, min(475, int(round(float(f32[h]) * 256.0)))),
            )
        return hw_s

    def lm_fit(start, sectors=None, iters=18):
        def residuals(p):
            c65 = params_to_c65(p)
            tones = p[6:105].reshape(3, 33)
            y2c_v = p[105:110]
            rgb_p = b16_forward_rgb65_hsl(rgb_pre_lin, c65, list(p[:6]), list(y2c_v), sectors, y_scale=y_scale)
            pred = srgb_to_lab(rgb_p)
            d = pred - tgt_lab
            dL = d[:, 0] * wL
            dC = (d[:, 1] * ch_r + d[:, 2] * sh_r) * wC
            dH = (-d[:, 1] * sh_r + d[:, 2] * ch_r) * wH
            n_rgb = b16_forward_rgb65_hsl(neut_pre_lin, c65, list(p[:6]), list(y2c_v), sectors, y_scale=y_scale)
            n_pred = srgb_to_lab(n_rgb)
            nd = n_pred - neut_tgt_lab
            ndL = nd[:, 0] * nwL
            ndC = (nd[:, 1] * nch_r + nd[:, 2] * nsh_r) * nwC
            ndH = (-nd[:, 1] * nsh_r + nd[:, 2] * nch_r) * nwH
            # Also lock pre-HS01 neutral axis so RG01 never relies on HS01 to cancel artificial green/cyan splits.
            n0_rgb = b16_forward_rgb65_hsl(neut_pre_lin, c65, list(p[:6]), list(y2c_v), None, y_scale=y_scale)
            n0_d = srgb_to_lab(n0_rgb) - neut_tgt_lab
            n0_a = n0_d[:, 1] * 6.0
            n0_b = n0_d[:, 2] * 6.0
            bend = (tones[:, 3:] - 2 * tones[:, 2:-1] + tones[:, 1:-2]).ravel() * 16.0
            creg = p[:6] * 22.0
            t_mean = tones.mean(axis=0, keepdims=True)
            s_toe = ((tones[:, :3] - t_mean[:, :3]) * 140.0).ravel()
            y2_diff = (y2c_v[1:] - y2c_v[:-1]) * 12.0
            y2_reg = (y2c_v - 1.0) * 8.0
            return np.concatenate((
                (dL * sw), (dC * sw), (dH * sw),
                (ndL * 10.0), (ndC * 10.0), (ndH * 10.0),
                n0_a, n0_b,
                bend, creg, s_toe, y2_diff, y2_reg,
            ))

        def cost(p):
            r = residuals(p)
            return float(r @ r)

        n_chr = len(rgb_pre_lin)
        n_neu = len(neut_pre_lin)
        o_nd = 3 * n_chr
        o_n0 = o_nd + 3 * n_neu
        o_bend = o_n0 + 2 * n_neu
        o_creg = o_bend + 90
        o_stoe = o_creg + 6

        # Precompute exact constant Jacobian rows for bend (90) and s_toe (9) w.r.t. tones p[6:105].
        J_bend = np.zeros((90, 99), dtype=np.float64)
        for ch in range(3):
            for j in range(30):
                row = ch * 30 + j
                J_bend[row, ch * 33 + j + 1] = 16.0
                J_bend[row, ch * 33 + j + 2] = -32.0
                J_bend[row, ch * 33 + j + 3] = 16.0
        J_stoe = np.zeros((9, 99), dtype=np.float64)
        for ch in range(3):
            for j in range(3):
                row = ch * 3 + j
                for ch2 in range(3):
                    J_stoe[row, ch2 * 33 + j] = (2.0 / 3.0 if ch2 == ch else -1.0 / 3.0) * 140.0

        def compute_jacobian(p, r):
            jac = np.zeros((r.size, p.size), dtype=np.float64)
            # 1. Exact single-column FD for CMAT (0..5) and Y2C (105..109)
            for k in (*range(6), *range(105, 110)):
                q = p.copy()
                q[k] += eps
                jac[:, k] = (residuals(q) - r) / eps

            # 2. Grouped FD for disjoint RGB33 curve nodes (6..104) with automatic fallback on clamped nodes
            a01, a02, a10, a12, a20, a21 = p[:6]
            M = np.array([[1.0 - a01 - a02, a01, a02],
                          [a10, 1.0 - a10 - a12, a12],
                          [a20, a21, 1.0 - a20 - a21]], dtype=np.float64)
            u_chr = np.power(np.clip(rgb_pre_lin @ M.T, 0.0, 1.0), 1.0 / 2.2)
            u_neu = np.power(np.clip(neut_pre_lin @ M.T, 0.0, 1.0), 1.0 / 2.2)
            c33_cur = p[6:105].reshape(3, 33)
            c65_raw = np.stack([np.interp(u65, u33, c33_cur[ch]) for ch in range(3)], axis=0) + fine_res65

            jac[o_bend:o_creg, 6:105] = J_bend
            jac[o_stoe:o_stoe + 9, 6:105] = J_stoe

            for ch in range(3):
                isolated = []
                fallback = []
                raw_ch = c65_raw[ch]
                for k in range(33):
                    lo = max(0, 2 * k - 1)
                    hi = min(64, 2 * k + 1)
                    seg = raw_ch[lo:hi + 1]
                    ok = (np.all(seg > 2.0 * eps) and np.all(seg < 1.0 - 2.0 * eps))
                    if ok and hi + 1 < 65:
                        ok = bool(np.all(np.diff(raw_ch[lo:hi + 2]) > 2.0 * eps))
                    if ok and lo > 0:
                        ok = bool(raw_ch[lo] - raw_ch[lo - 1] > 2.0 * eps)
                    if ok:
                        isolated.append(k)
                    else:
                        fallback.append(k)

                for parity in (0, 1):
                    grp = [k for k in isolated if (k & 1) == parity]
                    if not grp:
                        continue
                    q = p.copy()
                    for k in grp:
                        q[6 + ch * 33 + k] += eps
                    dr = (residuals(q) - r) / eps
                    u_c = u_chr[:, ch] * 32.0
                    u_n = u_neu[:, ch] * 32.0
                    for k in grp:
                        col = 6 + ch * 33 + k
                        mc = np.abs(u_c - k) < 1.0
                        if np.any(mc):
                            jac[:n_chr, col][mc] = dr[:n_chr][mc]
                            jac[n_chr:2 * n_chr, col][mc] = dr[n_chr:2 * n_chr][mc]
                            jac[2 * n_chr:3 * n_chr, col][mc] = dr[2 * n_chr:3 * n_chr][mc]
                        mn = np.abs(u_n - k) < 1.0
                        if np.any(mn):
                            jac[o_nd:o_nd + n_neu, col][mn] = dr[o_nd:o_nd + n_neu][mn]
                            jac[o_nd + n_neu:o_nd + 2 * n_neu, col][mn] = dr[o_nd + n_neu:o_nd + 2 * n_neu][mn]
                            jac[o_nd + 2 * n_neu:o_n0, col][mn] = dr[o_nd + 2 * n_neu:o_n0][mn]
                            jac[o_n0:o_n0 + n_neu, col][mn] = dr[o_n0:o_n0 + n_neu][mn]
                            jac[o_n0 + n_neu:o_bend, col][mn] = dr[o_n0 + n_neu:o_bend][mn]

                for k in fallback:
                    col = 6 + ch * 33 + k
                    q = p.copy()
                    q[col] += eps
                    jac[:, col] = (residuals(q) - r) / eps
            return jac

        p = project_clean(start)
        c, lam, eps = cost(p), 1e-3, 1e-4
        for _ in range(iters):
            r = residuals(p)
            jac = compute_jacobian(p, r)
            jtj, jtr = jac.T @ jac, jac.T @ r
            improved = False
            for _ in range(8):
                step = np.linalg.solve(jtj + lam * np.diag(np.diag(jtj) + 1e-9), -jtr)
                cand = project_clean(p + step)
                cc = cost(cand)
                if cc < c:
                    p, c, lam, improved = cand, cc, max(lam / 3, 1e-7), True
                    break
                lam *= 4
            if not improved or lam > 1e6:
                break
        return p

    p0 = np.concatenate([np.zeros(6), init_c33.ravel(), np.ones(5)])
    p1 = lm_fit(p0, sectors=None, iters=12)
    sec1 = solve_hs(p1)
    p2 = lm_fit(p1, sectors=sec1, iters=12)
    sec2 = solve_hs(p2)
    p3 = lm_fit(p2, sectors=sec2, iters=10)
    sec3 = solve_hs(p3)

    c65_final = params_to_c65(p3)
    p_mp = np.concatenate([p3[:6], c65_final[:, ::4].ravel(), p3[105:110]])
    mp_out = _mipu_quantize(p_mp)
    mp_out['flags'] = int(mp_out['flags']) | MIPU_FLAG_DIRECT_ISP | MIPU_FLAG_RGB65
    q65_all = []
    for ch in range(3):
        prev, row = 0, []
        for v in c65_final[ch]:
            q = max(prev, min(4095, int(round(float(v) * 4095.0))))
            row.append(q)
            prev = q
        q65_all.append(row)
    rg_out = dict(flags=RGB65_FLAG_VALID, rgb_r=q65_all[0], rgb_g=q65_all[1], rgb_b=q65_all[2])

    # v7-rc1: Post-quantization joint 32-sector HS01 refinement with sparse 2-sector normal
    # equations, post-E/F A6 chroma coupling, radial Q8 norm cap, and holdout gate.
    def _refine_hs01_joint_q8(init_hw_sectors):
        cm_q = mp_out['cmat']
        cmat_q6 = [cm_q[1] / 1024.0, cm_q[2] / 1024.0, cm_q[3] / 1024.0,
                   cm_q[5] / 1024.0, cm_q[6] / 1024.0, cm_q[7] / 1024.0]
        y2c_q5 = [v / 1024.0 for v in mp_out['y2c']]
        c65_q = np.array([rg_out['rgb_r'], rg_out['rgb_g'], rg_out['rgb_b']], dtype=np.float64) / 4095.0
        ax = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
        ay = np.array([y2c_q5[0], y2c_q5[0], y2c_q5[1], y2c_q5[2], y2c_q5[3], y2c_q5[4], y2c_q5[4]])
        b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
        b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
        a6_g = np.asarray(Z30_STD_A6_33, dtype=np.float64)
        max_q8 = int(round(HSL_MAX_NORM * 256.0))

        def _prep_set(seed, n_rand, n_gray):
            rng = np.random.default_rng(seed)
            st_rand = rng.uniform(0.015, 0.985, size=(n_rand, 3))
            g_lin = np.linspace(0.02, 0.98, n_gray)
            st_gray = np.stack((g_lin, g_lin, g_lin), axis=-1)
            st = np.vstack((st_rand, st_gray))
            pre = invert_stock_to_pre_lin(st, y_scale=y_scale_in)
            y0, cb0, cr0, y_raw0 = b16_stage12_ycc(pre, c65_q, cmat_q6, y_scale=y_scale, return_y_raw=True)
            g0 = np.interp(np.clip(y_raw0, 0.0, 1.0), b16_x, a6_g)
            y2c_s = np.interp(np.clip(y_raw0, 0.0, 1.0), ax, ay)
            ang = np.arctan2(cr0, cb0) % (2.0 * np.pi)
            hf = (ang * (HSL_SECTORS / (2.0 * np.pi)) + HSL_PHASE_OFFSET) % HSL_SECTORS
            h0 = np.floor(hf).astype(np.int32) % HSL_SECTORS
            h1 = (h0 + 1) % HSL_SECTORS
            fr = hf - np.floor(hf)
            tgt_s = trilinear_cube_numpy(cube65_f, st)
            tlab = srgb_to_lab(tgt_s)
            wt = photo_weight(st)
            sw_s = np.sqrt(wt / np.mean(wt))
            sw_s[n_rand:] *= 1.5
            wL_s, wC_s, wH_s, ch_s, sh_s = _de2000_weights(tlab)
            return dict(y0=y0, cb0=cb0, cr0=cr0, g0=g0, y2c_s=y2c_s, h0=h0, h1=h1, fr=fr,
                        tlab=tlab, wt=wt, sw=sw_s, wL=wL_s, wC=wC_s, wH=wH_s, ch=ch_s, sh=sh_s, n_rand=n_rand)

        fit_d = _prep_set(20260601, 5888, 256)
        val_d = _prep_set(20260602, 2816, 256)

        def _eval_rgb_from_abef(d, a, b, e, f):
            y = d['y0'] + HSL_EF_GAIN * (e * d['cb0'] + f * d['cr0'])
            g_eff = np.interp(np.clip(y, 0.0, 1.0), b16_y, a6_g)
            ratio = np.where(d['g0'] > 1e-4, g_eff / d['g0'], 1.0)
            cb = (a * d['cb0'] + b * d['cr0']) * ratio * d['y2c_s']
            cr = (-b * d['cb0'] + a * d['cr0']) * ratio * d['y2c_s']
            y = np.clip(y, 0.0, 1.0)
            return np.clip(np.stack((
                y + 1.402 * cr,
                y - 0.344136 * cb - 0.714136 * cr,
                y + 1.772 * cb,
            ), axis=-1), 0.0, 1.0)

        def _theta_to_hw_q8(theta):
            hw = [(256, 0, 0, 0)] * HSL_SECTORS
            for h in range(HSL_SECTORS):
                aq = max(64, min(max_q8, int(round(float(theta[h, 0]) * 256.0))))
                bq = max(-256, min(256, int(round(float(theta[h, 1]) * 256.0))))
                mag_q = float(np.hypot(aq, bq))
                if mag_q > max_q8:
                    s_q = max_q8 / mag_q
                    aq = max(64, min(max_q8, int(np.floor(aq * s_q))))
                    bq = max(-256, min(256, int(round(bq * s_q))))
                    while aq * aq + bq * bq > max_q8 * max_q8 and aq > 64:
                        aq -= 1
                hw[HSL_HUE_TO_HW[h]] = (
                    aq,
                    bq,
                    max(-475, min(475, int(round(float(theta[h, 2]) * 256.0)))),
                    max(-475, min(475, int(round(float(theta[h, 3]) * 256.0)))),
                )
            return hw

        def _hw_to_theta(hw):
            th = np.zeros((HSL_SECTORS, 4), dtype=np.float64)
            for h in range(HSL_SECTORS):
                th[h] = np.asarray(hw[HSL_HUE_TO_HW[h]], dtype=np.float64) / 256.0
            return th

        def _eval_holdout(hw_sec):
            th = _hw_to_theta(hw_sec)
            fr = val_d['fr']
            w0, w1 = 1.0 - fr, fr
            p0, p1 = th[val_d['h0']], th[val_d['h1']]
            a = p0[:, 0] * w0 + p1[:, 0] * w1
            b = p0[:, 1] * w0 + p1[:, 1] * w1
            e = p0[:, 2] * w0 + p1[:, 2] * w1
            f = p0[:, 3] * w0 + p1[:, 3] * w1
            lab = srgb_to_lab(_eval_rgb_from_abef(val_d, a, b, e, f))
            de = _delta_e2000_lab(lab, val_d['tlab'])
            nr = val_d['n_rand']
            w_mean = float(np.average(de[:nr], weights=val_d['wt'][:nr]))
            p95 = float(np.percentile(de[:nr], 95))
            gray_mean = float(np.mean(de[nr:]))
            return w_mean, p95, gray_mean

        theta0 = _hw_to_theta(init_hw_sectors)
        base_wm, base_p95, base_gray = _eval_holdout(init_hw_sectors)
        best_hw = init_hw_sectors
        best_wm = base_wm

        D1 = np.zeros((HSL_SECTORS, HSL_SECTORS), dtype=np.float64)
        for h in range(HSL_SECTORS):
            D1[h, h] = -1.0
            D1[h, (h + 1) % HSL_SECTORS] = 1.0
        S32 = D1.T @ D1
        I32 = np.eye(HSL_SECTORS)
        R_reg = np.zeros((128, 128), dtype=np.float64)
        sm_w = (120.0, 120.0, 80.0, 80.0)
        pr_w = (18.0, 18.0, 12.0, 12.0)
        for p_idx in range(4):
            R_reg[p_idx::4, p_idx::4] = sm_w[p_idx] * S32 + pr_w[p_idx] * I32
        pr_diag = np.tile(np.array(pr_w, dtype=np.float64), HSL_SECTORS)

        theta = theta0.copy()
        h0, h1, fr = fit_d['h0'], fit_d['h1'], fit_d['fr']
        w0, w1 = 1.0 - fr, fr
        sw_f = fit_d['sw']
        eps_h = 2e-3
        lam_h = 10.0

        def _scaled_res(a, b, e, f):
            lab = srgb_to_lab(_eval_rgb_from_abef(fit_d, a, b, e, f))
            d = lab - fit_d['tlab']
            rL = d[:, 0] * fit_d['wL'] * sw_f
            rC = (d[:, 1] * fit_d['ch'] + d[:, 2] * fit_d['sh']) * fit_d['wC'] * sw_f
            rH = (-d[:, 1] * fit_d['sh'] + d[:, 2] * fit_d['ch']) * fit_d['wH'] * sw_f
            return np.stack((rL, rC, rH), axis=-1)

        for _ in range(5):
            p0, p1 = theta[h0], theta[h1]
            a = p0[:, 0] * w0 + p1[:, 0] * w1
            b = p0[:, 1] * w0 + p1[:, 1] * w1
            e = p0[:, 2] * w0 + p1[:, 2] * w1
            f = p0[:, 3] * w0 + p1[:, 3] * w1
            res0 = _scaled_res(a, b, e, f)

            J_loc = np.empty((len(a), 3, 4), dtype=np.float64)
            J_loc[:, :, 0] = (_scaled_res(a + eps_h, b, e, f) - res0) / eps_h
            J_loc[:, :, 1] = (_scaled_res(a, b + eps_h, e, f) - res0) / eps_h
            J_loc[:, :, 2] = (_scaled_res(a, b, e + eps_h, f) - res0) / eps_h
            J_loc[:, :, 3] = (_scaled_res(a, b, e, f + eps_h) - res0) / eps_h

            JtJ_loc = np.einsum('nki,nkj->nij', J_loc, J_loc)
            Jtr_loc = np.einsum('nki,nk->ni', J_loc, res0)

            H_blk = np.zeros((HSL_SECTORS, HSL_SECTORS, 4, 4), dtype=np.float64)
            g_blk = np.zeros((HSL_SECTORS, 4), dtype=np.float64)
            np.add.at(H_blk, (h0, h0), JtJ_loc * (w0 * w0)[:, None, None])
            np.add.at(H_blk, (h1, h1), JtJ_loc * (w1 * w1)[:, None, None])
            cross = JtJ_loc * (w0 * w1)[:, None, None]
            np.add.at(H_blk, (h0, h1), cross)
            np.add.at(H_blk, (h1, h0), cross)
            np.add.at(g_blk, h0, Jtr_loc * w0[:, None])
            np.add.at(g_blk, h1, Jtr_loc * w1[:, None])

            H_mat = H_blk.transpose(0, 2, 1, 3).reshape(128, 128) + R_reg
            g_vec = g_blk.reshape(128) + (R_reg @ theta.ravel() - pr_diag * theta0.ravel())
            step = np.linalg.solve(H_mat + lam_h * np.eye(128), -g_vec).reshape(HSL_SECTORS, 4)
            cand_th = theta + step
            cand_th[:, 0] = np.clip(cand_th[:, 0], 64.0 / 256.0, HSL_MAX_NORM)
            cand_th[:, 1] = np.clip(cand_th[:, 1], -1.0, 1.0)
            cand_norm = np.hypot(cand_th[:, 0], cand_th[:, 1])
            over = cand_norm > HSL_MAX_NORM
            if np.any(over):
                cand_scale = HSL_MAX_NORM / cand_norm[over]
                cand_th[over, 0] *= cand_scale
                cand_th[over, 1] *= cand_scale
            cand_th[:, 2] = np.clip(cand_th[:, 2], -475.0 / 256.0, 475.0 / 256.0)
            cand_th[:, 3] = np.clip(cand_th[:, 3], -475.0 / 256.0, 475.0 / 256.0)

            hw_cand = _theta_to_hw_q8(cand_th)
            c_wm, c_p95, c_gray = _eval_holdout(hw_cand)
            if c_wm < best_wm and c_wm < base_wm * 0.99 and c_p95 <= base_p95 * 1.02 and c_gray <= base_gray + 0.05:
                best_wm = c_wm
                best_hw = hw_cand
                theta = cand_th
                lam_h = max(lam_h * 0.5, 1.0)
            else:
                if c_wm < best_wm:
                    theta = cand_th
                    lam_h = max(lam_h * 0.7, 1.0)
                else:
                    lam_h *= 3.0
                    if lam_h > 1e4:
                        break
        return best_hw

    sec_final = _refine_hs01_joint_q8(sec3)
    return mp_out, dict(flags=HSL_FLAG_VALID, sectors=sec_final), rg_out


def build_rgb65_isp_yf4_from_cube_text(cube_text: str, out_path: Path, title: str | None = None, source: str = '<cube>') -> dict:
    """Convert a .cube document string directly into a 1,024-byte Direct-ISP RGB65 .YF4 file."""
    size, rows = parse_cube_text(cube_text)
    grid65 = resample_to_65_u16(size, rows)
    mipu, hs01, rg01 = compile_grid65_to_rgb65_isp(grid65)
    mipu = dict(mipu, flags=int(mipu['flags']) | MIPU_FLAG_DIRECT_ISP | MIPU_FLAG_RGB65)
    mipu_blob = pack_mipu_block(mipu)
    hs01_blob = pack_hs01_block(hs01)
    rg01_blob = pack_rg01_block(rg01)
    digest = hashlib.sha256(mipu_blob + hs01_blob + rg01_blob).digest()
    label = (title or Path(source).stem).encode('ascii', 'replace')[:32].ljust(32, b'\0')
    header = bytearray(RGB65_FILE_BYTES)
    struct.pack_into('<4I', header, 0, YF4_MAGIC, 1, YF4_HEADER_BYTES, 0)
    header[16:48] = digest
    header[48:80] = label
    header[MIPU_BLOCK_OFFSET:MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES] = mipu_blob
    header[HSL_BLOCK_OFFSET:HSL_BLOCK_OFFSET + HSL_BLOCK_BYTES] = hs01_blob
    header[YF4_HEADER_BYTES:YF4_HEADER_BYTES + RGB65_BLOCK_BYTES] = rg01_blob
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(header))
    return dict(
        source=str(source), output=str(out_path), source_size=size,
        bytes=RGB65_FILE_BYTES, header_sha256=digest.hex(),
        mipu=mipu, hs01=hs01, rg01=rg01,
    )
