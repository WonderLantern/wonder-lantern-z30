# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Host reader/writer for the unified camera settings file (Z30/WL.CFG).

Binary layout (little-endian):
  Header (8 bytes):
    +0: uint32 magic = 0x46434C57 ('WLCF')
    +4: uint32 count (0..MAX_RECORDS)
  Records (count * 24 bytes):
    +0:  uint32 tag   (4-byte feature magic, e.g. 'WLS1', 'WLZ1', 'WIM2')
    +4:  uint32 w0
    +8:  uint32 w1
    +12: uint32 w2
    +16: uint32 w3
    +20: uint32 check = ~(tag ^ w0 ^ w1 ^ w2 ^ w3) & 0xFFFFFFFF
"""
from pathlib import Path
import struct

CFG_REL_PATH = Path('Z30') / 'WL.CFG'
CFG_CAMERA_PATH = 'A:\\Z30\\WL.CFG'
CFG_FALLBACK_PATH = 'A:\\WL.CFG'

MAGIC = 0x46434C57  # 'WLCF'
HEADER_STRUCT = struct.Struct('<2I')
RECORD_STRUCT = struct.Struct('<6I')
HEADER_BYTES = HEADER_STRUCT.size
RECORD_BYTES = RECORD_STRUCT.size
MAX_RECORDS = 64
MAX_BYTES = HEADER_BYTES + MAX_RECORDS * RECORD_BYTES
BUF_BYTES = 1600  # >= MAX_BYTES + 1, 64-byte aligned

KNOWN_TAGS = {
    0x31534C57: 'shutter-sound',
    0x32534C57: 'soft-focus',
    0x314B4C57: 'skin-soften',
    0x32464C57: 'face-v2',
    0x32424C57: 'bird-v1',
    0x33424C57: 'bird-v1 (Flow)',
    0x31414257: 'bird-v1 (AF area)',
    0x31464D57: 'mf-assist',  # WMF1
    0x31454157: 'af-enhance',  # WAE1
    0x31544157: 'af-tracker',
    0x31444957: 'iso-double-click',
    0x314C564C: 'level-type-a',
    0x3150454E: 'net-priority',
    0x314D4E52: 'red-night',
    0x31534443: 'custom-disp',
    0x474C4C57: 'diagnostics',
    0x32414C57: 'aspect-profiles',
    0x33475957: 'gyro-evr',
    0x314E4C57: 'nef-menu',
    0x31434657: 'af-frame-colour',
    0x31544457: 'date-stamp',
    0x31464C57: 'film-grain',
    0x4B464C57: 'fn-zebra',
    0x324D4957: 'imenu-page2',
    0x314D4957: 'imenu-page2 (page 1)',
    0x314C5057: 'photo-lut (v1)',
    0x324C5057: 'photo-lut',
    0x314C4657: 'fast-lut',
    0x31504E57: 'cloud-color',
    0x314C4357: 'color-mode',
    0x315A4C57: 'photo-zebra',
    0x31564C57: 'portrait-ui',
    0x31544C57: '3d-tracking',
    0x31424C57: 'bitrate-slowmo-uncap',
    0x31574C57: 'wireless-research',
    0x31435057: 'pre-capture',
    0x31504C57: 'live-photo',
    0x31484C57: 'subject-shield',
    0x31524C57: 'track-recover',
    0x314A4C57: 'af-jump-confirm',
    0x31514857: 'oversampled-1080p',
    0x314D5457: 'tone-mode',
    0x304C4D57: 'mode-look-memory (WML0)',
    0x314C4D57: 'mode-look-memory (WML1)',
    0x324C4D57: 'mode-look-memory (WML2)',
}


def record_checksum(tag, w0, w1, w2, w3):
    return (~(tag ^ w0 ^ w1 ^ w2 ^ w3)) & 0xFFFFFFFF


def pack_config(records):
    """Pack {tag: (w0, w1, w2, w3)} into the unified Z30/WL.CFG binary format."""
    if len(records) > MAX_RECORDS:
        raise ValueError(f'Too many config records: {len(records)} > {MAX_RECORDS}')
    parts = [HEADER_STRUCT.pack(MAGIC, len(records))]
    for tag, words in records.items():
        if len(words) != 4:
            raise ValueError(f'Record {tag:#x} must have 4 uint32 words')
        w0, w1, w2, w3 = (int(w) & 0xFFFFFFFF for w in words)
        tag_u32 = int(tag) & 0xFFFFFFFF
        parts.append(RECORD_STRUCT.pack(tag_u32, w0, w1, w2, w3, record_checksum(tag_u32, w0, w1, w2, w3)))
    return b''.join(parts)


def unpack_config(data):
    """Unpack Z30/WL.CFG bytes into {tag: (w0, w1, w2, w3)}; raises ValueError if invalid."""
    if len(data) < HEADER_BYTES:
        raise ValueError('Config file shorter than header')
    magic, count = HEADER_STRUCT.unpack_from(data, 0)
    if magic != MAGIC:
        raise ValueError(f'Unexpected config magic: {magic:#010x}')
    if count > MAX_RECORDS:
        raise ValueError(f'Config record count out of range: {count}')
    expected = HEADER_BYTES + count * RECORD_BYTES
    if len(data) != expected:
        raise ValueError(f'Config size mismatch: got {len(data)}, expected {expected}')
    out = {}
    for idx in range(count):
        tag, w0, w1, w2, w3, chk = RECORD_STRUCT.unpack_from(data, HEADER_BYTES + idx * RECORD_BYTES)
        if chk != record_checksum(tag, w0, w1, w2, w3):
            raise ValueError(f'Checksum mismatch for tag {tag:#010x}')
        out[tag] = (w0, w1, w2, w3)
    return out
