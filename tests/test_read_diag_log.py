# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""tools/read_diag_log.py: WL-DIAG.LOG sessions and the stock exception record."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

import read_diag_log  # noqa: E402

LINE = '[01:01:05] {} C=8100 B=8484mV F=16.5 T=1234/1200/1180 P=240M U=0/2/2 E={}\r\n'
DIAG = (
    LINE.format('TICK', '0')
    + '=== N=31 I=6926A9DF W=12-25 v0.9.1\r\n'
    + LINE.format('ERR', '1 R=8 G=974')
    + LINE.format('SNAP', '1 R=8 G=974 X=1234')
)
EXCEPTION = (
    '\x1b[31m\n**** !! exception !! ****\n excpno [2] = Data abort.\nVer.01.20.a0\n'
    '2026/12/25 03:04:05(UTC)\n task       : [MENU]\n'
    '   R[14](LR)=10465990, R[15](PC)=C4100010\n CP15 C[5] DFSR =00000005, IFSR =00000000\n'
    '      C[6] DFAR =00000008, IFAR =00000000\n'
)
LOADER = 'WL.PATCH S=01 B=C4100000 T=00012345 E=00000042 K=014 V=204 R=1A2B3C4D F=00000000\r\n'


class ReadDiagLogTests(unittest.TestCase):
    def run_tool(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(read_diag_log.main([str(a) for a in args]), 0)
        return out.getvalue()

    def test_sessions_and_events(self):
        first, second = read_diag_log.parse_diag(DIAG)
        self.assertIsNone(first['build'])
        self.assertEqual(first['events'][0]['event'], 'TICK')
        self.assertEqual((second['build'], second['resident_id']), ('12-25 v0.9.1', '6926A9DF'))
        self.assertEqual(second['events'][1]['error_page'], 974)
        self.assertEqual(second['events'][1]['exception_bytes'], 1234)

    def test_half_press_counts_with_old_and_current_field_names(self):
        counts, gates = '92/38/37/36/0/36/36', '1/2/3/4/5/6/7/8'
        text = (
            LINE.format('SNAP', f'0 H={counts}')
            + LINE.format('SNAP', f'0 H={counts} G={gates}')
            + LINE.format('SNAP', f'1 R=8 G=974 X=1234 H={counts} HG={gates}')
            + LINE.format('SNAP', '0 H=1/2')
        )
        sessions = read_diag_log.parse_diag(text)
        early, previous, current, broken = sessions[0]['events']
        self.assertEqual(early['half_press'], counts)
        self.assertNotIn('half_gates', early)
        self.assertEqual(previous['half_gates'], gates)
        self.assertNotIn('error_page', previous)
        self.assertEqual((current['error_page'], current['exception_bytes']), (974, 1234))
        self.assertEqual((current['half_press'], current['half_gates']), (counts, gates))
        self.assertIn('unknown', broken)
        self.assertIn(
            f'half-press {counts}; half-press gates {gates}', read_diag_log.describe(sessions, None, None)[-2]
        )

    def test_a_line_that_is_not_understood_is_kept(self):
        self.assertEqual(read_diag_log.parse_diag('half a li')[0]['events'], [dict(unknown='half a li')])

    def test_card_root_names_the_error_and_places_the_exception(self):
        with tempfile.TemporaryDirectory() as folder:
            z30 = Path(folder) / 'Z30'
            z30.mkdir()
            for name, text in (('WL-DIAG.LOG', DIAG), ('WL-EXC.LOG', EXCEPTION), ('WL.LOG', LOADER)):
                (z30 / name).write_bytes(text.encode('ascii'))
            text = self.run_tool(folder)
            self.assertIn('last error 8 (settings were not saved) on page 974 (menu/framework)', text)
            self.assertIn('Stock exception record: Data abort.', text)
            self.assertIn('PC 0xC4100010 (this card file + 0x10)', text)
            self.assertIn('LR 0x10465990 (stock firmware or resident code)', text)
            parsed = json.loads(self.run_tool('--json', z30 / 'WL-EXC.LOG'))
        self.assertIsNone(parsed['sessions'])
        self.assertEqual((parsed['exception']['task'], parsed['exception']['registers']['DFAR']), ('MENU', 8))

    def test_watchdog_record(self):
        record = read_diag_log.parse_exception('\x1b[31m\n**** !! watchdog !! ****\ncpu no:1\n')
        self.assertEqual((record['kind'], record['registers']), ('watchdog', {}))

    def test_error_names_follow_the_menu_codes(self):
        source = (ROOT / 'src/z30_extensions/features/menu/framework.py').read_text(encoding='utf-8')
        keys = source.split('ERROR_KEYS = (')[1].split(')')[0].count(',') + 1
        self.assertEqual(len(read_diag_log.ERRORS), keys)


if __name__ == '__main__':
    unittest.main()
