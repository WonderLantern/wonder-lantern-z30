# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30

"""Run the linked Z30 and ARM926 binaries in memory, without camera access.

Usage: python tools/verify_awdl_kit.py build/kit-awdl --base 0xc2ca0000
Requires a local build kit, Z_30_0120.bin and the repository test environment.
"""

import argparse
import hashlib
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tests')]
from z30_extensions import card, restore_check
from z30_extensions.container import extract_eg
from z30_extensions.platform.z30_120 import BASE, SCATTER
import test_awdl_scan as scan
import test_awdl_sync_scan as sync_scan
import test_awdl_session as direct
import test_awdl_worker as worker
import test_tcp_test as trial


def run(folder, base):
    if base & 0xFFFF:
        raise ValueError('Use a 64 KiB aligned load address')
    report = json.loads((folder / 'tcp-test-report.json').read_text(encoding='utf-8'))
    raw = (folder / card.PATCH_PATH).read_bytes()
    patch = card.parse(raw)
    if raw != (folder / card.PAT_PATH).read_bytes() or not report['tcp_test']['airdrop']['awdl']:
        raise ValueError('Expected identical AWDL PATCH and PAT files')
    stock = bytes(extract_eg(trial.SOURCE.read_bytes()))
    for result in restore_check.check_folder(folder, stock):
        print(result.describe())
        if not result.ok:
            raise ValueError('Kit restore check failed')
    program = (folder / 'offline' / 'awdl-worker.bin').read_bytes()
    meta = report['arm926']
    if len(program) != meta['size'] or hashlib.sha256(program).hexdigest() != meta['sha256']:
        raise ValueError('Unexpected ARM926 binary')
    print('Main CPU patch SHA-256', hashlib.sha256(raw).hexdigest())
    print('ARM926 poller SHA-256', meta['sha256'])
    resident = (folder / card.RESIDENT_NAME).read_bytes()
    mem = restore_check.apply_card(resident, [('WL.PATCH', patch)], int(report['resident_id'], 16), [base])
    image = bytearray(resident)
    image[: len(mem.code)] = mem.code
    source, _, size, _ = SCATTER
    image[source - BASE : source - BASE + size] = mem.ram
    info = report['tcp_test']

    def relocate(value):
        return int(value, 16) + base - patch.link_base

    info['functions'] = {k: hex(relocate(v)) for k, v in info['functions'].items()}

    def setup(cls):
        cls.stock = stock
        cls.plan = SimpleNamespace(tail=mem.tails[base])
        cls.trial = info
        cls.state = relocate(info['state'])
        cls.report = {'features': {'menu_framework': {'functions': {}}, 'airdrop_playback': report['airdrop_playback']}}
        cls.image = bytes(image)

    class Direct(direct.AwdlSessionTests):
        setUpClass = classmethod(setup)

    scan_test = (
        sync_scan.AwdlSyncScanTests if info['airdrop'].get('discovery', {}).get('sync_counter') else scan.AwdlScanTests
    )

    class Scan(scan_test):
        setUpClass = classmethod(setup)

    class QuickShare(trial.TcpTrialTests):
        setUpClass = classmethod(setup)

    suite = unittest.defaultTestLoader.loadTestsFromTestCase(Direct)
    if 'start_awdl_scan' in info['functions']:
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(Scan))
    suite.addTests(
        QuickShare(k) for k in ('test_playback_sends_the_shown_photo', 'test_photo_goes_over_the_phones_wifi')
    )
    original, builder = trial.TAIL, worker.build
    try:
        trial.TAIL = base
        worker.build = lambda: (program, meta['entry_offset'])
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        return result.wasSuccessful() and not result.skipped
    finally:
        trial.TAIL, worker.build = original, builder


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder', type=Path)
    cli.add_argument('--base', type=lambda v: int(v, 0), default=0x32340000)
    args = cli.parse_args()
    sys.exit(not run(args.folder, args.base))
