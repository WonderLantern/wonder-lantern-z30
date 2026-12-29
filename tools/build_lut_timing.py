# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the opt-in rect1 Photo LUT timing patch for Z30 C1.20."""
import argparse
from hashlib import sha256
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from z30_extensions import card
from z30_extensions.container import extract_eg


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'Z_30_0120.bin')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    stock = extract_eg(args.source.read_bytes())
    resident = card.build_resident(stock)
    patch, report = card.build_card(stock, 'full', resident, build_tag='82-p0', shot_timing=True)
    blob = card.pack(patch)
    card._restore_check(stock, resident, card.parse(blob), [], True)
    dest = args.output / 'Z30' / 'WL.PATCH'
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open('xb') as file:
        file.write(blob)
    print(dest, len(blob), sha256(blob).hexdigest())
    print('resident', hex(resident.identity), 'state_offset', report['features']['photo_lut_control']['state_offset'])


if __name__ == '__main__':
    main()
