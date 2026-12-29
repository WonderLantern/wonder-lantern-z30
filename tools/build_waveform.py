# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the standalone Luma Waveform SD-card patch (Z30/WL.PATCH).

Usage:
    python tools/build_waveform.py --source Z_30_0120.bin --output output/waveform-card
    python tools/build_waveform.py --source Z_30_0120.bin --output output/waveform-card --resident output/v2.4-kit/EG209020.json

Writes OUTDIR/Z30/WL.PATCH and OUTDIR/waveform.json. Copy the Z30 folder to the
SD card root (back up any existing Z30/WL.PATCH first). Removing WL.PATCH and
rebooting returns the camera to stock; the resident EG is not modified.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, required=True, help='Stock Z_30_0120.bin')
    p.add_argument('--output', type=Path, required=True, help='Output directory')
    p.add_argument('--resident', type=Path, help='Existing resident EG209020.json to match')
    p.add_argument('--expect-id', help='Verify resident identity (hex, e.g. 0x86a1b600)')
    p.add_argument('--toolchain', help='Optional arm-none-eabi bin directory')
    a = p.parse_args()

    from z30_extensions import card
    from z30_extensions.container import extract_eg
    from z30_extensions.features.research import waveform

    stock = extract_eg(a.source.read_bytes())
    if a.resident:
        resident = card.load_resident_report(a.resident)
    else:
        resident = card.build_resident(stock)

    if a.expect_id:
        want = int(a.expect_id, 0)
        if resident.identity != want:
            sys.exit(f'Resident identity {resident.identity:#010x} does not match expected {want:#010x}')

    patch, features = waveform.build_patch(stock, resident, toolchain_dir=a.toolchain)
    blob = card.pack(patch)

    out_patch = a.output / card.PATCH_PATH
    out_patch.parent.mkdir(parents=True, exist_ok=True)
    out_patch.write_bytes(blob)

    report = dict(
        name='waveform',
        resident_id=f'{resident.identity:#010x}',
        patch_bytes=len(blob),
        edits=len(patch.edits),
        tail_bytes=len(patch.tail),
        tail_relocs=len(patch.relocs),
        init_functions=len(patch.init),
        features=features,
    )
    (a.output / 'waveform.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print(f'Built {out_patch}: {len(blob)} bytes, tail {len(patch.tail)}, '
          f'{len(patch.relocs)} relocs, {len(patch.edits)} edit '
          f'(resident id {resident.identity:#010x})')


if __name__ == '__main__':
    main()
