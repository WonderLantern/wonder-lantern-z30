# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Launch a built single-file page in a real webview and report when it is ready.

Usage:
    python tools/launch_probe.py --artifact dist/page.html [--gui BACKEND] [--timeout SECS]

Loads the artifact with ``webview.create_window(html=...)`` (html= rather than
url=, so the file:// storage partition cannot interfere), then polls
``window.__APP_READY__ === true`` every 200 ms — the flag the frontend entry
module sets after mounting. Prints ``READY <ms>ms`` and exits 0 on success;
exits 1 on timeout. The timer starts right after pywebview is imported, so the
figure is in-app startup only, not Python interpreter start.

The --gui value is passed to webview.start as-is (e.g. ``gtk`` to pin
WebKitGTK on Linux); omitted = pywebview's default backend per platform.
"""

import argparse
import sys
import time


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--artifact', required=True, help='path to the built page.html')
    parser.add_argument('--gui', default='', help='pywebview backend (empty = platform default)')
    parser.add_argument('--timeout', type=float, default=30.0, help='seconds before giving up')
    args = parser.parse_args()

    with open(args.artifact, encoding='utf-8') as f:
        html = f.read()

    import webview

    started = time.monotonic()  # in-app startup: pywebview imported, interpreter excluded
    result = {'ready': False}

    def wait_ready(window) -> None:
        deadline = started + args.timeout
        while time.monotonic() < deadline:
            try:
                if window.evaluate_js('window.__APP_READY__ === true'):
                    result['ready'] = True
                    print(f'READY {int((time.monotonic() - started) * 1000)}ms')
                    window.destroy()
                    return
            except Exception:
                pass  # page still loading; evaluate_js can throw until the DOM is live
            time.sleep(0.2)
        print(f'TIMEOUT after {args.timeout}s: __APP_READY__ never became true', file=sys.stderr)
        window.destroy()

    kwargs = {'gui': args.gui} if args.gui else {}
    window = webview.create_window('launch-probe', html=html, js_api=None, width=900, height=600, hidden=False)
    webview.start(wait_ready, window, **kwargs)
    return 0 if result['ready'] else 1


if __name__ == '__main__':
    sys.exit(main())
