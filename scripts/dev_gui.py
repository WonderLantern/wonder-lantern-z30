# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Launch the builder window with the NEW front end for development.

Production never changes: the installed GUI (wonder-lantern-z30-gui.exe) keeps
loading src/wl_builder/page.html — the pre-rebuild front end that stays online
until switch-over day (user ruling 2026-12-24). This script only opens a second
window against the fresh build, with the same Api, so the real backend works:
real storage cards, version downloads, builds and sound writes all behave as in
the shipped program. src/wl_builder/page.html is never read or written here.

Usage (from the repository root, in the Python environment the GUI exe comes
from — the editable install already has wl_builder and pywebview):
  python scripts/dev_gui.py          # frontend/dist/page.html — run `npm run build` in frontend/ first
  python scripts/dev_gui.py --vite   # vite dev server with hot reload — run `npm run dev` in frontend/ first

On Windows, `pythonw scripts/dev_gui.py` runs without a console window."""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VITE_URL = 'http://localhost:5173/'


def page_source(argv: Sequence[str], root: Path | None = None) -> tuple[str, str]:
    """What the dev window loads: ('html', page text) or ('url', dev server address)."""
    unknown = [a for a in argv if a != '--vite']
    if unknown:
        raise SystemExit(f'usage: python scripts/dev_gui.py [--vite] (unknown argument: {unknown[0]})')
    if '--vite' in argv:
        return ('url', VITE_URL)
    page = (root or ROOT) / 'frontend' / 'dist' / 'page.html'
    try:
        return ('html', page.read_text(encoding='utf-8'))
    except OSError:
        raise SystemExit(f'{page} does not exist yet — run `npm run build` in frontend/ first') from None


def main(argv: Sequence[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else list(argv)
    from wl_builder import app

    app._ensure_ca_bundle()
    kind, src = page_source(argv)
    import webview
    from wl_builder.app import Api

    api = Api()
    window_args = dict(js_api=api, width=1100, height=800, min_size=(820, 600))
    if kind == 'url':
        webview.create_window('Wonder Lantern Z30 (dev)', url=src, **window_args)
    else:
        webview.create_window('Wonder Lantern Z30 (dev)', html=src, **window_args)
    try:
        webview.start()
    finally:
        api.shutdown()
    return 0


if __name__ == '__main__':
    sys.exit(main())
