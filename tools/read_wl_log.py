#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Read Z30/WL.LOG from a card: the loader's result, then Core's per-mod load results.

  python tools/read_wl_log.py E:/
  python tools/read_wl_log.py E:/Z30/WL.LOG
  python tools/read_wl_log.py --json E:/

The camera rewrites WL.LOG on every boot that finds WL.PATCH: the resident loader's
line first, then (Core with mods listed in MODS.LST, or a crash-loop skip) one CORE
line and one MOD line per MODS.LST entry. Given a card root, also reports whether
Z30/MODS/.BOOTING is present (the crash-loop guard: Core skips every mod while it is).
Exit code 0 when WL.PATCH and every listed mod loaded and no mod was skipped.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from z30_extensions import card  # noqa: E402

BOOTING = Path('Z30') / 'MODS' / '.BOOTING'


def read(path):
    """(report, booting) for a card root or a WL.LOG file; booting is None for a bare file."""
    path = Path(path)
    log = path if path.is_file() else path / card.LOG_PATH
    report = card.parse_wl_log(log.read_text(encoding='ascii', errors='replace'))
    booting = None if path.is_file() else (path / BOOTING).exists()
    return report, booting


def ok(report, booting):
    loader, core = report['loader'], report['core']
    if not loader or loader['status_code'] != 1 or booting:
        return False
    return core is None or (not core['status'] & 1 and all(m['loaded'] for m in report['mods']))


def describe(report, booting):
    lines = []
    loader = report['loader']
    if not loader:
        lines.append('WL.PATCH: no loader line (not written by the resident loader)')
    else:
        version = f" (loader {loader['loader_version']})" if 'loader_version' in loader else ''
        lines.append(f"WL.PATCH: {loader['status']} [S={loader['status_code']:02X}]{version}")
        detail = loader['raw'].get('F')
        if loader['status_code'] != 1 and detail and int(detail, 16):
            lines.append(f'  failing address / offset: 0x{detail}')
    core = report['core']
    if core is None:
        lines.append('Core: no report (no mods listed, or this WL.PATCH has no Core)')
    else:
        lines.append(f"Core API v{core['api_version']}: {core['loaded']} of {core['listed']} listed mods loaded")
        lines += [f'  {flag}' for flag in core['flags'] if flag != 'sealed']
        if core['status'] and not core['status'] & 2:
            lines.append('  not sealed: the buses were never published')
    for mod in report['mods']:
        line = f"  {mod['file'] or '?':<14} {mod['status']} [S={mod['status_code']:02X}]"
        if mod['loaded']:
            line += f" tail 0x{mod['base']:08X} + 0x{mod['tail_size']:X}, {mod['edits']} edits"
        elif mod['detail']:
            line += f" detail 0x{mod['detail']:08X}"
        lines.append(line)
    if booting:
        lines.append('Z30/MODS/.BOOTING is on the card: the last boot did not get through the boot window, '
                     'so the next boot skips every mod. Delete it after fixing MODS.LST.')
    elif booting is False and core and core['status'] & 1:
        lines.append('Z30/MODS/.BOOTING is gone now: the next boot loads the mods again.')
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('path', type=Path, help='card root (or any folder with Z30/WL.LOG), or the WL.LOG file')
    parser.add_argument('--json', action='store_true', help='print the parsed report as JSON')
    args = parser.parse_args(argv)
    try:
        report, booting = read(args.path)
    except OSError as error:
        parser.exit(2, f'read_wl_log: {error}\n')
    if args.json:
        print(json.dumps(dict(report, booting=booting), indent=2))
    else:
        print('\n'.join(describe(report, booting)))
    return 0 if ok(report, booting) else 1


if __name__ == '__main__':
    sys.exit(main())
