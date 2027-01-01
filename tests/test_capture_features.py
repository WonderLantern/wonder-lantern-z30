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
    def test_all_four_are_in_full(self):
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
        fx.call(self.fn[which + '_pick'], (row, 0))

    def tick(self, fx):
        fx.u.mem_write(precapture_ui.UI_SERVICE_PHASE, b'\1')
        for name in ('precap_tick', 'live_tick'):
            fx.call(self.fn[name])

    def set_field(self, fx, name, value):
        fx.u.mem_write(self.live['state'] + self.live['fields'][name], struct.pack('<I', value))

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
