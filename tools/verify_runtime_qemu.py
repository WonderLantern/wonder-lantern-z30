# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""QEMU runtime check: every boot tick, the menu block, photo-LUT / level / ISO entry points and the
stock menu run to completion in a full flash build (no call may hang: a store into the read-only EG
range faults and never returns, docs/card-loader-probe.md).

Adapted from verify_menu_categories_qemu.py (same replay of edits). QEMU display model only.
Original docstring of the base tool follows.

QEMU: the extension root lists categories; each opens, lists its pages and returns.

From the Extensions root (opened through the framework `open`): for every
category row, open it and check the page, its title and row labels and that the
focus sits on the first row; open every member page from it and go back with the
back button (expect the category page), then back to the root. With --fixture
(the diagnostic SD services of verify_sound_settings_qemu.py --prepare-fixture)
it also confirms a choice on the first member that has a plain choice list and
expects the confirmed choice to return to the category page. Frames are saved
per step. QEMU display model and synthetic touches only; not hardware evidence.
"""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

BACK = (675, 28)
# Pages whose first rows are plain choices that save and return (key: row to pick).
CHOICE = {'zebra': 0, 'nef': 0, 'gyro': 0, 'trk3d': 0, 'afcol': 0, 'bitrate': 0}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('qemu-root', 'image', 'report', 'output-dir'):
        p.add_argument('--' + key, type=Path, required=True)
    p.add_argument('--fixture', type=Path)
    p.add_argument('--language', choices=('en', 'zh-Hans', 'zh-Hant'), default='zh-Hans')
    a = p.parse_args()
    sys.path.insert(0, str(a.qemu_root.resolve() / 'tools'))
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
    from display_session import Session, png_from_ppm
    from z30_extensions.features.menu.text import TRANSLATIONS
    report = json.loads(a.report.read_text()); image = a.image.read_bytes()
    fixture = json.loads(a.fixture.read_text()) if a.fixture else None
    menu = report['features']['menu_framework']
    assert menu['category_pages'], 'the build has no category pages'
    s = Session(str(a.output_dir.resolve()))
    s.audit.append({'candidate_sha256': hashlib.sha256(image).hexdigest(), 'selected_presets': report['selected_presets']})

    def write(address, data):
        for off in range(0, len(data), 1024):
            v = data[off:off + 1024]
            assert s.remote.command(f'M{address + off:x},{len(v):x}:' + v.hex()) == 'OK'
        assert s.remote.memory(address, len(data)) == data
    def word(address): return int.from_bytes(s.remote.memory(address, 4), 'little')
    def current(): return int(s.input(0x1046109a, [])['registers']['r0'], 16)
    def touch(x, y):
        for contact in (1, 0):
            packet = bytearray(60); struct.pack_into('<I', packet, 0, 1)
            packet[8], packet[9] = contact, 1; struct.pack_into('<2H', packet, 0x12, x, y)
            s.input(0x103ce7e6, [('scratch', 0)], payload=packet); s.run_for(.5)
    def built(page, row):
        registry = word(page + 36)
        return registry and int(s.input(0x1045745e, [registry, 1, row])['registers']['r0'], 16)
    def settle(page, row=0):
        for _ in range(40):
            if current() == page and built(page, row): break
            s.run_for(.25)
        s.run_for(1.5)
    def activate(page, ident, row):
        # Same as verify_gyro_menu_qemu: wait for the row's widget, focus it, then touch.
        settle(page, row)
        for _ in range(20):
            s.input(0x1045d54c, [page, ident]); s.run_for(.5)
            if sum(struct.unpack('<2H', s.remote.memory(page + 22, 4))) == row: break
        for _ in range(3):
            touch(250, 86 + row * 52)
            if current() != page: break
    def back(expect):
        for _ in range(4):
            touch(*BACK)
            if current() == expect: break
        settle(expect)
    def frame(name):
        samples = []
        for _ in range(5):
            s.run_for(.25); raw = (s.graphics / 'gui-latest.ppm').read_bytes()
            pixels = raw.split(b'\n', 3)[3]
            white = sum(all(v >= 190 for v in pixels[j:j + 3]) for j in range(0, len(pixels), 3))
            samples.append((white, len(samples), raw))
        raw = max(samples, key=lambda x: x[:2])[2]
        (s.out / (name + '.png')).write_bytes(png_from_ppm(raw))
        assert max(x[0] for x in samples) > 500, name
        s.audit.append({'frame': name, 'white_pixels': max(x[0] for x in samples)})
    try:
        scatter = []
        for e in report['edits']:
            address = 0x10020000 + int(e['offset'], 16)
            old, new = bytes.fromhex(e['expected_hex']), bytes.fromhex(e['replacement_hex'])
            assert s.remote.memory(address, len(old)) == old
            write(address, new)
            if 0x11f81c94 <= address and address + len(old) <= 0x12079eec:
                scatter.append((0xc1800000 + address - 0x11f81c94, new))
        size = (a.qemu_root / '.local/firmware/eg2090_0120a0.bi').stat().st_size
        write(0x10020000 + size - 2, image[size - 2:])
        s.input(0x102355ee, [0xc182e688, 1]); s.run_for(2)
        for address, new in scatter: write(address, new)
        if fixture:
            for item in fixture['services']:
                write(item['address'], bytes.fromhex(item['code'])); write(item['site'], bytes.fromhex(item['jump']))
        lang, font = {'en': (3, 1), 'zh-Hans': (26, 8), 'zh-Hant': (27, 9)}[a.language]
        s.input(0x10465990, [0x1400, lang]); s.input(0x10452cc0, [font])
        failures = []
        results = []
        MS_CLOCK = 0xC18EB098
        def call(name, fn, args=(), payload=None, seconds=20):
            kw = dict(seconds=seconds)
            if payload is not None: kw['payload'] = payload
            try:
                r = s.input(int(fn, 16) & ~1 if isinstance(fn, str) else fn & ~1, list(args), **kw)
            except RuntimeError as error:      # the session reports a call that never returned
                text = str(error)
                r = dict(completed=False, registers=dict(r0='?', r15=text[text.find("'r15'"):][:24]))
            ok = r['completed']
            results.append(dict(step=name, function=hex(int(fn, 16) if isinstance(fn, str) else fn),
                                completed=ok, r0=r['registers']['r0'], pc=r['registers']['r15']))
            print(('PASS ' if ok else 'FAIL ') + name, r['registers']['r0'], flush=True)
            if not ok:
                failures.append(name)
                raise SystemExit(finish())
            s.run_for(.1)
            return int(r['registers']['r0'], 16)
        def finish():
            (s.out / 'runtime.json').write_text(json.dumps(dict(results=results, failures=failures), indent=1))
            print('RESULT', 'FAIL' if failures else 'PASS', len(results), 'calls', flush=True)
            return 1 if failures else 0
        def set_ms(ms): write(MS_CLOCK, struct.pack('<I', ms))
        feats = report['features']
        ticks = feats.get('imu_hook', {}).get('every_tick', [])
        menu_fn = menu['functions']
        # 1. Before the menu block exists: early boot (1 s) and after the 3 s boot delay.
        for ms in (1000, 3500):
            for k, t in enumerate(ticks):
                set_ms(ms); call(f'imu tick {k} {t} at {ms} ms (menu block may be absent)', t, [1])
        # 2. The menu block, then every tick again.
        set_ms(5000)
        block = call('menu ensure', menu_fn['ensure'])
        if not block: failures.append('menu block not created'); raise SystemExit(finish())
        for k, t in enumerate(ticks):
            set_ms(5000 + k); call(f'imu tick {k} {t} with the menu block', t, [1])
        # 3. Photo LUT entry points (flash build: buffers in RAM).
        pl = feats.get('photo_lut')
        if pl:
            call('plut scan(force)', pl['scan'], [1])
            call('plut next_slot(0, +1)', pl['next_slot'], [0, 1])
            call('plut next_slot(0, -1)', pl['next_slot'], [0, 0xFFFFFFFF])
            call('plut slot_name(1)', pl['slot_name'], [1])
            call('plut slot_name(0)', pl['slot_name'], [0])
            call('plut draw_hud(1)', pl['draw_hud'], [1])
            call('plut hud_tick', pl['hud_tick'])
            call('plut draw_hud(erase)', pl['draw_hud'], [0xFFFFFFFF])
            call('plut draw_picker(1)', pl['draw_picker'], [1])
            call('plut hud_tick (picker)', pl['hud_tick'])
            call('plut draw_picker(erase)', pl['draw_picker'], [0xFFFFFFFF])
            call('plut popup_tick', pl['popup_tick'])
            for fn in ('plut_list', 'plut_labels'):
                if fn in menu_fn:
                    call(fn, menu_fn[fn], [('scratch', 0)] if fn == 'plut_list' else [], payload=bytes(32) if fn == 'plut_list' else None)
        # 4. Level type and ISO double press.
        lv = feats.get('level_type_control')
        if lv:
            for fn in ('level_choice', 'level_labels', 'level_restore'):
                call(fn, lv['functions'][fn])
        iso = feats.get('iso_double_click')
        if iso:
            for fn in ('isodbl_choice', 'isodbl_labels', 'isodbl_restore'):
                if fn in menu_fn: call(fn, menu_fn[fn])
            message = bytearray(0x80)
            struct.pack_into('<I', message, 0x18, 0x20000000); struct.pack_into('<I', message, 0x20, 0x20000000)
            for k in range(2):
                set_ms(6000 + 100 * k)
                call(f'ISO gesture press {k + 1}', iso['gesture'], [('scratch', 0)], payload=bytes(message))
                struct.pack_into('<I', message, 0x18, 0)
                call(f'ISO gesture release {k + 1}', iso['gesture'], [('scratch', 0)], payload=bytes(message))
                struct.pack_into('<I', message, 0x18, 0x20000000)
        # 5. Every page label writer of the framework, then the stock menu and the extension root.
        for fn in sorted(menu_fn):
            if fn.endswith('_labels') and fn not in ('plut_labels', 'level_labels', 'isodbl_labels'):
                call(fn, menu_fn[fn])
        # 6. Settings pages share one ring of title / label / mark slots (menu/page.py's ring):
        #    the page's own writer, then the framework refresh: the shared title stays the page's.
        from z30_extensions.features.photo import af_tracker_ui, level_ui, iso_double_click_ui
        title_slot = af_tracker_ui.PAGE.TITLE_SLOT
        def shown(slot):
            length, ptr, _ = struct.unpack('<3I', s.remote.memory(0xc2013368 + slot * 12, 12))
            data = s.remote.memory(ptr, length * (2 if lang in (26, 27) else 1)) if length else b''
            return data.decode('utf-16-le' if lang in (26, 27) else 'ascii')
        def local(text): return text if lang == 3 else TRANSLATIONS.get(text, (text, text))[lang == 27]
        for key, module in (('aftrk', af_tracker_ui), ('level', level_ui), ('isodbl', iso_double_click_ui)):
            writer = f'{key}_page_labels' if f'{key}_page_labels' in menu_fn else f'{key}_labels'
            if writer not in menu_fn:
                continue
            call(writer, menu_fn[writer])
            call(f'menu labels after {key}', menu_fn['labels'])
            got, want = shown(title_slot), local(module.PAGE.title if isinstance(module.PAGE.title, str) else module.PAGE.title[0])
            results.append(dict(step=f'{key} shared title after refresh', got=got, want=want, completed=got == want))
            print(('PASS ' if got == want else 'FAIL ') + f'{key} title after refresh: {got!r} (want {want!r})', flush=True)
            if got != want:
                failures.append(f'{key} shared title'); raise SystemExit(finish())
        call('stock menu page 397', 0x1045f732, [2, 397])
        call('extension root open', menu_fn['open'])
        raise SystemExit(finish())
    finally:
        s.close()


if __name__ == "__main__":
    main()
