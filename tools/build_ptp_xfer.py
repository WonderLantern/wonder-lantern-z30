# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build a WL.PATCH card file with USB & Wi-Fi PTP/IP SD file push/pull (0x9FF2..0x9FF6).

Usage:
  python tools/build_ptp_xfer.py --source Z_30_0120.bin --resident-dir output/card-banner-v1 --output output/ptp-xfer
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--resident-dir', type=Path, required=True,
                   help='Directory containing flashed EG209020.BIN and EG209020.json')
    p.add_argument('--output', type=Path, required=True, help='Output directory (writes OUTDIR/Z30/WL.PATCH)')
    p.add_argument('--force', action='store_true')
    a = p.parse_args()

    from z30_extensions import card
    from z30_extensions.container import extract_eg
    from z30_extensions.features.research import ptp_xfer

    resident = card.load_resident(a.resident_dir / 'EG209020.BIN', a.resident_dir / 'EG209020.json')
    patch_path = a.output / 'Z30' / 'WL.PATCH'
    if patch_path.exists() and not a.force:
        sys.exit(f'Refusing to overwrite {patch_path} (pass --force)')

    eg = extract_eg(a.source.read_bytes())
    patch = ptp_xfer.build_standalone_patch(eg, resident)
    blob = card.pack(patch)
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    patch_path.write_bytes(blob)
    print(f'Built {patch_path}: {len(blob)} bytes, tail {len(patch.tail)}, '
          f'{len(patch.relocs)} relocs, {len(patch.edits)} edit (resident id {resident.identity:#010x})')


if __name__ == '__main__':
    main()
