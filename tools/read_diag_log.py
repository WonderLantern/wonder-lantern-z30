#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Read what Status > Export log leaves on a card: Z30/WL-DIAG.LOG and Z30/WL-EXC.LOG.

  python tools/read_diag_log.py E:/
  python tools/read_diag_log.py WL-DIAG.LOG
  python tools/read_diag_log.py WL-EXC.LOG
  python tools/read_diag_log.py --json E:/

WL-DIAG.LOG holds one line per event, grouped by camera start. WL-EXC.LOG is the stock
firmware's own record of its last CPU exception or watchdog stop; given a card root, its
addresses are compared with the place Z30/WL.LOG says the card file was loaded to, which
only helps while the card file is still the one that was running when the camera stopped.
The format is described in docs/diagnostic-log.md.
"""

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from z30_extensions import card  # noqa: E402

DIAG_NAME, EXC_NAME = 'WL-DIAG.LOG', 'WL-EXC.LOG'
FEATURES = ROOT / 'src' / 'z30_extensions' / 'features'

# RESULT codes in the order of features/menu/framework.ERROR_KEYS.
ERRORS = (
    'sound file is empty',
    'sound file is missing',
    'sound file could not be read',
    'sound file is invalid',
    'sound file could not be closed',
    'sound is busy',
    'sound queue failed',
    'audio failed',
    'settings were not saved',
    'electronic VR requires leaving Open gate',
    'high-speed burst requires silent photography and JPEG only',
    'exit high-speed burst first',
    'turn off pre-capture and live photo first',
    'check the card or wait for the burst to finish',
)
SESSION = re.compile(r'=== N=(?P<features>\d+)(?: I=(?P<resident_id>[0-9A-F]{8}))? W=(?P<build>.*)')
EVENT = re.compile(
    r'\[(?P<time>\d+:\d\d:\d\d)\] (?P<event>[A-Z]+) C=(?P<card>[0-9A-F]{4}) B=(?P<battery_mv>\d+)mV'
    r' F=(?P<focal>[\d.]+) T=(?P<temperatures>[\d/]+) P=(?P<pool_mb>\d+)M U=(?P<ui>[\d/]+) E=(?P<errors>\d+)'
    r'(?: R=(?P<error_code>\d+) G=(?P<error_page>\d+))?(?: X=(?P<exception_bytes>\d+))?'
    # Early experimental builds wrote H= alone, then used G= after H=.
    r'(?: H=(?P<half_press>\d+(?:/\d+){6})(?: (?:HG|G)=(?P<half_gates>\d+(?:/\d+){7}))?)?'
)
NUMBERS = ('battery_mv', 'pool_mb', 'errors', 'error_code', 'error_page', 'exception_bytes')
STOCK_CODE = range(0x10020000, 0x1207E03A)


def page_names():
    """{menu page index: 'folder/file[, ...]'} from the *INDEX constants of the features."""
    names = {}
    for path in sorted(FEATURES.rglob('*.py')):
        for index in re.findall(r'^\w*INDEX = (\d{3})\b', path.read_text(encoding='utf-8'), re.M):
            names.setdefault(int(index), []).append(path.relative_to(FEATURES).with_suffix('').as_posix())
    return {index: ', '.join(files) for index, files in names.items()}


def parse_diag(text):
    """Sessions with their events; lines before the first session line get a session of their own."""
    sessions = []
    for line in filter(None, (line.strip() for line in text.splitlines())):
        if head := SESSION.fullmatch(line):
            sessions.append(dict(head.groupdict(), features=int(head['features']), events=[]))
            continue
        if not sessions:
            sessions.append(dict(features=None, resident_id=None, build=None, events=[]))
        if event := EVENT.fullmatch(line):
            values = {key: value for key, value in event.groupdict().items() if value is not None}
            values.update({key: int(values[key]) for key in NUMBERS if key in values})
            sessions[-1]['events'].append(values)
        else:
            sessions[-1]['events'].append(dict(unknown=line))
    return sessions


def parse_exception(text):
    """The parts of the stock record that tell what stopped, where and when."""
    text = re.sub(r'\x1b\[[\d;]*m', '', text)

    def find(pattern):
        match = re.search(pattern, text)
        return match[1].strip() if match else None

    registers = {name: int(value, 16) for name, value in re.findall(r'\((LR|PC)\)\s*=([0-9A-F]{8})', text)}
    registers |= {name: int(value, 16) for name, value in re.findall(r'(DFSR|IFSR|DFAR|IFAR) =([0-9A-F]{8})', text)}
    return dict(
        kind='watchdog' if '!! watchdog !!' in text else find(r'excpno \[\d+\] = (.*)'),
        time=find(r'(\d+/\d+/\d+ \d\d:\d\d:\d\d)\(UTC\)'),
        firmware=find(r'(Ver\.\S+)'),
        task=find(r'task\s+: \[(.*)\]'),
        registers=registers,
    )


def place(address, loader):
    """What the code at address belongs to, as far as the loader line can tell."""
    if address in STOCK_CODE:
        return 'stock firmware or resident code'
    if loader and loader.get('status_code') == 1:
        base, size = (int(loader['raw'].get(key, '0'), 16) for key in 'BT')
        if base <= address < base + size:
            return f'this card file + 0x{address - base:X}'
    return 'other memory'


def read(path):
    """(sessions, exception, loader); a part whose file is missing is None."""
    path = Path(path)
    if path.is_file():
        raw = path.read_bytes()
        if raw[:1] == b'\x1b':
            return None, parse_exception(raw.decode('ascii', 'replace')), None
        return parse_diag(raw.decode('ascii', 'replace')), None, None

    def text(name):
        for file in (path / 'Z30' / name, path / name):
            if file.is_file():
                return file.read_text(encoding='ascii', errors='replace')
        return None

    diag, exception, loader = text(DIAG_NAME), text(EXC_NAME), text('WL.LOG')
    if diag is None and exception is None:
        raise FileNotFoundError(f'no {DIAG_NAME} or {EXC_NAME} in {path}')
    return (
        None if diag is None else parse_diag(diag),
        None if exception is None else parse_exception(exception),
        None if loader is None else card.parse_loader_log(loader),
    )


def describe(sessions, exception, loader):
    lines = []
    pages = page_names()
    for session in sessions or ():
        if session['build'] is None:
            lines.append(
                'Start with an unknown build (an older card file wrote these lines, or the first ones were dropped)'
            )
        else:
            ident = f', resident {session["resident_id"]}' if session['resident_id'] else ''
            lines.append(f'Start with build {session["build"]}, {session["features"]} features{ident}')
        for event in session['events']:
            if 'unknown' in event:
                lines.append(f'  not understood: {event["unknown"]}')
                continue
            line = (
                f'  {event["time"]} {event["event"]:<5} battery {event["battery_mv"]} mV, {event["focal"]} mm,'
                f' image memory {event["pool_mb"]} MB, errors {event["errors"]}'
            )
            if 'error_code' in event:
                code, page = event['error_code'], event['error_page']
                name = ERRORS[code] if code < len(ERRORS) else 'unknown code'
                line += f'; last error {code} ({name}) on page {page} ({pages.get(page, "unknown page")})'
            if 'exception_bytes' in event:
                line += f'; {event["exception_bytes"]} bytes of exception record exported'
            if 'half_press' in event:
                line += f'; half-press {event["half_press"]}'
            if 'half_gates' in event:
                line += f'; half-press gates {event["half_gates"]}'
            lines.append(line)
    if exception:
        lines.append(f'Stock exception record: {exception["kind"] or "unknown kind"}')
        for key in ('time', 'firmware', 'task'):
            if exception[key]:
                lines.append(f'  {key}: {exception[key]}' + (' UTC' if key == 'time' else ''))
        for name, value in exception['registers'].items():
            where = f' ({place(value, loader)})' if name in ('LR', 'PC') else ''
            lines.append(f'  {name} 0x{value:08X}{where}')
        lines.append('  The record stays in the camera until the next exception: compare its time with the freeze.')
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('path', type=Path, help='card root, or one WL-DIAG.LOG / WL-EXC.LOG file')
    parser.add_argument('--json', action='store_true', help='print the parsed content as JSON')
    args = parser.parse_args(argv)
    try:
        sessions, exception, loader = read(args.path)
    except OSError as error:
        parser.exit(2, f'read_diag_log: {error}\n')
    if args.json:
        print(json.dumps(dict(sessions=sessions, exception=exception), indent=2))
    else:
        print('\n'.join(describe(sessions, exception, loader)))
    return 0


if __name__ == '__main__':
    sys.exit(main())
