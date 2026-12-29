# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the int8 engine's speed test as a card WL.PATCH: every full feature, the 8th menu tab, the
benchmark task (features/research/qnn_bench.py) and PTP 0x9FF1 to read it (tools/qnn_bench.py read).

  python tools/build_qnn_bench.py --source Z_30_0120.bin --resident-dir build/kit-3d-track2 --output build/kit-qnn-bench1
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
    p.add_argument('--build-tag', default='qnn-bench1')
    p.add_argument('--preset', nargs='+', default=['full'])
    a = p.parse_args()
    from build_card import print_kit
    from build_cmos_window_card import resident_ptp_hook
    from z30_extensions import card
    from z30_extensions.features.research import qnn_bench
    from z30_extensions.features.research.ptp_read import add as add_ptp_read
    if a.output.exists():
        p.error('Choose a new output folder')
    parts = qnn_bench.payload()
    a.output.mkdir(parents=True)
    for name in (card.RESIDENT_NAME, card.REPORT_NAME):
        shutil.copyfile(a.resident_dir / name, a.output / name)
    fallback = resident_ptp_hook(card.load_resident(a.output / card.RESIDENT_NAME, a.output / card.REPORT_NAME))
    stock_build, seen = card.build, {}

    def build(*args, **kwargs):
        plan, report = stock_build(*args, **kwargs)
        qnn_bench.add(plan, parts)
        add_ptp_read(plan, fallback=fallback)
        seen[kwargs.get('tail_base')] = plan.features
        return plan, report

    card.build = build
    try:
        kit = card.write_kit(a.source, a.preset, a.output, patch_only=True, menu_tab=True, build_tag=a.build_tag,
                             fat32_compat=True)
    finally:
        card.build = stock_build
    info = dict(build_tag=a.build_tag, presets=a.preset, link_base=hex(card.LINK_BASE),
                qnn_bench=seen[card.LINK_BASE]['qnn_bench'])
    (a.output / 'qnn-bench-report.json').write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    print_kit(kit, a.preset)


if __name__ == '__main__':
    main()
