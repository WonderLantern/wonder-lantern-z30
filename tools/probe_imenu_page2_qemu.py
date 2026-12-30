# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""QEMU-only check of imenu-page2 on the stock f1 grid (custom setting f1, page 0x14C).

Boots stock firmware, opens the menu, writes the build's edits and tail (as the card
loader does, after boot initialized the scatter data), then on the f1 grid:
down twice (row 2 -> page 2), right, OK into the item list (0x14D), down one row
and OK, then up on the top row (back to page 1). Records the active page, the
focused cell, the page flag, the page-2 codes, the stock slots 0x1135..0x1140 and a
screenshot after each step. The live i menu itself does not open in QEMU
(docs/portrait-ui.md v21), so its flips are covered offline (tests/test_imenu_page2.py).
"""
import argparse
import json
import sys
from pathlib import Path

F1_GRID, F1_LIST = 0x14C, 0x14D
UP, DOWN, LEFT, RIGHT, OK = 0x253, 0x254, 0x255, 0x256, 0x27E
PAGES = 0xC1832D24
F1_CELL = 0xC182E854


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--qemu-root', type=Path, required=True)
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--image', type=Path, required=True)
    p.add_argument('--report', type=Path, required=True)
    p.add_argument('--language', choices=('en', 'zh-Hans', 'zh-Hant'), default='zh-Hans')
    a = p.parse_args()
    sys.path.insert(0, str(a.qemu_root.resolve() / 'tools'))
    from display_session import Session, png_from_ppm

    report = json.loads(a.report.read_text(encoding='utf-8'))
    s = Session(str(a.output_dir.resolve()))
    steps = []
    try:
        def half(address):
            return int.from_bytes(s.remote.memory(address, 2), 'little', signed=True)

        def word(address):
            return int.from_bytes(s.remote.memory(address, 4), 'little')

        def write(address, data):
            for off in range(0, len(data), 1024):
                v = data[off:off + 1024]
                assert s.remote.command(f'M{address + off:x},{len(v):x}:' + v.hex()) == 'OK'

        def call(function, args):
            return int(s.input(function, args)['registers']['r0'], 16)

        def observe(name):
            s.run_for(1.5)
            state_base = word(int(report['features']['menu_framework']['state_anchor'], 16))
            block = state_base + report['features']['imenu_page2_state']['state_offset'] if state_base else 0
            state = dict(step=name, active=hex(call(0x1046109a, [])), cell=half(F1_CELL),
                         page=word(block) if block else None,
                         page2=list(s.remote.memory(block + 4, 12)) if block else None,
                         stock=[call(0x10465984, [0x1135 + i]) for i in range(12)])
            (s.out / (name + '.png')).write_bytes(png_from_ppm((s.graphics / 'gui-latest.ppm').read_bytes()))
            steps.append(state)
            print(json.dumps(state), flush=True)
            return state

        def key(event):
            s.input(0x103ce96e, [event], seconds=10)

        s.input(0x102355ee, [0xc182e688, 1])
        s.run_for(2)
        image = a.image.read_bytes()
        for e in report['edits']:
            address = 0x10020000 + int(e['offset'], 16)
            old, new = bytes.fromhex(e['expected_hex']), bytes.fromhex(e['replacement_hex'])
            assert s.remote.memory(address, len(old)) == old, hex(address)
            in_scatter = 0x11f81c94 <= address and address + len(old) <= 0x12079eec
            write(0xc1800000 + address - 0x11f81c94 if in_scatter else address, new)
        size = (a.qemu_root / '.local/firmware/eg2090_0120a0.bi').stat().st_size
        write(0x10020000 + size - 2, image[size - 2:])
        lang, font = {'en': (3, 1), 'zh-Hans': (26, 8), 'zh-Hant': (27, 9)}[a.language]
        call(0x10465990, [0x1400, lang])
        call(0x10452cc0, [font])
        call(int(report['features']['menu_framework']['functions']['ensure'], 16), [])
        call(0x1045f732, [2, F1_GRID])
        observe('10-f1-page1')
        key(DOWN)
        observe('11-down-row2')
        key(DOWN)
        observe('12-down-page2')
        key(RIGHT)
        observe('13-right')
        key(OK)
        observe('14-list')
        key(DOWN)
        observe('15-list-down')
        key(OK)
        observe('16-chosen')
        # Our rows follow the 35 stock ones on page 2: move down to the first and choose it.
        obj = PAGES + F1_LIST * 44
        key(OK)
        for _ in range(45):
            if half(obj + 22) + half(obj + 24) >= 35:
                break
            key(DOWN)
            s.run_for(.3)
        observe('17-list-our-row', )
        key(OK)
        observe('18-chosen-ours')
        key(UP)
        observe('19-up-page1')
        key(OK)
        for _ in range(45):
            key(DOWN)
            s.run_for(.2)
        observe('20-page1-list-bottom')
        s.audit.append(dict(imenu_page2_steps=steps))
        s.write_audit()
        print('DONE', len(steps), flush=True)
    finally:
        s.close()


if __name__ == '__main__':
    main()
