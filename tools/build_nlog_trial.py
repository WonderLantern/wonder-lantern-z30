# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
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
    p.add_argument('--key', choices=('1b02', '1b01', 'both', 'v4', 'v5', 'v6', 'v7', 'v8', 'v9', 'v10', 'v10b', 'v11', 'v12', 'v13', 'v14', 'v15', 'v16', 'v17', 'v18', 'v19', 'v20', 'v21'), default='1b02',
                   help='setting read as on (1b02 = Z6 N-Log 0x1602; 1b01 = v1; v4 = real 0x146d=0 + is_nlog_active; v5 = v4 + 5 ISP bpl nops; v6 = v4 + MIPU N-Log hooks; v7 = pure MIPU N-Log hooks on 0x181e==2; v8 = v7 + force [r4+0x14]=1; v9 = v7 + strh [r4+0x14]=1 + init hook; v10 = force movie upload argument; v10b = HLG table selector only; v11 = HLG LUT 13 only via table copy; v12 = HLG gamma only; v13 = diagnostic gamma floor 12288; v14 = v13 + completed transfer trace; v15 = v14 + ceiling 16384; v16 = v15 + control write trace; v17 = prime only once; v18 = v16 with movie mode register set; v19 = v16 + stock bit 15 path; v20 = v18 + v19; v21 = v15 + init params+0x00..0x24 trace)')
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
    if info['keys']:
        print(f'{mode}: keys {"+".join(info["keys"])} read as {info.get("forced_value", 1)}, record check {info["record_check"]} skipped, '
              f'chained {info["chained"]}')
    else:
        print(f'{mode}: pure MIPU hooks {info["mipu_nlog_hooks"]}')


if __name__ == '__main__':
    main()
