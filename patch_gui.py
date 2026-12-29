# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the builder window directly from a source checkout, without installation.

The packaged program starts here too (tools/build_gui_exe.py), also as the
build worker (--wl-worker) and for the release check (--selftest)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'src'))
from wl_builder.app import main

if __name__ == '__main__':
    raise SystemExit(main())
