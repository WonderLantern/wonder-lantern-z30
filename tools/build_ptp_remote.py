# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build a standalone hot-loadable TEST.PAT for USB/Wi-Fi menu remote control (0x9FFC).

The resulting TEST.PAT makes 0 ROM edits: it only chains onto the resident
loader's DEBUG_STATE_CELL + 0x60 callback when hot-loaded via 0x9FF9 LoadPatch,
and disappears cleanly on camera reboot.

Usage (with a resident directory containing EG209020.BIN + EG209020.json):
  python tools/build_ptp_remote.py --source Z_30_0120.bin --resident-dir output/card --output output/remote

Usage (with only a known Resident Loader 2.5 identity, e.g. 0x6926a9df):
  python tools/build_ptp_remote.py --source Z_30_0120.bin --resident-id 0x6926a9df --output output/remote
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def _minimal_resident(resident_id: int, eg_bytes: bytes):
    from z30_extensions import card
    from z30_extensions.features.menu import cjk_fonts
    from z30_extensions.platform.fonts import CJK_FONTS
    return card.Resident(
        identity=resident_id & 0xFFFFFFFF,
        image=eg_bytes,
        symbols={},
        capabilities={
            'format': card.FORMAT,
            'sections': list(card.card_loader.SECTIONS),
            'code': [hex(card.BASE), hex(card.DRAM_END)],
            'ram': [hex(card.RAM_LO), hex(card.RAM_HI)],
            'init_abi': 1,
            'glyphs': {str(f): ''.join(sorted(cjk_fonts.label_chars(f))) for f in CJK_FONTS},
        },
        report={},
    )


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', type=Path, required=True, help='Stock Z_30_0120.bin update container')
    grp = p.add_mutually_exclusive_group(required=True)
    grp.add_argument('--resident-dir', type=Path, help='Directory containing EG209020.BIN and EG209020.json')
    grp.add_argument('--resident-id', type=lambda s: int(s, 0), help='Resident loader identity (e.g. 0x6926a9df)')
    p.add_argument('--output', type=Path, required=True, help='Output directory (writes OUTDIR/TEST.PAT)')
    p.add_argument('--force', action='store_true')
    a = p.parse_args(argv)

    from z30_extensions import card
    from z30_extensions.container import extract_eg
    from z30_extensions.features.research import ptp_remote

    eg = extract_eg(a.source.read_bytes())
    if a.resident_dir is not None:
        resident = card.load_resident(a.resident_dir / 'EG209020.BIN', a.resident_dir / 'EG209020.json')
    else:
        resident = _minimal_resident(a.resident_id, eg)

    out_path = a.output / 'TEST.PAT'
    if out_path.exists() and not a.force:
        sys.exit(f'Refusing to overwrite {out_path} (pass --force)')

    patch = ptp_remote.build_patch(eg, resident)
    blob = card.pack(patch)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(blob)

    print(f'Built {out_path}: {len(blob)} bytes, tail {len(patch.tail)}, '
          f'{len(patch.relocs)} relocs, {len(patch.edits)} edits (resident id {resident.identity:#010x})')
    print(f'  opcode: {ptp_remote.OP_REMOTE_INPUT:#06x} RemoteInput(seq, action_id)')
    print('  actions:', ', '.join(f'{i}={n}' for n, i in ptp_remote.ACTION_IDS.items()))


if __name__ == '__main__':
    main()
