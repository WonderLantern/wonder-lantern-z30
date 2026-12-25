# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the MF Triplet research card file for the current resident, without flashing."""

import argparse
import hashlib
import json
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions import card
from z30_extensions.build import FULL_FEATURES, build
from z30_extensions.features.card import ready_banner


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'output/mf-trap')
    args = parser.parse_args()
    return build_card(args.output)


def build_card(output):
    links = {}
    traps = {}

    def assisted(*a, **kw):
        plan, report = build(*a, **kw, mf_assist=True)
        feat = report['features']
        assert feat['battery_percent']['shared_overlay'] and len(plan.overlay_pre_images) == 2
        assert all(k in feat for k in ('level_type_a', 'jpeg_controller', 'live_photo', 'open_gate'))
        assert feat['mf_trap']['limits'] == [1, 3] and not feat['mf_trap']['direct_burst']
        path = feat['menu_framework']['menu_paths']['mftrap']
        assert path[-1]['page'] == 970 and len(feat['custom_disp_control']['root_controls']) == 5
        traps[plan.tail_base] = dict(
            feat['mf_trap'], menu_path=path, picker=feat['mf_trap_control']['functions']['mftrap_pick']
        )
        links[plan.tail_base] = feat['mf_assist']
        return plan, report

    with patch.object(card, 'build', assisted):
        result = card.write_kit(
            ROOT / 'Z_30_0120.bin',
            ['full', 'battery-percent'],
            output,
            patch_only=True,
            rebuild_resident=True,
            menu_tab=True,
            ready_banner=True,
            build_tag='MF Triplet research',
        )
    blob = (output / card.PATCH_PATH).read_bytes()
    p = card.parse(blob)
    assert p.resident_id == result['resident'].identity
    assert set(result['enabled']) == set(FULL_FEATURES) | {'battery-percent'}
    assert sum(e.address == ready_banner.ENTRY for e in p.edits) == 1
    assert len(links) == 3
    report = dict(
        trap=traps[card.LINK_BASE],
        mf=links[card.LINK_BASE],
        base=p.link_base,
        resident_id=hex(p.resident_id),
        sha256=hashlib.sha256(blob).hexdigest(),
        size=len(blob),
        enabled=result['enabled'],
        checks=result['restore'],
        hardware_tested=False,
    )
    with (output / 'mf-assist.json').open('x', encoding='utf-8') as f:
        json.dump(report, f, indent=2)
    print(report)


if __name__ == '__main__':
    main()
