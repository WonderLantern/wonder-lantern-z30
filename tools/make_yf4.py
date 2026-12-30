# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Convert a 3D .cube file (17/33/65) into the camera's .YF4 table for Z30 Photo LUT.

The camera loads one table format, DLTP (version 5, #82): the full 64 MiB lossless table,
compressed into a padded 16.5 MiB file. The input may also be an existing 64 MiB (version 1),
DLTC (version 4) or DLTP .YF4, which is converted with its header (title, preview) kept.
--direct-isp builds a 1 KiB Direct-ISP preset instead (no 3D table).

A table with more than 256 distinct deltas between neighbouring entries cannot be compressed
and is refused (the camera has no other table format).

Example:
    python tools/make_yf4.py input.cube output/Z30/LUT/LUT01.YF4
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from z30_extensions.host.photo_lut import (
    build_dltp_from_cube_text,
    build_dltp_from_yf4,
    build_rgb65_isp_yf4_from_cube_text,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('cube', type=Path, help='Input .cube file (17^3, 33^3, or 65^3) or .YF4 table')
    parser.add_argument('output', type=Path, help='Output .YF4 file (e.g. LUT01.YF4)')
    parser.add_argument('--title', default=None, help='Optional ASCII title stored in header')
    parser.add_argument('--direct-isp', action='store_true',
                        help='Build a 1 KiB EXPEED 6 Direct-ISP RGB65 .YF4 instead of a 3D LUT')
    parser.add_argument('--precise', action='store_true',
                        help='Sample the original .cube in float64 for capture (experimental, DLTP only)')
    args = parser.parse_args()
    if args.precise and (args.direct_isp or args.cube.suffix.lower() != '.cube'):
        parser.error('--precise requires .cube input and DLTP output')
    if args.direct_isp:
        text = args.cube.read_text(encoding='utf-8')
        info = build_rgb65_isp_yf4_from_cube_text(text, args.output, title=args.title, source=args.cube.name)
    elif args.cube.suffix.lower() == '.yf4':
        info = build_dltp_from_yf4(args.cube, args.output)
    else:
        text = args.cube.read_text(encoding='utf-8-sig')
        info = build_dltp_from_cube_text(text, args.output, title=args.title, source=args.cube.name,
                                         precise=args.precise)
    keep = ('source', 'output', 'bytes', 'table_sha256', 'dict_entries', 'used_bytes', 'literal', 'copy_above')
    print(json.dumps({k: info[k] for k in keep if k in info}, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
