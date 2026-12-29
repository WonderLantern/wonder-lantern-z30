# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline Z30 C1.20 map of the i menu and custom-control (Fn) settings and choice pages.

Static reading only: no camera, no emulation, no firmware changes. Prints JSON with
  - the i-menu slot settings and button-function settings from the property table,
  - every row of the stock choice pages (i-menu items, Fn1/Fn2 functions) with the
    value its OK callback stores,
  - the button-code -> setting-key mapper.
Background: docs/quick-access-research.md.
"""
import argparse
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from z30_extensions.container import extract_eg
from z30_extensions.platform.z30_120 import StockImage, sha256

GET, SET = 0x10465984, 0x10465990
PAGE_OBJECTS = 0xC1832D24          # 44-byte page objects; +40 -> page description
PROPERTY_NAMES, PROPERTY_KEYS, PROPERTY_COUNT = 0x1204EA5C, 0x1204EFC8, 347
CHOICE_PAGES = {
    0x14D: ('i menu items, photo', None),
    0x171: ('i menu items, movie', None),
    0x14F: ('Fn1 functions, photo', 0x1141),
    0x151: ('Fn2 functions, photo', 0x1144),
}
CUSTOM_CONTROLS_PAGES = {0x14E: 'custom controls, photo (f2)', 0x172: 'custom controls, movie (g2)'}
BUTTON_MAPPER = 0x10359810         # (button code) -> setting key, by photo/movie mode
INTERESTING = ('CustomizeImenu', 'FuncFn', 'FuncAeAf', 'FuncMultiSelector', 'FuncMovieRec',
               'FuncLens', 'FuncRelease', 'ReverseDial', 'SwapCmdDial', 'CmdDial', 'ButtonHold')


def properties(stock):
    out = []
    for index in range(PROPERTY_COUNT):
        pointer, = stock.words(PROPERTY_NAMES + index * 4, 1)
        name = stock.read(pointer, 180).split(b'\0')[0].decode('ascii')
        if not any(word in name for word in INTERESTING):
            continue
        key, = stock.words(PROPERTY_KEYS + index * 4, 1)
        group, local = divmod(key, 256)
        start, count = struct.unpack('<HH', stock.read(0x114F774C + group * 28 + 12, 4))
        kind, length, storage, _ = stock.words(0x114EB97C + (start + local) * 16, 4)
        out.append(dict(name=name.removeprefix('eDSID_Setting_'), key=hex(key), storage=hex(storage)))
    return out


def page(stock, index):
    obj = stock.words(PAGE_OBJECTS + index * 44, 11)
    header = stock.words(obj[10], 7)
    rows = header[5] & 0xFFFF
    return dict(description=obj[10], flags=header[0], controls=header[3], dispatch=header[4], rows=rows)


def stored_value(md, stock, function):
    """The r1 immediate passed to the settings setter by a choice-row callback."""
    r1 = None
    for ins in md.disasm(stock.read(function, 160), function):
        if ins.mnemonic in ('movs', 'mov.w', 'movw') and ins.op_str.startswith('r1, #'):
            r1 = int(ins.op_str.split('#')[1], 0)
        elif ins.mnemonic in ('bl', 'b.w', 'b') and ins.op_str == f'#{SET:#x}':
            return r1
        elif ins.mnemonic.startswith('pop') and 'pc' in ins.op_str:
            return None
    return None


def choice_rows(md, stock, index):
    p = page(stock, index)
    dispatch = stock.words(p['dispatch'], p['rows'])
    rows = []
    for row in range(p['rows']):
        control = struct.unpack('<7I', stock.read(p['controls'] + row * 28, 28))
        quads = [stock.words(dispatch[row] + k * 16, 4) for k in range(6)] if dispatch[row] else []
        callbacks = [q[1] & ~1 for q in quads if q[0] in (0x25B, 0x256) and q[1]]
        value = stored_value(md, stock, callbacks[0]) if callbacks else None
        rows.append(dict(row=row, text=hex(control[0]), control_id=hex(control[6]),
                         callback=hex(callbacks[0]) if callbacks else None,
                         value=None if value is None else hex(value)))
    return dict(page=hex(index), rows=p['rows'], flags=hex(p['flags']),
                controls=hex(p['controls']), dispatch=hex(p['dispatch']), items=rows)


def button_map(md, stock):
    """Read the compare/branch chain of the mapper: button code -> setting key."""
    pairs = []
    for ins in md.disasm(stock.read(BUTTON_MAPPER, 0x9E), BUTTON_MAPPER):
        if ins.mnemonic == 'movw' and ins.op_str.startswith('r0, #'):
            pairs.append((ins.address, int(ins.op_str.split('#')[1], 0)))
    return [dict(at=hex(a), key=hex(k)) for a, k in pairs]


LIVE_VIEW_ACTION = 0x10301F36     # live-view (view kind 0) action switch
LIVE_VIEW_SWITCH = 0x10301F4E     # tbb table, action codes 0..0x38
LIVE_VIEW_SWITCH_HIGH = 0x10302002  # tbb table, action codes 0xAA..0xBA
FN_HANDLERS = {0x1036938C: 'Fn1 press (keys 0x1141 photo / 0x1170 movie)',
               0x103693EE: 'Fn2 press (keys 0x1144 photo / 0x1173 movie)'}


def bl_target(stock, address):
    a, b = struct.unpack('<HH', stock.read(address, 4))
    if a & 0xF800 != 0xF000 or b & 0xD000 != 0xD000:
        return None
    sign = a >> 10 & 1
    i1, i2 = 1 ^ (b >> 13 & 1) ^ sign, 1 ^ (b >> 11 & 1) ^ sign
    imm = sign << 24 | i1 << 23 | i2 << 22 | (a & 1023) << 12 | (b & 2047) << 1
    return address + 4 + imm - (sign << 25)


def fn_path(stock):
    """Live-view action switch cases that call the Fn press handlers (the BL sites to retarget)."""
    cases = []
    for table, first, count in ((LIVE_VIEW_SWITCH, 0, 0x39), (LIVE_VIEW_SWITCH_HIGH, 0xAA, 0x11)):
        for i, step in enumerate(stock.read(table, count)):
            case = table + 2 * step
            for offset in range(0, 12, 2):
                target = bl_target(stock, case + offset)
                if target in FN_HANDLERS:
                    cases.append(dict(action=hex(first + i), case=hex(case), bl_site=hex(case + offset),
                                      handler=hex(target), meaning=FN_HANDLERS[target]))
                    break
    sites = sorted(c['bl_site'] for c in cases)
    if sites != ['0x1030209c', '0x103020a2', '0x103021ca', '0x103021da']:
        raise ValueError(f'Unexpected Fn press call sites: {sites}')
    return dict(view_dispatch='0x10310bf8 -> [0xc201a36c + view*4] +0x14; view 0 object 0xc18292b0 '
                              '+0x14 = 0x10302221 -> 0x10301f36',
                action_switch=hex(LIVE_VIEW_ACTION), cases=cases)


def main():
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--source', type=Path, default=Path('Z_30_0120.bin'))
    p.add_argument('--report', type=Path)
    args = p.parse_args()
    raw = args.source.read_bytes()
    stock = StockImage(raw if len(raw) == 33939514 else extract_eg(raw))
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    report = dict(
        stock_eg_sha256=sha256(stock.data),
        settings=properties(stock),
        custom_controls_pages={hex(i): dict(name=n, **{k: hex(v) for k, v in page(stock, i).items()})
                               for i, n in CUSTOM_CONTROLS_PAGES.items()},
        choice_pages={name: choice_rows(md, stock, i) for i, (name, _) in CHOICE_PAGES.items()},
        button_mapper=dict(address=hex(BUTTON_MAPPER), keys=button_map(md, stock)),
        fn_press_path=fn_path(stock),
        scope='static tables and the live-view Fn press path; i-menu cell drawing/opening and '
              'Fn + dial dispatch not traced',
        camera_verified=False)
    text = json.dumps(report, indent=1)
    if args.report:
        args.report.write_text(text, encoding='utf-8')
    else:
        print(text)


if __name__ == '__main__':
    main()
