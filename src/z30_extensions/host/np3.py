# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Nikon NP3 (Picture Control / Flexible Color) parser and sRGB 3D grid evaluator.

Parses NCP\\0 TLV containers (versions 0300 and 0310, with or without 257-point
master tone curve, 1-byte or 2-byte parameter records) and evaluates the
per-pixel color operators onto a (65, 65, 65, 3) uint16 sRGB LUT grid ready for
EXPEED 6 MIPU compilation (512 B lightweight ISP-only .YF4) or full 64 MiB .YF4.
"""
from pathlib import Path
import math
import struct

NP3_MAGIC = b'NCP\x00'
NP3_MAX_BYTES = 8 * 1024 * 1024
SUPPORTED_VERSIONS = frozenset({'0300', '0310'})

TAG_CURVE = 0x00000002
TAG_VERSION = 0x00000100
TAG_NAME = 0x00000200
TAG_BASE = 0x00000300
TAG_NOTE = 0x00010100

CURVE_BLOCK_LEN = 578
CURVE_DATA_OFFSET = 64
CURVE_POINTS = 257
CURVE_MAX = 32767.0

# Internal NP3 base ID -> PTP base index -> display name
# Note: 0x0020 (32) is Nikon's Flexible Color (ZeroFC) low-contrast base, NOT Vivid (0x00C3=195);
# on Z30 it pairs best with Flat (平面) or Neutral (自然).
BASE_ID_TO_PTP = {1: 1, 962: 2, 195: 3, 32: 0, 1613: 4, 1158: 5, 1223: 6, 654: 7}
BASE_NAMES = {
    0: 'Flexible (Standard)',
    1: 'Standard',
    2: 'Neutral',
    3: 'Vivid',
    4: 'Monochrome',
    5: 'Portrait',
    6: 'Landscape',
    7: 'Flat',
}

BLENDER_BANDS = ('Red', 'Orange', 'Yellow', 'Green', 'Aqua', 'Blue', 'Purple', 'Magenta')
BLENDER_CENTERS_DEG = (0.0, 30.0, 60.0, 120.0, 180.0, 240.0, 280.0, 320.0)
GRADING_ZONES = ('shadow', 'midtone', 'highlight')

# Direct-ISP RGB65 compiler is calibrated against Z30 Standard Picture Control
# (ROM B16_0 / A6_0), so no Flat chroma pre-boost is needed.
FLAT_CHROMA_COMP = 1.0

# Signed 1-byte parameter tags: (tag, name, lo, hi)
_I8_FIELDS = (
    (0x00000600, 'sharpening', -12, 36),
    (0x00000700, 'clarity', -20, 20),
    (0x00000800, 'contrast', -12, 12),
    (0x00000900, 'brightness', -6, 6),
    (0x00000A00, 'saturation', -12, 12),
    (0x00000B00, 'hue', -12, 12),
    (0x00001600, 'mid_range_sharpening', -20, 20),
    (0x00001900, 'fc_contrast', -100, 100),
    (0x00001A00, 'fc_highlights', -100, 100),
    (0x00001B00, 'fc_shadows', -100, 100),
    (0x00001C00, 'fc_white_level', -100, 100),
    (0x00001D00, 'fc_black_level', -100, 100),
    (0x00001E00, 'fc_saturation', -100, 100),
)

_U8_FIELDS = (
    (0x00000C00, 'filter_effects', 0, 4),
    (0x00000D00, 'toning', 0, 9),
    (0x00000E00, 'toning_density', 0, 28),
)

# Monochrome filter RGB weights: None, Yellow, Orange, Red, Green
_FILTER_WEIGHTS = {
    0: (0.299, 0.587, 0.114),
    1: (0.42, 0.53, 0.05),
    2: (0.60, 0.37, 0.03),
    3: (0.78, 0.20, 0.02),
    4: (0.18, 0.72, 0.10),
}

# Monochrome toning tint hues (RGB target tint for midtones)
_TONING_TINTS = {
    1: (1.00, 0.84, 0.64),  # Sepia
    2: (0.68, 0.84, 1.00),  # Cyanotype
    3: (1.00, 0.70, 0.70),  # Red
    4: (1.00, 0.96, 0.66),  # Yellow
    5: (0.72, 1.00, 0.74),  # Green
    6: (0.66, 0.96, 0.92),  # Blue-green
    7: (0.70, 0.80, 1.00),  # Blue
    8: (0.80, 0.72, 1.00),  # Purple-blue
    9: (1.00, 0.72, 0.88),  # Red-purple
}


def _clamp(v, lo, hi):
    return lo if v < lo else (hi if v > hi else v)


def _decode_i8(raw, lo, hi):
    if not raw:
        return None
    b = raw[0]
    if b in (0x00, 0x01, 0xFF):
        return None
    return _clamp(b - 128, lo, hi)


def _decode_u8(raw, lo, hi):
    if not raw:
        return 0
    b = raw[0]
    if b in (0x00, 0xFF):
        return 0
    return _clamp(max(0, b - 128), lo, hi)


def _decode_base(raw):
    if len(raw) < 2:
        return None, None, 'Unknown'
    ident = struct.unpack_from('>H', raw, 0)[0]
    if 2049 <= ident <= 2068:
        ptp = ident - 1948
        return ident, ptp, f'Creative #{ptp - 100}'
    ptp = BASE_ID_TO_PTP.get(ident)
    return ident, ptp, BASE_NAMES.get(ptp, 'Unknown') if ptp is not None else 'Unknown'


def _decode_blender(raw):
    bands = []
    for i, name in enumerate(BLENDER_BANDS):
        o = i * 3
        if o + 2 >= len(raw):
            bands.append(dict(band=name, hue=0, chroma=0, brightness=0))
        else:
            bands.append(dict(
                band=name,
                hue=_clamp(raw[o] - 128, -100, 100),
                chroma=_clamp(raw[o + 1] - 128, -100, 100),
                brightness=_clamp(raw[o + 2] - 128, -100, 100),
            ))
    return bands


def _decode_grading(raw):
    zones = []
    for i, name in enumerate(GRADING_ZONES):
        o = i * 4
        if o + 3 >= len(raw):
            zones.append(dict(zone=name, hue=0, chroma=0, brightness=0))
        else:
            hue = ((raw[o] & 0x0F) << 8) | raw[o + 1]
            zones.append(dict(
                zone=name,
                hue=_clamp(hue, 0, 359),
                chroma=_clamp(raw[o + 2] - 128, 0, 100),
                brightness=_clamp(raw[o + 3] - 128, -100, 100),
            ))
    blending = _clamp(raw[16] - 128, 0, 100) if len(raw) >= 17 else 50
    balance = _clamp(raw[18] - 128, -100, 100) if len(raw) >= 19 else 0
    return dict(zones=zones, blending=blending, balance=balance)


def _decode_curve(raw):
    if len(raw) != CURVE_BLOCK_LEN:
        raise ValueError(f'NP3 tone curve is {len(raw)} bytes, expected {CURVE_BLOCK_LEN}')
    samples = struct.unpack_from(f'>{CURVE_POINTS}H', raw, CURVE_DATA_OFFSET)
    return [min(1.0, max(0.0, s / CURVE_MAX)) for s in samples]


def parse_np3_bytes(data):
    """Parse raw .NP3 bytes into a structured recipe dict."""
    if not data:
        raise ValueError('Empty NP3 file')
    if len(data) > NP3_MAX_BYTES:
        raise ValueError(f'NP3 file exceeds {NP3_MAX_BYTES} bytes')
    if data[:4] != NP3_MAGIC:
        raise ValueError('Not an NP3 container (missing NCP\\0 magic)')

    records = {}
    offset = 4
    total = len(data)
    terminated = False
    while offset < total:
        rem = total - offset
        if rem == 4 and data[offset:offset + 4] == b'\x00\x00\x00\x00':
            terminated = True
            offset += 4
            break
        if rem < 8:
            raise ValueError(f'Truncated NP3 record header at offset {offset}')
        tag, length = struct.unpack_from('>II', data, offset)
        offset += 8
        if tag == 0:
            if length != 0:
                raise ValueError('NP3 terminator carries a non-zero length')
            terminated = True
            break
        if offset + length > total:
            raise ValueError(f'NP3 record 0x{tag:08X} overruns file')
        if tag in records:
            raise ValueError(f'Duplicate NP3 tag 0x{tag:08X}')
        records[tag] = data[offset:offset + length]
        offset += length

    if not terminated:
        raise ValueError('Missing NP3 4-byte zero terminator')
    if TAG_VERSION not in records:
        raise ValueError('Missing NP3 version record (0x00000100)')
    version = records[TAG_VERSION].split(b'\x00', 1)[0].decode('ascii', 'replace').strip()
    if version not in SUPPORTED_VERSIONS:
        raise ValueError(f'Unsupported NP3 version: {version!r}')

    name = 'Custom'
    if TAG_NAME in records:
        raw_name = records[TAG_NAME].split(b'\x00', 1)[0].decode('ascii', 'replace').strip()
        if raw_name:
            name = raw_name

    internal_base, ptp_base, base_name = _decode_base(records.get(TAG_BASE, b''))

    params = {}
    for tag, field, lo, hi in _I8_FIELDS:
        params[field] = _decode_i8(records[tag], lo, hi) if tag in records else None
    for tag, field, lo, hi in _U8_FIELDS:
        params[field] = _decode_u8(records[tag], lo, hi) if tag in records else 0

    toning_raw = records[0x00000D00][0] if (0x00000D00 in records and records[0x00000D00]) else 0
    monochrome = (ptp_base == 4) or (129 <= toning_raw <= 136)

    color_blender = _decode_blender(records[0x00001F00]) if 0x00001F00 in records else None
    color_grading = _decode_grading(records[0x00002000]) if 0x00002000 in records else None
    tone_curve = _decode_curve(records[TAG_CURVE]) if TAG_CURVE in records else None

    author_note = ''
    if TAG_NOTE in records:
        author_note = records[TAG_NOTE].split(b'\x00', 1)[0].decode('utf-8', 'replace').strip()

    return dict(
        version=version,
        name=name,
        internal_base=internal_base,
        ptp_base=ptp_base,
        base_name=base_name,
        monochrome=monochrome,
        params=params,
        color_blender=color_blender,
        color_grading=color_grading,
        tone_curve=tone_curve,
        author_note=author_note,
        size_bytes=len(data),
    )


def read_np3(path):
    """Read and parse an .NP3 file from disk."""
    return parse_np3_bytes(Path(path).read_bytes())


def inspect_np3(path):
    """Return a concise UI-friendly summary dict for an .NP3 file."""
    p = Path(path)
    recipe = read_np3(p)
    pr = recipe['params']
    return dict(
        path=str(p),
        file_name=p.name,
        name=recipe['name'],
        version=recipe['version'],
        base_name=recipe['base_name'],
        ptp_base=recipe['ptp_base'],
        monochrome=recipe['monochrome'],
        has_curve=recipe['tone_curve'] is not None,
        sharpening=pr['sharpening'],
        mid_range_sharpening=pr['mid_range_sharpening'],
        clarity=pr['clarity'],
        size_bytes=recipe['size_bytes'],
    )


def _rgb_to_hsv(rgb):
    import numpy as np
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    df = mx - mn
    h = np.zeros_like(mx)
    nz = df > 1e-7
    mr = nz & (mx == r)
    mg = nz & (~mr) & (mx == g)
    mb = nz & (~mr) & (~mg)
    h[mr] = (60.0 * ((g[mr] - b[mr]) / df[mr])) % 360.0
    h[mg] = (60.0 * ((b[mg] - r[mg]) / df[mg]) + 120.0) % 360.0
    h[mb] = (60.0 * ((r[mb] - g[mb]) / df[mb]) + 240.0) % 360.0
    s = np.where(mx > 1e-7, df / np.maximum(mx, 1e-7), 0.0)
    return h, s, mx


def _hsv_to_rgb(h, s, v):
    import numpy as np
    h6 = (h % 360.0) / 60.0
    c = v * s
    x = c * (1.0 - np.abs((h6 % 2.0) - 1.0))
    m = v - c
    i = np.floor(h6).astype(np.int32) % 6
    r = np.select([i == 0, i == 1, i == 2, i == 3, i == 4, i == 5], [c, x, 0.0, 0.0, x, c]) + m
    g = np.select([i == 0, i == 1, i == 2, i == 3, i == 4, i == 5], [x, c, c, x, 0.0, 0.0]) + m
    b = np.select([i == 0, i == 1, i == 2, i == 3, i == 4, i == 5], [0.0, 0.0, x, c, c, x]) + m
    return np.stack((r, g, b), axis=-1)


def _apply_luma_scale(rgb, y_in, y_out):
    """Apply a luma curve y_in -> y_out while preserving hue and preventing highlight clipping."""
    import numpy as np
    ratio = np.where(y_in > 1e-5, y_out / np.maximum(y_in, 1e-5), 1.0)
    # Blend toward additive lift near pure black so black-level lift stays neutral.
    add_lift = y_out - y_in
    k = np.clip(y_in / 0.06, 0.0, 1.0)[..., None]
    scaled = rgb * ratio[..., None]
    lifted = rgb + add_lift[..., None]
    return np.clip(k * scaled + (1.0 - k) * lifted, 0.0, 1.0)


def evaluate_np3_rgb(rgb_in, recipe):
    """Evaluate an NP3 recipe on an array of sRGB values (..., 3) in [0, 1].

    Follows Nikon NX Studio's Flexible Color internal stage order (calibrated by
    YCX81/lut-to-np3, with 0x2000 zones verified empirically on 260 real recipes
    as shadow -> midtone -> highlight):
      1. 3-zone Color Grading (shadow / midtone / highlight + balance & blending)
      2. Global Saturation & Hue (fc_saturation + legacy saturation/hue)
      3. 8-band Color Blender (per-hue hue / chroma / brightness)
      4. Flexible Color tonal shaping + legacy brightness/contrast + 257-pt Tone Curve
      5. Monochrome / filter_effects / toning (when monochrome is active)
    """
    import numpy as np
    rgb = np.clip(np.asarray(rgb_in, dtype=np.float64), 0.0, 1.0).copy()
    pr = recipe['params']

    # [1] 3-zone Color Grading (shadow / midtone / highlight + blending & balance)
    # Runs before saturation, blender, and tone curve so lifted blacks / film fade curves
    # do not shift shadow pixels into the midtone grading mask.
    grading = recipe.get('color_grading')
    if grading and any((z['chroma'] or z['brightness']) for z in grading['zones']):
        y = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
        # Higher balance expands the highlight zone (lower pivot) per NX Studio spec.
        pivot = 0.5 - (grading['balance'] / 100.0) * 0.25
        blend_w = 0.15 + (grading['blending'] / 100.0) * 0.35
        w_sh = np.clip((pivot - y) / max(pivot, 1e-4), 0.0, 1.0)
        w_sh = np.power(w_sh, 1.0 / (0.6 + blend_w))
        w_hi = np.clip((y - pivot) / max(1.0 - pivot, 1e-4), 0.0, 1.0)
        w_hi = np.power(w_hi, 1.0 / (0.6 + blend_w))
        w_mid = np.clip(1.0 - 0.75 * (w_sh + w_hi), 0.0, 1.0)
        zone_weights = (w_sh, w_mid, w_hi)
        tint_sum = np.zeros_like(rgb)
        luma_shift = np.zeros_like(y)
        for z, wz in zip(grading['zones'], zone_weights):
            if z['chroma']:
                ang = math.radians(z['hue'])
                # Unit-chroma RGB tint at hue angle (zero-sum so luma stays neutral)
                tr = math.cos(ang)
                tg = math.cos(ang - 2.0 * math.pi / 3.0)
                tb = math.cos(ang + 2.0 * math.pi / 3.0)
                strength = (z['chroma'] / 100.0) * 0.18
                tint_sum[..., 0] += wz * tr * strength
                tint_sum[..., 1] += wz * tg * strength
                tint_sum[..., 2] += wz * tb * strength
            if z['brightness']:
                luma_shift += wz * (z['brightness'] / 100.0) * 0.045
        # Soft rolloff at pure black/white so grading doesn't hard-clip endpoints
        end_roll = 4.0 * y * (1.0 - y)
        rgb = np.clip(rgb + tint_sum * (0.25 + 0.75 * end_roll)[..., None] + luma_shift[..., None], 0.0, 1.0)

    # [2] Global Saturation & Hue (BT.601 luma-preserving chroma scale)
    sat = pr.get('saturation') or 0
    fc_sat = pr.get('fc_saturation') or 0
    base_comp = FLAT_CHROMA_COMP if (recipe.get('ptp_base') == 0 and not recipe.get('monochrome')) else 1.0
    sat_scale = (1.0 + sat * 0.032) * (1.0 + (fc_sat / 100.0) * 0.65) * base_comp
    if fc_sat <= -100:
        sat_scale = 0.0   # an explicit -100 removes colour; the 0.65 slope left up to 45 codes (#94)
    if abs(sat_scale - 1.0) > 1e-6:
        y = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2])[..., None]
        rgb = np.clip(y + (rgb - y) * sat_scale, 0.0, 1.0)
    hue_legacy = pr.get('hue') or 0
    if hue_legacy:
        h, s, v = _rgb_to_hsv(rgb)
        rgb = np.clip(_hsv_to_rgb(h + hue_legacy * 0.5, s, v), 0.0, 1.0)

    # [3] 8-band Color Blender (per-hue hue/chroma/brightness)
    blender = recipe.get('color_blender')
    if blender and any((b['hue'] or b['chroma'] or b['brightness']) for b in blender):
        h, s, v = _rgb_to_hsv(rgb)
        dh = np.zeros_like(h)
        ds = np.zeros_like(s)
        dv = np.zeros_like(v)
        n_bands = len(BLENDER_CENTERS_DEG)
        for i, b in enumerate(blender):
            if not (b['hue'] or b['chroma'] or b['brightness']):
                continue
            c0 = BLENDER_CENTERS_DEG[i]
            prev_c = BLENDER_CENTERS_DEG[(i - 1) % n_bands]
            next_c = BLENDER_CENTERS_DEG[(i + 1) % n_bands]
            span_lo = (c0 - prev_c) % 360.0
            span_hi = (next_c - c0) % 360.0
            diff = (h - c0 + 180.0) % 360.0 - 180.0
            w = np.where(
                diff >= 0.0,
                np.where(diff < span_hi, 0.5 * (1.0 + np.cos(np.pi * diff / span_hi)), 0.0),
                np.where(-diff < span_lo, 0.5 * (1.0 + np.cos(np.pi * (-diff) / span_lo)), 0.0),
            )
            dh += w * (b['hue'] / 100.0) * 30.0
            ds += w * (b['chroma'] / 100.0) * 0.65
            dv += w * (b['brightness'] / 100.0) * 0.12
        # Attenuate blender effect on near-neutral greys to keep neutral axis clean
        chroma_gate = np.clip(s / 0.12, 0.0, 1.0)
        h_new = (h + dh * chroma_gate) % 360.0
        s_new = np.clip(s * (1.0 + ds * chroma_gate), 0.0, 1.0)
        v_new = np.clip(v + dv * chroma_gate * v * (1.0 - 0.5 * v), 0.0, 1.0)
        rgb = np.clip(_hsv_to_rgb(h_new, s_new, v_new), 0.0, 1.0)

    if blender and len(blender) >= 8 and all(b['chroma'] <= -100 for b in blender[:8]):
        # Every band at chroma -100 is an explicit desaturation, not a tint (#94).
        y = (0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2])[..., None]
        rgb = np.repeat(np.clip(y, 0.0, 1.0), 3, axis=-1)

    # [4a] Flexible Color tonal shaping (black/white level, shadows, highlights, fc_contrast)
    fc_bl = pr.get('fc_black_level') or 0
    fc_wl = pr.get('fc_white_level') or 0
    fc_sh = pr.get('fc_shadows') or 0
    fc_hi = pr.get('fc_highlights') or 0
    fc_ct = pr.get('fc_contrast') or 0
    if any((fc_bl, fc_wl, fc_sh, fc_hi, fc_ct)):
        y = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
        y_out = y.copy()
        if fc_bl:
            w_bl = np.power(np.clip(1.0 - y / 0.45, 0.0, 1.0), 2.0)
            y_out = y_out + (fc_bl / 100.0) * 0.14 * w_bl
        if fc_wl:
            w_wl = np.power(np.clip((y - 0.55) / 0.45, 0.0, 1.0), 2.0)
            y_out = y_out + (fc_wl / 100.0) * 0.14 * w_wl
        if fc_sh:
            w_sh = np.exp(-0.5 * ((y - 0.22) / 0.18) ** 2) * (1.0 - y)
            y_out = y_out + (fc_sh / 100.0) * 0.22 * w_sh
        if fc_hi:
            w_hi = np.exp(-0.5 * ((y - 0.78) / 0.18) ** 2) * y
            y_out = y_out + (fc_hi / 100.0) * 0.22 * w_hi
        if fc_ct:
            s_term = np.sin(2.0 * np.pi * np.clip(y_out, 0.0, 1.0)) / (2.0 * np.pi)
            y_out = y_out - (fc_ct / 100.0) * 0.42 * s_term
        y_out = np.clip(y_out, 0.0, 1.0)
        rgb = _apply_luma_scale(rgb, y, y_out)

    # [4b] Legacy Picture Control brightness / contrast
    br = pr.get('brightness') or 0
    if br:
        rgb = np.clip(rgb + (br / 6.0) * 0.18, 0.0, 1.0)
    ct = pr.get('contrast') or 0
    if ct:
        slope = 1.0 + (ct / 12.0) * 0.45
        rgb = np.clip(0.5 + (rgb - 0.5) * slope, 0.0, 1.0)

    # [4c] 257-point master tone curve (exact, preserves non-zero black point & non-monotonicity)
    curve = recipe.get('tone_curve')
    if curve is not None:
        c_arr = np.asarray(curve, dtype=np.float64)
        pos = rgb * (CURVE_POINTS - 1)
        lo = np.minimum(CURVE_POINTS - 2, pos.astype(np.int32))
        fr = pos - lo
        rgb = np.clip(c_arr[lo] * (1.0 - fr) + c_arr[lo + 1] * fr, 0.0, 1.0)

    # [5] Monochrome conversion + filter_effects + toning
    if recipe.get('monochrome'):
        fw = _FILTER_WEIGHTS.get(pr.get('filter_effects', 0), _FILTER_WEIGHTS[0])
        mono = np.clip(fw[0] * rgb[..., 0] + fw[1] * rgb[..., 1] + fw[2] * rgb[..., 2], 0.0, 1.0)
        rgb = np.stack((mono, mono, mono), axis=-1)
        toning = pr.get('toning', 0)
        density = pr.get('toning_density', 0)
        if toning in _TONING_TINTS and density > 0:
            tint = np.asarray(_TONING_TINTS[toning], dtype=np.float64)
            alpha = min(1.0, density / 28.0) * 0.75
            mid = (4.0 * mono * (1.0 - mono))[..., None]
            tinted = rgb * (1.0 - alpha * mid) + (mono[..., None] * tint) * (alpha * mid)
            rgb = np.clip(tinted, 0.0, 1.0)

    return rgb


def evaluate_np3_grid65(recipe):
    """Evaluate an NP3 recipe onto a (65, 65, 65, 3) uint16 sRGB LUT grid."""
    import numpy as np
    xs = np.linspace(0.0, 1.0, 65)
    B, G, R = np.meshgrid(xs, xs, xs, indexing='ij')
    rgb_in = np.stack((R, G, B), axis=-1)
    out = evaluate_np3_rgb(rgb_in, recipe)
    return np.floor(np.clip(out, 0.0, 1.0) * 65535.0 + 0.5).astype(np.uint16)
