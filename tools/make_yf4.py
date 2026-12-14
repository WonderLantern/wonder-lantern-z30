"""Convert a 3D .cube file (17/33/65) into a .YF4 table for Z30 Photo LUT.

Defaults to the 20 MiB non-uniform NU20 format (visually lossless, 3x faster cold load).
Pass --64m for a full 64 MiB lossless table or --direct-isp for a 1 KiB Direct-ISP preset.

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
    build_nu20_from_cube_text,
    build_rgb65_isp_yf4_from_cube_text,
    build_yf4_file,
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cube', type=Path, help='Input .cube file (17^3, 33^3, or 65^3)')
    parser.add_argument('output', type=Path, help='Output .YF4 file (e.g. LUT01.YF4)')
    parser.add_argument('--title', default=None, help='Optional ASCII title stored in header')
    parser.add_argument('--direct-isp', action='store_true',
                        help='Build a 1 KiB EXPEED 6 Direct-ISP RGB65 .YF4 instead of a 3D LUT')
    parser.add_argument('--64m', '--full-64m', dest='full_64m', action='store_true',
                        help='Build a full 64 MiB lossless .YF4 instead of the default 20 MiB NU20 table')
    parser.add_argument('--nu20', action='store_true',
                        help='Build a 20 MiB non-uniform NU20 .YF4 (default)')
    args = parser.parse_args()
    if args.direct_isp:
        text = args.cube.read_text(encoding='utf-8')
        info = build_rgb65_isp_yf4_from_cube_text(text, args.output, title=args.title, source=args.cube.name)
    elif args.full_64m:
        info = build_yf4_file(args.cube, args.output, title=args.title)
    else:
        text = args.cube.read_text(encoding='utf-8')
        info = build_nu20_from_cube_text(text, args.output, title=args.title, source=args.cube.name)
    print(json.dumps(info, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    main()
