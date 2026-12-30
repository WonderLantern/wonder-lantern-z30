# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""QEMU-only: can the stock "open a menu page from the i menu" request open an extension page?

The photo i menu opens some menu pages itself (0x103DF73E and nearby): it records the
page with 0x10462B28(page, id) and posts event 0x20008 with 0x10486076. The i menu
does not open in QEMU (docs/portrait-ui.md v21), so this calls the same two functions
from the screen QEMU boots to, first for the stock custom controls page (0x14E, the
one the i menu opens for item 0x33), then for an extension page of the build
(--page, default the film grain page), and records the active page and a screenshot.
"""
import argparse
import json
import sys
from pathlib import Path

PAGES = 0xC1832D24
REQUEST, POST, EVENT, ID = 0x10462B28, 0x10486076, 0x20008, 0x14C6


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--qemu-root', type=Path, required=True)
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--image', type=Path, required=True)
    p.add_argument('--report', type=Path, required=True)
    p.add_argument('--page', type=int, default=975, help='extension page index (975: film grain)')
    a = p.parse_args()
    sys.path.insert(0, str(a.qemu_root.resolve() / 'tools'))
    from display_session import Session, png_from_ppm

    report = json.loads(a.report.read_text(encoding='utf-8'))
    framework = report['features']['menu_framework']
    s = Session(str(a.output_dir.resolve()))
    steps = []
    try:
        def write(address, data):
            for off in range(0, len(data), 1024):
                v = data[off:off + 1024]
                assert s.remote.command(f'M{address + off:x},{len(v):x}:' + v.hex()) == 'OK'

        def call(function, args):
            return int(s.input(function, args)['registers']['r0'], 16)

        def observe(name, **extra):
            s.run_for(2)
            state = dict(step=name, active=hex(call(0x1046109a, [])), **extra)
            latest = s.graphics / 'gui-latest.ppm'
            if latest.exists():
                (s.out / (name + '.png')).write_bytes(png_from_ppm(latest.read_bytes()))
            steps.append(state)
            print(json.dumps(state), flush=True)

        s.run_for(3)
        image = a.image.read_bytes()
        for e in report['edits']:
            address = 0x10020000 + int(e['offset'], 16)
            old, new = bytes.fromhex(e['expected_hex']), bytes.fromhex(e['replacement_hex'])
            assert s.remote.memory(address, len(old)) == old, hex(address)
            in_scatter = 0x11f81c94 <= address and address + len(old) <= 0x12079eec
            write(0xc1800000 + address - 0x11f81c94 if in_scatter else address, new)
        size = (a.qemu_root / '.local/firmware/eg2090_0120a0.bi').stat().st_size
        write(0x10020000 + size - 2, image[size - 2:])
        call(0x10465990, [0x1400, 26])
        call(0x10452cc0, [8])
        state = call(int(framework['functions']['ensure'], 16), [])
        ours = state + framework['page_offsets'][str(a.page)]
        observe('10-boot', ui_state=call(0x10310c4c, []))
        call(REQUEST, [0x14E, ID])
        call(POST, [EVENT])
        observe('20-stock-0x14e', expected=hex(PAGES + 0x14E * 44), ui_state=call(0x10310c4c, []))
        s.input(0x103ce96e, [0x255], seconds=10)   # back
        observe('21-back')
        call(REQUEST, [a.page, ID])
        call(POST, [EVENT])
        observe('30-extension', expected=hex(ours), ui_state=call(0x10310c4c, []))
        s.audit.append(dict(open_page_steps=steps))
        s.write_audit()
        print('DONE', len(steps), flush=True)
    finally:
        s.close()


if __name__ == '__main__':
    main()
