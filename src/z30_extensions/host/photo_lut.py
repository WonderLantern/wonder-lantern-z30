# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
"""Host reference and offline .cube -> .YF4 pre-expander for in-camera Photo LUT.

Ports the 64 MiB full-domain YUV pre-expanded 3D LUT format from WonderLantern
Z6-Testflight (lut_yuv_preexpand_v1) to Nikon Z30:
  - File layout: 512-byte header + 67,108,864-byte payload (256^3 uint32 LE).
  - Table index: (Cr << 16) | (Cb << 8) | Y  (Y fastest for NV16 cache locality).
  - Entry value: outY | (outCb << 8) | (outCr << 16)  (top byte 0).

Both Z6-Testflight .YF4 files and files produced by this module share the exact
same 512 + 64 MiB binary payload layout and are directly interchangeable.
"""
from pathlib import Path
import hashlib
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
HSL_BLOCK_OFFSET = MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES  # 0xF0 (240)
HSL_SECTORS = 32
HSL_BLOCK_BYTES = 8 + HSL_SECTORS * 8                    # 264 bytes (0xF0..0x1F7)
HSL_MAGIC = 0x31305348                                   # 'HS01'
HSL_FLAG_VALID = 1
MIPU_TOTAL_BYTES = MIPU_BLOCK_BYTES + HSL_BLOCK_BYTES    # 408 bytes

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


def _mipu_forward(rgb_lin, tones_f, cmat_6, y2c_5, gamma=2.2):
    """Exact differentiable forward simulation of the EXPEED 6 MIPU 3-stage pipeline."""
    import numpy as np
    a01, a02, a10, a12, a20, a21 = cmat_6
    M = np.array([
        [1.0 - a01 - a02, a01, a02],
        [a10, 1.0 - a10 - a12, a12],
        [a20, a21, 1.0 - a20 - a21],
    ], dtype=np.float64)
    cm = np.clip(np.einsum('ij,...j->...i', M, rgb_lin), 0.0, 1.0)
    gam = np.power(cm, 1.0 / gamma) * 16.0
    out = np.empty_like(rgb_lin)
    for ch in range(3):
        lo = np.minimum(15, gam[..., ch].astype(np.int32))
        fr = gam[..., ch] - lo
        out[..., ch] = tones_f[ch, lo] * (1.0 - fr) + tones_f[ch, lo + 1] * fr
    y = 0.299 * out[..., 0] + 0.587 * out[..., 1] + 0.114 * out[..., 2]
    cb = -0.168736 * out[..., 0] - 0.331264 * out[..., 1] + 0.5 * out[..., 2]
    cr = 0.5 * out[..., 0] - 0.418688 * out[..., 1] - 0.081312 * out[..., 2]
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
    max_chroma = float(np.max(np.abs(cl[..., 0] - cl[..., 1]) + np.abs(cl[..., 1] - cl[..., 2])))
    is_bw = max_chroma < 0.04

    # 2. 3-channel 17-point TONE_LUT along neutral diagonal cl[k, k, k]
    tones = []
    for ch in range(3):
        curve = []
        prev = 0
        for k in range(17):
            v = int(round(float(np.clip(cl[k, k, k, ch], 0.0, 1.0)) * 4096.0))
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


def build_yf4_from_cube_text(cube_text, out_path, title=None, source='<cube>'):
    """Convert a .cube document string to a 64 MiB + 512 B .YF4 file ready for A:\\Z30\\LUT\\."""
    size, rows = parse_cube_text(cube_text)
    grid65 = resample_to_65_u16(size, rows)
    payload = generate_yf4_payload(grid65)
    assert len(payload) == YF4_PAYLOAD_BYTES
    mipu = compile_grid65_to_mipu(grid65)
    hs01 = compile_hs01(grid65, mipu)
    mipu_blob = pack_mipu_block(mipu)
    hs01_blob = pack_hs01_block(hs01)
    digest = hashlib.sha256(payload).digest()
    label = (title or Path(source).stem).encode('ascii', 'replace')[:32].ljust(32, b'\0')
    header = bytearray(YF4_HEADER_BYTES)
    struct.pack_into('<4I', header, 0, YF4_MAGIC, 1, YF4_HEADER_BYTES, YF4_PAYLOAD_BYTES)
    header[16:48] = digest
    header[48:80] = label
    header[MIPU_BLOCK_OFFSET:MIPU_BLOCK_OFFSET + MIPU_BLOCK_BYTES] = mipu_blob
    header[HSL_BLOCK_OFFSET:HSL_BLOCK_OFFSET + HSL_BLOCK_BYTES] = hs01_blob
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(bytes(header) + payload)
    return dict(source=str(source), output=str(out_path), source_size=size,
                bytes=YF4_FILE_BYTES, payload_sha256=digest.hex(), mipu=mipu, hs01=hs01)


def build_yf4_file(cube_path, out_path, title=None):
    """Convert a .cube file to a 64 MiB + 512 B .YF4 file ready for A:\\Z30\\LUT\\."""
    text = Path(cube_path).read_text(encoding='utf-8-sig')
    return build_yf4_from_cube_text(text, out_path, title=title or Path(cube_path).stem, source=str(cube_path))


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
    """Keep the parameters what the hardware can take: curves in [0, 1] and rising,
    matrix diagonals >= 0.15, chroma gains in [0, 2.5]."""
    import numpy as np
    p = params.copy()
    p[:6] = np.clip(p[:6], -0.85, 0.85)
    for r, (i, j) in enumerate(((0, 1), (2, 3), (4, 5))):
        excess = 0.15 - (1.0 - p[i] - p[j])
        if excess > 0:
            p[i] -= excess / 2
            p[j] -= excess / 2
    for ch in range(3):
        k = slice(6 + 17 * ch, 6 + 17 * (ch + 1))
        p[k] = np.maximum.accumulate(np.clip(p[k], 0.0, 1.0))
    p[57:62] = np.clip(p[57:62], 0.0, 2.5)
    return p


def compile_grid65_to_mipu(grid65_u16, iterations=40):
    """Compile a (65, 65, 65, 3) uint16 3D LUT into EXPEED 6 MIPU hardware tables.

    Starts from compile_grid65_to_mipu_legacy (curves along the grey diagonal, a pattern
    search for the matrix, closed-form chroma gains) and refines all 62 parameters together
    with Levenberg-Marquardt on the perceptual error: Lab differences between the hardware
    model (_mipu_forward) and the LUT at its 17^3 nodes, weighted by photo_weight, plus a
    light curvature penalty on the curves. Projected onto what the hardware takes after
    every step; the legacy result is kept when the refinement does not lower the error.
    """
    import numpy as np
    legacy = compile_grid65_to_mipu_legacy(grid65_u16)
    if legacy['flags'] & MIPU_FLAG_BW:
        return legacy
    xs = np.linspace(0.0, 1.0, 17)
    B, G, R = np.meshgrid(xs, xs, xs, indexing='ij')
    rgb_in = np.stack((R, G, B), axis=-1).reshape(-1, 3)
    rgb_lin = np.power(rgb_in, 2.2)
    target = _srgb_to_lab(grid65_u16[::4, ::4, ::4].astype(np.float64).reshape(-1, 3) / 65535.0)
    sw = np.sqrt(photo_weight(rgb_in) / np.mean(photo_weight(rgb_in)))[:, None]
    smooth = 0.5

    def residuals(p):
        tones = p[6:57].reshape(3, 17)
        pred = _srgb_to_lab(_mipu_forward(rgb_lin, tones, list(p[:6]), list(p[57:62])))
        bend = (tones[:, 2:] - 2 * tones[:, 1:-1] + tones[:, :-2]).ravel() * (100.0 * smooth)
        return np.concatenate((((pred - target) * sw).ravel(), bend))

    def cost(p):
        r = residuals(p)
        return float(r @ r)

    start = _project(_mipu_params(legacy))
    p, c, lam = start, cost(start), 1e-3
    eps = 1e-4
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
    refined = _mipu_quantize(p)
    return refined if cost(_project(_mipu_params(refined))) < cost(start) else legacy


def _mipu_forward_hsl(rgb_lin, tones_f, cmat_6, y2c_5, sectors_q8, gamma=2.2):
    """Forward simulation of EXPEED 6 MIPU 4-stage pipeline: CMAT -> TONE -> 32-sector HSL -> Y2C."""
    import numpy as np
    a01, a02, a10, a12, a20, a21 = cmat_6
    M = np.array([
        [1.0 - a01 - a02, a01, a02],
        [a10, 1.0 - a10 - a12, a12],
        [a20, a21, 1.0 - a20 - a21],
    ], dtype=np.float64)
    cm = np.clip(np.einsum('ij,...j->...i', M, rgb_lin), 0.0, 1.0)
    gam = np.power(cm, 1.0 / gamma) * 16.0
    out = np.empty_like(rgb_lin)
    for ch in range(3):
        lo = np.minimum(15, gam[..., ch].astype(np.int32))
        fr = gam[..., ch] - lo
        out[..., ch] = tones_f[ch, lo] * (1.0 - fr) + tones_f[ch, lo + 1] * fr
    y = 0.299 * out[..., 0] + 0.587 * out[..., 1] + 0.114 * out[..., 2]
    cb = -0.168736 * out[..., 0] - 0.331264 * out[..., 1] + 0.5 * out[..., 2]
    cr = 0.5 * out[..., 0] - 0.418688 * out[..., 1] - 0.081312 * out[..., 2]

    sec = np.asarray(sectors_q8, dtype=np.float64) / 256.0
    ang = np.arctan2(cr, cb) % (2.0 * np.pi)
    hf = ang * (HSL_SECTORS / (2.0 * np.pi))
    h0 = np.floor(hf).astype(np.int32) % HSL_SECTORS
    h1 = (h0 + 1) % HSL_SECTORS
    fr = hf - np.floor(hf)
    a = sec[h0, 0] * (1.0 - fr) + sec[h1, 0] * fr
    b = sec[h0, 1] * (1.0 - fr) + sec[h1, 1] * fr
    e = sec[h0, 2] * (1.0 - fr) + sec[h1, 2] * fr
    f = sec[h0, 3] * (1.0 - fr) + sec[h1, 3] * fr
    y2 = y + e * cb + f * cr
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
    w = w / np.mean(w)
    sw = np.sqrt(w)

    p = _mipu_params(compiled)
    cmat_6, tones_f, y2c_5 = list(p[:6]), p[6:57].reshape(3, 17), list(p[57:62])
    base_pred = _mipu_forward(rgb_lin, tones_f, cmat_6, y2c_5)
    base_cost = float(np.sum(((_srgb_to_lab(base_pred) - tgt_lab) * sw[:, None]) ** 2))

    # Intermediate RGB after CMAT + TONE_LUT
    a01, a02, a10, a12, a20, a21 = cmat_6
    M = np.array([
        [1.0 - a01 - a02, a01, a02],
        [a10, 1.0 - a10 - a12, a12],
        [a20, a21, 1.0 - a20 - a21],
    ], dtype=np.float64)
    cm = np.clip(rgb_lin @ M.T, 0.0, 1.0)
    gam = np.power(cm, 1.0 / 2.2) * 16.0
    out = np.empty_like(rgb_lin)
    for ch in range(3):
        lo = np.minimum(15, gam[..., ch].astype(np.int32))
        fr = gam[..., ch] - lo
        out[..., ch] = tones_f[ch, lo] * (1.0 - fr) + tones_f[ch, lo + 1] * fr

    y = 0.299 * out[:, 0] + 0.587 * out[:, 1] + 0.114 * out[:, 2]
    cb = -0.168736 * out[:, 0] - 0.331264 * out[:, 1] + 0.5 * out[:, 2]
    cr = 0.5 * out[:, 0] - 0.418688 * out[:, 1] - 0.081312 * out[:, 2]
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
    reg_s, reg_id = 2.0, 0.15
    H_ab = A_ab.T @ A_ab + np.block([[reg_s * S + reg_id * I32, Z32], [Z32, reg_s * S + reg_id * I32]])
    rhs_ab = A_ab.T @ b_ab + np.concatenate([np.full(HSL_SECTORS, reg_id), np.zeros(HSL_SECTORS)])
    sol_ab = np.linalg.solve(H_ab, rhs_ab)
    a_32 = np.clip(sol_ab[:HSL_SECTORS], 0.25, 2.0)
    b_32 = np.clip(sol_ab[HSL_SECTORS:], -1.0, 1.0)

    A_ef = np.hstack([Phi * (cb * sw)[:, None], Phi * (cr * sw)[:, None]])
    b_ef = (yt - y) * sw
    reg_ef_s, reg_ef_0 = 3.0, 0.5
    H_ef = A_ef.T @ A_ef + np.block([[reg_ef_s * S + reg_ef_0 * I32, Z32], [Z32, reg_ef_s * S + reg_ef_0 * I32]])
    sol_ef = np.linalg.solve(H_ef, A_ef.T @ b_ef)
    e_32 = np.clip(sol_ef[:HSL_SECTORS], -0.75, 0.75)
    f_32 = np.clip(sol_ef[HSL_SECTORS:], -0.75, 0.75)

    sectors = [
        (
            max(64, min(512, int(round(float(a_32[k]) * 256.0)))),
            max(-256, min(256, int(round(float(b_32[k]) * 256.0)))),
            max(-192, min(192, int(round(float(e_32[k]) * 256.0)))),
            max(-192, min(192, int(round(float(f_32[k]) * 256.0)))),
        )
        for k in range(HSL_SECTORS)
    ]

    hsl_pred = _mipu_forward_hsl(rgb_lin, tones_f, cmat_6, y2c_5, sectors)
    hsl_cost = float(np.sum(((_srgb_to_lab(hsl_pred) - tgt_lab) * sw[:, None]) ** 2))
    if hsl_cost < base_cost * 0.98:
        return dict(flags=HSL_FLAG_VALID, sectors=sectors)
    return dict(flags=0, sectors=identity)
