# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build WL.PATCH containing poke: ptp_xfer (0x9FF2..0x9FF6) + Poke32 (0x9FF7).

`0x9FF7` writes a 32-bit value to an address, reads the address back and returns
the four bytes that are actually there.  A read-only register answers with its
old value, so one call answers "is this writable?" without a second round trip.

Usage:
  python tools/build_poke.py --source Z_30_0120.bin --resident-dir output/full-ptp-xfer-mark --output "$env:TEMP\\poke"
  python tools/poke32.py 0x0428201C 0x0000C208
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
    from z30_extensions.features.research import poke

    resident = card.load_resident(a.resident_dir / 'EG209020.BIN', a.resident_dir / 'EG209020.json')
    patch_path = a.output / 'Z30' / 'WL.PATCH'
    if patch_path.exists() and not a.force:
        sys.exit(f'Refusing to overwrite {patch_path} (pass --force)')

    eg = extract_eg(a.source.read_bytes())
    patch = poke.build_patch(eg, resident)
    blob = card.pack(patch)
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    patch_path.write_bytes(blob)

    print(f'Built {patch_path}: {len(blob)} bytes, tail {len(patch.tail)}, '
          f'{len(patch.relocs)} relocs, {len(patch.edits)} edits (resident id {resident.identity:#010x})')
    print('  ptp_xfer: 0x9FF2 BeginWrite, 0x9FF3 WriteChunk, 0x9FF4 CommitWrite, '
          '0x9FF5 AbortWrite, 0x9FF6 ReadFile')
    print('  0x9FF7 Poke32(address, value) -> 4-byte readback')
    print('  probe: python tools/poke32.py 0x0428201C 0x0000C208')


if __name__ == '__main__':
    main()
