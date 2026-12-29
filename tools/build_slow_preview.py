# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build a research WL.PATCH: full (or the given presets) + movie slow shutter P1 (slow_preview).

The P1 hook rewrites the Tv of the sensor timing message in the movie live view only
(docs/movie-slow-shutter-research.md); it is off until tools/slow_shutter_probe.py
p1-set writes a choice over USB. The card file is built for the resident EG this
program builds (as `--card --patch-only` without an EG in the folder), or for the
EG209020.BIN + .json in --resident-dir.

Usage:
  python tools/build_slow_preview.py --source Z_30_0120.bin --output build/slow-p1
  -> build/slow-p1/Z30/WL.PATCH and build/slow-p1/slow-preview.json (the state block's link offset)
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--resident-dir', type=Path)
    p.add_argument('--preset', nargs='*', default=['full'])
    p.add_argument('--ptp-xfer', action='store_true',
                   help='add the card ptp_xfer; it takes over the PTP lookup and hides the resident '
                        'ReadMem/Poke32 the P1 probe needs (the resident already serves 0x9FF2..0x9FF6)')
    p.add_argument('--force', action='store_true')
    a = p.parse_args()

    from z30_extensions import card
    from z30_extensions.build import resolve_presets
    from z30_extensions.container import extract_eg

    patch_path = a.output / 'Z30' / 'WL.PATCH'
    info_path = a.output / 'slow-preview.json'
    for path in (patch_path, info_path):
        if path.exists() and not a.force:
            sys.exit(f'Refusing to overwrite {path} (pass --force)')
    stock = extract_eg(a.source.read_bytes())
    if a.resident_dir:
        resident = card.load_resident(a.resident_dir / card.RESIDENT_NAME, a.resident_dir / card.REPORT_NAME)
    else:
        resident = card.build_resident(stock)
    selected, features = resolve_presets(a.preset)
    preset = selected[0] if len(selected) == 1 else selected
    patch, report = card.build_card(stock, preset, resident, build_tag=card.default_build_tag(),
                                    ptp_xfer=a.ptp_xfer, slow_preview=True)
    blob = card.pack(patch)
    feature = report['features']['slow_preview']
    # The report is the last link's (CHECK_BASES[-1]); the tail offset is the same in every link.
    state = int(feature['state'], 16)
    state_offset = next(state - base for base in (card.LINK_BASE,) + card.CHECK_BASES
                        if 0 <= state - base < len(patch.tail))
    patch_path.parent.mkdir(parents=True, exist_ok=True)
    patch_path.write_bytes(blob)
    info = dict(feature, state_offset=hex(state_offset),
                presets=selected, features=features, resident_id=hex(resident.identity),
                patch_bytes=len(blob), **report['card'])
    info_path.write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    print(f'Built {patch_path}: {len(blob)} bytes, resident id {resident.identity:#010x}')
    print(f'slow_preview state at tail + {state_offset:#x} -> {info_path}')


if __name__ == '__main__':
    main()
