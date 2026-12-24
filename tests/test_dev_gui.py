# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The dev launcher (scripts/dev_gui.py) opens the NEW front end for development:
frontend/dist/page.html by default, or the vite dev server with --vite. Production
keeps loading src/wl_builder/page.html and is never touched by the script."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def load_dev_gui():
    spec = importlib.util.spec_from_file_location('dev_gui', ROOT / 'scripts' / 'dev_gui.py')
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_default_loads_built_dist_page(tmp_path):
    mod = load_dev_gui()
    dist = tmp_path / 'frontend' / 'dist'
    dist.mkdir(parents=True)
    (dist / 'page.html').write_text('<!doctype html>new front end', encoding='utf-8')
    assert mod.page_source([], root=tmp_path) == ('html', '<!doctype html>new front end')


def test_vite_flag_loads_dev_server_url(tmp_path):
    mod = load_dev_gui()
    assert mod.page_source(['--vite'], root=tmp_path) == ('url', 'http://localhost:5173/')


def test_missing_dist_tells_how_to_build(tmp_path):
    mod = load_dev_gui()
    with pytest.raises(SystemExit) as exc:
        mod.page_source([], root=tmp_path)
    assert 'npm run build' in str(exc.value)


def test_unknown_argument_shows_usage(tmp_path):
    mod = load_dev_gui()
    with pytest.raises(SystemExit) as exc:
        mod.page_source(['--old'], root=tmp_path)
    assert 'usage' in str(exc.value)
