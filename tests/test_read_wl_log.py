# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""WL.LOG with Core's mod report (O5): card.parse_wl_log and tools/read_wl_log.py."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

from z30_extensions import card  # noqa: E402
import read_wl_log  # noqa: E402

LOADER = 'WL.PATCH S=01 B=C4100000 T=00012345 E=00000042 K=014 V=204 R=1A2B3C4D F=00000000\r\n'
REPORT = (LOADER +
          'CORE A=03 N=01 L=03 X=02\r\n'
          'MOD MODA.PAT S=01 B=C4200000 T=00000800 E=00000001 F=00000000\r\n'
          'MOD MISSING.PAT S=02 B=00000000 T=00000000 E=00000000 F=00000000\r\n'
          'MOD GUARD_TE.PAT S=0E B=C4300000 T=00000400 E=00000000 F=C4300011\r\n')
SKIPPED = LOADER + 'CORE A=03 N=00 L=00 X=03\r\n'


class ParseWlLogTests(unittest.TestCase):
    def test_the_loader_line_is_not_overwritten_by_mod_lines(self):
        parsed = card.parse_loader_log(REPORT)
        self.assertEqual((parsed['status_code'], parsed['loader_version'], parsed['resident_id']), (1, '2.4', 0x1A2B3C4D))
        self.assertIsNone(card.parse_loader_log('CORE A=03 N=00 L=00 X=03\r\n'))

    def test_core_and_mod_lines(self):
        report = card.parse_wl_log(REPORT)
        self.assertEqual(report['loader']['status'], 'loaded')
        self.assertEqual(report['core'], dict(api_version=3, loaded=1, listed=3, status=2, flags=['sealed']))
        self.assertEqual([(m['file'], m['status'], m['loaded']) for m in report['mods']],
                         [('MODA.PAT', 'loaded', True), ('MISSING.PAT', 'no file', False),
                          ('GUARD_TE.PAT', 'a load-time function reported failure', False)])
        self.assertEqual((report['mods'][0]['base'], report['mods'][0]['tail_size'], report['mods'][2]['detail']),
                         (0xC4200000, 0x800, 0xC4300011))
        self.assertIsNone(card.parse_wl_log(LOADER)['core'])

    def test_crash_skip(self):
        report = card.parse_wl_log(SKIPPED)
        self.assertEqual(report['core']['status'], 3)
        self.assertIn('crash-loop guard', report['core']['flags'][0])


class ReadWlLogToolTests(unittest.TestCase):
    def _card(self, tmp, log, booting=False):
        root = Path(tmp)
        (root / 'Z30' / 'MODS').mkdir(parents=True)
        (root / 'Z30' / 'WL.LOG').write_text(log, encoding='ascii', newline='')
        if booting:
            (root / 'Z30' / 'MODS' / '.BOOTING').write_bytes(b'')
        return root

    def test_all_loaded_is_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._card(tmp, LOADER + 'CORE A=03 N=01 L=01 X=02\r\n'
                                            'MOD MODA.PAT S=01 B=C4200000 T=00000800 E=00000001 F=00000000\r\n')
            report, booting = read_wl_log.read(root)
            self.assertIs(booting, False)
            self.assertTrue(read_wl_log.ok(report, booting))
            self.assertEqual(read_wl_log.main([str(root)]), 0)
            self.assertEqual(read_wl_log.main([str(root / 'Z30' / 'WL.LOG')]), 0)

    def test_failed_mod_and_crash_skip_are_not_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._card(tmp, REPORT)
            report, booting = read_wl_log.read(root)
            self.assertFalse(read_wl_log.ok(report, booting))
            text = '\n'.join(read_wl_log.describe(report, booting))
            self.assertIn('Core API v3: 1 of 3 listed mods loaded', text)
            self.assertIn('GUARD_TE.PAT   a load-time function reported failure [S=0E] detail 0xC4300011', text)
        with tempfile.TemporaryDirectory() as tmp:
            root = self._card(tmp, SKIPPED, booting=True)
            report, booting = read_wl_log.read(root)
            self.assertTrue(booting)
            self.assertFalse(read_wl_log.ok(report, booting))
            self.assertIn('.BOOTING is on the card', '\n'.join(read_wl_log.describe(report, booting)))


if __name__ == '__main__':
    unittest.main()
