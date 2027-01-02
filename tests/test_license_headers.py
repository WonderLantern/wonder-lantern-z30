# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Every tracked source file names its licence and copyright holder in its first lines."""
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUFFIXES = {'.py', '.c', '.h', '.ld', '.sh', '.html', '.ts', '.tsx', '.mjs',
            '.js', '.css', '.cs', '.ps1', '.inc', '.m', '.S'}
HEAD_LINES = 8
DEFAULT_LICENSE = 'LicenseRef-Wonder-Lantern-Community-2.0'
WHITEBOX = {f'src/z30_extensions/host/cloud_np3/{n}.py' for n in ('whitebox_fc', 'nonfc_ops', 'whitebox_compiler')}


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
                continue
            identifier = head.split('SPDX-License-Identifier: ', 1)[1].splitlines()[0]
            identifier = identifier.removesuffix(' -->').removesuffix(' */')
            if name in WHITEBOX:
                self.assertEqual(identifier, 'LicenseRef-MIT-NC', name)
            else:
                self.assertIn(identifier, (DEFAULT_LICENSE, DEFAULT_LICENSE + ' AND MIT'), name)
        self.assertEqual(missing, [], 'add the SPDX and copyright lines (CONTRIBUTING.md)')

    def test_project_license_and_notices(self):
        self.assertTrue((ROOT / 'LICENSE').read_text(encoding='utf-8').startswith('Wonder Lantern Community License 2.0'))
        self.assertIn(DEFAULT_LICENSE, (ROOT / 'NOTICE').read_text(encoding='utf-8'))
        for name in ('Wonder-Lantern-Z30-MIT.txt', 'Wonder-Lantern.txt', 'Z30-Direct-ISP-Tool-Whitebox-MIT-NC.txt'):
            self.assertTrue((ROOT / 'licenses' / name).is_file(), name)

    def test_lut_studio_notice(self):
        name = 'LUT-Studio-MIT.txt'
        license_text = (ROOT / 'licenses' / name).read_text(encoding='utf-8')
        self.assertIn('Copyright (c) 2026 shisongsong', license_text)
        self.assertIn('Permission is hereby granted', license_text)
        self.assertIn('licenses/' + name, (ROOT / 'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8'))
        self.assertIn(name, (ROOT / 'tools' / 'build_gui_exe.py').read_text(encoding='utf-8'))

    def test_burst_notice(self):
        name = 'Z30BOOST.txt'
        text = (ROOT / 'licenses' / name).read_text(encoding='utf-8')
        self.assertIn('Copyright (c) 2026 Z30BOOST contributors', text)
        self.assertIn('Permission is hereby granted', text)
        self.assertIn('licenses/' + name, (ROOT / 'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8'))
        self.assertIn(name, (ROOT / 'tools' / 'build_gui_exe.py').read_text(encoding='utf-8'))

    def test_sharing_kit_notices(self):
        from tools.build_tcp_test import write_notices

        name = 'licenses/BearSSL-MIT.txt'
        notice = (ROOT / name).read_bytes()
        self.assertIn(b'Copyright (c) 2016 Thomas Pornin', notice)
        self.assertIn(b'Permission is hereby granted', notice)
        self.assertIn(name, (ROOT / 'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8'))
        for external in (None, notice):
            with self.subTest(airdrop=external is not None), tempfile.TemporaryDirectory() as tmp:
                folder = Path(tmp)
                write_notices(folder, external)
                for filename in ('LICENSE', 'NOTICE'):
                    self.assertEqual((folder / filename).read_bytes(), (ROOT / filename).read_bytes())
                bear = folder / 'BearSSL-LICENSE.txt'
                if external is None:
                    self.assertFalse(bear.exists())
                else:
                    self.assertEqual(bear.read_bytes(), external)

    def test_generated_headers_use_current_license(self):
        for path in [*(ROOT / 'tools').glob('*.py'), ROOT / 'modules/free_wifi/build.py']:
            lines = path.read_text(encoding='utf-8').splitlines()[HEAD_LINES:]
            for line in lines:
                if '# SPDX-License-Identifier: ' in line:
                    self.assertIn('# SPDX-License-Identifier: ' + DEFAULT_LICENSE, line, path.name)


if __name__ == '__main__':
    unittest.main()
