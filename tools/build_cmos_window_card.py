# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the CMOS readout-window experiment (cmos-window12) as a card WL.PATCH.

Built through the normal card pipeline (build.py, card.write_kit) with the
shutter-sound preset, the 8th menu tab and build(cmos_window=...): the extension
menu with the CMOS page (Save CMOS data, Arm SPI log, Window test via the choice
picker) plus the read-only USB PTP operation 0x9FF1. Every other PTP opcode goes on
to the resident EG's own hook, so z30_ptp_xfer.py push/pull keep working. It replaces
the usual full WL.PATCH while the test runs.

RESIDENT_DIR holds the flashed resident EG209020.BIN + .json (any device kit folder);
they are copied into OUTDIR, as card.write_kit --patch-only expects.

  python tools/build_cmos_window_card.py --source Z_30_0120.bin --resident-dir build/kit-type-a-refresh --output build/kit-cmos-window12b
"""
import argparse
import json
import shutil
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))


def resident_ptp_hook(resident):
    """Target of the resident EG's jump at the PTP lookup (its file push/pull and debug opcodes)."""
    from z30_extensions.features.research.ptp_read import LOOKUP
    at = LOOKUP - 0x10020000
    code = resident.image[at:at + 8]
    if code[:4] != bytes.fromhex('dff800f0'):
        raise ValueError(f'Resident PTP lookup is not a jump: {code.hex()}')
    return struct.unpack('<I', code[4:])[0] & ~1


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--resident-dir', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--build-tag', default='cmos-window12')
    p.add_argument('--native-og', action='store_true',
                   help='Full as 3072x2048 square-pixel recording, as in the open-gate preset')
    p.add_argument('--preset', nargs='+', default=['shutter-sound'],
                   help="presets for the card; 'full' is every full feature except bitrate-slowmo-uncap, "
                        "whose video page the CMOS window page takes")
    a = p.parse_args()
    from z30_extensions.build import FULL_FEATURES
    presets = []
    for name in a.preset:
        presets += [f for f in FULL_FEATURES if f != 'bitrate-slowmo-uncap'] if name == 'full' else [name]
    presets = list(dict.fromkeys(presets))
    from z30_extensions import card
    from build_card import print_kit
    if a.output.exists():
        p.error('Choose a new output folder')
    a.output.mkdir(parents=True)
    for name in (card.RESIDENT_NAME, card.REPORT_NAME):
        shutil.copyfile(a.resident_dir / name, a.output / name)
    resident = card.load_resident(a.output / card.RESIDENT_NAME, a.output / card.REPORT_NAME)
    option = dict(ptp_fallback=resident_ptp_hook(resident), native_og=a.native_og)
    stock_build, seen = card.build, {}

    def build(*args, **kwargs):
        plan, report = stock_build(*args, cmos_window=option, **kwargs)
        seen[kwargs.get('tail_base')] = plan.features
        return plan, report

    card.build = build
    kit = card.write_kit(a.source, presets, a.output, patch_only=True, menu_tab=True,
                         build_tag=a.build_tag, fat32_compat=True)
    features = seen[card.LINK_BASE]
    # Build report for tools/cmos_live.py --report (page state offsets, ptp_read).
    (a.output / 'cmos-window-report.json').write_text(
        json.dumps(dict(features=features, link_base=hex(card.LINK_BASE), ptp_fallback=hex(option['ptp_fallback'])),
                   indent=2, default=str) + '\n', encoding='utf-8')
    print_kit(kit, presets)


if __name__ == '__main__':
    main()
