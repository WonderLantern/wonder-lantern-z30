# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the read-only L1 page-table dump card patch (Z30/WL.PATCH).

Generates a zero-edit format-2 WL.PATCH that runs once in the IMU task after
boot (~3 s), reads ARMv7-A CP15 CPU/MMU registers and the 16 KiB runtime L1
page table (plus up to 64 L2 tables), and writes A:\\Z30\\L1DUMP.BIN to the SD
card. No stock code or RAM is modified.

Usage:
  python tools/build_l1_dump.py --resident-report output/card-banner-v1/EG209020.json --output output/l1-dump
  python tools/build_l1_dump.py --resident-id 0x67f308e7 --output output/l1-dump
  python tools/build_l1_dump.py --source Z_30_0120.bin --output output/l1-dump
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def _resolve_resident_id(args):
    if args.resident_id is not None:
        return int(args.resident_id, 0)
    if args.resident_report is not None:
        report = json.loads(args.resident_report.read_text(encoding='utf-8'))
        if not report.get('card_resident') or 'resident_id' not in report:
            raise ValueError(f'{args.resident_report} is not a resident EG report')
        return int(report['resident_id'], 16)
    if args.source is not None:
        from z30_extensions.container import extract_eg
        from z30_extensions import card
        resident = card.build_resident(extract_eg(args.source.read_bytes()))
        return resident.identity
    raise ValueError('Specify one of --resident-report, --resident-id, or --source')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument('--resident-report', type=Path, help='EG209020.json of the resident EG on camera')
    g.add_argument('--resident-id', help='Hex resident id (e.g. 0x67f308e7)')
    g.add_argument('--source', type=Path, help='Z_30_0120.bin (derives current default resident id)')
    p.add_argument('--output', type=Path, required=True, help='Output directory (writes OUTDIR/Z30/WL.PATCH)')
    p.add_argument('--force', action='store_true', help='Overwrite existing WL.PATCH')
    a = p.parse_args()

    from z30_extensions import card
    from z30_extensions.features.research import l1_dump

    try:
        resident_id = _resolve_resident_id(a)
    except (ValueError, OSError) as err:
        sys.exit(str(err))

    patch_path = a.output / 'Z30' / 'WL.PATCH'
    if patch_path.exists() and not a.force:
        sys.exit(f'Refusing to overwrite {patch_path} (pass --force to overwrite)')

    patch = l1_dump.build_patch(resident_id)
    blob = card.pack(patch)
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    patch_path.write_bytes(blob)
    print(f'Built {patch_path}: {len(blob)} bytes, tail {len(patch.tail)}, '
          f'{len(patch.relocs)} relocs, 0 edits, {len(patch.init)} init '
          f'(resident id {resident_id:#010x})')
    print('Copy Z30/WL.PATCH to the SD card, boot the camera for ~5 s, then inspect Z30/L1DUMP.BIN and Z30/WL.LOG.')


if __name__ == '__main__':
    main()
