# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""QEMU-only check of the added Fn1 list row: does the list hold a widget for it, and
can it be focused and reached with the keys. Research for fn-zebra; see
docs/quick-access-research.md.
"""
import argparse
import json
import sys
from pathlib import Path

FN1_LIST = 0x14F
PAGES = 0xC1832D24


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('qemu-root', 'output-dir', 'image', 'report'):
        p.add_argument('--' + key, type=Path, required=True)
    a = p.parse_args()
    sys.path.insert(0, str(a.qemu_root.resolve() / 'tools'))
    from display_session import Session, png_from_ppm
    report = json.loads(a.report.read_text(encoding='utf-8'))
    s = Session(str(a.output_dir.resolve()))
    obj = PAGES + FN1_LIST * 44
    try:
        def half(address):
            return int.from_bytes(s.remote.memory(address, 2), 'little')

        def word(address):
            return int.from_bytes(s.remote.memory(address, 4), 'little')

        def write(address, data):
            for off in range(0, len(data), 1024):
                v = data[off:off + 1024]
                assert s.remote.command(f'M{address + off:x},{len(v):x}:' + v.hex()) == 'OK'

        def call(function, args, seconds=45):
            return int(s.input(function, args, seconds=seconds)['registers']['r0'], 16)

        def shot(name, **extra):
            s.run_for(1.2)
            raw = (s.graphics / 'gui-latest.ppm').read_bytes()
            (s.out / (name + '.png')).write_bytes(png_from_ppm(raw))
            state = dict(step=name, row=half(obj + 22) + half(obj + 24), cursor=half(obj + 22), top=half(obj + 24), **extra)
            print(json.dumps(state), flush=True)
            return state

        call(0x10465990, [0x1141, 9])
        s.input(0x102355ee, [0xc182e688, 1])
        s.run_for(2)
        # Write the build once boot has initialized the scatter data, as the card loader does.
        image = a.image.read_bytes()
        for e in report['edits']:
            address = 0x10020000 + int(e['offset'], 16)
            old, new = bytes.fromhex(e['expected_hex']), bytes.fromhex(e['replacement_hex'])
            in_scatter = 0x11f81c94 <= address and address + len(old) <= 0x12079eec
            write(0xc1800000 + address - 0x11f81c94 if in_scatter else address, new)
        size = (a.qemu_root / '.local/firmware/eg2090_0120a0.bi').stat().st_size
        write(0x10020000 + size - 2, image[size - 2:])
        desc = 0xC18728F0   # the Fn1 list description (scatter RAM)
        print(json.dumps(dict(step='after-edits', rows=hex(word(desc + 0x14)), controls=hex(word(desc + 12)))), flush=True)
        call(0x10465990, [0x1400, 26])
        call(0x10452cc0, [8])
        print(json.dumps(dict(step='after-language', rows=hex(word(desc + 0x14)), controls=hex(word(desc + 12)))), flush=True)
        call(0x1045f732, [2, FN1_LIST])
        desc = word(obj + 0x28)
        info = dict(desc=hex(desc), rows=hex(word(desc + 0x14)), controls=hex(word(desc + 12)),
                    registry=hex(word(obj + 0x24)))
        shot('00-open', **info)
        registry = word(obj + 0x24)
        widgets = {row: hex(call(0x1045745e, [registry, 1, row])) for row in (0, 1, 40, 41, 42)}
        shot('01-widgets', widgets=widgets)
        ident = int(report['features']['fn_zebra']['rows'][0]['control_id'], 16)
        try:
            call(0x1045d54c, [obj, ident], seconds=20)
            shot('02-focus-new-row')
        except RuntimeError as error:
            print(json.dumps(dict(step='02-focus-new-row', error=str(error)[:300])), flush=True)
            raise
        for n in range(4):
            s.input(0x103ce96e, [0x253], seconds=10)
            shot(f'1{n}-up')
        for n in range(6):
            s.input(0x103ce96e, [0x254], seconds=10)
            shot(f'2{n}-down')
        s.write_audit()
        print('DONE', flush=True)
    finally:
        s.close()


if __name__ == '__main__':
    main()
