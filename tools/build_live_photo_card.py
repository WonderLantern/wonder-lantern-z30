# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the Live Photo trial (Z30 C 1.20) as a card WL.PATCH. See docs/live-photo.md.

Built through the normal card pipeline (build.py build(live_photo=...), card.write_kit). Its menu
page takes the video/bitrate slot, so 'full' here is every full feature except
bitrate-slowmo-uncap. The read-only PTP operation 0x9FF1 for tools/live_photo_trace.py is
included; every other opcode goes on to the resident EG's hook, so z30_ptp_xfer.py keeps working.

RESIDENT_DIR holds the flashed resident EG209020.BIN + .json (any device kit folder).

  python tools/build_live_photo_card.py --source Z_30_0120.bin --resident-dir build/kit-shared-popup2 --output build/kit-live-photo4
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--resident-dir', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--build-tag', default='live-photo4')
    p.add_argument('--preset', nargs='+', default=['full'])
    a = p.parse_args()
    from build_card import print_kit
    from build_cmos_window_card import resident_ptp_hook
    from z30_extensions import card
    from z30_extensions.build import FULL_FEATURES
    from z30_extensions.features.research import live_photo
    from z30_extensions.features.research.ptp_read import add as add_ptp_read
    presets = []
    for name in a.preset:
        presets += [f for f in FULL_FEATURES if f != 'bitrate-slowmo-uncap'] if name == 'full' else [name]
    presets = list(dict.fromkeys(presets))
    if a.output.exists():
        p.error('Choose a new output folder')
    compiled = live_photo.compile_code()
    a.output.mkdir(parents=True)
    for name in (card.RESIDENT_NAME, card.REPORT_NAME):
        shutil.copyfile(a.resident_dir / name, a.output / name)
    fallback = resident_ptp_hook(card.load_resident(a.output / card.RESIDENT_NAME, a.output / card.REPORT_NAME))

    def install(plan):
        live_photo.add(plan, compiled)
        add_ptp_read(plan, fallback=fallback)

    stock_build, seen = card.build, {}

    def build(*args, **kwargs):
        plan, report = stock_build(*args, live_photo=install, **kwargs)
        seen[kwargs.get('tail_base')] = plan.features
        return plan, report

    card.build = build
    try:
        kit = card.write_kit(a.source, presets, a.output, patch_only=True, menu_tab=True,
                             build_tag=a.build_tag, fat32_compat=True)
    finally:
        card.build = stock_build
    info = dict(camera_verified=False, build_tag=a.build_tag, presets=presets, link_base=hex(card.LINK_BASE),
                live_photo=seen[card.LINK_BASE]['live_photo'])
    (a.output / 'live-photo-report.json').write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    print_kit(kit, presets)


if __name__ == '__main__':
    main()
