# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline checks of mixed C30 batches and optional USB evidence."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from research.high_speed_burst import series

if __package__:
    from .test_burst_telemetry import (
        R03,
        R04,
        R05,
        R06,
        R07,
        R08,
        R09,
        R10,
        fixture,
        paired_fixture,
        put,
        seal,
        window_fixture,
    )
else:
    from test_burst_telemetry import (
        R03,
        R04,
        R05,
        R06,
        R07,
        R08,
        R09,
        R10,
        fixture,
        paired_fixture,
        put,
        seal,
        window_fixture,
    )


class TestSeries(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.out = self.folder / 'output'
        printer = patch('builtins.print')
        printer.start()
        self.addCleanup(printer.stop)

    def log(self, batch, build, done=0):
        buf = fixture(build, 4898, n=40)
        put(buf, 116, batch)
        put(buf, 2636 + 40 * 4, 96_000, done)
        path = self.folder / f'C3B{batch:03}.BIN'
        path.write_bytes(seal(buf))
        return path

    def test_mixed_builds_count_only_reported_reconfigurations(self):
        logs = [self.log(1, R03), self.log(2, R04), self.log(3, R05), self.log(4, R05, 1), self.log(5, R06, 1)]
        result = series.audit(logs, self.out)
        self.assertEqual(result['frames'], 200)
        self.assertEqual((result['evf_recfg_reported'], result['evf_recfg_confirmed']), (3, 2))
        self.assertEqual([b['evf_recfg_done'] for b in result['batches']], [None, None, False, True, True])
        self.assertEqual(json.loads((self.out / 'hardware.json').read_text(encoding='utf-8')), result)
        self.assertEqual(len((self.out / 'frames.csv').read_text(encoding='utf-8-sig').splitlines()), 201)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            series.audit(logs + [logs[-1]], self.out)

    def test_r05_missing_reconfiguration_keeps_post_checks(self):
        path = self.log(5, R05)
        post = {
            '11': [40, 40, 40, 40, 0, 1, 1, 5],
            '5': [0, 0, 3, 0, 3, 0, 2, 0],
            '4': [0],
            '13': [0, 0, 12],
            '14': [0, 0, 0, 0],
            '15': [0] * 6 + [40, 40],
        }
        evidence = self.folder / 'post.json'
        evidence.write_text(json.dumps(post), encoding='utf-8')
        (self.folder / 'mode.json').write_text(json.dumps(dict(cap=40, serial=False)), encoding='utf-8')
        result = series.audit([path], self.out, posts=True)
        self.assertEqual(result['evf_recfg_confirmed'], 0)
        self.assertEqual(result['batches'][0]['evf_frames'], 2)
        post['5'][6] = 1
        evidence.write_text(json.dumps(post), encoding='utf-8')
        with self.assertRaisesRegex(ValueError, 'Missing live view'):
            series.audit([path], self.out, posts=True)

    def test_r07_usb_targets_and_early_stop(self):
        logs = []
        for batch, (target, n) in enumerate(((6, 6), (40, 40), (44, 44), (46, 46), (46, 42))):
            buf = fixture(R07, 4898, n)
            put(buf, 16, target)
            put(buf, 116, batch)
            put(buf, 4452 + 8 * 4, 2 if n < target else 1)
            put(buf, 2636 + 40 * 4, 96_000, 1)
            path = self.folder / f'C3B{batch:03}.BIN'
            path.write_bytes(seal(buf))
            logs.append(path)
        result = series.audit(logs, self.out)
        self.assertEqual((result['frames'], result['evf_recfg_confirmed']), (178, 5))
        self.assertEqual(result['batches'][-1]['stop_reason'], 2)

    def test_r08_reports_paired_restores_separately(self):
        logs = [self.log(1, R07, 1), self.log(2, R08, 1)]
        for batch, buf in ((3, paired_fixture()), (4, paired_fixture(count=0, valid=1))):
            put(buf, 116, batch)
            path = self.folder / f'C3B{batch:03}.BIN'
            path.write_bytes(seal(buf))
            logs.append(path)
        result = series.audit(logs, self.out)
        self.assertEqual((result['paired_batches'], result['paired_grants'], result['paired_restorations']), (3, 2, 1))
        self.assertEqual((result['paired_frames'], result['paired_fallbacks'], result['single_tail_frames']), (2, 2, 6))
        self.assertEqual(result['evf_recfg_confirmed'], 4)

    def test_r09_counts_windows_separately_from_batches(self):
        logs = [self.log(1, R09, 1)]
        for batch, buf in (
            (2, paired_fixture()),
            (3, window_fixture(build=R10)),
            (4, window_fixture(restores=1, minimum=1)),
        ):
            put(buf, 116, batch)
            path = self.folder / f'C3B{batch:03}.BIN'
            path.write_bytes(seal(buf))
            logs.append(path)
        result = series.audit(logs, self.out)
        self.assertEqual((result['paired_batches'], result['paired_grants'], result['paired_restorations']), (4, 3, 2))
        self.assertEqual((result['paired_window_batches'], result['paired_window_stops']), (3, 4))
        self.assertEqual((result['paired_window_grants'], result['paired_window_restores']), (4, 3))
        self.assertEqual((result['paired_max_window_ms'], result['paired_total_window_ms']), (147, 414))
        self.assertEqual((result['paired_restore_wait_ms'], result['paired_min_evf_frames']), (142, 1))
        self.assertEqual([b['paired_window_frame_limit'] for b in result['batches'][2:]], [2, 5])


if __name__ == '__main__':
    unittest.main()
