# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Host reference and offline .cube -> .YF4 pre-expander for in-camera Photo LUT.

Ports the 64 MiB full-domain YUV pre-expanded 3D LUT format from WonderLantern
Z6-Testflight (lut_yuv_preexpand_v1) to Nikon Z30:
  - Reference layout: 512 or 1024 header bytes + 256^3 uint32 LE entries.
  - Table index: (Cr << 16) | (Cb << 8) | Y  (Y fastest for NV16 cache locality).
  - Entry value: outY | (outCb << 8) | (outCr << 16)  (top byte 0).

The current Z30 card build reads full tables as DLTP v5. The host keeps the
linear v1 representation for reference, conversion and comparison.
"""
from pathlib import Path
import hashlib
import math
import struct

YF4_HEADER_BYTES = 512
YF4_ENTRIES = 256 * 256 * 256
YF4_PAYLOAD_BYTES = YF4_ENTRIES * 4
YF4_FILE_BYTES = YF4_HEADER_BYTES + YF4_PAYLOAD_BYTES
YF4_MAGIC = 0x3446595A  # 'ZYF4'
MIPU_BLOCK_OFFSET = 0x60
MIPU_BLOCK_BYTES = 144
MIPU_MAGIC = 0x3130504D  # 'MP01'
MIPU_FLAG_VALID = 1
MIPU_FLAG_BW = 2
MIPU_FLAG_DIRECT_ISP = 4
MIPU_FLAG_RGB65 = 8
HSL_BLOCK_OFFSET = MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES  # 0xF0 (240)
HSL_SECTORS = 32
HSL_BLOCK_BYTES = 8 + HSL_SECTORS * 8                    # 264 bytes (0xF0..0x1F7)
HSL_MAGIC = 0x31305348                                   # 'HS01'
HSL_FLAG_VALID = 1
MIPU_TOTAL_BYTES = MIPU_BLOCK_BYTES + HSL_BLOCK_BYTES    # 408 bytes
RGB65_MAGIC = 0x31304752                                 # 'RG01'
RGB65_FLAG_VALID = 1
RGB65_POINTS = 65
RGB65_BLOCK_BYTES = 8 + 3 * RGB65_POINTS * 2 + 2         # 400 bytes (8B hdr + 390B curves + 2B pad)
RGB65_FILE_BYTES = YF4_HEADER_BYTES + 512                # 1024 bytes (1 KiB Direct-ISP RGB65 .YF4)
YF4_RGB65_FILE_BYTES = RGB65_FILE_BYTES + YF4_PAYLOAD_BYTES  # 64 MiB + 1024 B (64 MiB LUT + MP01/HS01/RG01 preview)
NU20_PAYLOAD_BYTES = 20 * 1024 * 1024                        # 20,971,520 B (80 x 256 KiB; 65536 dir + <=20145 x 257 rows)
NU20_DIR_ENTRIES = 65536
NU20_ROW_STRIDE = 257
NU20_MAX_ROWS = (NU20_PAYLOAD_BYTES // 4 - NU20_DIR_ENTRIES) // NU20_ROW_STRIDE  # 20,145
NU20_FILE_BYTES = YF4_HEADER_BYTES + NU20_PAYLOAD_BYTES      # 20 MiB + 512 B
NU20_RGB65_FILE_BYTES = RGB65_FILE_BYTES + NU20_PAYLOAD_BYTES  # 20 MiB + 1024 B
# YS01: the preview chroma gain (5 Y2C anchors, Q10) per partial strength, fitted against the
# blended photo. The camera blends the other preview parameters linearly with the strength, but
# chroma scales with the curve slope times Y2C, so a linear Y2C blend leaves too much chroma
# (B&W at 75 %: the curves amplify what the 0.25 Y2C lets through). Right after RG01, in the
# file at +0x390 and in RAM at mipu_buf+808; a header without it keeps the linear Y2C blend.
YS01_MAGIC = 0x31305359                                    # 'YS01'
YS01_FLAG_VALID = 1
YS01_STRENGTHS = (0.75, 0.50, 0.25)                        # rows: strength 3/4, 2/4, 1/4
YS01_BLOCK_BYTES = 8 + len(YS01_STRENGTHS) * 5 * 2 + 2     # 40 bytes
YS01_FILE_OFFSET = YF4_HEADER_BYTES + RGB65_BLOCK_BYTES    # 0x390
RGB65_EXT_BYTES = RGB65_BLOCK_BYTES + YS01_BLOCK_BYTES     # 440 bytes read after the 512 B header
MIPU_EXT_TOTAL_BYTES = MIPU_TOTAL_BYTES + RGB65_EXT_BYTES  # 848 bytes (MP01 + HS01 + RG01 + YS01 in RAM)
# DLT8: lossless 64 MiB table as per-row word deltas through a <= 256-entry dictionary (#82).
# Payload: 1 KiB dictionary (256 u32) + 1 KiB plane sums (256 u32, the sum mod 2^32 of the
# plane's compressed words), then 256 Cr planes of 256 Cb rows. A row is a u32 base and 256
# dictionary indices: word[k] = base + dict[idx[0]] + ... + dict[idx[k]] (mod 2^32).
DLT8_VERSION = 3
DLT8_DICT_ENTRIES = 256
DLT8_BLOCK_BYTES = 2048
DLT8_ROW_BYTES = 4 + 256
DLT8_PLANE_BYTES = 256 * DLT8_ROW_BYTES                         # 66,560 B
DLT8_PAYLOAD_BYTES = DLT8_BLOCK_BYTES + 256 * DLT8_PLANE_BYTES  # 17,041,408 B
DLT8_FILE_BYTES = YF4_HEADER_BYTES + DLT8_PAYLOAD_BYTES
DLT8_RGB65_FILE_BYTES = RGB65_FILE_BYTES + DLT8_PAYLOAD_BYTES

# DLTC (version 4): DLT8 plus 64 B group copies. Per Cr batch of 4 planes (DLTC_BATCH_PLANES), each
# row (fixed Cr, Cb) is a stream of u32 words: base, op mask (2 bits a 16-word group, group 0 in
# bits 31..30), then per group in order: op 0 (literal) 4 words = 16 DLT8 byte indices (word k =
# previous + dict[index], the base standing before word 0); op 1 (the same 16 words as the row
# above, same Cr plane, never in row 0) nothing; op 2 (the same 16 words found earlier in this
# Cr plane's output) 1 word = byte offset of that group from the plane's first output byte in the
# D2 layout. The encoder leaves op 2
# out by default: on the camera a far source misses the cache (~300 cycles a group, more than
# expanding it), while op 1 reads a 1 KiB copy of the row above that stays in L1. A copied group's last word is the next group's previous.
# Each batch is padded to 512 B with zeros in front, so its stream ends at the top of its region
# when read in place (expanded output stops 128 B below that, never reaching unread input).
# Block: dict (256 u32), per Cr plane the sum mod 2^32 of its rows' stream words (256 u32), per
# batch its padded byte count + the zero bytes in front (< 512; 64 u32), zeros to 2560 B
# (so every card read starts on a sector). The payload is
# padded to the fixed DLTC_PAYLOAD_BYTES, which the camera recognises; it reads only what is used.
DLTC_VERSION = 4
DLTC_BATCH_PLANES = 4
DLTC_BLOCK_BYTES = 2560
DLTC_PLANE_STRIDE = 0x40080                                       # the camera's D2 layout
DLTC_MAX_BATCH_BYTES = 1024 * (8 + 16 * 16)                       # every group literal
DLTC_PAYLOAD_BYTES = DLTC_BLOCK_BYTES + 64 * DLTC_MAX_BATCH_BYTES  # 17,304,064 B: any table fits
DLTC_FILE_BYTES = YF4_HEADER_BYTES + DLTC_PAYLOAD_BYTES
DLTC_RGB65_FILE_BYTES = RGB65_FILE_BYTES + DLTC_PAYLOAD_BYTES

# DLTP (version 5, #82): the only table the camera loads. The DLTC stream of a PC-permuted table,
# every entry [Y, 0, 255 - Cb, 255 - Cr] (byte 0 first): the kernel averages two pixels' chroma
# with one UHADD8 of the inverted bytes and one MVN, exactly (a + b + 1) >> 1.
# The camera expands it straight into the Q16 layout its kernel addresses with SMULWB / SMULWT
# (Q16_K * signed(Cb | Cr << 8) >> 16, + Y): word 256 * Cb + Cb // 8 + 65568 * (Cr ^ 128) from
# the pool, so the Cr halves swap and every 8 Cb rows leave one word free (the D2 pad spread over
# the plane, same 64 MiB + 32 KiB pool). Op 2 (offset copies) is not allowed. The payload is the
# DLTC payload plus DLTP_TRAILER_BYTES zeros, so neither firmware takes the other's file by size.
DLTP_VERSION = 5
DLTP_TRAILER_BYTES = 1024
DLTP_PAYLOAD_BYTES = DLTC_PAYLOAD_BYTES + DLTP_TRAILER_BYTES
DLTP_FILE_BYTES = YF4_HEADER_BYTES + DLTP_PAYLOAD_BYTES
DLTP_RGB65_FILE_BYTES = RGB65_FILE_BYTES + DLTP_PAYLOAD_BYTES
Q16_K = 0x01002000                                                   # 256 + 1/8 in Q16
Q16_PLANE_STRIDE = DLTC_PLANE_STRIDE
Q16_BASE_OFFSET = 128 * Q16_PLANE_STRIDE                             # 0x02004000: signed Cr 0

# Verified Z30 C 1.20 Standard Picture Control downstream ROM tables (E:\Z_30_0120.bin):
# B16_0 (0x116C8164, 257-pt / 32767 -> 33-pt) late luma S-curve & A6_0/B17_0 (0x116C869C / 4096 * 1.30).
# Calibrated jointly against real Z30 param+0x64 captures (Scene 1 & Scene 2, 2026-12-11).
Z30_STD_B16_33 = (
    0.00000, 0.00467, 0.01996, 0.04266, 0.07581, 0.11728, 0.16645, 0.22379, 0.28755,
    0.35426, 0.42073, 0.48531, 0.54707, 0.60497, 0.65804, 0.70595, 0.74850, 0.78619,
    0.81954, 0.84927, 0.87640, 0.90002, 0.92056, 0.93854, 0.95444, 0.96844, 0.98038,
    0.99069, 0.99939, 1.00000, 1.00000, 1.00000, 1.00000,
)
Z30_STD_A6_33 = (
    0.2324, 0.7083, 1.1648, 1.5818, 1.9401, 2.2282, 2.4469, 2.5971, 2.6803,
    2.7003, 2.6732, 2.6164, 2.5490, 2.4855, 2.4253, 2.3640, 2.2989, 2.2334,
    2.1736, 2.1206, 2.0733, 2.0303, 1.9901, 1.9514, 1.9140, 1.8773, 1.8406,
    1.8040, 1.7676, 1.7316, 1.6961, 1.6605, 1.6254,
)
# Probe-calibrated Q11 A6_0 (0x116C869C / 2048) and HSL_EF_GAIN=1.18 (v5 EXPEED 6 model):
Z30_STD_A6_V5_33 = (
    0.2999, 0.9139, 1.5030, 2.0410, 2.5034, 2.8751, 3.1573, 3.3511, 3.4585,
    3.4843, 3.4493, 3.3760, 3.2890, 3.2071, 3.1294, 3.0503, 2.9663, 2.8818,
    2.8046, 2.7363, 2.6752, 2.6197, 2.5679, 2.5179, 2.4697, 2.4223, 2.3750,
    2.3277, 2.2808, 2.2343, 2.1885, 2.1426, 2.0973,
)
Z30_STD_B16_17 = Z30_STD_B16_33[::2]
Z30_STD_A6_17 = Z30_STD_A6_33[::2]
Z30_STD_Y_SCALE_IN = 1.04
Z30_STD_Y_SCALE_OUT = 1.00
Z30_STD_Y_SCALE = Z30_STD_Y_SCALE_OUT

# Verified on-device via CAL_HSL_SEC / CAL_HSL_EF (2026-12-07):
# EXPEED 6 indexes the 32 HSL sectors by (Cr >= 0)<<4 | (Cb >= 0)<<3 | sub(atan2(|Cr|, |Cb|)).
# Map CCW hue index h=0..31 (atan2(Cr, Cb) in [0, 2*pi)) -> hardware sector k=0..31.
HSL_HUE_TO_HW = (
    24, 25, 26, 27, 28, 29, 30, 31,   # Q0:   0.. 90 deg (Cb >= 0, Cr >= 0)
    23, 22, 21, 20, 19, 18, 17, 16,   # Q1:  90..180 deg (Cb <  0, Cr >= 0)
     0,  1,  2,  3,  4,  5,  6,  7,   # Q2: 180..270 deg (Cb <  0, Cr <  0)
    15, 14, 13, 12, 11, 10,  9,  8,   # Q3: 270..360 deg (Cb >= 0, Cr <  0)
)
HSL_EF_GAIN = 1.35       # Calibrated dY = 1.35 * (E*Cb + F*Cr) / 256 on Z30 hardware
HSL_EF_GAIN_V5 = 1.18    # Single-stage probe calibrated dY gain for EXPEED 6 v5 model
# Verified on-device via CAL_TONE + CAL_JOINT_V2 (2026-12-07):
# EXPEED 6 TONE_LUT sits before stock Y2C_GAIN (ROM A6 ~1.8x midtone chroma boost),
# amplifying per-channel TONE_LUT chroma splits while leaving CMAT and pure luma 1.0x.
STOCK_Y2C_BOOST = 1.8

LUT_SLOTS = 16
SLOTS = ('OFF',) + tuple(f'LUT {i:02d}' for i in range(1, LUT_SLOTS + 1))
# 1..16 -> A:\Z30\LUT\LUT01.YF4 .. LUT16.YF4 (1..9 fall back to legacy LUT1..LUT9.YF4)
LUT_NAME_BYTES = 32


def slot_filename(slot):
    """Canonical .YF4 filename for a 1-based LUT slot (LUT01.YF4 .. LUT16.YF4)."""
    return f'LUT{int(slot):02d}.YF4'


def legacy_slot_filename(slot):
    """Legacy single-digit filename for slots 1..9 (LUT1.YF4 .. LUT9.YF4), or None."""
    idx = int(slot)
    return f'LUT{idx}.YF4' if 1 <= idx <= 9 else None


def _nearest16(v):
    return (v + 32768) // 65536 if v >= 0 else -((-v + 32767) // 65536)


def _clamp8(v):
    return 0 if v < 0 else (255 if v > 255 else v)


def _floor256(v):
    return v // 256 if v >= 0 else -((-v + 255) // 256)


def _blend(a, b, f):
    return (a * (255 - f) + b * f + 127) // 255


def parse_cube_text(text):
    """Parse a standard 3D .cube document (size 16, 17, 33, or 65) into (size, rows)."""
    rows = []
    size = None
    domain_min = [0.0, 0.0, 0.0]
    domain_max = [1.0, 1.0, 1.0]
    seen_domain = set()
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
        if key.startswith('LUT_1D'):
            raise ValueError('1D LUTs are not supported (expected a 3D .cube)')
        if key in ('DOMAIN_MIN', 'DOMAIN_MAX'):
            if key in seen_domain:
                raise ValueError(f'Duplicate {key}')
            seen_domain.add(key)
            values = [float(x) for x in parts[1:]]
            if len(values) != 3 or not all(math.isfinite(x) for x in values):
                raise ValueError(f'Invalid {key}: {line}')
            if key == 'DOMAIN_MIN':
                domain_min = values
            else:
                domain_max = values
            continue
        if len(parts) != 3 or key.startswith('LUT_'):
            raise ValueError(f'Unsupported .cube line: {line}')
        row = (float(parts[0]), float(parts[1]), float(parts[2]))
        if not all(math.isfinite(x) for x in row):
            # A NaN / inf survives float() and would compile into a corrupt table.
            raise ValueError(f'Non-finite value in .cube: {line}')
        rows.append(row)
    if size is None or not (2 <= size <= 65):
        raise ValueError(f'Unsupported LUT_3D_SIZE: {size} (expected 2..65)')
    if len(rows) != size ** 3:
        raise ValueError(f'Expected {size ** 3} entries, got {len(rows)}')
    if domain_min != [0.0, 0.0, 0.0] or domain_max != [1.0, 1.0, 1.0]:
        raise ValueError(f'Unsupported domain [{domain_min}, {domain_max}] (expected [0,1]^3)')
    return size, rows


def read_cube(path):
    """Parse a standard 3D .cube file (size 16, 17, 33, or 65) into (size, rows)."""
    return parse_cube_text(Path(path).read_text(encoding='utf-8-sig'))


def trilinear_cube_numpy(cube_4d, coords):
    """Evaluate a (N, N, N, 3) float64 cube (indexed [b, g, r, c]) at coords (..., 3) in [0, 1]."""
    import numpy as np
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


def resample_to_65_u16(size, rows):
    """Resample a 17^3/33^3/65^3 .cube to a (65, 65, 65, 3) uint16 grid (matches Z6 prepare_looks.py)."""
    import numpy as np
    t = np.asarray(rows, dtype=np.float64).reshape(size, size, size, 3)
    if size != 65:
        z, y, x = np.meshgrid(np.linspace(0.0, 1.0, 65),
                              np.linspace(0.0, 1.0, 65),
                              np.linspace(0.0, 1.0, 65), indexing='ij')
        nodes = np.stack((x, y, z), axis=-1)
        t = trilinear_cube_numpy(t, nodes)
    return np.floor(np.clip(t, 0.0, 1.0) * 65535.0 + 0.5).astype(np.uint16)


def generate_precise_payload(size, rows):
    """Sample the original .cube in float64 using full-range BT.601, Y fastest.

    Only the final Y/Cb/Cr channels are quantized. Keep the RGB65 preview and
    Z6-compatible integer generator independent of this optional capture path.
    """
    import numpy as np
    cube = np.asarray(rows, dtype=np.float64).reshape(size, size, size, 3)
    if not np.isfinite(cube).all():
        raise ValueError('Non-finite RGB value in .cube')
    y = np.arange(256, dtype=np.float64)[None, :]
    u = np.arange(256, dtype=np.float64)[:, None] - 128
    out = np.zeros((256, 256, 256, 4), dtype=np.uint8)
    # One Cr plane at a time to bound the interpolation scratch space.
    coords = np.empty((256, 256, 3), dtype=np.float64)
    coords[..., 2] = (y + 1.772 * u) / 255
    for cr in range(256):
        v = cr - 128
        coords[..., 0] = (y + 1.402 * v) / 255
        coords[..., 1] = (y - 0.344136 * u - 0.714136 * v) / 255
        rgb = trilinear_cube_numpy(cube, coords)
        np.clip(rgb, 0, 1, out=rgb)
        r, g, b = np.moveaxis(rgb * 255, -1, 0)
        luma = 0.299 * r + 0.587 * g + 0.114 * b
        for channel, value in enumerate((luma, 128 + (b - luma) / 1.772, 128 + (r - luma) / 1.402)):
            out[cr, ..., channel] = np.clip(np.floor(value + 0.5), 0, 255)
    return out.tobytes()


def generate_yf4_payload(grid65_u16):
    """Generate the 64 MiB Y-fastest uint32 payload matching Z6 independent_point() bit-for-bit."""
    import numpy as np
    if grid65_u16.shape != (65, 65, 65, 3) or grid65_u16.dtype != np.uint16:
        raise ValueError('Expected (65, 65, 65, 3) uint16 grid')

    # Precompute 256-entry 1D indices and weights matching Z6 reference.c:
    #   x = c // 4, fx = x + 64 * (c % 4)
    c_vals = np.arange(256, dtype=np.int32)
    idx_lut = c_vals // 4
    frac_lut = idx_lut + 64 * (c_vals % 4)
    # Clamp upper index to 64 when c == 255 (idx=63, fx=255 -> weight 1 on idx+1=64).
    y_vec = np.arange(256, dtype=np.int32)[None, :]  # (1, 256)

    out = np.empty((256, 256, 256), dtype='<u4')
    cb_vals = np.arange(256, dtype=np.int32) - 128

    def nearest_vec(v):
        return np.where(v >= 0, (v + 32768) // 65536, -((-v + 32767) // 65536))

    def floor256_vec(v):
        return np.where(v >= 0, v // 256, -((-v + 255) // 256))

    def blend_vec(a, b, f):
        return (a * (255 - f) + b * f + 127) // 255

    db_row = nearest_vec(116130 * cb_vals)[:, None]  # (256, 1)

    for cr_u8 in range(256):
        v = cr_u8 - 128
        dr = _nearest16(91881 * v)
        dg_row = nearest_vec(-22554 * cb_vals - 46802 * v)[:, None]  # (256, 1)

        r = np.clip(y_vec + dr, 0, 255)            # (1, 256) -> broadcast to (256, 256)
        g = np.clip(y_vec + dg_row, 0, 255)        # (256, 256)
        b = np.clip(y_vec + db_row, 0, 255)        # (256, 256)

        ix, fx = idx_lut[r], frac_lut[r]
        iy, fy = idx_lut[g], frac_lut[g]
        iz, fz = idx_lut[b], frac_lut[b]

        # Broadcast ix/fx to (256, 256) for fancy indexing
        ix_b = np.broadcast_to(ix, (256, 256))
        fx_b = np.broadcast_to(fx, (256, 256))

        rgb_out = []
        for ch in range(3):
            g_ch = grid65_u16[..., ch].astype(np.int64)
            p00 = blend_vec(g_ch[iz, iy, ix_b],     g_ch[iz, iy, ix_b + 1],     fx_b)
            p10 = blend_vec(g_ch[iz, iy + 1, ix_b], g_ch[iz, iy + 1, ix_b + 1], fx_b)
            p01 = blend_vec(g_ch[iz + 1, iy, ix_b], g_ch[iz + 1, iy, ix_b + 1], fx_b)
            p11 = blend_vec(g_ch[iz + 1, iy + 1, ix_b], g_ch[iz + 1, iy + 1, ix_b + 1], fx_b)
            p0 = blend_vec(p00, p10, fy)
            p1 = blend_vec(p01, p11, fy)
            val = (blend_vec(p0, p1, fz) + 128) // 257
            rgb_out.append(val.astype(np.int32))

        rr, gg, bb = rgb_out
        oy = (77 * rr + 150 * gg + 29 * bb) // 256
        ocb = (128 + floor256_vec(-43 * rr - 85 * gg + 128 * bb)) & 0xFF
        ocr = (128 + floor256_vec(128 * rr - 107 * gg - 20 * bb)) & 0xFF
        out[cr_u8] = (oy.astype(np.uint32) | (ocb.astype(np.uint32) << 8) | (ocr.astype(np.uint32) << 16))

    return out.tobytes()


def _mipu_stage12_ycc(rgb_lin, tones_f, cmat_6, gamma=2.2, stock_y2c=STOCK_Y2C_BOOST):
    """EXPEED 6 MIPU stages 1-2 (CMAT -> TONE -> post-TONE stock Y2C) returning (y, cb, cr)."""
    import numpy as np
    a01, a02, a10, a12, a20, a21 = cmat_6
    M = np.array([
        [1.0 - a01 - a02, a01, a02],
        [a10, 1.0 - a10 - a12, a12],
        [a20, a21, 1.0 - a20 - a21],
    ], dtype=np.float64)
    cm = np.clip(np.einsum('ij,...j->...i', M, rgb_lin), 0.0, 1.0)
    x = np.power(cm, 1.0 / gamma)
    gam = x * 16.0
    out = np.empty_like(rgb_lin)
    for ch in range(3):
        lo = np.minimum(15, gam[..., ch].astype(np.int32))
        fr = gam[..., ch] - lo
        out[..., ch] = tones_f[ch, lo] * (1.0 - fr) + tones_f[ch, lo + 1] * fr
    y = 0.299 * out[..., 0] + 0.587 * out[..., 1] + 0.114 * out[..., 2]
    cb_t = -0.168736 * out[..., 0] - 0.331264 * out[..., 1] + 0.5 * out[..., 2]
    cr_t = 0.5 * out[..., 0] - 0.418688 * out[..., 1] - 0.081312 * out[..., 2]
    if stock_y2c != 1.0:
        cb_pre = -0.168736 * x[..., 0] - 0.331264 * x[..., 1] + 0.5 * x[..., 2]
        cr_pre = 0.5 * x[..., 0] - 0.418688 * x[..., 1] - 0.081312 * x[..., 2]
        cb = cb_pre + stock_y2c * (cb_t - cb_pre)
        cr = cr_pre + stock_y2c * (cr_t - cr_pre)
    else:
        cb, cr = cb_t, cr_t
    return y, cb, cr


def _mipu_forward(rgb_lin, tones_f, cmat_6, y2c_5, gamma=2.2, stock_y2c=STOCK_Y2C_BOOST):
    """Exact differentiable forward simulation of the EXPEED 6 MIPU 3-stage pipeline."""
    import numpy as np
    y, cb, cr = _mipu_stage12_ycc(rgb_lin, tones_f, cmat_6, gamma=gamma, stock_y2c=stock_y2c)
    anchors_x = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
    anchors_y = np.array([y2c_5[0], y2c_5[0], y2c_5[1], y2c_5[2], y2c_5[3], y2c_5[4], y2c_5[4]])
    scale = np.interp(y, anchors_x, anchors_y)
    cb = cb * scale
    cr = cr * scale
    r2 = np.clip(y + 1.402 * cr, 0.0, 1.0)
    g2 = np.clip(y - 0.344136 * cb - 0.714136 * cr, 0.0, 1.0)
    b2 = np.clip(y + 1.772 * cb, 0.0, 1.0)
    return np.stack((r2, g2, b2), axis=-1)


def photo_weight(rgb_in):
    """Photo-statistics weight of an sRGB input: natural chroma and mid-tones over neon corners."""
    import numpy as np
    in_chroma = np.max(rgb_in, axis=-1) - np.min(rgb_in, axis=-1)
    in_luma = 0.299 * rgb_in[..., 0] + 0.587 * rgb_in[..., 1] + 0.114 * rgb_in[..., 2]
    return (1.0 / (0.20 + in_chroma * in_chroma)) * (0.4 + 0.6 * np.sin(np.pi * np.clip(in_luma, 0.05, 0.95)))


MONO_SPREAD = 1.0 / 255   # largest R/G/B spread anywhere on the grid that still counts as pure B&W


def is_pure_mono(grid65_u16):
    """True when every node of the 65^3 grid is neutral within MONO_SPREAD.

    The B&W preview path writes Y2C = 0 (no chroma at all), so a toned monochrome (sepia,
    selenium: small but deliberate chroma) must not take it. The old 17^3 sample with a 0.04 sum
    of differences let a sepia NP3 through (#94).
    """
    import numpy as np
    g = np.asarray(grid65_u16)
    return int((g.max(axis=-1).astype(np.int32) - g.min(axis=-1)).max()) <= MONO_SPREAD * 65535


def compile_grid65_to_mipu_legacy(grid65_u16):
    """Compile a (65, 65, 65, 3) uint16 3D LUT into EXPEED 6 MIPU hardware tables.

    Uses perceptual photo-gamut-weighted Gauss-Newton / coordinate optimization
    against the exact EXPEED 6 MIPU forward model:
      1. Exact 3-channel 17-point TONE_LUT_R/G/B along the neutral diagonal cl[k,k,k].
      2. Jointly optimized linear-space 3x3 CMAT (row-sum strictly 1024) and
         5-anchor Y2C_GAIN (12.5/25/50/75/87.5% luma) minimizing weighted RGB + chroma error.
    """
    import numpy as np
    cl = grid65_u16[::4, ::4, ::4].astype(np.float64) / 65535.0  # (17, 17, 17, 3) indexed [b, g, r, c]

    # 1. Pure monochrome check
    is_bw = is_pure_mono(grid65_u16)

    # 2. 3-channel 17-point TONE_LUT along neutral diagonal cl[k, k, k],
    #    pre-compensated for downstream stock Y2C chroma amplification so grey-axis tints match.
    diag = np.array([cl[k, k, k] for k in range(17)], dtype=np.float64)
    if not is_bw and STOCK_Y2C_BOOST != 1.0:
        yd = 0.299 * diag[:, 0] + 0.587 * diag[:, 1] + 0.114 * diag[:, 2]
        cbd = (-0.168736 * diag[:, 0] - 0.331264 * diag[:, 1] + 0.5 * diag[:, 2]) / STOCK_Y2C_BOOST
        crd = (0.5 * diag[:, 0] - 0.418688 * diag[:, 1] - 0.081312 * diag[:, 2]) / STOCK_Y2C_BOOST
        diag = np.clip(np.stack((yd + 1.402 * crd, yd - 0.344136 * cbd - 0.714136 * crd, yd + 1.772 * cbd), -1), 0.0, 1.0)
    tones = []
    for ch in range(3):
        curve = []
        prev = 0
        for k in range(17):
            v = int(round(float(np.clip(diag[k, ch], 0.0, 1.0)) * 4096.0))
            if v < prev:
                v = prev
            if v > 4096:
                v = 4096
            curve.append(v)
            prev = v
        tones.append(curve)

    if is_bw:
        return dict(
            flags=MIPU_FLAG_VALID | MIPU_FLAG_BW,
            cmat=[1024, 0, 0, 0, 1024, 0, 0, 0, 1024],
            tone_r=tones[0], tone_g=tones[1], tone_b=tones[2],
            y2c=[0, 0, 0, 0, 0],
        )

    # 3. Subsample 9x9x9 grid (stride 2 of 17^3 = 729 points) with photo-gamut weights
    xs = np.linspace(0.0, 1.0, 9)
    B, G, R = np.meshgrid(xs, xs, xs, indexing='ij')
    rgb_in = np.stack((R, G, B), axis=-1)
    rgb_lin = np.power(rgb_in, 2.2)
    tgt = cl[::2, ::2, ::2]
    tones_f = np.asarray(tones, dtype=np.float64) / 4096.0

    # Perceptual weight: prioritize natural photo chroma & mid-tones over extreme neon corners
    w = photo_weight(rgb_in)
    w = (w / np.sum(w))[..., None]

    # Target YCbCr for closed-form optimal Y2C update at each iteration
    cb_t = -0.168736 * tgt[..., 0] - 0.331264 * tgt[..., 1] + 0.5 * tgt[..., 2]
    cr_t = 0.5 * tgt[..., 0] - 0.418688 * tgt[..., 1] - 0.081312 * tgt[..., 2]
    w2d = w[..., 0]

    def fit_y2c(cmat_6):
        pred = _mipu_forward(rgb_lin, tones_f, cmat_6, [1.0] * 5)
        y_p = 0.299 * pred[..., 0] + 0.587 * pred[..., 1] + 0.114 * pred[..., 2]
        cb_p = -0.168736 * pred[..., 0] - 0.331264 * pred[..., 1] + 0.5 * pred[..., 2]
        cr_p = 0.5 * pred[..., 0] - 0.418688 * pred[..., 1] - 0.081312 * pred[..., 2]
        out_y2c = []
        for anc in (0.125, 0.25, 0.5, 0.75, 0.875):
            bw_m = np.exp(-0.5 * ((y_p - anc) / 0.14) ** 2) * w2d
            den = float(np.sum(bw_m * (cb_p * cb_p + cr_p * cr_p)))
            num = float(np.sum(bw_m * (cb_p * cb_t + cr_p * cr_t)))
            ratio = max(0.0, min(2.2, num / den)) if den > 1e-7 else 1.0
            out_y2c.append(ratio)
        return out_y2c

    def loss_fn(cmat_6, y2c_5):
        pred = _mipu_forward(rgb_lin, tones_f, cmat_6, y2c_5)
        diff = pred - tgt
        # Weight chroma error slightly higher (1.5x) for accurate hue/saturation match
        return float(np.sum(w * (diff * diff)))

    # Coordinate pattern search over 6 CMAT off-diagonal terms with closed-form Y2C re-fit
    cmat_6 = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    y2c_5 = fit_y2c(cmat_6)
    best_loss = loss_fn(cmat_6, y2c_5)
    for step in (0.16, 0.08, 0.04, 0.02, 0.01, 0.005):
        for _ in range(3):
            improved = False
            for idx_p in range(6):
                for delta in (step, -step):
                    cand = list(cmat_6)
                    cand[idx_p] = max(-0.85, min(0.85, cand[idx_p] + delta))
                    # Keep diagonal entries reasonable (> 0.15)
                    a01, a02, a10, a12, a20, a21 = cand
                    if min(1.0 - a01 - a02, 1.0 - a10 - a12, 1.0 - a20 - a21) < 0.15:
                        continue
                    cand_y2c = fit_y2c(cand)
                    l_val = loss_fn(cand, cand_y2c)
                    if l_val < best_loss - 1e-7:
                        cmat_6, y2c_5, best_loss = cand, cand_y2c, l_val
                        improved = True
            if not improved:
                break

    a01, a02, a10, a12, a20, a21 = cmat_6
    rows_f = [
        [1.0 - a01 - a02, a01, a02],
        [a10, 1.0 - a10 - a12, a12],
        [a20, a21, 1.0 - a20 - a21],
    ]
    cmat = []
    for r in range(3):
        row = [max(-4096, min(4095, int(round(v * 1024.0)))) for v in rows_f[r]]
        row[r] = max(-4096, min(4095, row[r] + (1024 - sum(row))))
        cmat.extend(row)
    y2c = [max(0, min(2560, int(round(v * 1024.0)))) for v in y2c_5]

    return dict(
        flags=MIPU_FLAG_VALID,
        cmat=cmat,
        tone_r=tones[0], tone_g=tones[1], tone_b=tones[2],
        y2c=y2c,
    )


def pack_mipu_block(compiled):
    """Pack a compiled MIPU dict into the 144-byte 'MP01' header block."""
    buf = struct.pack(
        '<2I9hh17H17H17H5H2H',
        MIPU_MAGIC,
        compiled['flags'],
        *compiled['cmat'],
        0,
        *compiled['tone_r'],
        *compiled['tone_g'],
        *compiled['tone_b'],
        *compiled['y2c'],
        0, 0,
    )
    assert len(buf) == MIPU_BLOCK_BYTES
    return buf


def pack_hs01_block(hs01):
    """Pack a compiled 32-sector HSL dict into the 264-byte 'HS01' header block."""
    if not hs01 or not (hs01.get('flags', 0) & HSL_FLAG_VALID):
        return b'\0' * HSL_BLOCK_BYTES
    vals = []
    for a, b, e, f in hs01['sectors']:
        vals.extend((int(a), int(b), int(e), int(f)))
    buf = struct.pack('<2I128h', HSL_MAGIC, int(hs01['flags']), *vals)
    assert len(buf) == HSL_BLOCK_BYTES
    return buf


def pack_rg01_block(rg01):
    """Pack a compiled 3x65-point 12-bit RGB curve dict into the 400-byte 'RG01' block."""
    if not rg01 or not (rg01.get('flags', 0) & RGB65_FLAG_VALID):
        return b'\0' * RGB65_BLOCK_BYTES
    curves = []
    for key in ('rgb_r', 'rgb_g', 'rgb_b'):
        seq = rg01[key]
        if len(seq) != RGB65_POINTS:
            raise ValueError(f'{key} expected {RGB65_POINTS} entries, got {len(seq)}')
        prev = 0
        out = []
        for v in seq:
            q = max(prev, min(4095, int(v)))
            out.append(q)
            prev = q
        curves.append(out)
    buf = struct.pack('<2I65H65H65HH', RGB65_MAGIC, int(rg01['flags']),
                      *curves[0], *curves[1], *curves[2], 0)
    assert len(buf) == RGB65_BLOCK_BYTES
    return buf


def pack_ys01_block(ys01):
    """Pack per-strength Y2C anchors (rows for 75 / 50 / 25 %) into the 40-byte 'YS01' block."""
    if not ys01 or not (ys01.get('flags', 0) & YS01_FLAG_VALID):
        return b'\0' * YS01_BLOCK_BYTES
    rows = ys01['y2c']
    if len(rows) != len(YS01_STRENGTHS) or any(len(r) != 5 for r in rows):
        raise ValueError('YS01 needs 3 rows of 5 Y2C anchors')
    vals = [max(0, min(2560, int(v))) for r in rows for v in r]
    buf = struct.pack('<2I15HH', YS01_MAGIC, int(ys01['flags']), *vals, 0)
    assert len(buf) == YS01_BLOCK_BYTES
    return buf


def _nu20_partition():
    """Deterministic BT.601 RGB-gamut-aware UV partition (<= NU20_MAX_ROWS = 20,145 rows).
    Returns (row_ids[256, 256] uint32, groups list of lists of (cr, cb) pairs).
    Zone 1 (1x1): RGB chroma span <= 110 (near-neutral & low-sat, exact 1x1 precision).
    Zone 2 (2x2): 110 < span <= 265 (reachable RGB gamut, 2x2 averaged).
    Zone 3 (4x4): span > 265 (outside reachable gamut, 4x4 averaged).
    """
    import numpy as np
    cb, cr = np.meshgrid(np.arange(256, dtype=np.float32), np.arange(256, dtype=np.float32), indexing='xy')
    u, v = cb - 128.0, cr - 128.0
    dr = 1.402 * v
    dg = -0.344136 * u - 0.714136 * v
    db = 1.772 * u
    span = np.maximum(np.maximum(dr, dg), db) - np.minimum(np.minimum(dr, dg), db)
    rows = {}
    groups = []
    row_ids = np.zeros((256, 256), dtype=np.uint32)
    for r in range(256):
        for c in range(256):
            s = span[r, c]
            key = (1, r, c) if s <= 110.0 else ((2, r & ~1, c & ~1) if s <= 265.0 else (4, r & ~3, c & ~3))
            rid = rows.get(key)
            if rid is None:
                rid = len(groups)
                rows[key] = rid
                groups.append([])
            groups[rid].append((r, c))
            row_ids[r, c] = rid
    assert len(groups) <= NU20_MAX_ROWS, f'NU20 partition exceeded {NU20_MAX_ROWS}: {len(groups)}'
    return row_ids, groups


def compress_yf4_payload_to_nu20(payload):
    """Compress a 64 MiB linear YF4 payload into a 20 MiB NU20 payload (20,971,520 bytes).
    Layout: 65,536 uint32 word offsets (indexed by (Cr<<8)|Cb), followed by N x 257 uint32 rows
    (256 Y entries + 1 pad word), zero-padded to exact 20 MiB."""
    import numpy as np
    assert len(payload) == YF4_PAYLOAD_BYTES
    src = np.frombuffer(payload, dtype=np.uint8).reshape(256, 256, 256, 4)
    row_ids, groups = _nu20_partition()
    out = np.zeros(NU20_PAYLOAD_BYTES // 4, dtype=np.uint32)
    # Directory: word offset 65536 + row_id * 257 for each (Cr << 8) | Cb
    out[:NU20_DIR_ENTRIES] = NU20_DIR_ENTRIES + row_ids.reshape(-1) * NU20_ROW_STRIDE
    # Fill each unique row by channel-wise rounded mean over all (Cr, Cb) in its group.
    for rid, coords in enumerate(groups):
        base = NU20_DIR_ENTRIES + rid * NU20_ROW_STRIDE
        if len(coords) == 1:
            r, c = coords[0]
            out[base:base + 256] = src[r, c].view(np.uint32).reshape(256)
        else:
            rs = [p[0] for p in coords]
            cs = [p[1] for p in coords]
            blk = src[rs, cs, :, :3].astype(np.uint32)  # (K, 256, 3)
            k = len(coords)
            avg = (blk.sum(axis=0) + (k // 2)) // k     # (256, 3)
            out[base:base + 256] = avg[:, 0] | (avg[:, 1] << 8) | (avg[:, 2] << 16)
    return out.tobytes()


def build_nu20_from_yf4(yf4_path, out_path):
    """Convert an existing 64 MiB .YF4 file (512 B or 1024 B header) into a 20 MiB NU20 .YF4."""
    raw = Path(yf4_path).read_bytes()
    if len(raw) == YF4_FILE_BYTES:
        hdr_len = YF4_HEADER_BYTES
    elif len(raw) == YF4_RGB65_FILE_BYTES:
        hdr_len = RGB65_FILE_BYTES
    else:
        raise ValueError(f'Unsupported YF4 size {len(raw)} for {yf4_path}')
    header = bytearray(raw[:hdr_len])
    nu20_payload = compress_yf4_payload_to_nu20(raw[hdr_len:])
    digest = hashlib.sha256(nu20_payload).digest()
    struct.pack_into('<4I', header, 0, YF4_MAGIC, 2, hdr_len, NU20_PAYLOAD_BYTES)
    header[16:48] = digest
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(header) + nu20_payload)
    return dict(source=str(yf4_path), output=str(out_path), bytes=hdr_len + NU20_PAYLOAD_BYTES,
                payload_sha256=digest.hex())


def build_nu20_from_cube_text(cube_text, out_path, title=None, source='<cube>'):
    """Convert a .cube string directly into a 20 MiB + 1024 B NU20 .YF4 file."""
    size, rows = parse_cube_text(cube_text)
    grid65 = resample_to_65_u16(size, rows)
    payload = compress_yf4_payload_to_nu20(generate_yf4_payload(grid65))
    mipu, hs01, rg01 = compile_grid65_to_rgb65_isp(grid65)
    mipu = dict(mipu, flags=int(mipu['flags']) & ~MIPU_FLAG_DIRECT_ISP)
    digest = hashlib.sha256(payload).digest()
    label = (title or Path(source).stem).encode('ascii', 'replace')[:32].ljust(32, b'\0')
    header = bytearray(RGB65_FILE_BYTES)
    struct.pack_into('<4I', header, 0, YF4_MAGIC, 2, RGB65_FILE_BYTES, NU20_PAYLOAD_BYTES)
    header[16:48] = digest
    header[48:80] = label
    header[MIPU_BLOCK_OFFSET:MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES] = pack_mipu_block(mipu)
    header[HSL_BLOCK_OFFSET:HSL_BLOCK_OFFSET + HSL_BLOCK_BYTES] = pack_hs01_block(hs01)
    header[YF4_HEADER_BYTES:YF4_HEADER_BYTES + RGB65_BLOCK_BYTES] = pack_rg01_block(rg01)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(header) + payload)
    return dict(source=str(source), output=str(out_path), source_size=size,
                bytes=NU20_RGB65_FILE_BYTES, payload_sha256=digest.hex())


def compress_yf4_payload_to_dlt8(payload, with_count=False):
    """Losslessly compress a 64 MiB YF4 payload into a DLT8 payload (DLT8_PAYLOAD_BYTES).
    Raises ValueError when the table has more than 256 distinct row deltas."""
    import numpy as np
    assert len(payload) == YF4_PAYLOAD_BYTES
    words = np.frombuffer(payload, dtype='<u4').reshape(65536, 256)
    deltas = words[:, 1:] - words[:, :-1]               # uint32, wraps mod 2^32
    values = np.unique(deltas)
    if len(values) > DLT8_DICT_ENTRIES:
        raise ValueError(f'{len(values)} distinct row deltas (DLT8 holds {DLT8_DICT_ENTRIES})')
    dictionary = np.zeros(DLT8_DICT_ENTRIES, dtype='<u4')
    dictionary[:len(values)] = values
    idx = np.zeros((65536, 256), dtype=np.uint8)        # idx[:, 0] = 0
    idx[:, 1:] = np.searchsorted(values, deltas)
    rows = np.empty((65536, DLT8_ROW_BYTES // 4), dtype='<u4')
    rows[:, 0] = words[:, 0] - dictionary[0]
    rows[:, 1:] = np.ascontiguousarray(idx).view('<u4')
    sums = rows.reshape(256, -1).sum(axis=1, dtype=np.uint64) & 0xFFFFFFFF
    blob = dictionary.tobytes() + sums.astype('<u4').tobytes() + rows.tobytes()
    return (blob, len(values)) if with_count else blob


def expand_dlt8_payload(blob):
    """Expand a DLT8 payload back to the 64 MiB YF4 payload (checks the plane sums)."""
    import numpy as np
    assert len(blob) == DLT8_PAYLOAD_BYTES
    dictionary = np.frombuffer(blob, dtype='<u4', count=DLT8_DICT_ENTRIES)
    sums = np.frombuffer(blob, dtype='<u4', count=256, offset=DLT8_DICT_ENTRIES * 4)
    rows = np.frombuffer(blob, dtype='<u4', offset=DLT8_BLOCK_BYTES).reshape(65536, DLT8_ROW_BYTES // 4)
    got = rows.reshape(256, -1).sum(axis=1, dtype=np.uint64) & 0xFFFFFFFF
    bad = np.nonzero(got != sums)[0]
    if len(bad):
        raise ValueError(f'DLT8 plane sum mismatch in Cr plane {int(bad[0])}')
    idx = np.ascontiguousarray(rows[:, 1:]).view(np.uint8)
    words = np.cumsum(dictionary[idx], axis=1, dtype=np.uint32) + rows[:, :1]
    return words.astype('<u4').tobytes()


def compress_yf4_payload_to_dltc(payload, with_stats=False, offset_copies=False, layout='d2'):
    """Losslessly compress a 64 MiB YF4 payload into a DLTC payload (DLTC_PAYLOAD_BYTES, see
    above). Raises ValueError for more than 256 distinct row deltas or a payload that does not fit.
    layout 'q16' checks the in-place expansion against the DLTP camera layout (a free word after
    every 8 rows) instead of D2, group by group; it allows no op 2."""
    import numpy as np
    assert len(payload) == YF4_PAYLOAD_BYTES
    assert layout in ('d2', 'q16') and not (offset_copies and layout == 'q16')
    words = np.frombuffer(payload, dtype='<u4').reshape(65536, 256)
    deltas = words[:, 1:] - words[:, :-1]
    values = np.unique(deltas)
    if len(values) > DLT8_DICT_ENTRIES:
        raise ValueError(f'{len(values)} distinct row deltas (DLTC holds {DLT8_DICT_ENTRIES})')
    dictionary = np.zeros(DLT8_DICT_ENTRIES, dtype='<u4')
    dictionary[:len(values)] = values
    idx = np.zeros((65536, 256), dtype=np.uint8)
    idx[:, 1:] = np.searchsorted(values, deltas)
    lit = np.ascontiguousarray(idx).view('<u4').reshape(256, 256, 16, 4)     # [Cr][Cb][group][4]
    bases = (words[:, 0] - dictionary[0]).reshape(256, 256)
    groups = words.reshape(256, 256, 16, 16)
    stride = DLTC_PLANE_STRIDE // 4 * 4
    batches, sums, sizes = [], np.zeros(256, np.uint64), []
    counts = np.zeros(3, np.int64)
    n_rows = DLTC_BATCH_PLANES * 256
    for b in range(256 // DLTC_BATCH_PLANES):
        cr = slice(b * DLTC_BATCH_PLANES, (b + 1) * DLTC_BATCH_PLANES)
        g = groups[cr]                                                   # [q][r][g][16]
        above = np.zeros(g.shape[:3], bool)
        above[:, 1:] = np.all(g[:, 1:] == g[:, :-1], axis=3)
        # DLTP and default DLTC can only copy from the previous row. Only
        # legacy offset copies need to look up earlier 64-byte groups.
        if not offset_copies:
            op = above.ravel().astype(np.intp)
        else:
            keys = np.ascontiguousarray(g).reshape(-1, 16).view([('', '<u4')] * 16).ravel()
            _, inv = np.unique(keys, return_inverse=True)
            order = np.lexsort((np.arange(len(inv)), inv))                   # by key, then output order
            prev = np.full(len(inv), -1, np.int64)
            same = inv[order[1:]] == inv[order[:-1]]
            prev[order[1:][same]] = order[:-1][same]                         # latest earlier occurrence
            op = np.where(above.ravel(), 1, np.where((prev >= 0) & (prev // 4096 == np.arange(len(prev)) // 4096), 2, 0))
            src = np.maximum(prev, 0)
            own = np.arange(len(prev)) // 4096 * stride
            offs = ((src // 4096) * stride + (src // 16 % 256) * 1024 + (src % 16) * 64 - own) & 0xFFFFFFFF
        counts += np.bincount(op, minlength=3)
        op = op.reshape(n_rows, 16)
        mask = (op.astype(np.uint64) << (30 - 2 * np.arange(16, dtype=np.uint64))).sum(axis=1)
        glen = np.choose(op, [4, 0, 1])
        rlen = 2 + glen.sum(axis=1)
        rstart = np.concatenate(([0], np.cumsum(rlen)[:-1]))
        gpos = rstart[:, None] + 2 + np.cumsum(glen, axis=1) - glen
        out = np.zeros(int(rlen.sum()), '<u4')
        out[rstart] = bases[cr].ravel()
        out[rstart + 1] = mask.astype('<u4')
        l = op == 0
        out[(gpos[l][:, None] + np.arange(4)).ravel()] = lit[cr].reshape(n_rows, 16, 4)[l].ravel()
        if offset_copies:
            c = op == 2
            out[gpos[c]] = offs.reshape(n_rows, 16)[c].astype('<u4')
        ends = np.cumsum(rlen)
        plane_ends = ends[255::256]
        plane_starts = np.concatenate(([0], plane_ends[:-1]))
        sums[cr] = np.add.reduceat(out.astype(np.uint64), plane_starts)
        pad = -len(out) % 128
        blob = np.concatenate((np.zeros(pad, '<u4'), out)).tobytes()
        assert len(blob) <= DLTC_MAX_BATCH_BYTES
        region = DLTC_BATCH_PLANES * DLTC_PLANE_STRIDE
        if layout == 'd2':
            # In place: at every row, the output written so far stays below the input not yet read
            # (+16 B: the decoder's one-word read-ahead and 64 B group stores never get closer).
            rows = np.arange(n_rows)
            out_end = (rows // 256) * DLTC_PLANE_STRIDE + (rows % 256 + 1) * 1024
            in_next = region - 4 * len(out) + 4 * ends
            if not np.all(out_end + 16 <= np.minimum(in_next, region)):
                raise ValueError(f'DLTC batch {b} would overwrite its input')
        else:
            # Q16: after each group, leave all unread input intact. Within a
            # literal the second pair is loaded after just 32 B of stores.
            rows = np.arange(n_rows)[:, None]
            r = rows % 256
            dst_end = ((rows // 256) * Q16_PLANE_STRIDE + (r * 256 + r // 8) * 4
                       + np.arange(16)[None, :] * 64 + 64)
            limit = region - 4 * len(out) + 4 * (gpos + glen)
            if not np.all(dst_end <= limit):
                raise ValueError(f'DLTP batch {b} would overwrite its input')
        batches.append(blob)
        sizes.append(len(blob) + 4 * pad)
    block = (dictionary.tobytes() + (sums & 0xFFFFFFFF).astype('<u4').tobytes()
             + np.array(sizes, '<u4').tobytes() + bytes(256))
    data = block + b''.join(batches)
    if len(data) > DLTC_PAYLOAD_BYTES:
        raise ValueError(f'DLTC data {len(data)} B exceeds {DLTC_PAYLOAD_BYTES} B')
    blob = data + bytes(DLTC_PAYLOAD_BYTES - len(data))
    stats = dict(dict_entries=len(values), used_bytes=len(data), literal=int(counts[0]),
                 copy_above=int(counts[1]), copy_offset=int(counts[2]))
    return (blob, stats) if with_stats else blob


def dltp_permute(payload):
    """The DLTP entry order of a 64 MiB YF4 payload: [Y, Cb, Cr, x] -> [Y, 0, 255 - Cb, 255 - Cr]."""
    import numpy as np
    w = np.frombuffer(payload, '<u4')
    out = (w & 0xFF) | ((0xFF - ((w >> 8) & 0xFF)) << 16) | ((0xFF - ((w >> 16) & 0xFF)) << 24)
    return out.astype('<u4').tobytes()


def dltp_unpermute(payload):
    """dltp_permute back to [Y, Cb, Cr, 0]."""
    import numpy as np
    w = np.frombuffer(payload, '<u4')
    out = (w & 0xFF) | ((0xFF - ((w >> 16) & 0xFF)) << 8) | ((0xFF - (w >> 24)) << 16)
    return out.astype('<u4').tobytes()


def compress_yf4_payload_to_dltp(payload, with_stats=False):
    """A 64 MiB YF4 payload ([Y, Cb, Cr, x] entries) as a DLTP payload (DLTP_PAYLOAD_BYTES)."""
    blob, stats = compress_yf4_payload_to_dltc(dltp_permute(payload), with_stats=True, layout='q16')
    blob += bytes(DLTP_TRAILER_BYTES)
    return (blob, stats) if with_stats else blob


def expand_dltp_payload(blob):
    """The 64 MiB YF4 payload ([Y, Cb, Cr, 0] entries) of a DLTP payload."""
    assert len(blob) == DLTP_PAYLOAD_BYTES
    planes = expand_dltc_payload(blob[:DLTC_PAYLOAD_BYTES], offset_copies=False)
    return dltp_unpermute(b''.join(planes[b] for b in range(64)))


def q16_layout(permuted):
    """The camera's pool (D2_PAYLOAD_BYTES, from the pool base) holding a dltp_permute'd payload."""
    import numpy as np
    src = np.frombuffer(permuted, '<u4').reshape(256, 256, 256)
    pool = np.zeros(256 * Q16_PLANE_STRIDE // 4, '<u4')
    for cr in range(256):
        base = (cr ^ 128) * Q16_PLANE_STRIDE // 4
        for g in range(32):                      # 8 rows of 256 words, then a free word
            start = base + g * 2049
            pool[start:start + 2048] = src[cr, g * 8:g * 8 + 8].ravel()
    return pool.tobytes()


def expand_dltc_payload(blob, batches=None, *, offset_copies=True):
    """Reference expansion of a DLTC payload (batches = the Cr batches to expand, default all):
    returns {batch: its 4 Cr planes, 1 MiB of YF4 payload}; checks the plane sums."""
    import numpy as np
    assert len(blob) == DLTC_PAYLOAD_BYTES
    dictionary = [int(v) for v in np.frombuffer(blob, '<u4', count=256)]
    sums = np.frombuffer(blob, '<u4', count=256, offset=1024)
    words = np.frombuffer(blob, '<u4', count=64, offset=2048)
    sizes, pads = words & np.uint32(0xFFFFFE00), words & np.uint32(511)
    if np.any((sizes == 0) | (sizes > DLTC_MAX_BATCH_BYTES) | ((pads & 3) != 0)):
        raise ValueError('Invalid DLTC batch size or padding')
    starts = DLTC_BLOCK_BYTES + np.concatenate(([0], np.cumsum(sizes)[:-1])) + pads
    out = {}
    for b in (range(64) if batches is None else batches):
        stream = np.frombuffer(blob, '<u4', count=int(sizes[b] - pads[b]) // 4, offset=int(starts[b])).tolist()
        mem = {}      # D2 byte offset in the batch -> 16 words
        pos, planes = 0, []
        for q in range(DLTC_BATCH_PLANES):
            first = pos
            table = []
            for r in range(256):
                if pos + 2 > len(stream):
                    raise ValueError(f'Truncated row in batch {b}')
                prev, mask = stream[pos], stream[pos + 1]
                pos += 2
                row = []
                for gi in range(16):
                    op = (mask >> (30 - 2 * gi)) & 3
                    dst = q * DLTC_PLANE_STRIDE + r * 1024 + gi * 64
                    if op == 0:
                        if pos + 4 > len(stream):
                            raise ValueError(f'Truncated literal in batch {b}')
                        idx = b''.join(w.to_bytes(4, 'little') for w in stream[pos:pos + 4])
                        pos += 4
                        grp = []
                        for i in idx:
                            prev = (prev + dictionary[i]) & 0xFFFFFFFF
                            grp.append(prev)
                    elif op == 1:
                        if not r:
                            raise ValueError(f'First row cannot copy above in batch {b}')
                        grp = mem[dst - 1024]
                    elif op == 2:
                        if not offset_copies or pos >= len(stream):
                            raise ValueError(f'Invalid offset copy in batch {b}')
                        off = stream[pos] - (1 << 32 if stream[pos] >> 31 else 0)
                        if off < 0 or off % 64 or off >= r * 1024 + gi * 64:
                            raise ValueError(f'Invalid copy source in batch {b}')
                        grp = mem[q * DLTC_PLANE_STRIDE + off]
                        pos += 1
                    else:
                        raise ValueError(f'DLTC op 3 in batch {b}')
                    mem[dst] = grp
                    prev = grp[-1]
                    row += grp
                table += row
            if sum(stream[first:pos]) & 0xFFFFFFFF != int(sums[b * DLTC_BATCH_PLANES + q]):
                raise ValueError(f'DLTC plane sum mismatch in Cr plane {b * DLTC_BATCH_PLANES + q}')
            planes.append(np.array(table, '<u4').tobytes())
        if pos != len(stream):
            raise ValueError(f'Trailing words in batch {b}')
        out[b] = b''.join(planes)
    return out


def _write_dlt8(header, hdr_len, payload, out_path, source):
    """Write header (512 or 1024 B, from a 64 MiB file) + DLT8 payload. sha256 is of the 64 MiB table."""
    blob, entries = compress_yf4_payload_to_dlt8(payload, with_count=True)
    digest = hashlib.sha256(payload).digest()
    header = bytearray(header)
    struct.pack_into('<4I', header, 0, YF4_MAGIC, DLT8_VERSION, hdr_len, DLT8_PAYLOAD_BYTES)
    header[16:48] = digest
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(header) + blob)
    return dict(source=str(source), output=str(out_path), bytes=hdr_len + DLT8_PAYLOAD_BYTES,
                table_sha256=digest.hex(), dict_entries=entries)


def _write_dltc(header, hdr_len, payload, out_path, source):
    """Write header (512 or 1024 B, from a 64 MiB file) + DLTC payload. sha256 is of the 64 MiB table."""
    blob, stats = compress_yf4_payload_to_dltc(payload, with_stats=True)
    digest = hashlib.sha256(payload).digest()
    header = bytearray(header)
    struct.pack_into('<4I', header, 0, YF4_MAGIC, DLTC_VERSION, hdr_len, DLTC_PAYLOAD_BYTES)
    header[16:48] = digest
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(header) + blob)
    return dict(stats, source=str(source), output=str(out_path), bytes=hdr_len + DLTC_PAYLOAD_BYTES,
                table_sha256=digest.hex())


def _write_dltp(header, hdr_len, payload, out_path, source):
    """Write header (512 or 1024 B) + DLTP payload. sha256 is of the 64 MiB [Y, Cb, Cr] table."""
    blob, stats = compress_yf4_payload_to_dltp(payload, with_stats=True)
    digest = hashlib.sha256(payload).digest()
    header = bytearray(header)
    struct.pack_into('<4I', header, 0, YF4_MAGIC, DLTP_VERSION, hdr_len, DLTP_PAYLOAD_BYTES)
    header[16:48] = digest
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(header) + blob)
    return dict(stats, source=str(source), output=str(out_path), bytes=hdr_len + DLTP_PAYLOAD_BYTES,
                table_sha256=digest.hex(), payload_sha256=digest.hex())


def read_table_file(yf4_path):
    """(header, header bytes, 64 MiB [Y, Cb, Cr, x] payload) of a 64 MiB .YF4 (version 1), a DLTC
    (version 4) or a DLTP (version 5) file."""
    data = Path(yf4_path).read_bytes()
    hdr_len = struct.unpack_from('<I', data, 8)[0] if len(data) >= 16 else 0
    if hdr_len not in (YF4_HEADER_BYTES, RGB65_FILE_BYTES) or struct.unpack_from('<I', data, 0)[0] != YF4_MAGIC:
        raise ValueError(f'{yf4_path}: not a .YF4 table')
    body = data[hdr_len:]
    if len(body) == YF4_PAYLOAD_BYTES:
        payload = body
    elif len(body) == DLTC_PAYLOAD_BYTES:
        planes = expand_dltc_payload(body)
        payload = b''.join(planes[b] for b in range(64))
    elif len(body) == DLTP_PAYLOAD_BYTES:
        payload = expand_dltp_payload(body)
    else:
        raise ValueError(f'{yf4_path}: not a 64 MiB, DLTC or DLTP table ({len(data)} B)')
    return data[:hdr_len], hdr_len, payload


def build_dltp_from_yf4(yf4_path, out_path):
    """Convert a 64 MiB .YF4, a DLTC or a DLTP file into a DLTP .YF4 with the same header."""
    header, hdr_len, payload = read_table_file(yf4_path)
    return _write_dltp(header, hdr_len, payload, out_path, yf4_path)


def build_dltp_from_cube_text(cube_text, out_path, title=None, source='<cube>', *, precise=False):
    """Convert a .cube string into a DLTP .YF4 (1024 B RGB65 header + DLTP payload), the camera's table."""
    header, payload, metadata = _compile_capture(cube_text, title, source, precise)
    info = _write_dltp(header, len(header), payload, out_path, source)
    return {**metadata, **info}


def build_dltc_from_cube_text(cube_text, out_path, title=None, source='<cube>'):
    """Convert a .cube string into a lossless DLTC .YF4 (1024 B RGB65 header + DLTC payload)."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        full = Path(tmp) / 'full.YF4'
        build_yf4_from_cube_text(cube_text, full, title=title, source=source)
        info = build_dltc_from_yf4(full, out_path)
    return dict(info, source=str(source))


def build_dltc_from_yf4(yf4_path, out_path):
    """Convert a 64 MiB .YF4 (512 or 1024 B header) into a lossless DLTC .YF4 with the same header."""
    data = Path(yf4_path).read_bytes()
    if len(data) not in (YF4_FILE_BYTES, RGB65_FILE_BYTES + YF4_PAYLOAD_BYTES):
        raise ValueError(f'{yf4_path}: not a 64 MiB YF4 ({len(data)} B)')
    hdr_len = len(data) - YF4_PAYLOAD_BYTES
    return _write_dltc(data[:hdr_len], hdr_len, data[hdr_len:], out_path, yf4_path)


def build_dlt8_from_yf4(yf4_path, out_path):
    """Convert an existing 64 MiB .YF4 file (512 B or 1024 B header) into a lossless DLT8 .YF4."""
    raw = Path(yf4_path).read_bytes()
    if len(raw) == YF4_FILE_BYTES:
        hdr_len = YF4_HEADER_BYTES
    elif len(raw) == YF4_RGB65_FILE_BYTES:
        hdr_len = RGB65_FILE_BYTES
    else:
        raise ValueError(f'Unsupported YF4 size {len(raw)} for {yf4_path} (needs a 64 MiB table)')
    return _write_dlt8(raw[:hdr_len], hdr_len, raw[hdr_len:], out_path, yf4_path)


def build_dlt8_from_cube_text(cube_text, out_path, title=None, source='<cube>'):
    """Convert a .cube string into a lossless DLT8 .YF4 (1024 B RGB65 header + DLT8 payload)."""
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        full = Path(tmp) / 'full.YF4'
        build_yf4_from_cube_text(cube_text, full, title=title, source=source)
        info = build_dlt8_from_yf4(full, out_path)
    return dict(info, source=str(source))


def build_yf4_from_cube_text(cube_text, out_path, title=None, source='<cube>', *, precise=False):
    """Convert a .cube document to a legacy v1 file for offline comparison.

    Uses the EXPEED 6 RGB65 compiler (MP01 + HS01 + 3x65 RG01, including B&W HS01 luminance
    terms) for high-accuracy live-view preview while keeping MIPU_FLAG_DIRECT_ISP cleared so
    still capture runs the exact 64 MiB 3D LUT.
    """
    header, payload, metadata = _compile_capture(cube_text, title, source, precise)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(header) + payload)
    return dict(metadata, source=str(source), output=str(out_path),
                bytes=YF4_RGB65_FILE_BYTES, payload_sha256=header[16:48].hex())


def _compile_capture(cube_text, title, source, precise):
    size, rows = parse_cube_text(cube_text)
    grid65 = resample_to_65_u16(size, rows)
    payload = generate_precise_payload(size, rows) if precise else generate_yf4_payload(grid65)
    assert len(payload) == YF4_PAYLOAD_BYTES
    mipu, hs01, rg01 = compile_grid65_to_rgb65_isp(grid65)
    ys01 = compile_strength_y2c(grid65, mipu, hs01, rg01)
    mipu = dict(mipu, flags=int(mipu['flags']) & ~MIPU_FLAG_DIRECT_ISP)
    mipu_blob = pack_mipu_block(mipu)
    hs01_blob = pack_hs01_block(hs01)
    rg01_blob = pack_rg01_block(rg01)
    digest = hashlib.sha256(payload).digest()
    label = (title or Path(source).stem).encode('ascii', 'replace')[:32].ljust(32, b'\0')
    header = bytearray(RGB65_FILE_BYTES)
    struct.pack_into('<4I', header, 0, YF4_MAGIC, 1, RGB65_FILE_BYTES, YF4_PAYLOAD_BYTES)
    header[16:48] = digest
    header[48:80] = label
    header[MIPU_BLOCK_OFFSET:MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES] = mipu_blob
    header[HSL_BLOCK_OFFSET:HSL_BLOCK_OFFSET + HSL_BLOCK_BYTES] = hs01_blob
    header[YF4_HEADER_BYTES:YF4_HEADER_BYTES + RGB65_BLOCK_BYTES] = rg01_blob
    header[YS01_FILE_OFFSET:YS01_FILE_OFFSET + YS01_BLOCK_BYTES] = pack_ys01_block(ys01)
    return header, payload, dict(source_size=size, mipu=mipu, hs01=hs01, rg01=rg01, ys01=ys01)


def build_direct_isp_yf4_from_grid65(grid65, out_path, title=None, source='<direct-isp>'):
    """Compile a 65^3 LUT into a 512-byte Direct-ISP .YF4 (MIPU hardware only, 0 payload)."""
    mipu, hs01 = compile_grid65_to_preview(grid65)
    mipu = dict(mipu, flags=int(mipu['flags']) | MIPU_FLAG_DIRECT_ISP)
    mipu_blob = pack_mipu_block(mipu)
    hs01_blob = pack_hs01_block(hs01)
    digest = hashlib.sha256(mipu_blob + hs01_blob).digest()
    label = (title or Path(source).stem).encode('ascii', 'replace')[:32].ljust(32, b'\0')
    header = bytearray(YF4_HEADER_BYTES)
    struct.pack_into('<4I', header, 0, YF4_MAGIC, 1, YF4_HEADER_BYTES, 0)
    header[16:48] = digest
    header[48:80] = label
    header[MIPU_BLOCK_OFFSET:MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES] = mipu_blob
    header[HSL_BLOCK_OFFSET:HSL_BLOCK_OFFSET + HSL_BLOCK_BYTES] = hs01_blob
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(header))
    return dict(source=str(source), output=str(out_path), bytes=YF4_HEADER_BYTES,
                header_sha256=digest.hex(), mipu=mipu, hs01=hs01)


def build_direct_isp_yf4_from_cube_text(cube_text, out_path, title=None, source='<cube>'):
    """Convert a .cube document string to a 512-byte Direct-ISP .YF4 file."""
    size, rows = parse_cube_text(cube_text)
    grid65 = resample_to_65_u16(size, rows)
    info = build_direct_isp_yf4_from_grid65(grid65, out_path, title=title, source=source)
    info['source_size'] = size
    return info


def build_rgb65_isp_yf4_from_tables(mipu, hs01, rg01, out_path, title=None, source='<rgb65-isp>'):
    """Pack precompiled (MP01, HS01, RG01) tables into a 1024-byte Direct-ISP RGB65 .YF4."""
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
    return dict(source=str(source), output=str(out_path), bytes=RGB65_FILE_BYTES,
                header_sha256=digest.hex(), mipu=mipu, hs01=hs01, rg01=rg01)


def build_rgb65_isp_yf4_from_grid65(grid65, out_path, title=None, source='<rgb65-isp>'):
    """Compile a 65^3 LUT into a 1024-byte Direct-ISP RGB65 .YF4 (param+0x64 65/129-pt + HS01 + Y2C)."""
    mipu, hs01, rg01 = compile_grid65_to_rgb65_isp(grid65)
    return build_rgb65_isp_yf4_from_tables(mipu, hs01, rg01, out_path, title=title, source=source)


def build_rgb65_isp_yf4_from_cube_text(cube_text, out_path, title=None, source='<cube>'):
    """Convert a .cube document string to a 1024-byte Direct-ISP RGB65 .YF4 file."""
    size, rows = parse_cube_text(cube_text)
    grid65 = resample_to_65_u16(size, rows)
    info = build_rgb65_isp_yf4_from_grid65(grid65, out_path, title=title, source=source)
    info['source_size'] = size
    return info


def build_yf4_from_np3(np3_path, out_path, title=None):
    """Convert a Nikon .NP3 recipe into a 1 KiB Direct-ISP RGB65 .YF4 (MP01 + HS01 + RG01).

    0310 Flexible Color (0x0020) recipes use the 60-control NX Studio-calibrated EXPEED 6
    basis directly (fast, zero-dependency, calibrated against Nikon NX Studio). Legacy 0300
    and non-Flexible bases fall back to the 65^3 sRGB evaluator + RGB65 LM compiler.
    """
    from . import np3, np3_basis
    recipe = np3.read_np3(np3_path)
    final_title = title or recipe['name'] or Path(np3_path).stem
    if np3_basis.can_compile_flexible_basis(recipe):
        mipu, hs01, rg01 = np3_basis.compile_np3_flexible_to_isp(recipe)
        res = build_rgb65_isp_yf4_from_tables(mipu, hs01, rg01, out_path, title=final_title, source=str(np3_path))
        res['compiler'] = 'flexible_basis'
    else:
        grid65 = np3.evaluate_np3_grid65(recipe)
        res = build_rgb65_isp_yf4_from_grid65(grid65, out_path, title=final_title, source=str(np3_path))
        res['compiler'] = 'grid65_lm'
    res['source_size'] = 65
    res['isp_only'] = True
    res['payload_sha256'] = res['header_sha256']
    res['np3'] = dict(
        version=recipe['version'],
        name=recipe['name'],
        base_name=recipe['base_name'],
        monochrome=recipe['monochrome'],
        has_curve=recipe['tone_curve'] is not None,
        sharpening=recipe['params']['sharpening'],
        mid_range_sharpening=recipe['params']['mid_range_sharpening'],
        clarity=recipe['params']['clarity'],
        compiler=res['compiler'],
    )
    return res


def build_yf4_file(source_path, out_path, title=None, *, precise=False):
    """Convert .NP3 to 1 KiB Direct-ISP RGB65 .YF4, or .cube to the camera's DLTP table."""
    p = Path(source_path)
    if p.suffix.lower() == '.np3':
        if precise:
            raise ValueError('Precise capture tables require a .cube input')
        return build_yf4_from_np3(p, out_path, title=title)
    text = p.read_text(encoding='utf-8-sig')
    return build_dltp_from_cube_text(text, out_path, title=title or p.stem, source=str(p), precise=precise)


def apply_yf4_plane(y_plane, uv_plane, width, height, y_stride, uv_stride, fmt, table, vu=0):
    """Exact pixel contract for the ARM Thumb-2 kernel (NV16 fmt=1 and NV12 fmt=2).

    `table` is a sequence/array of 2^24 uint32 entries (or a callable/dict for small tests),
    indexed by (Cr << 16) | (Cb << 8) | Y, returning outY | (outCb << 8) | (outCr << 16).
    Mutates `y_plane` and `uv_plane` (bytearrays) in place.
    """
    if fmt not in (1, 2):
        raise ValueError(f'Unsupported format: {fmt}')
    if width & 1:
        raise ValueError('Width must be even')
    if fmt == 2 and (height & 1):
        raise ValueError('NV12 height must be even')

    lookup = table if callable(table) else table.__getitem__

    if fmt == 1:
        for row in range(height):
            yo = row * y_stride
            uo = row * uv_stride
            for x in range(0, width, 2):
                y0 = y_plane[yo + x]
                y1 = y_plane[yo + x + 1]
                cb = uv_plane[uo + x + vu]
                cr = uv_plane[uo + x + 1 - vu]
                idx = (cr << 16) | (cb << 8)
                a = lookup(idx | y0)
                b = a if y0 == y1 else lookup(idx | y1)
                y_plane[yo + x] = a & 0xFF
                y_plane[yo + x + 1] = b & 0xFF
                uv_plane[uo + x + vu] = (((a >> 8) & 0xFF) + ((b >> 8) & 0xFF) + 1) >> 1
                uv_plane[uo + x + 1 - vu] = (((a >> 16) & 0xFF) + ((b >> 16) & 0xFF) + 1) >> 1
    else:
        for row in range(0, height, 2):
            yo0 = row * y_stride
            yo1 = (row + 1) * y_stride
            uo = (row >> 1) * uv_stride
            for x in range(0, width, 2):
                cb = uv_plane[uo + x + vu]
                cr = uv_plane[uo + x + 1 - vu]
                idx = (cr << 16) | (cb << 8)
                a0 = lookup(idx | y_plane[yo0 + x])
                a1 = lookup(idx | y_plane[yo0 + x + 1])
                b0 = lookup(idx | y_plane[yo1 + x])
                b1 = lookup(idx | y_plane[yo1 + x + 1])
                y_plane[yo0 + x] = a0 & 0xFF
                y_plane[yo0 + x + 1] = a1 & 0xFF
                y_plane[yo1 + x] = b0 & 0xFF
                y_plane[yo1 + x + 1] = b1 & 0xFF
                uv_plane[uo + x + vu] = (
                    ((a0 >> 8) & 0xFF) + ((a1 >> 8) & 0xFF)
                    + ((b0 >> 8) & 0xFF) + ((b1 >> 8) & 0xFF) + 2
                ) >> 2
                uv_plane[uo + x + 1 - vu] = (
                    ((a0 >> 16) & 0xFF) + ((a1 >> 16) & 0xFF)
                    + ((b0 >> 16) & 0xFF) + ((b1 >> 16) & 0xFF) + 2
                ) >> 2


def _srgb_to_lab(rgb):
    import numpy as np
    rgb = np.clip(rgb, 0.0, 1.0)
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124564, 0.3575761, 0.1804375],
                  [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack((116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])), axis=-1)


def _mipu_quantize(params):
    """Parameters (6 matrix terms, 3x17 curve points, 5 chroma gains) -> the MP01 fields."""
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


def _mipu_params(compiled):
    import numpy as np
    m = np.asarray(compiled['cmat'], dtype=np.float64).reshape(3, 3) / 1024.0
    tones = [v / 4096.0 for key in ('tone_r', 'tone_g', 'tone_b') for v in compiled[key]]
    return np.array([m[0, 1], m[0, 2], m[1, 0], m[1, 2], m[2, 0], m[2, 1]] + tones
                    + [v / 1024.0 for v in compiled['y2c']], dtype=np.float64)


def _project(params):
    """Keep the parameters within safe camera hardware limits: curves in [0, 1] and rising,
    matrix off-diagonals in [-0.45, 0.45] with diagonals in [0.45, 1.45] (so our_cmat *
    stock_cmat avoids 13-bit overflow and severe linear-RGB negative clipping), chroma gains
    in [0, 2.5]."""
    import numpy as np
    p = params.copy()
    p[:6] = np.clip(p[:6], -0.45, 0.45)
    for r, (i, j) in enumerate(((0, 1), (2, 3), (4, 5))):
        diag = 1.0 - p[i] - p[j]
        if diag < 0.45:
            excess = 0.45 - diag
            p[i] -= excess / 2
            p[j] -= excess / 2
        elif diag > 1.45:
            excess = diag - 1.45
            p[i] += excess / 2
            p[j] += excess / 2
    for ch in range(3):
        k = slice(6 + 17 * ch, 6 + 17 * (ch + 1))
        p[k] = np.maximum.accumulate(np.clip(p[k], 0.0, 1.0))
    p[57:62] = np.clip(p[57:62], 0.0, 2.5)
    return p


def _fit_bw_cmat(grid65_u16, legacy):
    """Fit a linear RGB channel-mixer CMAT for color-filtered B&W LUTs (e.g. red-filter Tri-X).

    Neutral Rec.601 B&W LUTs keep the exact legacy identity CMAT; only LUTs whose channel
    weights differ meaningfully from standard luma (lowering weighted Lab MSE by >= 25%)
    switch to the fitted channel-mixer CMAT.
    """
    import numpy as np
    xs = np.linspace(0.0, 1.0, 17)
    B, G, R = np.meshgrid(xs, xs, xs, indexing='ij')
    rgb_in = np.stack((R, G, B), axis=-1).reshape(-1, 3)
    rgb_lin = np.power(rgb_in, 2.2)
    tgt = grid65_u16[::4, ::4, ::4].astype(np.float64).reshape(-1, 3) / 65535.0
    tgt_lab = _srgb_to_lab(tgt)
    w = photo_weight(rgb_in)
    sw = np.sqrt(w / np.mean(w))

    tones_f = np.asarray([legacy['tone_r'], legacy['tone_g'], legacy['tone_b']], dtype=np.float64) / 4096.0
    base_pred = _mipu_forward(rgb_lin, tones_f, [0.0] * 6, [0.0] * 5)
    base_cost = float(np.sum(((_srgb_to_lab(base_pred) - tgt_lab) * sw[:, None]) ** 2))
    if base_cost < 1e-6:
        return legacy

    cl17 = grid65_u16[::4, ::4, ::4].astype(np.float64) / 65535.0
    diag = np.mean([cl17[k, k, k] for k in range(17)], axis=1)
    yt = np.mean(tgt, axis=1)
    lin_t = np.power(np.interp(yt, diag, xs), 2.2)
    A = np.column_stack([rgb_lin[:, 0] - rgb_lin[:, 2], rgb_lin[:, 1] - rgb_lin[:, 2]]) * sw[:, None]
    b = (lin_t - rgb_lin[:, 2]) * sw
    sol, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
    w_r, w_g = float(sol[0]), float(sol[1])
    w_b = 1.0 - w_r - w_g
    # Clamp weights so every quantized diagonal stays >= 0.15 * 1024 and row sum == 1024.
    ws = np.clip(np.array([w_r, w_g, w_b], dtype=np.float64), 0.16, 0.68)
    ws = ws / np.sum(ws)
    q = [int(round(float(v) * 1024.0)) for v in ws]
    q[int(np.argmax(ws))] += 1024 - sum(q)
    cand = dict(legacy, cmat=q * 3)
    m = np.asarray(cand['cmat'], dtype=np.float64).reshape(3, 3) / 1024.0
    cmat_6 = [m[0, 1], m[0, 2], m[1, 0], m[1, 2], m[2, 0], m[2, 1]]
    cand_pred = _mipu_forward(rgb_lin, tones_f, cmat_6, [0.0] * 5)
    cand_cost = float(np.sum(((_srgb_to_lab(cand_pred) - tgt_lab) * sw[:, None]) ** 2))
    return cand if cand_cost < base_cost * 0.75 else legacy


def _lm_refine_mipu(rgb_lin, target_lab, sw, start, sectors=None, iterations=40, cmat_reg=6.0):
    """Levenberg-Marquardt refinement of all 62 MP01 parameters (optionally through fixed HS01)."""
    import numpy as np
    smooth = 0.5

    def residuals(p):
        tones = p[6:57].reshape(3, 17)
        if sectors is None:
            rgb_p = _mipu_forward(rgb_lin, tones, list(p[:6]), list(p[57:62]))
        else:
            rgb_p = _mipu_forward_hsl(rgb_lin, tones, list(p[:6]), list(p[57:62]), sectors)
        pred = _srgb_to_lab(rgb_p)
        bend = (tones[:, 2:] - 2 * tones[:, 1:-1] + tones[:, :-2]).ravel() * (100.0 * smooth)
        creg = p[:6] * cmat_reg
        return np.concatenate((((pred - target_lab) * sw[:, None]).ravel(), bend, creg))

    def cost(p):
        r = residuals(p)
        return float(r @ r)

    p = _project(start)
    c, lam, eps = cost(p), 1e-3, 1e-4
    for _ in range(iterations):
        r = residuals(p)
        jac = np.empty((r.size, p.size))
        for k in range(p.size):
            q = p.copy()
            q[k] += eps
            jac[:, k] = (residuals(q) - r) / eps
        jtj, jtr = jac.T @ jac, jac.T @ r
        improved = False
        for _ in range(8):
            step = np.linalg.solve(jtj + lam * np.diag(np.diag(jtj) + 1e-9), -jtr)
            cand = _project(p + step)
            cc = cost(cand)
            if cc < c:
                p, c, lam, improved = cand, cc, max(lam / 3, 1e-7), True
                break
            lam *= 4
        if not improved or lam > 1e6:
            break
    return p


def compile_grid65_to_mipu(grid65_u16, iterations=40):
    """Compile a (65, 65, 65, 3) uint16 3D LUT into EXPEED 6 MIPU hardware tables.

    Starts from compile_grid65_to_mipu_legacy (curves along the grey diagonal, a pattern
    search for the matrix, closed-form chroma gains) and refines all 62 parameters together
    with Levenberg-Marquardt on the perceptual error: Lab differences between the hardware
    model (_mipu_forward) and the LUT at its 17^3 nodes, weighted by photo_weight, plus a
    light curvature penalty on the curves and CMAT off-diagonal regularization.
    """
    import numpy as np
    legacy = compile_grid65_to_mipu_legacy(grid65_u16)
    if legacy['flags'] & MIPU_FLAG_BW:
        return _fit_bw_cmat(grid65_u16, legacy)
    xs = np.linspace(0.0, 1.0, 17)
    B, G, R = np.meshgrid(xs, xs, xs, indexing='ij')
    rgb_in = np.stack((R, G, B), axis=-1).reshape(-1, 3)
    rgb_lin = np.power(rgb_in, 2.2)
    target = _srgb_to_lab(grid65_u16[::4, ::4, ::4].astype(np.float64).reshape(-1, 3) / 65535.0)
    sw = np.sqrt(photo_weight(rgb_in) / np.mean(photo_weight(rgb_in)))

    start = _mipu_params(legacy)
    p = _lm_refine_mipu(rgb_lin, target, sw, start, sectors=None, iterations=iterations)
    refined = _mipu_quantize(p)

    def lab_mse(compiled):
        q = _mipu_params(compiled)
        pred = _srgb_to_lab(_mipu_forward(rgb_lin, q[6:57].reshape(3, 17), list(q[:6]), list(q[57:62])))
        return float(np.sum(((pred - target) * sw[:, None]) ** 2))

    return refined if lab_mse(refined) < lab_mse(legacy) else legacy


def _mipu_forward_hsl(rgb_lin, tones_f, cmat_6, y2c_5, sectors_q8, gamma=2.2, stock_y2c=STOCK_Y2C_BOOST):
    """Forward simulation of EXPEED 6 MIPU 4-stage pipeline: CMAT -> TONE -> stock Y2C -> 32-sector HSL -> Y2C."""
    import numpy as np
    y, cb, cr = _mipu_stage12_ycc(rgb_lin, tones_f, cmat_6, gamma=gamma, stock_y2c=stock_y2c)

    sec = np.asarray(sectors_q8, dtype=np.float64) / 256.0
    hw_map = np.asarray(HSL_HUE_TO_HW, dtype=np.int32)
    ang = np.arctan2(cr, cb) % (2.0 * np.pi)
    hf = ang * (HSL_SECTORS / (2.0 * np.pi))
    h0 = np.floor(hf).astype(np.int32) % HSL_SECTORS
    h1 = (h0 + 1) % HSL_SECTORS
    fr = hf - np.floor(hf)
    k0, k1 = hw_map[h0], hw_map[h1]
    a = sec[k0, 0] * (1.0 - fr) + sec[k1, 0] * fr
    b = sec[k0, 1] * (1.0 - fr) + sec[k1, 1] * fr
    e = sec[k0, 2] * (1.0 - fr) + sec[k1, 2] * fr
    f = sec[k0, 3] * (1.0 - fr) + sec[k1, 3] * fr
    y2 = y + HSL_EF_GAIN * (e * cb + f * cr)
    cb2 = a * cb + b * cr
    cr2 = -b * cb + a * cr

    anchors_x = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
    anchors_y = np.array([y2c_5[0], y2c_5[0], y2c_5[1], y2c_5[2], y2c_5[3], y2c_5[4], y2c_5[4]])
    scale = np.interp(np.clip(y2, 0.0, 1.0), anchors_x, anchors_y)
    cb2 = cb2 * scale
    cr2 = cr2 * scale
    r2 = np.clip(y2 + 1.402 * cr2, 0.0, 1.0)
    g2 = np.clip(y2 - 0.344136 * cb2 - 0.714136 * cr2, 0.0, 1.0)
    b2 = np.clip(y2 + 1.772 * cb2, 0.0, 1.0)
    return np.stack((r2, g2, b2), axis=-1)


def _solve_hs01_sectors(rgb_lin, tgt, sw, p, reg_s=0.35, reg_id=0.04, reg_ef_s=0.5, reg_ef_0=0.08):
    """Closed-form circularly-smooth linear least-squares for 32-sector HS01 (a, b, e, f) in Q8."""
    import numpy as np
    cmat_6, tones_f, y2c_5 = list(p[:6]), p[6:57].reshape(3, 17), list(p[57:62])
    y, cb, cr = _mipu_stage12_ycc(rgb_lin, tones_f, cmat_6)
    anchors_x = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
    anchors_y = np.array([y2c_5[0], y2c_5[0], y2c_5[1], y2c_5[2], y2c_5[3], y2c_5[4], y2c_5[4]])
    y2c_s = np.interp(y, anchors_x, anchors_y)

    yt = 0.299 * tgt[:, 0] + 0.587 * tgt[:, 1] + 0.114 * tgt[:, 2]
    cbt = -0.168736 * tgt[:, 0] - 0.331264 * tgt[:, 1] + 0.5 * tgt[:, 2]
    crt = 0.5 * tgt[:, 0] - 0.418688 * tgt[:, 1] - 0.081312 * tgt[:, 2]

    ang = np.arctan2(cr, cb) % (2.0 * np.pi)
    hf = ang * (HSL_SECTORS / (2.0 * np.pi))
    h0 = np.floor(hf).astype(np.int32) % HSL_SECTORS
    h1 = (h0 + 1) % HSL_SECTORS
    fr = hf - np.floor(hf)
    N = len(y)
    Phi = np.zeros((N, HSL_SECTORS), dtype=np.float64)
    idx_n = np.arange(N)
    Phi[idx_n, h0] += (1.0 - fr)
    Phi[idx_n, h1] += fr

    D1 = np.zeros((HSL_SECTORS, HSL_SECTORS), dtype=np.float64)
    for k in range(HSL_SECTORS):
        D1[k, k] = -1.0
        D1[k, (k + 1) % HSL_SECTORS] = 1.0
    S = D1.T @ D1
    I32 = np.eye(HSL_SECTORS)
    Z32 = np.zeros((HSL_SECTORS, HSL_SECTORS))

    A_cb = np.hstack([Phi * (y2c_s * cb * sw)[:, None], Phi * (y2c_s * cr * sw)[:, None]])
    A_cr = np.hstack([Phi * (y2c_s * cr * sw)[:, None], Phi * (-y2c_s * cb * sw)[:, None]])
    A_ab = np.vstack([A_cb, A_cr])
    b_ab = np.concatenate([cbt * sw, crt * sw])
    H_ab = A_ab.T @ A_ab + np.block([[reg_s * S + reg_id * I32, Z32], [Z32, reg_s * S + reg_id * I32]])
    rhs_ab = A_ab.T @ b_ab + np.concatenate([np.full(HSL_SECTORS, reg_id), np.zeros(HSL_SECTORS)])
    sol_ab = np.linalg.solve(H_ab, rhs_ab)
    a_32 = np.clip(sol_ab[:HSL_SECTORS], 0.25, 2.0)
    b_32 = np.clip(sol_ab[HSL_SECTORS:], -1.0, 1.0)

    A_ef = np.hstack([Phi * (HSL_EF_GAIN * cb * sw)[:, None], Phi * (HSL_EF_GAIN * cr * sw)[:, None]])
    b_ef = (yt - y) * sw
    H_ef = A_ef.T @ A_ef + np.block([[reg_ef_s * S + reg_ef_0 * I32, Z32], [Z32, reg_ef_s * S + reg_ef_0 * I32]])
    sol_ef = np.linalg.solve(H_ef, A_ef.T @ b_ef)
    e_32 = np.clip(sol_ef[:HSL_SECTORS], -0.75, 0.75)
    f_32 = np.clip(sol_ef[HSL_SECTORS:], -0.75, 0.75)

    hw_sectors = [(256, 0, 0, 0)] * HSL_SECTORS
    for h in range(HSL_SECTORS):
        hw_sectors[HSL_HUE_TO_HW[h]] = (
            max(64, min(512, int(round(float(a_32[h]) * 256.0)))),
            max(-256, min(256, int(round(float(b_32[h]) * 256.0)))),
            max(-192, min(192, int(round(float(e_32[h]) * 256.0)))),
            max(-192, min(192, int(round(float(f_32[h]) * 256.0)))),
        )
    return hw_sectors


def compile_hs01(grid65_u16, compiled):
    """Fit a 32-sector per-hue YCbCr grading block ('HS01') on top of compiled MP01.

    Solves closed-form circularly-smooth linear least-squares for per-hue chroma
    rotation+saturation (a, b) and per-hue luminance shift (e, f) in Q8 (256 = 1.0).
    Only enables HS01 if the quantized 32-sector table strictly lowers perceptual Lab
    error over MP01 alone; B&W LUTs and identity LUTs stay disabled (flags=0).
    """
    import numpy as np
    identity = [(256, 0, 0, 0)] * HSL_SECTORS
    if compiled.get('flags', 0) & MIPU_FLAG_BW:
        return dict(flags=0, sectors=identity)

    xs = np.linspace(0.0, 1.0, 17)
    B, G, R = np.meshgrid(xs, xs, xs, indexing='ij')
    rgb_in = np.stack((R, G, B), axis=-1).reshape(-1, 3)
    rgb_lin = np.power(rgb_in, 2.2)
    tgt = grid65_u16[::4, ::4, ::4].astype(np.float64).reshape(-1, 3) / 65535.0
    tgt_lab = _srgb_to_lab(tgt)
    w = photo_weight(rgb_in)
    sw = np.sqrt(w / np.mean(w))

    p = _mipu_params(compiled)
    cmat_6, tones_f, y2c_5 = list(p[:6]), p[6:57].reshape(3, 17), list(p[57:62])
    base_pred = _mipu_forward(rgb_lin, tones_f, cmat_6, y2c_5)
    base_cost = float(np.sum(((_srgb_to_lab(base_pred) - tgt_lab) * sw[:, None]) ** 2))

    sectors = _solve_hs01_sectors(rgb_lin, tgt, sw, p)
    hsl_pred = _mipu_forward_hsl(rgb_lin, tones_f, cmat_6, y2c_5, sectors)
    hsl_cost = float(np.sum(((_srgb_to_lab(hsl_pred) - tgt_lab) * sw[:, None]) ** 2))
    if hsl_cost < base_cost * 0.98:
        return dict(flags=HSL_FLAG_VALID, sectors=sectors)
    return dict(flags=0, sectors=identity)


def compile_grid65_to_preview(grid65_u16):
    """Jointly compile MP01 + HS01 hardware preview tables via alternating optimization.

    Round 1 fits MP01 (with safe CMAT bounds + regularization) and solves 32-sector HS01;
    Round 2 re-optimizes MP01 through the 4-stage pipeline with HS01 active, then re-solves
    HS01. Lets per-hue film shifts live in HS01 instead of distorting the global linear CMAT.
    """
    import numpy as np
    identity = [(256, 0, 0, 0)] * HSL_SECTORS
    legacy = compile_grid65_to_mipu_legacy(grid65_u16)
    if legacy['flags'] & MIPU_FLAG_BW:
        return _fit_bw_cmat(grid65_u16, legacy), dict(flags=0, sectors=identity)

    xs = np.linspace(0.0, 1.0, 17)
    B, G, R = np.meshgrid(xs, xs, xs, indexing='ij')
    rgb_in = np.stack((R, G, B), axis=-1).reshape(-1, 3)
    rgb_lin = np.power(rgb_in, 2.2)
    tgt = grid65_u16[::4, ::4, ::4].astype(np.float64).reshape(-1, 3) / 65535.0
    tgt_lab = _srgb_to_lab(tgt)
    w = photo_weight(rgb_in)
    sw = np.sqrt(w / np.mean(w))

    start = _mipu_params(legacy)
    p1 = _lm_refine_mipu(rgb_lin, tgt_lab, sw, start, sectors=None, iterations=18, cmat_reg=6.0)
    mp1 = _mipu_quantize(p1)
    q1 = _mipu_params(mp1)
    cost_mp1 = float(np.sum(((_srgb_to_lab(_mipu_forward(
        rgb_lin, q1[6:57].reshape(3, 17), list(q1[:6]), list(q1[57:62]))) - tgt_lab) * sw[:, None]) ** 2))
    cost_leg = float(np.sum(((_srgb_to_lab(_mipu_forward(
        rgb_lin, start[6:57].reshape(3, 17), list(start[:6]), list(start[57:62]))) - tgt_lab) * sw[:, None]) ** 2))
    best_mp_only = mp1 if cost_mp1 < cost_leg else legacy
    best_mp_cost = min(cost_mp1, cost_leg)

    sectors1 = _solve_hs01_sectors(rgb_lin, tgt, sw, p1)
    p2 = _lm_refine_mipu(rgb_lin, tgt_lab, sw, p1, sectors=sectors1, iterations=18, cmat_reg=6.0)
    sectors2 = _solve_hs01_sectors(rgb_lin, tgt, sw, p2)
    mp2 = _mipu_quantize(p2)
    q2 = _mipu_params(mp2)
    cost_joint = float(np.sum(((_srgb_to_lab(_mipu_forward_hsl(
        rgb_lin, q2[6:57].reshape(3, 17), list(q2[:6]), list(q2[57:62]), sectors2)) - tgt_lab) * sw[:, None]) ** 2))

    if cost_joint < best_mp_cost * 0.98:
        return mp2, dict(flags=HSL_FLAG_VALID, sectors=sectors2)
    return best_mp_only, dict(flags=0, sectors=identity)


def _invert_stock_to_pre_lin(rgb_stock, y_scale=1.00, a6_table=Z30_STD_A6_V5_33):
    """Algebraically invert stock Z30 Standard (B16_0, A6_0) from sRGB to pre-RGB65 linear RGB."""
    import numpy as np
    b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
    b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
    a6_g = np.asarray(a6_table, dtype=np.float64)
    idx_max = int(np.argmax(b16_y >= 1.0)) + 1
    yp = 0.299 * rgb_stock[..., 0] + 0.587 * rgb_stock[..., 1] + 0.114 * rgb_stock[..., 2]
    cbp = -0.168736 * rgb_stock[..., 0] - 0.331264 * rgb_stock[..., 1] + 0.5 * rgb_stock[..., 2]
    crp = 0.5 * rgb_stock[..., 0] - 0.418688 * rgb_stock[..., 1] - 0.081312 * rgb_stock[..., 2]
    yr = np.interp(np.clip(yp, 0.0, 1.0), b16_y[:idx_max], b16_x[:idx_max]) * y_scale
    gp = np.maximum(0.2, np.interp(np.clip(yr, 0.0, 1.0), b16_x, a6_g))
    cbr, crr = cbp / gp, crp / gp
    r_pre = np.stack((yr + 1.402 * crr, yr - 0.344136 * cbr - 0.714136 * crr, yr + 1.772 * cbr), axis=-1)
    return np.power(np.clip(r_pre, 0.0, 1.0), 2.2)


def _b16_stage12_ycc(rgb_pre_lin, curve65, cmat_6, y_scale=Z30_STD_Y_SCALE, a6_table=Z30_STD_A6_33, return_y_raw=False):
    """EXPEED 6 early RGB stage (CMAT -> param+0x64 RGB65) + downstream B16_0 luma & A6_0 chroma."""
    import numpy as np
    b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
    b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
    a6_g = np.asarray(a6_table, dtype=np.float64)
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


def _b16_forward_rgb65_hsl(
    rgb_pre_lin, curve65, cmat_6, y2c_5, sectors_q8=None,
    y_scale=Z30_STD_Y_SCALE, a6_table=Z30_STD_A6_33, ef_gain=HSL_EF_GAIN, y2c_by_yraw=False,
):
    """Forward simulation of EXPEED 6 RGB65 Direct-ISP: CMAT -> RGB65 -> B16/A6 -> HS01 -> Y2C."""
    import numpy as np
    y, cb, cr, y_raw = _b16_stage12_ycc(
        rgb_pre_lin, curve65, cmat_6, y_scale=y_scale, a6_table=a6_table, return_y_raw=True,
    )
    if sectors_q8 is not None:
        sec = np.asarray(sectors_q8, dtype=np.float64) / 256.0
        hw_map = np.asarray(HSL_HUE_TO_HW, dtype=np.int32)
        ang = np.arctan2(cr, cb) % (2.0 * np.pi)
        hf = ang * (HSL_SECTORS / (2.0 * np.pi))
        h0 = np.floor(hf).astype(np.int32) % HSL_SECTORS
        h1 = (h0 + 1) % HSL_SECTORS
        fr = hf - np.floor(hf)
        k0, k1 = hw_map[h0], hw_map[h1]
        a = sec[k0, 0] * (1.0 - fr) + sec[k1, 0] * fr
        b = sec[k0, 1] * (1.0 - fr) + sec[k1, 1] * fr
        e = sec[k0, 2] * (1.0 - fr) + sec[k1, 2] * fr
        f = sec[k0, 3] * (1.0 - fr) + sec[k1, 3] * fr
        y = y + ef_gain * (e * cb + f * cr)
        cb, cr = a * cb + b * cr, -b * cb + a * cr
    ax = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
    ay = np.array([y2c_5[0], y2c_5[0], y2c_5[1], y2c_5[2], y2c_5[3], y2c_5[4], y2c_5[4]])
    y_idx = y_raw if y2c_by_yraw else y
    scale = np.interp(np.clip(y_idx, 0.0, 1.0), ax, ay)
    cb = cb * scale
    cr = cr * scale
    return np.clip(np.stack((y + 1.402 * cr, y - 0.344136 * cb - 0.714136 * cr, y + 1.772 * cb), axis=-1), 0.0, 1.0)


# Fit settings of compile_grid65_to_rgb65_isp (fit= overrides them, tools/eval_rgb65_preview.py
# measures them). samples: stock colours per axis fitted on (17: one more than 15 cut the
# live-view vs photo error of the 34 built-ins further, 12.8 s a LUT). keep_best: keep the best
# (curves, sectors) pair over the stages; False is the earlier last-stage result. wide: extra LM
# stages with the matrix off-diagonals in +-wide_lim. Not the default: the camera multiplies
# the matrix onto the stock one with a 13-bit clamp, and the stock values are not measured yet.
RGB65_FIT = dict(iters=(12, 12, 10), creg=22.0, bend=16.0, y2_reg=8.0, y2_diff=12.0,
                 cmat_lim=0.30, y2c0_hi=1.00, y2c_hi=1.25, samples=17, keep_best=True,
                 wide=(), wide_lim=0.45)


def _de2000_weights(lab_ref):
    """dE2000 SL / SC / SH scales (as 1/S) and the hue direction of reference Lab colours."""
    import numpy as np
    Lr = lab_ref[:, 0]
    Cr = np.sqrt(lab_ref[:, 1] ** 2 + lab_ref[:, 2] ** 2)
    SL = 1.0 + 0.015 * (Lr - 50.0) ** 2 / np.sqrt(20.0 + (Lr - 50.0) ** 2)
    SC = 1.0 + 0.045 * Cr
    SH = 1.0 + 0.015 * Cr
    cos_h = np.where(Cr > 1e-4, lab_ref[:, 1] / np.maximum(Cr, 1e-4), 1.0)
    sin_h = np.where(Cr > 1e-4, lab_ref[:, 2] / np.maximum(Cr, 1e-4), 0.0)
    return 1.0 / SL, 1.0 / SC, 1.0 / SH, cos_h, sin_h


def compile_grid65_to_rgb65_isp(
    grid65_u16, y_scale=Z30_STD_Y_SCALE_OUT, y_scale_in=Z30_STD_Y_SCALE_IN, direct_isp_v5=True, fit=None,
):
    """Compile a 65^3 LUT into EXPEED 6 RGB65 tables (MP01 + HS01 + 3x65 RG01).

    By default (direct_isp_v5=True), uses the probe-calibrated EXPEED 6 v5 model (Q11 A6_0,
    ys=1.00, HSL_EF_GAIN=1.18, Y2C(y_raw)), 100% unclipped inverse gamut sampling, CIE L*
    3-step Gauss-Newton HS01 (E, F) solver (+-475 Q8), B&W HS01 luminance terms, and
    asymmetric shadow-green protection.
    """
    import numpy as np
    if direct_isp_v5:
        y_scale = 1.00
        y_scale_in = 1.00
        a6_table = Z30_STD_A6_V5_33
        ef_gain = HSL_EF_GAIN_V5
    else:
        a6_table = Z30_STD_A6_33
        ef_gain = HSL_EF_GAIN

    opt = dict(RGB65_FIT, **(fit or {}))
    opt['lim_now'] = opt['cmat_lim']
    identity_hs = dict(flags=0, sectors=[(256, 0, 0, 0)] * HSL_SECTORS)
    cube65_f = grid65_u16.astype(np.float64) / 65535.0
    b16_x = np.linspace(0.0, 1.0, len(Z30_STD_B16_33))
    b16_y = np.asarray(Z30_STD_B16_33, dtype=np.float64)
    a6_g = np.asarray(a6_table, dtype=np.float64)
    idx_max = int(np.argmax(b16_y >= 1.0)) + 1
    u65 = np.linspace(0.0, 1.0, RGB65_POINTS)
    u33 = np.linspace(0.0, 1.0, 33)

    # Pure monochrome check
    is_bw = is_pure_mono(grid65_u16)

    # Compute exact 65-point neutral pre-B16 curve (captures steep shadow knees at 4x resolution!)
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
        # Fit 32-sector HS01 E/F luminance terms before Y2C desaturation (preserves exact neutral
        # gray axis while capturing B&W color-filter channel response, e.g. Leica Mono / GR3 HiBW).
        fwd_bw_kw = dict(y_scale=y_scale, a6_table=a6_table, ef_gain=ef_gain, y2c_by_yraw=direct_isp_v5)
        if direct_isp_v5:
            us_bw = np.linspace(0.015, 0.985, 15)
            Bb, Gb, Rb = np.meshgrid(us_bw, us_bw, us_bw, indexing='ij')
            stock_bw = np.stack((Rb, Gb, Bb), axis=-1).reshape(-1, 3)
            pre_bw_lin = _invert_stock_to_pre_lin(stock_bw, y_scale=y_scale_in, a6_table=a6_table)
            ok = (np.max(stock_bw, axis=1) - np.min(stock_bw, axis=1)) > 0.03
        else:
            u_bw = np.array([0.0, 0.04, 0.08, 0.125, 0.17, 0.22, 0.27, 0.33, 0.39, 0.46, 0.53, 0.60, 0.68, 0.75, 0.82, 0.88, 0.95])
            Bb, Gb, Rb = np.meshgrid(u_bw, u_bw, u_bw, indexing='ij')
            pre_bw = np.stack((Rb, Gb, Bb), axis=-1).reshape(-1, 3)
            pre_bw_lin = np.power(pre_bw, 2.2)
            id_c65 = np.tile(u65, (3, 1))
            stock_bw = _b16_forward_rgb65_hsl(pre_bw_lin, id_c65, [0.0] * 6, [1.0] * 5, None, y_scale=y_scale_in)
            chroma_bw = np.max(pre_bw, axis=1) - np.min(pre_bw, axis=1)
            ok = (chroma_bw > 0.02) & (stock_bw.min(axis=1) > 0.002) & (stock_bw.max(axis=1) < 0.998)
        hs_bw = identity_hs
        if int(np.sum(ok)) >= 64:
            p_lin, s_rgb = pre_bw_lin[ok], stock_bw[ok]
            tgt_bw = trilinear_cube_numpy(cube65_f, s_rgb)
            yt = 0.299 * tgt_bw[:, 0] + 0.587 * tgt_bw[:, 1] + 0.114 * tgt_bw[:, 2]
            tgt_lab = _srgb_to_lab(np.stack((yt, yt, yt), axis=-1))
            c65_3 = np.tile(np.asarray(q65, dtype=np.float64) / 4095.0, (3, 1))
            y0, cb0, cr0 = _b16_stage12_ycc(p_lin, c65_3, [0.0] * 6, y_scale=y_scale, a6_table=a6_table)
            ang = np.arctan2(cr0, cb0) % (2.0 * np.pi)
            hf = ang * (HSL_SECTORS / (2.0 * np.pi))
            h0 = np.floor(hf).astype(np.int32) % HSL_SECTORS
            h1 = (h0 + 1) % HSL_SECTORS
            fr = hf - np.floor(hf)
            N = len(y0)
            Phi = np.zeros((N, HSL_SECTORS), dtype=np.float64)
            rows_idx = np.arange(N)
            Phi[rows_idx, h0] += 1.0 - fr
            Phi[rows_idx, h1] += fr
            D1 = np.zeros((HSL_SECTORS, HSL_SECTORS), dtype=np.float64)
            for k in range(HSL_SECTORS):
                D1[k, k] = -1.0
                D1[k, (k + 1) % HSL_SECTORS] = 1.0
            S = D1.T @ D1
            I32 = np.eye(HSL_SECTORS)
            Z32 = np.zeros((HSL_SECTORS, HSL_SECTORS))
            if direct_isp_v5:
                e32 = np.zeros(HSL_SECTORS, dtype=np.float64)
                f32 = np.zeros(HSL_SECTORS, dtype=np.float64)
                reg_ef = np.block([[0.12 * S + 0.008 * I32, Z32], [Z32, 0.12 * S + 0.008 * I32]]) * 1500.0
                base_ef = np.hstack([Phi * (ef_gain * cb0)[:, None], Phi * (ef_gain * cr0)[:, None]])
                for _ in range(3):
                    y_cur = np.clip(y0 + base_ef[:, :HSL_SECTORS] @ e32 + base_ef[:, HSL_SECTORS:] @ f32, 0.0, 1.0)
                    L_cur = _srgb_to_lab(np.stack((y_cur, y_cur, y_cur), axis=-1))[:, 0]
                    y_eps = np.clip(y_cur + 1e-3, 0.0, 1.0)
                    dL_dy = np.maximum(10.0, (_srgb_to_lab(np.stack((y_eps, y_eps, y_eps), axis=-1))[:, 0] - L_cur) / 1e-3)
                    J_ef = base_ef * dL_dy[:, None]
                    delta = np.linalg.solve(J_ef.T @ J_ef + reg_ef, J_ef.T @ (tgt_lab[:, 0] - L_cur))
                    e32 = np.clip(e32 + delta[:HSL_SECTORS], -1.85, 1.85)
                    f32 = np.clip(f32 + delta[HSL_SECTORS:], -1.85, 1.85)
                ef_lim = 475
            else:
                A_ef = np.hstack([Phi * (ef_gain * cb0)[:, None], Phi * (ef_gain * cr0)[:, None]])
                H_ef = A_ef.T @ A_ef + np.block([[0.40 * S + 0.06 * I32, Z32], [Z32, 0.40 * S + 0.06 * I32]])
                sol_ef = np.linalg.solve(H_ef, A_ef.T @ (yt - y0))
                e32 = np.clip(sol_ef[:HSL_SECTORS], -0.90, 0.90)
                f32 = np.clip(sol_ef[HSL_SECTORS:], -0.90, 0.90)
                ef_lim = 230
            hw_s = [(256, 0, 0, 0)] * HSL_SECTORS
            for h in range(HSL_SECTORS):
                hw_s[HSL_HUE_TO_HW[h]] = (
                    256, 0,
                    max(-ef_lim, min(ef_lim, int(round(float(e32[h]) * 256.0)))),
                    max(-ef_lim, min(ef_lim, int(round(float(f32[h]) * 256.0)))),
                )
            pred_base = _b16_forward_rgb65_hsl(p_lin, c65_3, [0.0] * 6, [0.0] * 5, None, **fwd_bw_kw)
            pred_ef = _b16_forward_rgb65_hsl(p_lin, c65_3, [0.0] * 6, [0.0] * 5, hw_s, **fwd_bw_kw)
            err_base = float(np.mean(np.abs(_srgb_to_lab(pred_base)[:, 0] - tgt_lab[:, 0])))
            err_ef = float(np.mean(np.abs(_srgb_to_lab(pred_ef)[:, 0] - tgt_lab[:, 0])))
            if err_ef + 0.25 < err_base:
                hs_bw = dict(flags=HSL_FLAG_VALID, sectors=hw_s)
        return mp_bw, hs_bw, rg_bw

    g65 = np.maximum(0.8, np.interp(np.clip(y_pre65, 0.0, 1.0), b16_x, a6_g))
    # Smoothly damp chroma split in deep blacks so downstream A6 never causes green blacks.
    shadow_damp = np.clip((u65 - 0.03) / 0.08, 0.0, 1.0) if direct_isp_v5 else np.clip((u65 - 0.04) / 0.16, 0.0, 1.0)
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
    # Luma-only odd-sample residual above 33-knot base (preserves exact 65-pt black toe knee)
    y_pre65_mono = np.maximum.accumulate(np.clip(y_pre65, 0.0, 1.0))
    fine_luma65 = y_pre65_mono - np.interp(u65, u33, y_pre65_mono[::2])
    fine_res65 = np.tile(fine_luma65, (3, 1))

    if direct_isp_v5:
        us = np.linspace(0.015, 0.985, opt['samples'])
        Bs, Gs, Rs = np.meshgrid(us, us, us, indexing='ij')
        rgb_stock = np.stack((Rs, Gs, Bs), axis=-1).reshape(-1, 3)
        rgb_pre_lin = _invert_stock_to_pre_lin(rgb_stock, y_scale=y_scale_in, a6_table=a6_table)
    else:
        # Forward-sample rgb_pre in [0, 0.95]^3 with denser shadow coverage
        u_samp = np.array([0.0, 0.04, 0.08, 0.125, 0.17, 0.22, 0.27, 0.33, 0.39, 0.46, 0.53, 0.60, 0.68, 0.75, 0.82, 0.88, 0.95])
        B, G, R = np.meshgrid(u_samp, u_samp, u_samp, indexing='ij')
        rgb_pre = np.stack((R, G, B), axis=-1).reshape(-1, 3)
        rgb_pre_lin = np.power(rgb_pre, 2.2)
        id_c65 = np.tile(u65, (3, 1))
        rgb_stock = _b16_forward_rgb65_hsl(rgb_pre_lin, id_c65, [0.0] * 6, [1.0] * 5, None, y_scale=y_scale_in)

        chroma_pre = np.max(rgb_pre, axis=1) - np.min(rgb_pre, axis=1)
        valid = (chroma_pre < 0.01) | ((rgb_stock.min(axis=1) > 0.002) & (rgb_stock.max(axis=1) < 0.998))
        rgb_pre_lin, rgb_stock = rgb_pre_lin[valid], rgb_stock[valid]

    tgt = trilinear_cube_numpy(cube65_f, rgb_stock)
    tgt_lab = _srgb_to_lab(tgt)
    w = photo_weight(rgb_stock)
    sw = np.sqrt(w / np.mean(w))

    wL, wC, wH, ch_r, sh_r = _de2000_weights(tgt_lab)

    # Dedicated 33-point neutral-axis targets so chromatic fitting never pollutes neutral shadows
    s33 = np.interp(np.clip(u33 / y_scale_in, 0.0, 1.0), b16_x, b16_y)
    neut_pre_lin = np.power(np.stack((u33, u33, u33), axis=-1), 2.2)
    neut_tgt = trilinear_cube_numpy(cube65_f, np.stack((s33, s33, s33), axis=-1))
    neut_tgt_lab = _srgb_to_lab(neut_tgt)
    nwL, nwC, nwH, nch_r, nsh_r = _de2000_weights(neut_tgt_lab)

    blk_y = float(0.299 * cube65_f[0, 0, 0, 0] + 0.587 * cube65_f[0, 0, 0, 1] + 0.114 * cube65_f[0, 0, 0, 2])
    blk_pre = float(np.interp(blk_y, b16_y[:idx_max], b16_x[:idx_max]) * y_scale)

    # Parameter vector: [0:6] CMAT off-diagonals, [6:105] 3x33 RGB curves, [105:110] 5 Y2C anchors
    def params_to_c65(p):
        c33 = p[6:105].reshape(3, 33)
        c65 = np.stack([np.interp(u65, u33, c33[ch]) for ch in range(3)], axis=0) + fine_res65
        c65 = np.clip(c65, 0.0, 1.0)
        for ch in range(3):
            c65[ch] = np.maximum.accumulate(c65[ch])
        return c65

    def project_clean(p):
        q = p.copy()
        q[:6] = np.clip(q[:6], -opt['lim_now'], opt['lim_now'])
        t = np.clip(q[6:105].reshape(3, 33), 0.0, 1.0)
        for ch in range(3):
            t[ch, 0] = min(t[ch, 0], blk_pre + 0.015)
            t[ch] = np.maximum.accumulate(t[ch])
        q[6:105] = t.ravel()
        q[105] = np.clip(q[105], 0.65, opt['y2c0_hi'])
        q[106:110] = np.clip(q[106:110], 0.60, opt['y2c_hi'])
        return q

    def solve_hs(p):
        c65 = params_to_c65(p)
        y2c_5 = list(p[105:110])
        y, cb, cr, y_raw = _b16_stage12_ycc(
            rgb_pre_lin, c65, list(p[:6]), y_scale=y_scale, a6_table=a6_table, return_y_raw=True,
        )
        ax = np.array([0.0, 0.125, 0.25, 0.5, 0.75, 0.875, 1.0])
        ay = np.array([y2c_5[0], y2c_5[0], y2c_5[1], y2c_5[2], y2c_5[3], y2c_5[4], y2c_5[4]])
        y2c_s = np.interp(np.clip(y_raw if direct_isp_v5 else y, 0.0, 1.0), ax, ay)
        yt = 0.299 * tgt[:, 0] + 0.587 * tgt[:, 1] + 0.114 * tgt[:, 2]
        cbt = -0.168736 * tgt[:, 0] - 0.331264 * tgt[:, 1] + 0.5 * tgt[:, 2]
        crt = 0.5 * tgt[:, 0] - 0.418688 * tgt[:, 1] - 0.081312 * tgt[:, 2]
        ang = np.arctan2(cr, cb) % (2.0 * np.pi)
        hf = ang * (HSL_SECTORS / (2.0 * np.pi))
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
        s_reg, i_reg = (0.20, 0.02) if direct_isp_v5 else (0.30, 0.03)
        H_ab = A_ab.T @ A_ab + np.block([[s_reg * S + i_reg * I32, Z32], [Z32, s_reg * S + i_reg * I32]])
        rhs_ab = A_ab.T @ b_ab + np.concatenate([np.full(HSL_SECTORS, i_reg), np.zeros(HSL_SECTORS)])
        sol_ab = np.linalg.solve(H_ab, rhs_ab)
        a32 = np.clip(sol_ab[:HSL_SECTORS], 0.25, 2.0)
        b32 = np.clip(sol_ab[HSL_SECTORS:], -1.0, 1.0)
        if direct_isp_v5:
            cb_rot = (Phi @ a32 * cb + Phi @ b32 * cr) * y2c_s
            cr_rot = (-Phi @ b32 * cb + Phi @ a32 * cr) * y2c_s
            e32 = np.zeros(HSL_SECTORS, dtype=np.float64)
            f32 = np.zeros(HSL_SECTORS, dtype=np.float64)
            reg_ef = np.block([[0.12 * S + 0.008 * I32, Z32], [Z32, 0.12 * S + 0.008 * I32]]) * 1500.0
            base_ef = np.hstack([Phi * (ef_gain * cb)[:, None], Phi * (ef_gain * cr)[:, None]])
            wt = sw * wL
            for _ in range(3):
                y_cur = y + base_ef[:, :HSL_SECTORS] @ e32 + base_ef[:, HSL_SECTORS:] @ f32
                rgb_cur = np.clip(np.stack((
                    y_cur + 1.402 * cr_rot,
                    y_cur - 0.344136 * cb_rot - 0.714136 * cr_rot,
                    y_cur + 1.772 * cb_rot,
                ), axis=-1), 0.0, 1.0)
                L_cur = _srgb_to_lab(rgb_cur)[:, 0]
                rgb_eps = np.clip(np.stack((
                    y_cur + 1e-3 + 1.402 * cr_rot,
                    y_cur + 1e-3 - 0.344136 * cb_rot - 0.714136 * cr_rot,
                    y_cur + 1e-3 + 1.772 * cb_rot,
                ), axis=-1), 0.0, 1.0)
                dL_dy = np.maximum(10.0, (_srgb_to_lab(rgb_eps)[:, 0] - L_cur) / 1e-3)
                J_ef = base_ef * (dL_dy * wt)[:, None]
                delta = np.linalg.solve(J_ef.T @ J_ef + reg_ef, J_ef.T @ ((tgt_lab[:, 0] - L_cur) * wt))
                e32 = np.clip(e32 + delta[:HSL_SECTORS], -1.85, 1.85)
                f32 = np.clip(f32 + delta[HSL_SECTORS:], -1.85, 1.85)
            ef_lim = 475
        else:
            A_ef = np.hstack([Phi * (ef_gain * cb * sw)[:, None], Phi * (ef_gain * cr * sw)[:, None]])
            H_ef = A_ef.T @ A_ef + np.block([[0.40 * S + 0.06 * I32, Z32], [Z32, 0.40 * S + 0.06 * I32]])
            sol_ef = np.linalg.solve(H_ef, A_ef.T @ ((yt - y) * sw))
            e32 = np.clip(sol_ef[:HSL_SECTORS], -0.90, 0.90)
            f32 = np.clip(sol_ef[HSL_SECTORS:], -0.90, 0.90)
            ef_lim = 230
        hw_s = [(256, 0, 0, 0)] * HSL_SECTORS
        for h in range(HSL_SECTORS):
            hw_s[HSL_HUE_TO_HW[h]] = (
                max(64, min(512, int(round(float(a32[h]) * 256.0)))),
                max(-256, min(256, int(round(float(b32[h]) * 256.0)))),
                max(-ef_lim, min(ef_lim, int(round(float(e32[h]) * 256.0)))),
                max(-ef_lim, min(ef_lim, int(round(float(f32[h]) * 256.0)))),
            )
        return hw_s

    def lm_fit(start, sectors=None, iters=18):
        fwd_kw = dict(y_scale=y_scale, a6_table=a6_table, ef_gain=ef_gain, y2c_by_yraw=direct_isp_v5)

        def residuals(p):
            c65 = params_to_c65(p)
            tones = p[6:105].reshape(3, 33)
            y2c_v = p[105:110]
            rgb_p = _b16_forward_rgb65_hsl(rgb_pre_lin, c65, list(p[:6]), list(y2c_v), sectors, **fwd_kw)
            pred = _srgb_to_lab(rgb_p)
            d = pred - tgt_lab
            dL = d[:, 0] * wL
            dC = (d[:, 1] * ch_r + d[:, 2] * sh_r) * wC
            dH = (-d[:, 1] * sh_r + d[:, 2] * ch_r) * wH
            n_rgb = _b16_forward_rgb65_hsl(neut_pre_lin, c65, list(p[:6]), list(y2c_v), sectors, **fwd_kw)
            n_pred = _srgb_to_lab(n_rgb)
            nd = n_pred - neut_tgt_lab
            ndL = nd[:, 0] * nwL
            ndC = (nd[:, 1] * nch_r + nd[:, 2] * nsh_r) * nwC
            ndH = (-nd[:, 1] * nsh_r + nd[:, 2] * nch_r) * nwH
            n0_rgb = _b16_forward_rgb65_hsl(neut_pre_lin, c65, list(p[:6]), list(y2c_v), None, **fwd_kw)
            n0_d = _srgb_to_lab(n0_rgb) - neut_tgt_lab
            n0_a = n0_d[:, 1] * 6.0
            n0_b = n0_d[:, 2] * 6.0
            bend = (tones[:, 3:] - 2 * tones[:, 2:-1] + tones[:, 1:-2]).ravel() * opt['bend']
            creg = p[:6] * opt['creg']
            t_mean = tones.mean(axis=0, keepdims=True)
            if direct_isp_v5:
                # Light deep-black neutral lock (k=0..3) + gentle guard against unintended green shift (>0.5 a* unit)
                toe_w = np.array([150.0, 120.0, 70.0, 25.0])[None, :]
                s_toe = ((tones[:, :4] - t_mean[:, :4]) * toe_w).ravel()
                n_sh = np.clip((32.0 - neut_tgt_lab[:, 0]) / 16.0, 0.0, 1.0)
                g_neut = np.minimum(0.0, nd[:, 1] + 0.5) * n_sh * 5.0
                g_n0 = np.minimum(0.0, n0_d[:, 1] + 0.5) * n_sh * 5.0
                g_sh = np.zeros(1, dtype=np.float64)
            else:
                # Tapered neutral lock across deep shadows k=0..6 (u<=0.1875) + asymmetric shadow-green penalty
                toe_w = np.array([160.0, 140.0, 120.0, 75.0, 40.0, 20.0, 10.0])[None, :]
                s_toe = ((tones[:, :7] - t_mean[:, :7]) * toe_w).ravel()
                n_sh = np.clip((38.0 - neut_tgt_lab[:, 0]) / 20.0, 0.0, 1.0)
                g_neut = np.minimum(0.0, nd[:, 1]) * n_sh * 18.0
                g_n0 = np.minimum(0.0, n0_d[:, 1]) * n_sh * 18.0
                sh_m = np.clip((35.0 - tgt_lab[:, 0]) / 18.0, 0.0, 1.0)
                g_sh = np.minimum(0.0, d[:, 1]) * sh_m * sw * 4.0
            y2_diff = (y2c_v[1:] - y2c_v[:-1]) * opt['y2_diff']
            y2_reg = (y2c_v - 1.0) * opt['y2_reg']
            return np.concatenate((
                (dL * sw), (dC * sw), (dH * sw),
                (ndL * 11.0), (ndC * 11.0), (ndH * 11.0),
                n0_a, n0_b, g_neut, g_n0, g_sh,
                bend, creg, s_toe, y2_diff, y2_reg,
            ))

        def cost(p):
            r = residuals(p)
            return float(r @ r)

        p = project_clean(start)
        c, lam, eps = cost(p), 1e-3, 1e-4
        for _ in range(iters):
            r = residuals(p)
            jac = np.empty((r.size, p.size))
            for k in range(p.size):
                q = p.copy()
                q[k] += eps
                jac[:, k] = (residuals(q) - r) / eps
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
        opt['_cost'] = c
        return p

    def pair_cost(p, sectors):
        lm_fit(p, sectors=sectors, iters=0)
        return opt['_cost']

    p0 = np.concatenate([np.zeros(6), init_c33.ravel(), np.ones(5)])
    if direct_isp_v5:
        # LM fits the curves, matrix and Y2C for fixed HS01 sectors; solve_hs re-fits the sectors
        # by its own linear criterion, which can raise the LM objective. Keep the best pair seen:
        # (LM result, the sectors it was fitted with) never costs more than the stage started at.
        p_final, sec = p0, None
        stages = [(i, opt['cmat_lim']) for i in opt['iters']] + [(i, opt['wide_lim']) for i in opt['wide']]
        best = None
        for iters, lim in stages:
            opt['lim_now'] = lim
            p_lm = lm_fit(p_final, sectors=sec, iters=iters)
            cands = [(opt['_cost'], p_lm, sec)] if sec is not None else []
            sec_new = solve_hs(p_lm)
            cands.append((pair_cost(p_lm, sec_new), p_lm, sec_new))
            if not opt['keep_best']:
                best = cands[-1]
            else:
                for cand in cands:
                    if best is None or cand[0] < best[0]:
                        best = cand
            _, p_final, sec = best
        sec_final = sec
        if 'debug' in opt:
            opt['debug']['cost'] = best[0]
    else:
        p1 = lm_fit(p0, sectors=None, iters=16)
        sec1 = solve_hs(p1)
        p2 = lm_fit(p1, sectors=sec1, iters=16)
        sec2 = solve_hs(p2)
        p3 = lm_fit(p2, sectors=sec2, iters=14)
        sec3 = solve_hs(p3)
        p_final = lm_fit(p3, sectors=sec3, iters=10)
        sec_final = solve_hs(p_final)

    c65_final = params_to_c65(p_final)
    # Build 17-pt fallback tone curves + quantized CMAT/Y2C in MP01
    p_mp = np.concatenate([p_final[:6], c65_final[:, ::4].ravel(), p_final[105:110]])
    mp_out = _mipu_quantize(p_mp)
    mp_out['flags'] = int(mp_out['flags']) | MIPU_FLAG_DIRECT_ISP | MIPU_FLAG_RGB65
    q65_all = []
    for ch in range(3):
        prev = 0
        row = []
        for v in c65_final[ch]:
            q = max(prev, min(4095, int(round(float(v) * 4095.0))))
            row.append(q)
            prev = q
        q65_all.append(row)
    rg_out = dict(flags=RGB65_FLAG_VALID, rgb_r=q65_all[0], rgb_g=q65_all[1], rgb_b=q65_all[2])
    return mp_out, dict(flags=HSL_FLAG_VALID, sectors=sec_final), rg_out


def compile_strength_y2c(grid65_u16, mipu, hs01, rg01, samples=15, iters=12, reg=1.0, weighted=True):
    """Fit the YS01 preview chroma gains: 5 Y2C anchors per partial strength (75 / 50 / 25 %).

    The camera blends the packed CMAT, RGB65 curves and HS01 linearly with the strength; this
    keeps that and only re-fits Y2C so the preview matches the photo blended the same way (stock
    + w * (LUT - stock)), by Levenberg-Marquardt on photo-weighted, dE2000-scaled Lab differences over
    stock colours (the v5 model). reg (per sample) pulls the anchors toward the linear blend, so
    an anchor few colours reach stays put. Returns dict(flags, y2c=[[5] * 3]) in Q10.
    """
    import numpy as np
    fwd = dict(y_scale=1.0, a6_table=Z30_STD_A6_V5_33, ef_gain=HSL_EF_GAIN_V5, y2c_by_yraw=True)
    us = np.linspace(0.015, 0.985, samples)
    bb, gg, rr = np.meshgrid(us, us, us, indexing='ij')
    stock = np.stack((rr, gg, bb), axis=-1).reshape(-1, 3)
    pre = _invert_stock_to_pre_lin(stock, y_scale=1.0, a6_table=Z30_STD_A6_V5_33)
    back = _b16_forward_rgb65_hsl(pre, np.tile(np.linspace(0.0, 1.0, RGB65_POINTS), (3, 1)),
                                  [0.0] * 6, [1.0] * 5, None, **fwd)
    keep = np.abs(back - stock).max(axis=1) < 1.0 / 255
    stock, pre = stock[keep], pre[keep]
    full = trilinear_cube_numpy(grid65_u16.astype(np.float64) / 65535.0, stock)
    sw = np.sqrt(photo_weight(stock))[:, None] if weighted else np.ones((len(stock), 1))

    q = np.asarray(mipu['cmat'], dtype=np.float64) / 1024.0
    cmat6 = np.array([q[1], q[2], q[3], q[5], q[6], q[7]])
    curve = np.stack([np.asarray(rg01[k], dtype=np.float64) / 4095.0 for k in ('rgb_r', 'rgb_g', 'rgb_b')])
    y2c = np.asarray(mipu['y2c'], dtype=np.float64) / 1024.0
    if mipu['flags'] & MIPU_FLAG_BW:
        y2c = np.zeros(5)
    sectors = np.asarray(hs01['sectors'], dtype=np.float64) if hs01 and hs01.get('flags') else None
    u65 = np.linspace(0.0, 1.0, RGB65_POINTS)

    rows = []
    for w in YS01_STRENGTHS:
        c = w * curve + (1.0 - w) * u65
        for ch in range(3):
            c[ch] = np.maximum.accumulate(c[ch])
        s = None
        if sectors is not None:
            s = sectors.copy()
            s[:, 0] = w * s[:, 0] + (1.0 - w) * 256.0
            s[:, 1:] *= w
        target = _srgb_to_lab(stock + w * (full - stock))
        wL, wC, wH, ch_r, sh_r = _de2000_weights(target)
        lin = w * y2c + (1.0 - w)
        reg_w = reg * np.sqrt(len(stock))

        def resid(y):
            out = _b16_forward_rgb65_hsl(pre, c, list(w * cmat6), list(y), s, **fwd)
            d = _srgb_to_lab(out) - target
            parts = (d[:, 0] * wL, (d[:, 1] * ch_r + d[:, 2] * sh_r) * wC, (-d[:, 1] * sh_r + d[:, 2] * ch_r) * wH)
            return np.concatenate([(np.stack(parts, -1) * sw).ravel(), reg_w * (y - lin)])

        p, r = lin.copy(), resid(lin)
        cost, lam = float(r @ r), 1e-3
        for _ in range(iters):
            jac = np.empty((r.size, 5))
            for k in range(5):
                d = p.copy()
                d[k] += 1e-3
                jac[:, k] = (resid(d) - r) / 1e-3
            jtj, jtr = jac.T @ jac, jac.T @ r
            for _ in range(8):
                cand = np.clip(p + np.linalg.solve(jtj + lam * np.diag(np.diag(jtj) + 1e-9), -jtr), 0.0, 2.5)
                rc = resid(cand)
                cc = float(rc @ rc)
                if cc < cost:
                    p, r, cost, lam = cand, rc, cc, max(lam / 3.0, 1e-7)
                    break
                lam *= 4.0
            else:
                break
        rows.append([max(0, min(2560, int(round(v * 1024.0)))) for v in p])
    return dict(flags=YS01_FLAG_VALID, y2c=rows)
