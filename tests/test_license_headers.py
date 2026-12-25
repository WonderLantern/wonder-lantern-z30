# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Every tracked source file names its licence and copyright holder in its first lines."""
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUFFIXES = {'.py', '.c', '.h', '.ld', '.sh', '.html', '.ts', '.tsx', '.mjs'}
HEAD_LINES = 8


class LicenseHeaderTests(unittest.TestCase):
    def test_ts_suffixes_are_scanned(self):
        self.assertTrue({'.ts', '.tsx', '.mjs'}.issubset(SUFFIXES))

    def test_every_source_file_has_a_header(self):
        try:
            listed = subprocess.run(['git', 'ls-files', '-z'], cwd=ROOT, capture_output=True, check=True).stdout
        except (OSError, subprocess.CalledProcessError):
            self.skipTest('needs a git checkout')
        missing = []
        for name in listed.decode('utf-8').split('\0'):
            path = ROOT / name
            if path.suffix not in SUFFIXES or not path.is_file():
                continue
            with path.open(encoding='utf-8') as source:
                head = ''.join(line for _, line in zip(range(HEAD_LINES), source))
            if 'SPDX-License-Identifier: ' not in head or 'Copyright (c) ' not in head:
                missing.append(name)
        self.assertEqual(missing, [], 'add the SPDX and copyright lines (CONTRIBUTING.md)')


if __name__ == '__main__':
    unittest.main()
