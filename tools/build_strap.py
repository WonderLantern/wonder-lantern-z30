# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build WL.PATCH that drives the SoC strap bit and reports what it latches.

The load-time function reads `0x0428201C`, writes `0x02000200` (bit 9 plus the
per-bit write enable at bit 25), reads it back, and restores the original value.
Both readings land in a scratch word at `0xC1BFF000`, which the `0x9FF7` window
exposes, so one boot answers "does this register accept writes?" with no reset
and no risk of a boot loop.

Usage:
  python tools/build_strap.py --source Z_30_0120.bin --resident-dir output/full-ptp-xfer-mark --output "$env:TEMP\\strap"
  python tools/read_trace.py --length 8 --out strap.bin
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--resident-dir', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--force', action='store_true')
    a = p.parse_args()

    from z30_extensions import card
    from z30_extensions.container import extract_eg
    from z30_extensions.features.research import strap

    resident = card.load_resident(a.resident_dir / 'EG209020.BIN', a.resident_dir / 'EG209020.json')
    patch_path = a.output / 'Z30' / 'WL.PATCH'
    if patch_path.exists() and not a.force:
        sys.exit(f'Refusing to overwrite {patch_path} (pass --force)')

    eg = extract_eg(a.source.read_bytes())
    patch = strap.build_patch(eg, resident)
    blob = card.pack(patch)
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    patch_path.write_bytes(blob)

    print(f'Built {patch_path}: {len(blob)} bytes, tail {len(patch.tail)}, '
          f'{len(patch.relocs)} relocs, {len(patch.edits)} edits, {len(patch.init)} init '
          f'(resident id {resident.identity:#010x})')
    print(f'  strap register {strap.STRAP:#010x}: write {strap.DRIVE_HIGH:#010x}, '
          f'restore the old value')
    print(f'  results at {strap.SCRATCH:#010x} (old, readback) exposed through 0x9FF7')
    print('  read: python tools/read_trace.py --length 8 --out strap.bin')


if __name__ == '__main__':
    main()
