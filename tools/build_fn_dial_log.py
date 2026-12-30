# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build a device kit WL.PATCH with the fn-dial-log research hooks (features/research/fn_dial_log.py).

Same as the usual device kit (full, --patch-only, --menu-tab) plus the settings read/write
log. The resident EG209020.BIN/.json the camera runs must already be in OUTDIR. Writes
OUTDIR/Z30/WL.PATCH and OUTDIR/fn-dial-log.json (the log buffer at the link base, which
tools/fn_dial_log.py relocates with the tail base from Z30/WL.LOG).

  python tools/build_fn_dial_log.py --source Z_30_0120.bin --output build/kit-fn-dial-log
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
    p.add_argument('--build-tag')
    a = p.parse_args()
    from z30_extensions import card
    from build_card import print_kit
    stock_build, seen = card.build, {}

    def build(*args, **kwargs):
        plan, report = stock_build(*args, fn_dial_log=True, **kwargs)
        seen[kwargs.get('tail_base')] = plan.features['fn_dial_log']
        return plan, report

    card.build = build
    kit = card.write_kit(a.source, ['full'], a.output, patch_only=True, menu_tab=True,
                         build_tag=a.build_tag or 'fn-dial-log')
    info = dict(seen[card.LINK_BASE], link_base=hex(card.LINK_BASE))
    (a.output / 'fn-dial-log.json').write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    print_kit(kit, ['full'])
    print(f'Log buffer at link {info["buffer"]} (link base {info["link_base"]})')


if __name__ == '__main__':
    main()
