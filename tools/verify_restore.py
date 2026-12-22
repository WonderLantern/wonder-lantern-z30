#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Reverse-restore check of a kit folder: undoing every declared edit gives stock back.

  python tools/verify_restore.py --source Z_30_0120.bin build/kit
  python tools/verify_restore.py --source Z_30_0120.bin --all-mods E:/

Checks stock EG -> EG209020.BIN (the resident report's edits) and the resident
memory -> WL.PATCH plus the mods MODS.LST loads (--all-mods: every .PAT in
Z30/MODS). Exit code 0 when every layer restores byte for byte.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from z30_extensions import restore_check  # noqa: E402
from z30_extensions.container import extract_eg  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('kit', type=Path, help='folder with EG209020.BIN, EG209020.json and Z30/WL.PATCH')
    parser.add_argument('--source', type=Path, default=ROOT / 'Z_30_0120.bin', help='stock Z_30_0120.bin')
    parser.add_argument('--all-mods', action='store_true', help='check every .PAT in Z30/MODS, parked or not')
    args = parser.parse_args(argv)
    try:
        stock = extract_eg(args.source.read_bytes())
        results = restore_check.check_folder(args.kit, stock, args.all_mods)
    except (ValueError, OSError) as error:
        parser.exit(2, f'verify_restore: {error}\n')
    for result in results:
        print(result.describe())
        for problem in result.problems:
            print(f'  {problem}')
    return 0 if all(r.ok for r in results) else 1


if __name__ == '__main__':
    sys.exit(main())
