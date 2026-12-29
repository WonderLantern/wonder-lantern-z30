# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Generate 512-byte header-only .YF4 probe files for single-stage EXPEED 6 MIPU calibration.

Each probe perturbs exactly ONE stage of the 4-stage live-view/video MIPU pipeline
(CMAT, TONE_LUT, Y2C_GAIN, or 32-sector HS01) while keeping the other three stages at
identity. Because plut_scan_slots only reads the 512-byte header for live-view/video
preview, these 512-byte files work directly in A:\\Z30\\LUT\\LUTxx.YF4 without needing
a 64 MiB payload.

Usage:
  python tools/make_isp_cal_probes.py [--start-slot 10] [--out build/isp-cal/probes]
"""
import argparse
import json
import math
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions.host import photo_lut as hl  # noqa: E402

ID_CMAT = [1024, 0, 0, 0, 1024, 0, 0, 0, 1024]
ID_TONE = [round(4096 * i / 16) for i in range(17)]
ID_Y2C = [1024, 1024, 1024, 1024, 1024]
ID_HSL = dict(flags=0, sectors=[(256, 0, 0, 0)] * hl.HSL_SECTORS)


def _base_mp01(**overrides):
    d = dict(
        flags=hl.MIPU_FLAG_VALID,
        cmat=list(ID_CMAT),
        tone_r=list(ID_TONE),
        tone_g=list(ID_TONE),
        tone_b=list(ID_TONE),
        y2c=list(ID_Y2C),
    )
    d.update(overrides)
    return d


def build_probes():
    """Return list of (name, description, mp01_dict, hs01_dict)."""
    # 1. CMAT only: cyclic asymmetric +0.20 off-diagonal (row sums strictly 1024 -> neutral grey preserved)
    cmat_probe = _base_mp01(cmat=[
        819, 205, 0,
        0, 819, 205,
        205, 0, 819,
    ])

    # 2. TONE_LUT only: distinct gamma curves on R (brighten), G (identity), B (darken)
    tone_r = [round(4096 * ((i / 16.0) ** 0.75)) for i in range(17)]
    tone_b = [round(4096 * ((i / 16.0) ** 1.40)) for i in range(17)]
    tone_probe = _base_mp01(tone_r=tone_r, tone_g=list(ID_TONE), tone_b=tone_b)

    # 3. Y2C_GAIN low: flat 0.5x chroma across all luma
    y2c_lo_probe = _base_mp01(y2c=[512] * 5)

    # 4. Y2C_GAIN high: flat 1.5x chroma across all luma
    y2c_hi_probe = _base_mp01(y2c=[1536] * 5)

    # 5. HS01 uniform hue rotation: +25.5 deg (cos=231/256, sin=110/256)
    hsl_rot = dict(flags=hl.HSL_FLAG_VALID, sectors=[(231, 110, 0, 0)] * hl.HSL_SECTORS)

    # 6. HS01 sector-encoded saturation: cos(theta) + 0.375*sin(2*theta) breaks mirror symmetry
    #    so one capture uniquely identifies BOTH sector-0 origin angle AND CW/CCW direction.
    sec_sectors = []
    for k in range(hl.HSL_SECTORS):
        th = 2.0 * math.pi * k / hl.HSL_SECTORS
        scale = 1.0 + 0.40 * math.cos(th) + 0.15 * math.sin(2.0 * th)
        sec_sectors.append((max(64, min(512, round(256 * scale))), 0, 0, 0))
    hsl_sec = dict(flags=hl.HSL_FLAG_VALID, sectors=sec_sectors)

    # 7. HS01 uniform chroma-to-luma coupling: E = +100, F = 0
    hsl_ef = dict(flags=hl.HSL_FLAG_VALID, sectors=[(256, 0, 100, 0)] * hl.HSL_SECTORS)

    return [
        ('CAL_CMAT', 'CMAT only: cyclic +0.20 (G->R, B->G, R->B)', cmat_probe, ID_HSL),
        ('CAL_TONE', 'TONE only: R^0.75, G^1.0, B^1.40', tone_probe, ID_HSL),
        ('CAL_Y2C_LO', 'Y2C only: flat 0.5x chroma', y2c_lo_probe, ID_HSL),
        ('CAL_Y2C_HI', 'Y2C only: flat 1.5x chroma', y2c_hi_probe, ID_HSL),
        ('CAL_HSL_ROT', 'HS01 only: uniform +25.5 deg rotation (A=231, B=+110)', _base_mp01(), hsl_rot),
        ('CAL_HSL_SEC', 'HS01 only: asymmetric 32-sector saturation wave', _base_mp01(), hsl_sec),
        ('CAL_HSL_EF', 'HS01 only: uniform E=+100, F=0 chroma-to-luma', _base_mp01(), hsl_ef),
    ]


def pack_probe_header(title, mp01, hs01):
    header = bytearray(hl.YF4_HEADER_BYTES)
    struct.pack_into('<4I', header, 0, hl.YF4_MAGIC, 1, hl.YF4_HEADER_BYTES, hl.YF4_PAYLOAD_BYTES)
    header[48:80] = title.encode('ascii', 'replace')[:32].ljust(32, b'\0')
    header[hl.MIPU_BLOCK_OFFSET:hl.MIPU_BLOCK_OFFSET + hl.MIPU_BLOCK_BYTES] = hl.pack_mipu_block(mp01)
    header[hl.HSL_BLOCK_OFFSET:hl.HSL_BLOCK_OFFSET + hl.HSL_BLOCK_BYTES] = hl.pack_hs01_block(hs01)
    return bytes(header)


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--start-slot', type=int, default=10, help='First LUT slot number (default: 10 -> LUT10..LUT16)')
    p.add_argument('--out', type=Path, default=ROOT / 'build' / 'isp-cal' / 'probes')
    a = p.parse_args()

    probes = build_probes()
    if a.start_slot < 1 or a.start_slot + len(probes) - 1 > hl.LUT_SLOTS:
        raise SystemExit(f'start-slot {a.start_slot} with {len(probes)} probes exceeds 1..{hl.LUT_SLOTS}')

    a.out.mkdir(parents=True, exist_ok=True)
    manifest = []
    for idx, (name, desc, mp01, hs01) in enumerate(probes):
        slot = a.start_slot + idx
        fname = hl.slot_filename(slot)
        blob = pack_probe_header(name, mp01, hs01)
        assert len(blob) == hl.YF4_HEADER_BYTES
        (a.out / fname).write_bytes(blob)
        manifest.append(dict(slot=slot, filename=fname, name=name, description=desc, mp01=mp01, hs01=hs01))
        print(f'  slot {slot:02d} -> {a.out / fname} ({len(blob)} B)  {name}: {desc}')

    (a.out / 'probes.json').write_text(json.dumps(manifest, indent=2))
    print(f'Manifest saved to {a.out / "probes.json"}')


if __name__ == '__main__':
    main()
