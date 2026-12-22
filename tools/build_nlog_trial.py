# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build a device kit WL.PATCH with the N-Log trial (features/research/nlog_trial.py).

Same as the usual device kit (full, --patch-only, --menu-tab) plus: the dormant setting
0x1B02 (Z6 N-Log 0x1602; --key 1b01 for the v1 trial) reads as on, and the movie record-start
check that refuses to record under N-Log is skipped. The resident EG209020.BIN/.json
the camera runs must already be in OUTDIR. See docs/nlog-z6-comparison.md.

  python tools/build_nlog_trial.py --source Z_30_0120.bin --output build/kit-nlog-trial
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--key', choices=('1b02', '1b01', 'both'), default='1b02',
                   help='setting read as on (1b02 = Z6 N-Log 0x1602; 1b01 = the v1 trial)')
    p.add_argument('--build-tag')
    a = p.parse_args()
    from z30_extensions import card
    from build_card import print_kit
    mode = a.key
    stock_build, seen = card.build, {}

    def build(*args, **kwargs):
        plan, report = stock_build(*args, nlog_trial=mode, **kwargs)
        seen[kwargs.get('tail_base')] = plan.features['nlog_trial']
        return plan, report

    card.build = build
    kit = card.write_kit(a.source, ['full'], a.output, patch_only=True, menu_tab=True,
                         build_tag=a.build_tag or f'nlog-{mode}')
    info = dict(seen[card.LINK_BASE], link_base=hex(card.LINK_BASE))
    (a.output / 'nlog-trial.json').write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    print_kit(kit, ['full'])
    print(f'{mode}: keys {"+".join(info["keys"])} read as 1, record check {info["record_check"]} skipped, '
          f'chained {info["chained"]}')


if __name__ == '__main__':
    main()
