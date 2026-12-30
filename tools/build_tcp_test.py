# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build the TCP connection trial (modules/tcp_test) as a card WL.PATCH: every full feature, the
8th menu tab and the page Extensions > Quick Share. Add --airdrop build/bearssl-0.6.tar.gz
for the AirDrop (LAN) trial or --awdl build/bearssl-0.6.tar.gz for the direct
link research build. See docs/airdrop-lan.md and docs/airdrop-awdl.md.

RESIDENT_DIR holds the flashed resident EG209020.BIN + .json (any device kit folder).

  python tools/build_tcp_test.py --source Z_30_0120.bin --resident-dir build/kit-diag-log1 --output build/kit-tcp-test16
"""

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))


def write_notices(output, bearssl_notice=None):
    for name in ('LICENSE', 'NOTICE'):
        shutil.copyfile(ROOT / name, output / name)
    if bearssl_notice is not None:
        (output / 'BearSSL-LICENSE.txt').write_bytes(bearssl_notice)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--source', type=Path, required=True)
    p.add_argument('--resident-dir', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--build-tag')
    p.add_argument('--preset', nargs='+', default=['full'])
    route = p.add_mutually_exclusive_group()
    route.add_argument('--airdrop', type=Path, metavar='BEARSSL_TAR_GZ', help='Enable AirDrop (LAN) with BearSSL 0.6')
    route.add_argument(
        '--awdl', type=Path, metavar='BEARSSL_TAR_GZ', help='BCM43455 scan trial. Photos require a B31M v1 data driver.'
    )
    p.add_argument('--sync-counter', action='store_true', help='Z30 C1.20 only. Count AWDL sync frames on the radio.')
    a = p.parse_args()
    if a.sync_counter and not a.awdl:
        p.error('--sync-counter requires --awdl')
    from build_card import print_kit
    from z30_extensions import card
    from z30_extensions.features.research import tcp_test

    if a.output.exists():
        p.error('Choose a new output folder')
    if not a.build_tag:
        a.build_tag = 'airdrop-awdl1' if a.awdl else 'airdrop-lan1' if a.airdrop else 'tcp-test16'
        if a.sync_counter:
            a.build_tag = 'airdrop-sync6'
    if a.airdrop or a.awdl:
        from build_airdrop import compile_code

        code, notice = compile_code(a.awdl or a.airdrop, awdl=bool(a.awdl), sync=a.sync_counter)
    else:
        code = tcp_test.compile_code(ROOT)
        notice = None
    a.output.mkdir(parents=True)
    write_notices(a.output, notice)
    for name in (card.RESIDENT_NAME, card.REPORT_NAME):
        shutil.copyfile(a.resident_dir / name, a.output / name)
    stock_build, seen = card.build, {}

    def build(*args, **kwargs):
        plan, report = stock_build(*args, tcp_test=lambda plan: tcp_test.add(plan, code), **kwargs)
        seen[kwargs.get('tail_base')] = plan.features
        return plan, report

    card.build = build
    try:
        kit = card.write_kit(
            a.source, a.preset, a.output, patch_only=True, menu_tab=True, build_tag=a.build_tag, fat32_compat=True
        )
    finally:
        card.build = stock_build
    info = dict(
        camera_verified=False,
        build_tag=a.build_tag,
        presets=a.preset,
        link_base=hex(card.LINK_BASE),
        tcp_test=seen[card.LINK_BASE]['tcp_test'],
        page=seen[card.LINK_BASE]['tcp_test_control'],
    )
    if a.airdrop or a.awdl:
        info.update(
            resident_id=hex(kit['resident'].identity),
            restore=kit['restore'],
            airdrop_playback=seen[card.LINK_BASE]['airdrop_playback'],
        )
    if a.awdl:
        from build_airdrop import compile_worker

        worker, entry = compile_worker()
        # The poller is a separate offline artifact, never put it on the card.
        (a.output / 'offline').mkdir()
        (a.output / 'offline' / 'awdl-worker.bin').write_bytes(worker)
        info['arm926'] = dict(
            size=len(worker), entry_offset=entry, sha256=hashlib.sha256(worker).hexdigest(), installed=False
        )
    (a.output / 'tcp-test-report.json').write_text(json.dumps(info, indent=2) + '\n', encoding='utf-8')
    print_kit(kit, a.preset)


if __name__ == '__main__':
    main()
