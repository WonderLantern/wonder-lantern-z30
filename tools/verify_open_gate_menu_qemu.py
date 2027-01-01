# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Native QEMU check of the Open gate rows in the stock Frame size/frame rate list.

Builds on the stock UI with the research image's edits applied (as verify_native_rows_qemu):
the movie tab -> Frame size/frame rate shows 13 stock rows plus three Open gate rows with
their labels; an Open gate row sets the Full preset and the stock 4K triple of its rate and
returns to the movie menu; reopening focuses that Open gate row; a stock row clears the
preset. An image built with --release --hq has three 1080p HQ rows after them, which set
their own switch in place of the preset. SD services are the fixture's diagnostic models.

  python tools/build_cmos_dump.py --source Z_30_0120.bin --window --output build/ui-qemu/og/EG.BIN
  python tools/verify_open_gate_menu_qemu.py --qemu-root ../z30-qemu --image build/ui-qemu/og/EG.BIN \
      --report build/ui-qemu/og/EG.json --fixture build/sound-memory/qemu-sd-fixture.json \
      --output-dir build/ui-qemu/og/run --language zh-Hans
"""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from z30_extensions.features.research import cmos_window as cw

TAB = 0xc1832d50
MOVIE = 0xC1834FDC
TAB_X, PHOTO_TAB_Y = 32, 90
EVENT_UP, EVENT_DOWN, EVENT_RIGHT = 0x253, 0x254, 0x25b
FRAME_ROW = 2          # Frame size/frame rate in the movie menu


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for key in ('qemu-root', 'image', 'report', 'fixture', 'output-dir'):
        p.add_argument('--'+key, type=Path, required=True)
    p.add_argument('--language', choices=('en', 'zh-Hans', 'zh-Hant'), default='zh-Hans')
    a = p.parse_args()
    sys.path.insert(0, str(a.qemu_root.resolve()/'tools'))
    from display_session import Session, png_from_ppm
    report = json.loads(a.report.read_text())
    image = a.image.read_bytes()
    fixture = json.loads(a.fixture.read_text())
    framework = report['features']['menu_framework']
    window = report['features'].get('open_gate') or report['features']['cmos_window']   # --release or --window image
    rows = window.get('frame_size_rows', dict(ids=['0x0']*3))
    ids = [int(i, 16) for i in rows['ids']]
    hq = rows.get('hq')
    ours = [(cw.OG_SLOT + i, label) for i, label in enumerate(cw.OG_LABELS)]
    ours += [(cw.HQ_SLOT + i, label) for i, label in enumerate(cw.HQ_LABELS)] if hq else []
    s = Session(str(a.output_dir.resolve()))
    s.audit.append({'candidate_sha256': hashlib.sha256(image).hexdigest()})

    def write(address, data):
        for off in range(0, len(data), 1024):
            v = data[off:off+1024]
            assert s.remote.command(f'M{address+off:x},{len(v):x}:'+v.hex()) == 'OK'
        assert s.remote.memory(address, len(data)) == data

    def word(address): return int.from_bytes(s.remote.memory(address, 4), 'little')
    def half(address): return int.from_bytes(s.remote.memory(address, 2), 'little')
    def active(): return int(s.input(0x1046109a, [])['registers']['r0'], 16)
    def setting(key): return int(s.input(0x10465984, [key])['registers']['r0'], 16) & 0xFF
    def triple(): return tuple(setting(k) for k in (0xC02, 0xC03, 0xC04))

    def tab_child():
        pointer = active()
        return word(pointer+8) if pointer == TAB else pointer

    def touch(x, y):
        for contact in (1, 0):
            packet = bytearray(60)
            struct.pack_into('<I', packet, 0, 1)
            packet[8], packet[9] = contact, 1
            struct.pack_into('<2H', packet, 0x12, x, y)
            s.input(0x103ce7e6, [('scratch', 0)], payload=packet)
            s.run_for(.5)

    def frame(name):
        samples = []
        for _ in range(5):
            s.run_for(.25)
            raw = (s.graphics/'gui-latest.ppm').read_bytes()
            pixels = raw.split(b'\n', 3)[3]
            white = sum(all(v >= 190 for v in pixels[j:j+3]) for j in range(0, len(pixels), 3))
            samples.append((white, len(samples), raw))
        raw = max(samples, key=lambda x: x[:2])[2]
        (s.out/(name+'.png')).write_bytes(png_from_ppm(raw))
        assert max(x[0] for x in samples) > 500, name
        record = {'frame': name, 'white_pixels': max(x[0] for x in samples)}
        remap = rows.get('icon_remap', {}).get('remap', {})
        ptr = word(int(framework['state_anchor'], 16))
        if ptr and 'log_offset' in remap:
            log = ptr + window['state_offset'] + remap['log_offset']
            total = word(log)
            record['icon_count'] = total
            record['last_icons'] = [hex(half(log + 4 + 2 * (i % remap['entries'])))
                                    for i in range(max(0, total - 12), total)]
        s.audit.append(record)

    def slot_text(slot, chinese):
        length, pointer, _ = struct.unpack('<3I', s.remote.memory(0xc2013368+slot*12, 12))
        data = s.remote.memory(pointer, length*(2 if chinese else 1)) if length else b''
        return data.decode('utf-16-le' if chinese else 'ascii')

    def open_movie_tab():
        # The frame-size OK handler already returns here. Reopen directly
        # instead of dispatching another tab change during the redraw.
        if tab_child() == MOVIE:
            return
        touch(TAB_X, PHOTO_TAB_Y)
        s.run_for(.5)
        for _ in range(6):
            if tab_child() == MOVIE:
                return
            s.input(0x103ce96e, [EVENT_DOWN], seconds=15)
            s.run_for(.7)
        raise AssertionError(f'Tab bar did not reach the movie menu, last {tab_child():#x}')

    def walk_to(page, row, total):
        for _ in range(total + 2):
            if half(page+22)+half(page+24) == row:
                break
            s.input(0x103ce96e, [EVENT_UP if half(page+22)+half(page+24) > row else EVENT_DOWN], seconds=15)
            s.run_for(.5)
        assert half(page+22)+half(page+24) == row, (half(page+24), half(page+22), row)
        return half(page+22)

    def open_frame_size():
        open_movie_tab()
        if active() == TAB:
            s.input(0x103ce96e, [EVENT_RIGHT], seconds=15)
            s.run_for(.7)
        assert active() == MOVIE, hex(active())
        cursor = walk_to(MOVIE, FRAME_ROW, 30)
        touch(250, 86+cursor*52)
        s.run_for(1.5)
        assert active() == cw.FRAME_PAGE, hex(active())

    def choose(row, name):
        cursor = walk_to(cw.FRAME_PAGE, row, 20)
        frame(name + '-focus')
        touch(250, 86+cursor*52)
        s.run_for(2)
        assert tab_child() == MOVIE, (name, hex(tab_child()))
        frame(name + '-back')

    try:
        scatter = []
        for e in report['edits']:
            address = 0x10020000+int(e['offset'], 16)
            old, new = bytes.fromhex(e['expected_hex']), bytes.fromhex(e['replacement_hex'])
            assert s.remote.memory(address, len(old)) == old
            write(address, new)
            if 0x11f81c94 <= address and address+len(old) <= 0x12079eec:
                scatter.append((0xc1800000+address-0x11f81c94, new))
        # Research builds can place the image lookup and icons inside a
        # reclaimed range. Installing only the jumps leaves stock font bytes
        # at their destinations, so the menu aborts before the first frame.
        for region in report.get('reclaimed_writes', []):
            offset, length = int(region['offset'], 16), region['size']
            data = image[offset:offset + length]
            assert hashlib.sha256(data).hexdigest() == region['replacement_sha256']
            write(0x10020000 + offset, data)
        size = (a.qemu_root/'.local/firmware/eg2090_0120a0.bi').stat().st_size
        write(0x10020000+size-2, image[size-2:])
        s.input(0x102355ee, [0xc182e688, 1])
        s.run_for(2)
        for address, new in scatter:
            write(address, new)
        for item in fixture['services']:
            write(item['address'], bytes.fromhex(item['code']))
            write(item['site'], bytes.fromhex(item['jump']))
        write(fixture['config'], bytes(16))
        if hq:
            write(window['hq_flag'], bytes(4))
        lang, font = {'en': (3, 1), 'zh-Hans': (26, 8), 'zh-Hant': (27, 9)}[a.language]
        chinese = a.language != 'en'
        s.input(0x10465990, [0x1400, lang])
        s.input(0x10452cc0, [font])
        s.input(0x1045f732, [2, 397])
        s.run_for(1)
        # Simulate opening Extensions once. The stock movie list alone
        # doesn't allocate the extension state in the direct EG fixture.
        s.input(int(framework['functions']['ensure'], 16) & ~1, [])
        s.audit.append({'start_triple': triple()})
        guard_vr = 'og_active' in framework['functions']
        if guard_vr:
            s.input(0x1048BB9C, [])
            assert setting(0xC2F) == 1

        open_frame_size()
        page = cw.FRAME_PAGE
        meta = word(page+40)
        total = cw.FRAME_ROWS + len(ours)
        assert half(meta+20) == total, half(meta+20)
        controls = word(meta+12)
        for i, (slot, label) in enumerate(ours):
            row = cw.FRAME_ROWS + i
            assert word(controls+row*28+16) == (0x3001 if chinese else 0x1201)
            assert word(controls+row*28) == slot and half(controls+row*28+24) == ids[i]
            assert slot_text(slot, chinese) == label, slot_text(slot, chinese)
        frame('01-frame-size-open')
        state = word(int(framework['state_anchor'], 16))
        assert state
        preset = state + window['state_offset'] + cw.WINDOW_PRESET
        observations = []
        # Open gate 24p, then reopen: focus on it; then Open gate 30p; then stock 4K 30p.
        first_hq = cw.FRAME_ROWS + len(cw.OG_LABELS)
        hq_steps = ((first_hq + 2, '08-hq24', 0, (2, 6, 0)), (None, '09-reopen', None, None),
                    (first_hq, '10-hq30', 0, (2, 4, 0)), (None, '11-reopen', None, None),
                    (cw.FRAME_ROWS + 1, '12-og25', cw.FULL_PRESET, (2, 5, 0)), (None, '13-reopen', None, None),
                    (first_hq + 1, '14-hq25', 0, (2, 5, 0)), (None, '15-reopen', None, None),
                    (0, '16-stock30', 0, (2, 4, 0)), (None, '17-reopen', None, None)) if hq else ()
        for row, name, want_preset, want_triple in (
                (cw.FRAME_ROWS + 2, '02-og24', cw.FULL_PRESET, (2, 6, 0)),
                (None, '03-reopen', None, None),
                (cw.FRAME_ROWS + 0, '04-og30', cw.FULL_PRESET, (2, 4, 0)),
                (None, '05-reopen', None, None),
                (0, '06-stock30', 0, (2, 4, 0)),
                (None, '07-reopen', None, None), *hq_steps):
            if row is None:
                open_frame_size()
                focus = half(page+22) + half(page+24)
                observations.append(dict(step=name, focus=focus, preset=word(preset)))
                frame(name)
                continue
            choose(row, name)
            got = dict(step=name, preset=word(preset), triple=triple())
            observations.append(got)
            assert got['preset'] == want_preset, got
            if guard_vr:
                got['electronic_vr'] = setting(0xC2F)
                if want_preset == cw.FULL_PRESET:
                    assert got['electronic_vr'] == 0, got
                    s.input(0x1048BB9C, [])
                    assert setting(0xC2F) == 0
                elif row == 0:
                    s.input(0x1048BB9C, [])
                    assert setting(0xC2F) == 1
            if hq:
                got['hq'] = word(window['hq_flag'])
                assert got['hq'] == (row >= first_hq), got
                assert got['triple'][:2] == want_triple[:2] or row < first_hq, got
        chosen = {o['step']: o['triple'] for o in observations if 'triple' in o}
        # Open gate 30p stores the stock 4K 30p setting; 24p a different one.
        assert chosen['04-og30'] == chosen['06-stock30'] != chosen['02-og24'], chosen
        reopen = [o for o in observations if 'focus' in o]
        assert [o['focus'] for o in reopen] == [
            cw.FRAME_ROWS + 2, cw.FRAME_ROWS + 0, 0,
            *([first_hq + 2, first_hq, cw.FRAME_ROWS + 1, first_hq + 1, 0] if hq else [])], reopen
        s.audit.append(dict(open_gate_menu=observations, language=a.language, passed=True))
        s.write_audit()
        print(json.dumps(observations))
    finally:
        s.close()


if __name__ == '__main__':
    main()
