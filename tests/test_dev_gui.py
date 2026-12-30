# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The dev launcher (scripts/dev_gui.py) opens the NEW front end for development:
frontend/dist/page.html by default, or the vite dev server with --vite. Production
keeps loading src/wl_builder/page.html and is never touched by the script."""

import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_dev_gui():
    spec = importlib.util.spec_from_file_location('dev_gui', ROOT / 'scripts' / 'dev_gui.py')
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class DevGuiTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_default_loads_built_dist_page(self):
        mod = load_dev_gui()
        dist = self.root / 'frontend' / 'dist'
        dist.mkdir(parents=True)
        (dist / 'page.html').write_text('<!doctype html>new front end', encoding='utf-8')
        self.assertEqual(mod.page_source([], root=self.root), ('html', '<!doctype html>new front end'))

    def test_vite_flag_loads_dev_server_url(self):
        mod = load_dev_gui()
        self.assertEqual(mod.page_source(['--vite'], root=self.root), ('url', 'http://localhost:5173/'))

    def test_missing_dist_tells_how_to_build(self):
        mod = load_dev_gui()
        with self.assertRaises(SystemExit) as ctx:
            mod.page_source([], root=self.root)
        self.assertIn('npm run build', str(ctx.exception))

    def test_unknown_argument_shows_usage(self):
        mod = load_dev_gui()
        with self.assertRaises(SystemExit) as ctx:
            mod.page_source(['--old'], root=self.root)
        self.assertIn('usage', str(ctx.exception))


if __name__ == '__main__':
    unittest.main()
