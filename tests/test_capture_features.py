# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Pre-capture, Live Photo, Open gate and starlight together, as the full card preset builds them.

Each one alone is covered by its own tests. Here: what they share (hook sites, text slots, the icon,
the photo memory) and what the release build must not contain.
"""
import contextlib
import io
import struct
import sys
import unittest
from pathlib import Path

from z30_extensions import card
from z30_extensions.build import CARD_FEATURES, build, resolve_presets
from z30_extensions.features.card import loader
from z30_extensions.features.liveview import starlight
from z30_extensions.features.card.ready_banner import MS_CLOCK
from z30_extensions.features.menu.slots import SHARED_POOLS
from z30_extensions.features.research import (cmos_trace, cmos_window as cw, live_photo as lp, live_photo_payload,
                                              live_photo_ui, open_gate, precapture, precapture_payload,
                                              precapture_ui)

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
sys.path.insert(0, str(ROOT))
import tests.test_starlight as star_tests  # noqa: E402
TAIL = 0x20000000
try:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R4
except ImportError:  # pragma: no cover
    UC_HOOK_CODE = None
OK = 0
ALL = [*CARD_FEATURES, 'starlight']
COMBINED = ['shutter-sound', 'photo-zebra', 'bitrate-slowmo-uncap', *ALL]


class PresetTests(unittest.TestCase):
    def test_all_capture_features_are_in_full(self):
        self.assertIn('high-speed-burst', CARD_FEATURES)
        self.assertLessEqual(set(ALL), set(resolve_presets('full')[1]))

    def test_payloads_match_the_sources(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        self.addCleanup(sys.path.pop, 0)
        import precapture_queue_lab as lab
        self.assertEqual(precapture_payload.PAYLOAD['revision'], lab.revision(release=True),
                         'run tools/build_capture_payloads.py')
        self.assertEqual(live_photo_payload.PAYLOAD['revision'], lp.revision(),
                         'run tools/build_capture_payloads.py')

    def test_refused_outside_card_files(self):
        for name in CARD_FEATURES:
            for options in ({}, dict(menu_tab=True), dict(card=True, tail_base=TAIL),
                            dict(card=True, tail_base=TAIL, menu_tab=True, ready_banner=False)):
                with self.subTest(name=name, options=options), self.assertRaisesRegex(ValueError, 'only in card files'):
                    build(b'', [name], **options)


@unittest.skipUnless(UC_HOOK_CODE and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class CombinedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        cls.addClassCleanup(sys.path.pop, 0)
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        with contextlib.redirect_stdout(io.StringIO()):
            cls.plan, cls.report = build(
                cls.stock, COMBINED, card=True, tail_base=TAIL,
                resident=dict(cjk_font_table=0x10001000), menu_tab=True)
        cls.features = cls.report['features']
        cls.menu = cls.features['menu_framework']
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.menu['functions'].items()}
        cls.pre, cls.live = cls.features['jpeg_controller'], cls.features['live_photo']
        image = bytearray(cls.plan.image.data)
        for edit in cls.plan.edits:
            image[edit.offset:edit.offset + len(edit.replacement)] = edit.replacement
        cls.image = bytes(image)
        cls.sites = {card.runtime_address(e.offset, len(e.expected)): e for e in cls.plan.edits}

    def boot(self, files):
        from verify_sound_settings import Fixture
        fx = Fixture(self.stock, self.image, self.report, files, initialize=False, properties={})
        u = fx.u
        u.mem_map(TAIL, (len(self.plan.tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(TAIL, bytes(self.plan.tail))
        fx.selected, fx.slots, fx.errors, fx.pre_result = [], {}, 0, OK

        def hook(address, action):
            address &= ~1
            u.hook_add(UC_HOOK_CODE, lambda *_: action(), begin=address, end=address)

        def select(name, result):
            fx.selected.append((name, u.reg_read(UC_ARM_REG_R1)))
            fx.ret(result())

        def text():
            pointer, = struct.unpack('<I', u.mem_read(u.reg_read(UC_ARM_REG_R0), 4))
            fx.slots[u.reg_read(UC_ARM_REG_R1)] = bytes(u.mem_read(pointer, 32)).split(b'\0')[0].decode('ascii', 'replace')
            fx.ret(0)

        def error():
            fx.errors += 1
            fx.ret(0)
        hook(self.pre['functions']['pc_select'], lambda: select('pre', lambda: fx.pre_result))
        hook(self.live['functions']['lp_select'], lambda: select('live', lambda: 1))
        hook(self.fn['text'], text)
        hook(self.fn['show_error'], error)
        hook(0x1045F732, lambda: fx.ret(0))
        hook(0x1045D54C, lambda: fx.ret(0))
        fx.map(precapture_ui.UI_SERVICE_PHASE, 4)
        fx.state = fx.call(self.fn['ensure'])
        return fx

    def rows(self, fx):
        return tuple(fx.word(self.features[k]['state_offset']) for k in ('precapture_control', 'live_photo_control'))

    def pick(self, fx, which, row):
        name = 'precap_pick_standard' if which == 'precap' and 'precap_pick_standard' in self.fn else which + '_pick'
        fx.call(self.fn[name], (row, 0))

    def tick(self, fx):
        fx.u.mem_write(precapture_ui.UI_SERVICE_PHASE, b'\1')
        for name in ('precap_tick', 'live_tick'):
            fx.call(self.fn[name])

    def set_field(self, fx, name, value):
        fx.u.mem_write(self.live['state'] + self.live['fields'][name], struct.pack('<I', value))

    def test_pre_window_picker_preserves_standard_settings(self):
        from unicorn.arm_const import UC_ARM_REG_R2
        files = {}
        fx = self.boot(files)
        self.tick(fx)
        before = files.copy()
        ctl, pre, select, _ = self.plan.fast_pre
        calls = []

        def bind(*_):
            self.assertEqual(fx.u.reg_read(UC_ARM_REG_R1), pre)
            fx.ret(1)

        def choose(*_):
            self.assertEqual(fx.u.reg_read(UC_ARM_REG_R0), ctl)
            calls.append((fx.u.reg_read(UC_ARM_REG_R1), fx.u.reg_read(UC_ARM_REG_R2)))
            fx.ret(1)

        for addr, hook in [(self.pre['functions']['pc_fast_bind'], bind), (select, choose)]:
            fx.u.hook_add(UC_HOOK_CODE, hook, begin=addr & ~1, end=addr & ~1)
        for mode, rate in enumerate((20, 30), 1):
            for index in (1, 2, 3, 0):
                fx.call(self.fn[f'precap_pick_c{rate}'], (index, 0))
                self.assertEqual(calls[-1], (mode, index))
        self.assertEqual(files, before)
        self.assertEqual(self.rows(fx), (0, 0))
        self.assertEqual(fx.errors, 0)
        self.assertEqual([label[0] for label in precapture_ui.timings(30)[1:]],
                         ['9F (0.3s)', '15F (0.5s)', '30F (1s)'])

    def test_pre_switch_both_ways_and_rollback(self):
        from z30_extensions.features.photo.burst_guard import ACTIVE
        files = {}
        fx = self.boot(files)
        self.tick(fx)
        ctl, pre, select, _ = self.plan.fast_pre
        calls = []
        accepted = True

        def arm(*_):
            mode = fx.u.reg_read(UC_ARM_REG_R1)
            calls.append(mode)
            if accepted:
                fx.u.mem_write(pre, struct.pack('<I', 1 if mode else 0))
                fx.u.mem_write(TAIL + ACTIVE, struct.pack('<I', pre-153544 if mode else 0))
            fx.ret(int(accepted))

        for address, action in [(select, arm), (self.plan.burst_select, arm),
                                (self.pre['functions']['pc_fast_bind'], lambda *_: fx.ret(1))]:
            fx.u.hook_add(UC_HOOK_CODE, action, begin=address & ~1, end=address & ~1)
        self.pick(fx, 'precap', 2)
        fx.selected.clear()
        self.assertEqual(fx.call(self.fn['precap_pick_c20'], (2, 0)), 1)
        self.assertEqual(fx.selected, [('pre', 0)])
        self.assertEqual(self.rows(self.boot(files)), (0, 0))
        self.assertEqual(fx.call(self.fn['precap_pick_c30'], (3, 0)), 1)
        self.pick(fx, 'precap', 1)
        self.assertEqual(calls, [1, 2, 0])
        self.assertEqual(self.rows(fx), (1, 0))
        self.pick(fx, 'live', 1)
        self.assertEqual(fx.call(self.fn['precap_pick_c20'], (1, 0)), 1)
        self.assertEqual(self.rows(fx), (0, 0))
        self.pick(fx, 'precap', 2)
        self.assertEqual(fx.errors, 0)
        before = files.copy()
        accepted = False
        self.assertEqual(fx.call(self.fn['precap_pick_c30'], (1, 0)), 0)
        self.assertEqual(fx.errors, 1)
        self.assertEqual(self.rows(fx), (2, 0))
        self.assertEqual(files, before)

    def test_burst_and_half_press_controllers_cannot_share_capture_memory(self):
        from z30_extensions.features.photo.burst_guard import ACTIVE
        from z30_extensions.features.menu.framework import ERROR_KEYS
        from z30_extensions.features.menu.layout import RESULT
        files = {}
        fx = self.boot(files)
        self.tick(fx)
        layout = self.features['high_speed_burst']
        active = TAIL + ACTIVE
        state = TAIL + layout['state']
        control = TAIL + layout['control']
        arm = struct.unpack('<I', fx.u.mem_read(control + 16, 4))[0] & ~1
        self.assertEqual(len(layout['peers']), 2)
        before = files.copy()
        fx.u.mem_write(active, struct.pack('<I', state))
        for mode in ('precap', 'live'):
            self.pick(fx, mode, 1)
            self.assertEqual(self.rows(fx), (0, 0))
            self.assertEqual(files, before)
        self.assertEqual(fx.errors, 2)
        self.assertEqual(fx.word(RESULT), ERROR_KEYS.index('burst_off'))
        fx.u.mem_write(active, bytes(4))
        for peer in layout['peers']:
            for field, value in ((0, 1), (12, 0), (12, 2), (16, 1)):
                old = fx.word(peer + field)
                fx.set(peer + field, value)
                self.assertEqual(fx.call(arm, (state, 0, active)), 0)
                self.assertEqual(fx.u.mem_read(active, 4), bytes(4))
                fx.set(peer + field, old)
        self.pick(fx, 'precap', 1)
        self.assertEqual(self.rows(fx), (1, 0))

    def test_last_choice_wins_and_both_are_saved(self):
        files = {}
        fx = self.boot(files)
        self.tick(fx)
        for which, row, want in (('precap', 2, (2, 0)), ('live', 1, (0, 1)), ('precap', 1, (1, 0)), ('live', 0, (1, 0))):
            with self.subTest(which=which, row=row):
                self.pick(fx, which, row)
                self.tick(fx)
                self.assertEqual((self.rows(fx), fx.errors), (want, 0))
                self.assertEqual(self.rows(self.boot(files)), want)       # after a power cycle

    def test_the_other_one_goes_off_first(self):
        fx = self.boot({})
        self.pick(fx, 'live', 1)
        fx.selected.clear()
        self.pick(fx, 'precap', 2)
        self.assertEqual(fx.selected, [('live', 0), ('pre', 2)])
        fx.selected.clear()
        self.pick(fx, 'live', 1)
        self.assertEqual(fx.selected, [('pre', 0), ('live', 2)])

    def test_pre_capture_waits_for_the_photo_memory(self):
        for field in ('owned', 'step', 'armed'):
            with self.subTest(field=field):
                fx = self.boot({})
                self.pick(fx, 'live', 1)
                self.set_field(fx, field, 1)
                fx.selected.clear()
                self.pick(fx, 'precap', 2)
                self.tick(fx)
                self.assertEqual(fx.selected, [('live', 0)])
                self.set_field(fx, field, 0)
                self.tick(fx)
                self.tick(fx)
                self.assertEqual(fx.selected, [('live', 0), ('pre', 2)])

    def test_live_photo_waits_until_pre_capture_took_the_off(self):
        fx = self.boot({})
        self.pick(fx, 'precap', 2)
        fx.selected.clear()
        fx.pre_result = 1                                                  # busy: not off yet
        self.pick(fx, 'live', 1)
        self.assertNotIn(('live', 2), fx.selected)
        fx.pre_result = OK
        self.tick(fx)
        self.tick(fx)
        self.assertEqual([s for s in fx.selected if s[0] == 'live'], [('live', 2)])

    def test_off_racing_a_live_draw_delays_pre_capture(self):
        fx = self.boot({})
        self.tick(fx)
        self.pick(fx, 'live', 1)
        fx.selected.clear()
        live = fx.state + self.features['live_photo_control']['state_offset']
        fx.u.mem_write(live + precapture_ui.APPLYING, struct.pack('<I', 1))
        self.pick(fx, 'precap', 2)
        self.tick(fx)
        self.assertEqual(fx.selected, [])
        fx.u.mem_write(live + precapture_ui.APPLYING, bytes(4))
        self.tick(fx)
        self.tick(fx)
        self.assertEqual(fx.selected, [('live', 0), ('pre', 2)])

    def test_live_photo_waits_for_a_running_burst(self):
        fx = self.boot({})
        fx.u.mem_write(self.pre['state'] + 4, struct.pack('<I', 2))        # queue.phase: SEALED, files draining
        self.pick(fx, 'live', 1)
        self.tick(fx)
        self.assertNotIn(('live', 2), fx.selected)
        fx.u.mem_write(self.pre['state'] + 4, struct.pack('<I', 3))        # FINISHED
        self.tick(fx)
        self.assertIn(('live', 2), fx.selected)

    def test_both_saved_as_on_starts_only_pre_capture(self):
        fx = self.boot({})
        for key, row in (('precapture_control', 2), ('live_photo_control', 1)):
            fx.u.mem_write(fx.state + self.features[key]['state_offset'], struct.pack('<I', row))
        self.tick(fx)
        self.tick(fx)
        self.assertIn(('pre', 2), fx.selected)
        self.assertNotIn(('live', 2), fx.selected)
        self.assertEqual(self.rows(fx), (2, 0))

    def test_pages_have_their_own_text_slots(self):
        used = [precapture_ui.PAGE.ROOT_SLOT, precapture_ui.PAGE.CURRENT_SLOT, live_photo_ui.PAGE.ROOT_SLOT, live_photo_ui.PAGE.CURRENT_SLOT,
                starlight.PAGE.ROOT_SLOT, starlight.PAGE.CURRENT_SLOT, starlight.FN_SLOT,
                *range(cw.OG_SLOT, cw.OG_SLOT + 3)]
        self.assertEqual(len(set(used)), len(used))
        fx = self.boot({})
        fx.call(self.fn['labels'])
        self.assertLessEqual(set(used) - {starlight.FN_SLOT}, set(fx.slots))
        self.assertEqual((fx.slots[precapture_ui.PAGE.ROOT_SLOT], fx.slots[live_photo_ui.PAGE.ROOT_SLOT],
                          fx.slots[starlight.PAGE.ROOT_SLOT]), ('Pre-capture', 'Live Photo', 'Starlight view'))
        self.assertFalse(set(fx.slots) & {s for pool in SHARED_POOLS.values() for s in pool['slots']})

    def test_one_callback_hook_calls_both(self):
        """0x100A6E8C: pc_leave, lp_photo with the photo, the stock callback, then pc_ack."""
        self.assertEqual(precapture.LEAVE, lp.LEAVE)
        self.assertIn(precapture.LEAVE, self.sites)
        fx = self.boot({})
        u, order = fx.u, []

        def record(name, address):
            def action(*_):
                order.append((name, u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)))
                u.reg_write(UC_ARM_REG_R0, 1)
                u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
            u.hook_add(UC_HOOK_CODE, action, begin=address & ~1, end=address & ~1)
        for name in ('pc_leave', 'pc_ack'):
            record(name, self.pre['functions'][name])
        record('lp_photo', self.live['functions']['lp_photo'])
        end = precapture.LEAVE + len(self.sites[precapture.LEAVE].expected)
        u.reg_write(UC_ARM_REG_R4, 0xC2000000)
        with contextlib.suppress(Exception):
            u.emu_start(precapture.LEAVE | 1, end, count=4000)
        names = [name for name, *_ in order]
        self.assertEqual(names[:2], ['lp_photo', 'pc_leave'])
        self.assertEqual(order[0][1:], (self.live['state'], 0xC2000000))
        self.assertEqual(order[1][1:], (self.pre['state'], 0xC2000000))

    def test_fast_release_stops_only_our_sdk_capture_once(self):
        fx = self.boot({})
        q = self.pre['state']
        pre = self.plan.fast_pre[1]
        f = self.pre['functions']
        fast = q + fx.call(f['pc_size']) - 36
        callback = self.features['jpeg_callback']
        stops = []

        def put(a, *words):
            fx.u.mem_write(a, struct.pack('<%dI' % len(words), *words))

        for a in (0xc18a6fe8, 0xc23a63c8):
            fx.map(a, 80)
        put(q + 316, callback)
        put(fast, pre, 8968, 8, 0, 1)
        put(0xc18a6fe8, 0x20200, 0, 2)
        put(0xc18a7020, 1)
        put(0xc23a63c8, 0x10)
        slots = {0x46: callback + 4, 0x47: 0}

        def lookup(*_):
            fx.ret(slots[fx.u.reg_read(UC_ARM_REG_R0)])

        def stop(*_):
            stops.append(bytes(fx.u.mem_read(fx.u.reg_read(UC_ARM_REG_R0), 4)))
            fx.ret(0)

        for addr, hook in ((0x10061064, lookup), (0x1020ab86, stop)):
            fx.u.hook_add(UC_HOOK_CODE, hook, begin=addr, end=addr)
        put(pre, 2)
        self.assertEqual(fx.call(f['pc_icon'], (q,)), 1)
        put(pre, 5, 0, 1)
        fx.call(f['pc_fast_tick'], (q,))
        slots[0x46] = callback
        put(pre, 4)
        fx.call(f['pc_fast_tick'], (q,))
        self.assertEqual(stops, [])
        put(pre, 5)
        for _ in range(3):
            fx.call(f['pc_fast_tick'], (q,))
        self.assertEqual(stops, [bytes(4)])
        self.assertEqual(fx.call(f['pc_icon'], (q,)), 2)
        self.assertEqual(bytes(fx.u.mem_read(fast + 16, 4)), struct.pack('<I', 1))

    def test_fast_mechanical_before_export_no_double_shot(self):
        fx = self.boot({})
        q, f = self.pre['state'], self.pre['functions']
        pre = self.plan.fast_pre[1]
        fast = q + fx.call(f['pc_size']) - 36
        pool = 0xc1d8c1a0 + 16 * 0x2f70
        shots = []

        def put(a, *words):
            if not TAIL <= a < TAIL + len(self.plan.tail):
                fx.map(a, 4 * len(words))
            fx.u.mem_write(a, struct.pack('<%dI' % len(words), *words))

        def word(a):
            return int.from_bytes(fx.u.mem_read(a, 4), 'little')

        def count(u, pc, size, regs):
            u.reg_write(UC_ARM_REG_R0 + regs[0], 987654)
            u.reg_write(UC_ARM_REG_R0 + regs[1], 0)
            u.reg_write(UC_ARM_REG_PC, (pc + 4) | 1)

        code = bytes.fromhex(precapture_payload.PAYLOAD['code'])
        start = f['pc_trace']
        for off in range(0, len(code) - 3, 2):
            a, b, c, d = code[off:off+4]
            if a >> 4 == 5 and b == 0xec and c == 14 and d & 15 == 15:
                fx.u.hook_add(UC_HOOK_CODE, count, (d >> 4, a & 15), begin=start+off, end=start+off)

        def service(u, pc, size, _):
            if pc == 0x1020a630:
                shots.append((word(pre), word(pre+48), bytes(u.mem_read(u.reg_read(UC_ARM_REG_R0), 20))))
                put(0xc18a6ff0, 2)
            fx.ret(int(pc == 0x10062cec) + 2 * int(pc == 0x100cc63c))

        for pc in (0x10061064, 0x100cc63c, 0x10188776, 0x1020bbc4, 0x1020bc2e,
                   0x1020bb8a, 0x1006316e, 0x10063166, 0x10065964, 0x1020baec,
                   0x10062cec, 0x1020a630):
            fx.u.hook_add(UC_HOOK_CODE, service, begin=pc, end=pc)
        put(0xc18102a4, 0)
        put(0xc2664774, 0xd4e00000)
        put(pool, 0xd4e00000, 80*0x34c800, 0x34c800, 256, 80)
        put(pool+0x2f24, 0x13c, 1)
        put(pool+0x2f6c, 0)
        put(0xc1885fc8, 0, 0)
        put(0xc18a6fe8, *([0]*18))
        put(MS_CLOCK, 1000)
        put(q+16396, 0x1020a631)
        put(q+316, self.features['jpeg_callback'])
        put(q+216+53*4, 1)
        put(fast, pre, 1, 1, 0, 1)
        put(pre, 8, 5000)
        for _ in range(3):
            fx.call(f['pc_fast_tick'], (q,))
        self.assertEqual(word(pre), 9)
        self.assertEqual(shots, [(9, 0, struct.pack('<5I', 0, 0, 0, 0, 1))])
        put(0xc18a6ff0, 0)
        fx.call(f['pc_fast_tick'], (q,))
        self.assertEqual(word(pre), 9, 'SDK idle precedes file registration')
        request = 0xc3100000
        fx.map(request, 0x4800)
        put(request+0x7c, 1)
        put(request+12, 0xc3110000)
        fx.call(f['pc_enter'], (q, request))
        self.assertEqual(word(fast-40), request)
        ticket = fx.call(f['pc_leave'], (q, request))
        self.assertEqual(ticket, 0xffffffff)
        fx.call(f['pc_fast_tick'], (q,))
        self.assertEqual(word(pre), 9, 'wait for forwarding of the stock notification')
        fx.call(f['pc_ack'], (q, ticket))
        fx.call(f['pc_fast_tick'], (q,))
        self.assertEqual(word(pre), 10)
        self.assertEqual(word(fast+16), 0)
        put(pre+48, 1)
        put(pre, 6)
        fx.call(f['pc_fast_tick'], (q,))
        self.assertEqual(word(pre), 0)
        self.assertEqual(len(shots), 1)

    def test_fast_carrier_matches_only_its_own_jpeg(self):
        fx = self.boot({})
        q, f = self.pre['state'], self.pre['functions']
        pre = self.plan.fast_pre[1]
        fast = q + fx.call(f['pc_size']) - 36
        req, image, meta = 0xc3100000, 0xc3110000, 0xc3120000
        for a in (req, image, meta, 0xc1885fc8):
            fx.map(a, 0x4800)

        def put(a, *words):
            fx.u.mem_write(a, struct.pack('<%dI' % len(words), *words))

        put(fast, pre, 1, 1, 0, 1)
        put(pre, 5)
        put(pre+244, image, meta)
        put(req+12, image)
        put(req+0x7c, 1)
        put(req+0xb0, 0x100, 0, meta)
        put(0xc1885fc8, req)
        args = (q, req, 0, req+0xb0)
        self.assertEqual(fx.call(f['pc_intercept'], args), 0)
        put(image+0x3a4, meta)
        put(pre, 6)
        self.assertEqual(fx.call(f['pc_intercept'], args), 0)
        put(pre, 5)
        self.assertEqual(fx.call(f['pc_intercept'], args), 1)
        self.assertEqual(fx.call(f['pc_intercept'], args), 0)

    def test_one_icon_renderer(self):
        self.assertIn('capture_osd', self.features)
        self.assertNotIn('precapture_osd', self.features)
        self.assertNotIn('live_photo_osd', self.features)
        self.assertEqual(len(self.features['capture_osd']['templates']), 3)

    def test_no_research_observers(self):
        for site in (cmos_trace.SELECTOR, cw.PREVIEW_SITES['preview_graph'][0]):
            self.assertNotIn(site, self.sites)
        self.assertNotIn('cmos_dump', self.features)
        for name in open_gate.UNUSED:
            self.assertNotIn(name, self.features['open_gate']['functions'])
        blob = bytes(self.plan.tail) + self.image
        self.assertNotIn(b'WL_PRE.TRC', blob)

    def test_menu(self):
        self.assertLessEqual({'precap', 'live', 'star', 'bitrate'}, set(self.menu['menu_paths']))
        self.assertNotIn('og', self.menu['menu_paths'])

    def test_no_window_returns_into_the_patch(self):
        """The v0.8.2 freeze: a task blocked in a call inside a rewritten window returns into the jump."""
        # The sound tick takes over the resident loader jump. At card load
        # time the stock accelerometer BL from the raw plan is already gone.
        resident = card.build_resident(self.stock)
        patch, _ = card.build_card(self.stock, COMBINED, resident, menu_tab=True)
        sites = {e.address: e for e in patch.edits}
        self.assertLessEqual(self.sites.keys(), sites.keys())
        imu = sites[loader.IMU_SITE]
        offset = loader.IMU_SITE - card.BASE
        self.assertEqual(imu.expected, resident.image[offset:offset + len(loader.IMU_STOCK)])
        self.assertFalse(card.thumb_calls(imu.expected))
        for edit in patch.edits:
            for i, n in card.thumb_calls(edit.expected):
                with self.subTest(address=hex(edit.address), name=edit.name):
                    self.assertEqual(edit.replacement[i + n:], edit.expected[i + n:])


class StarlightBesideTheOthers(star_tests.StarlightTest):
    """All starlight tests again in the combined card build, and its two rules for the others."""
    test_fn_assignment_and_reboot = None                 # its fixture has no card tail
    # COMBINED has no portrait UI. Its stock graph path is covered by test_toggle_and_graph.
    test_portrait_owns_graph_even_when_stock_widget_is_hidden = None
    test_portrait_without_custom_disp_guards_stock_graph = None

    @classmethod
    def setUpClass(cls):
        CombinedTests.setUpClass.__func__(cls)
        cls.star = cls.features['starlight']
        cls.slot = star_tests.HEAP + cls.star['state_offset']
        cls.f = {k: int(v, 16) for k, v in cls.star['functions'].items()}

    def setUp(self):
        super().setUp()
        self.u.mem_map(TAIL, (len(self.plan.tail) + 0xFFFF) & ~0xFFFF)
        self.u.mem_write(TAIL, bytes(self.plan.tail))

    def active(self):
        return self.run_to(self.f['star_active'], star_tests.STOP)

    def test_off_while_the_others_are_finishing(self):
        self.put(self.slot, 2)
        self.assertEqual(self.active(), 2)
        words = [(self.live['state'] + self.live['fields'][n], 1) for n in ('step', 'owned', 'armed')]
        words += [(self.pre['state'] + 4, phase) for phase in (1, 2)]
        for address, value in words:
            with self.subTest(address=hex(address), value=value):
                self.put(address, value)
                self.assertEqual(self.active(), 0)
                self.put(address, 0)
        # Only turned on, or finished: no reason to stay off.
        self.put(self.live['state'] + self.live['fields']['mode'], 2)
        self.put(self.pre['state'] + 4, 3)
        self.assertEqual(self.active(), 2)

    def test_tells_pre_capture_about_a_long_frame(self):
        state = self.pre['state']
        for mode, told in ((0, False), (2, True)):
            self.put(self.slot, mode)
            self.put(MS_CLOCK, 0x12345678)
            before = bytes(self.u.mem_read(state, 16384))
            self.run_to(starlight.SITE, star_tests.END, starlight.MESSAGE, starlight.CALLER)
            after = bytes(self.u.mem_read(state, 16384))
            changed = [i for i in range(0, 16384, 4) if before[i:i + 4] != after[i:i + 4]]
            self.assertEqual(len(changed), int(told))
            if told:
                self.assertEqual(struct.unpack_from('<I', after, changed[0]), (0x12345679,))


if __name__ == '__main__':
    unittest.main()
