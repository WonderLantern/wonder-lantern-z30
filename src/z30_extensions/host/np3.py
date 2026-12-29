# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Nikon NP3 (Picture Control / Flexible Color) parser.

Parses NCP\\0 TLV containers (versions 0300 and 0310, with or without 257-point
master tone curve, 1-byte or 2-byte parameter records). Colour conversion is in cloud_np3/.
"""
from pathlib import Path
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
GRADING_ZONES = ('shadow', 'midtone', 'highlight')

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
    from .cloud_np3 import service
    return dict(
        unsupported=service.unsupported_reason(recipe),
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
