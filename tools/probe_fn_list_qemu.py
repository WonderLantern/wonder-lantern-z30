# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""QEMU-only observer of the stock custom-controls pages: f2 overview (0x14E) and the
Fn1 / Fn2 function lists (0x14F / 0x151).

Boots stock firmware (or, with --image/--report, a build overlaid on it), opens the
menu, sets the Fn1 / Fn2 functions (--fn1 / --fn2) and, with a build, the Fn zebra
key record (--zebra-key), then opens each page and records the active page, its
cursor, its focused and marked control IDs and a screenshot. With --choose it
moves the Fn1 list to the given row and confirms it, then reports the stored
function codes. See docs/quick-access-research.md.
"""
import argparse
import json
import struct
import sys
from pathlib import Path

OVERVIEW, FN1_LIST, FN2_LIST = 0x14E, 0x14F, 0x151
EVENT_UP, EVENT_DOWN, EVENT_OK = 0x253, 0x254, 0x256   # 0x256 runs the row's choice callback
PAGES = 0xC1832D24


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--qemu-root', type=Path, required=True)
    p.add_argument('--output-dir', type=Path, required=True)
    p.add_argument('--image', type=Path)
    p.add_argument('--report', type=Path)
    p.add_argument('--language', choices=('en', 'zh-Hans', 'zh-Hant'), default='zh-Hans')
    p.add_argument('--fn1', type=lambda v: int(v, 0), default=0)
    p.add_argument('--fn2', type=lambda v: int(v, 0), default=0)
    p.add_argument('--zebra-key', type=int, help='write this choice (0 off, 1 Fn1, 2 Fn2) into the build state')
    p.add_argument('--choose', type=int, help='Fn1 list row to move to and confirm with OK')
    p.add_argument('--trace-images', action='store_true', help='record image lookups while each page draws')
    a = p.parse_args()
    sys.path.insert(0, str(a.qemu_root.resolve() / 'tools'))
    from display_session import Session, png_from_ppm

    report = json.loads(a.report.read_text(encoding='utf-8')) if a.report else None
    s = Session(str(a.output_dir.resolve()))
    steps = []
    try:
        def half(address):
            return int.from_bytes(s.remote.memory(address, 2), 'little')

        def word(address):
            return int.from_bytes(s.remote.memory(address, 4), 'little')

        def write(address, data):
            for off in range(0, len(data), 1024):
                v = data[off:off + 1024]
                assert s.remote.command(f'M{address + off:x},{len(v):x}:' + v.hex()) == 'OK'

        def call(function, args):
            return int(s.input(function, args)['registers']['r0'], 16)

        def observe(name, page=None, **extra):
            s.run_for(1.5)
            obj = call(0x1046109a, [])
            state = dict(step=name, active=hex(obj), cursor=half(obj + 22), top=half(obj + 24), **extra)
            if page is not None:
                state['page'] = hex(page)
                state['expected_active'] = obj == PAGES + page * 44
            raw = (s.graphics / 'gui-latest.ppm').read_bytes()
            (s.out / (name + '.png')).write_bytes(png_from_ppm(raw))
            steps.append(state)
            print(json.dumps(state), flush=True)
            return state

        call(0x10465990, [0x1141, a.fn1])
        call(0x10465990, [0x1144, a.fn2])
        s.input(0x102355ee, [0xc182e688, 1])
        s.run_for(2)
        # Write the build once boot has initialized the scatter data, as the card loader does.
        if a.image:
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
        if report and a.zebra_key is not None:
            framework = report['features']['menu_framework']
            state = call(int(framework['functions']['ensure'], 16), [])
            control = report['features']['fn_zebra_control']
            write(state + control['state_offset'], struct.pack('<I', a.zebra_key))
        for page, name in ((OVERVIEW, '10-overview'), (FN1_LIST, '20-fn1-list'), (FN2_LIST, '30-fn2-list')):
            images = []
            if a.trace_images:
                # Image IDs the page asks for while it builds, with the caller.
                result = s.input(0x1045f732, [2, page], observe=[0x104ED4E2, 0x104546c6, 0x1045e180],
                                 capture=lambda remote, regs: {'id': int.from_bytes(remote.memory(int(regs['r0'], 16), 2), 'little')
                                                               if int(regs['r15'], 16) == 0x104ED4E2 else int(regs['r1'], 16),
                                                               'pc': regs['r15'], 'lr': regs['r14']})
                images = [(o['pc'], o['id'], o['lr']) for o in result.get('observations', [])
                          if int(o['pc'], 16) != 0x104ED4E2 or int(o['lr'], 16) not in (0x10518e5d, 0x10518f53)]
            else:
                call(0x1045f732, [2, page])
            observe(name, page, fn1=call(0x10465984, [0x1141]), fn2=call(0x10465984, [0x1144]),
                    images=[(pc, hex(i), lr) for pc, i, lr in images])
        if a.choose is not None:
            call(0x1045f732, [2, FN1_LIST])
            observe('40-fn1-before', FN1_LIST)
            obj = PAGES + FN1_LIST * 44
            for _ in range(60):
                row = half(obj + 22) + half(obj + 24)
                if row == a.choose:
                    break
                s.input(0x103ce96e, [EVENT_DOWN if row < a.choose else EVENT_UP], seconds=10)
                s.run_for(.4)
            observe('41-fn1-at-row', FN1_LIST, row=half(obj + 22) + half(obj + 24))
            s.input(0x103ce96e, [EVENT_OK], seconds=10)
            record = None
            if report and 'fn_zebra_control' in report['features']:
                state = word(int(report['features']['menu_framework']['state_anchor'], 16))
                record = word(state + report['features']['fn_zebra_control']['state_offset']) if state else None
            observe('42-after-ok', fn1=call(0x10465984, [0x1141]), fn2=call(0x10465984, [0x1144]), zebra_key=record)
            call(0x1045f732, [2, OVERVIEW])
            observe('43-overview-after', OVERVIEW)
            call(0x1045f732, [2, FN1_LIST])
            observe('44-fn1-list-again', FN1_LIST)
            for name in ('45-up', '46-up', '47-down', '48-down', '49-down'):
                s.input(0x103ce96e, [EVENT_UP if 'up' in name else EVENT_DOWN], seconds=10)
                observe(name, FN1_LIST, row=half(obj + 22) + half(obj + 24))
        s.audit.append(dict(fn_list_steps=steps))
        s.write_audit()
        print('DONE', len(steps), flush=True)
    finally:
        s.close()


if __name__ == '__main__':
    main()
