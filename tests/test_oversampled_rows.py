# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The 1080p HQ rows (preset oversampled-1080p): the oversampled copy behind a switch, beside Open gate and Live Photo,
and the rows, icons and i-menu lock that work it. Software only, as in test_oversampled_copy.py."""
import contextlib
import io
import struct
import types
import unittest

import tests.test_oversampled_copy as copy_tests
from tests.test_oversampled_copy import OversampledCopy, SOURCE, STATE_RUN, arm

OTHERS = ['open-gate', 'live-photo', 'video-rot', 'bitrate-slowmo-uncap']


def combined():
    """One card build with everything that shares a site, kept for all classes here."""
    if not hasattr(combined, 'built'):
        from z30_extensions import card
        from z30_extensions.container import extract_eg
        stock = extract_eg(SOURCE.read_bytes())
        resident = card.build_resident(stock)
        with contextlib.redirect_stdout(io.StringIO()):
            combined.built = (stock, resident, card.build_card(stock, [*OTHERS, 'oversampled-1080p'], resident, menu_tab=True))
    return combined.built


@unittest.skipUnless(arm and SOURCE.exists(), 'needs Unicorn, Keystone and the stock firmware')
class SwitchedOn(OversampledCopy):
    """Every test of the copy again, in the combined build with a 1080p HQ row chosen."""
    test_observer_leaves_the_recorded_frame_alone = None       # D0 and D0b have no switch
    test_probe_copies_but_the_clip_stays_4k = None
    test_every_hook_runs_all_it_displaced = None               # SwitchedOff compares them with stock
    on = 1

    @classmethod
    def setUpClass(cls):
        from z30_extensions import card
        from z30_extensions.features.research import oversampled_copy as route
        cls.card, cls.route = card, route
        cls.stock, resident, (patch, report) = combined()
        cls.image, cls.features = resident.image, report['features']
        cls.patches = {True: (patch, cls.features)}

    def machine(self, copy):
        h = super().machine(True)
        h.put(self.flag(), self.on)
        return h

    def flag(self):
        return STATE_RUN + self.features['oversampled_1080p']['switch_offset']

    def test_every_frame_gets_its_own_buffer(self):
        for site, _ in self.route.COLUMNS:
            for rate in (4, 5, 6):
                self.assertEqual(self.column(site, rate, 1), 4)
            self.assertEqual(self.column(site, 4, 5), 6)       # an external display has its own rate
            self.assertEqual(self.column(site, 2, 1), 6)       # not a 24/25/30p movie

    def column(self, site, rate, external):
        from replay_video_handoff import BACK
        h = self.machine(True)
        self.frame(h, 2)
        h.u.mem_write(BACK + 0x4d6, bytes([rate]))
        h.put(BACK + 0xac, external)
        h.u.mem_write(BACK + 0xd4, bytes([6]))
        h.call(site, BACK, 0, 5, 0xC2345CEC, stop=self.route.EXPAND, regs={10: rate})
        self.assertEqual((h.reg(0), h.reg(2), h.reg(3)), (rate, 5, 0xC2345CEC))
        self.assertEqual(h.u.reg_read(arm.UC_ARM_REG_LR), (site + 10) | 1)
        return h.reg(1)

    def test_the_cover_is_the_1080p_picture(self):
        """The recorded frame of a stock 1080p clip, and ours, must give the cover code the same description."""
        from replay_video_handoff import DST
        seen = []
        for back in (1, 2):
            h = self.machine(True)
            self.frame(h, back)
            before = bytes(h.u.mem_read(DST, 0x80))
            h.call(0x1009F884, DST + 0x18, 0x12345678, stop=0x1009F8B2)
            frame = h.reg(8)
            self.assertEqual(h.u.mem_read(DST, 0x80), before)
            self.assertEqual((h.reg(4), h.reg(6), h.reg(7)), (1, 1, 0x12345678))
            self.assertEqual(h.u.mem_read(h.reg(0), 1), b'\1')     # the 1080p layout
            seen.append(bytes(h.u.mem_read(frame, 28)))
        self.assertEqual(seen[0], seen[1])


class SwitchedOff(SwitchedOn):
    """No row chosen: the same build must behave as the stock code at every site."""
    on = 0
    test_the_copy_is_switched_on_with_the_4k_output = None
    test_copy_makes_a_stock_1080p_frame = None
    test_no_usable_copy_still_gives_the_encoder_its_size = None
    test_partial_dma_completes_only_the_failed_plane = None
    test_external_display_keeps_the_whole_4k_path = None
    test_the_stock_copy_is_exactly_half = None
    test_the_cover_is_the_1080p_picture = None

    def test_every_hook_runs_all_it_displaced(self):
        # Only the edits to compare; the combined build has many more.
        patch, features = self.patches[True]
        sites = {int(a, 16) for a in features['oversampled_1080p']['sites']}
        ours = types.SimpleNamespace(tail=patch.tail, relocs=patch.relocs, link_base=patch.link_base,
                                     edits=[e for e in patch.edits if e.address in sites])
        self.assertEqual(len(ours.edits), len(sites))
        self.patches = {True: (ours, features)}
        copy_tests.OversampledCopy.test_every_hook_runs_all_it_displaced(self)

    def test_every_frame_gets_its_own_buffer(self):
        for site, _ in self.route.COLUMNS:
            for rate in (4, 5, 6):
                self.assertEqual(self.column(site, rate, 1), 6)

    def test_the_4k_frame_goes_to_the_encoder_untouched(self):
        from replay_video_handoff import DST, TASK, CTX
        h = self.machine(True)
        self.frame(h)
        before = bytes(h.u.mem_read(DST, 0x68))
        pointer, _ = self.submit(h)
        self.assertEqual((pointer, h.transfers, h.u.mem_read(DST, 0x68)), (DST + 0x18, [], before))
        self.assertEqual(self.trace(h)['submits'], 0)
        h.put(CTX + 0x30, 1)
        h.setup()
        self.assertEqual((h.word(TASK + 0x7ec), h.word(TASK + 0x7f4)), (0, 1))
        h.call(0x1009F884, DST + 0x18, 1, stop=0x1009F8B2)
        self.assertEqual((h.reg(8), h.u.mem_read(h.reg(0), 1)), (DST + 0x18, b'\2'))

    def test_only_the_half_size_clip_is_tagged_bt601(self):
        from replay_video_handoff import REQUEST, SUBMIT
        import verify_native_og as og
        h = self.machine(True)
        h.u.mem_map(og.MMIO, 0x2000)
        h.u.mem_write(REQUEST + 0x6e, bytes([0, 4, 0]))
        h.call(0x102AC590, REQUEST, og.CONFIG)
        self.assertEqual(h.call(0x102C9B5E, stop=0x102C9C2C), 0)
        self.assertEqual(h.get(SUBMIT + 2, '2H'), (3840, 2160))
        h.call(0x102DFF5C, SUBMIT, 0, 0, 0)
        self.assertEqual(h.get(SUBMIT + 0x10, 'I3B'), (1, 1, 1, 1))
        info, params = 0xC3700000, 0xC3701000
        h.put(params, 3840, 2160)
        h.call(0x102EF402, info + 0x100, params, stop=0x102EF416)
        self.assertEqual(h.get(info + 0x100 + 0x430, '2I'), (3840, 2160))
        h.call(0x102EB7D2, info, info + 4)
        address, size = h.get(info, '2I')
        self.assertEqual(bytes(h.u.mem_read(address, size)), b'nclc' + struct.pack('>3H', 1, 1, 1))

    def test_encoder_and_track_size(self):
        from replay_video_handoff import REQUEST, SUBMIT
        import verify_native_og as og
        h = self.machine(True)
        h.u.mem_map(og.MMIO, 0x2000)
        for mode, size in ((0, (3840, 2160)), (1, (1920, 1080)), (2, (1280, 720))):
            h.u.mem_write(REQUEST + 0x6e, bytes([mode, 4, 0]))
            h.call(0x102AC590, REQUEST, og.CONFIG)
            self.assertEqual(h.call(0x102C9B5E, stop=0x102C9C2C), 0)
            self.assertEqual(h.get(SUBMIT + 2, '2H'), size)
            h.call(0x102DFF5C, SUBMIT, 0, 0, 0)
            self.assertEqual(h.get(SUBMIT + 0x61, 'B')[0] == 51, mode == 0)

    def test_live_photo_still_gets_its_copy(self):
        """Live Photo armed: the shared sites do what they did before."""
        from replay_video_handoff import BACK, TASK
        live, switch = self.features['live_photo'], int(self.features['oversampled_1080p']['switch'], 16)
        armed = live['state'] + live['fields']['armed'] - switch + self.flag()
        h = self.machine(True)
        self.frame(h, 2)
        h.put(armed, 1)
        h.setup()
        self.assertEqual(h.word(TASK + 0x7ec), 1)
        for site, _ in self.route.COLUMNS:
            h.u.mem_write(BACK + 0xd4, bytes([6]))
            h.call(site, BACK, 0, 5, 0xC2345CEC, stop=self.route.EXPAND, regs={10: 6})
            self.assertEqual(h.reg(1), 4)


@unittest.skipUnless(arm and SOURCE.exists(), 'needs Unicorn, Keystone and the stock firmware')
class MovieMenu(unittest.TestCase):
    extra = ()
    TAIL = 0x20000000
    SIZES = {0xC02: 2, 0xC03: 4, 0xC04: 0}

    @classmethod
    def setUpClass(cls):
        from z30_extensions.build import build
        from z30_extensions.container import extract_eg
        from z30_extensions.features.research import cmos_window as cw
        cls.cw, cls.stock = cw, extract_eg(SOURCE.read_bytes())
        with contextlib.redirect_stdout(io.StringIO()):
            cls.plan, cls.report = build(cls.stock, ['shutter-sound', *OTHERS, 'oversampled-1080p', *cls.extra], card=True,
                                         tail_base=cls.TAIL, resident=dict(cjk_font_table=0x10001000), menu_tab=True)
        cls.f = cls.report['features']
        cls.og, cls.rows = cls.f['open_gate'], cls.f['open_gate']['frame_size_rows']
        image = bytearray(cls.plan.image.data)
        for edit in cls.plan.edits:
            image[edit.offset:edit.offset + len(edit.replacement)] = edit.replacement
        cls.image = bytes(image)
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.f['menu_framework']['functions'].items()}

    def boot(self, files, row=0):
        """A powered-on menu. The camera's own size is stock row ROW; rows 0-2 are 4K 30/25/24p."""
        from unicorn import UC_HOOK_CODE
        from verify_sound_settings import Fixture
        props = {}
        fx = Fixture(self.stock, self.image, self.report, files, initialize=False, properties=props)
        fx.props = props
        u = fx.u
        u.mem_map(self.TAIL, (len(self.plan.tail) + 0xFFFF) & ~0xFFFF)
        u.mem_write(self.TAIL, bytes(self.plan.tail))
        fx.size, fx.stock_calls = row, []

        def stub(address, action):
            u.hook_add(UC_HOOK_CODE, lambda *_: fx.ret(action()), begin=address & ~1, end=address & ~1)

        def lookup():       # the stock (size, rate, 0) triple's row
            u.mem_write(u.reg_read(arm.UC_ARM_REG_R3), struct.pack('<I', fx.size))
            return 1
        stub(0x1042DFE0, lookup)
        for i, handler in enumerate(self.cw.FRAME_HANDLERS):
            def chosen(i=i):
                fx.stock_calls.append((i, u.reg_read(arm.UC_ARM_REG_R0)))
                fx.size = i
                return 0
            stub(handler, chosen)
        fx.map(self.cw.CELL_IMAGES, 64)
        fx.state = fx.call(self.fn['ensure'])
        fx.on = lambda: struct.unpack('<I', u.mem_read(self.og['hq_flag'], 4))[0]
        fx.preset = lambda: fx.word(self.og['state_offset'] + self.og['preset_offset'])
        fx.cells = lambda: [struct.unpack('<I', u.mem_read(self.cw.CELL_IMAGES + 8 + 20 * i, 4))[0] for i in range(3)]
        return fx


class WithGyro(MovieMenu):
    extra = ('gyro-evr',)

    def test_open_gate_blocks_evr_but_keeps_the_data_track(self):
        from unicorn import UC_HOOK_CODE
        from native_runtime import RAM
        from z30_extensions.features.gyro import native, ui
        from z30_extensions.features.menu.layout import RESULT
        fx = self.boot({})
        fx.props.update({ui.EVR: 1, ui.MOVIE_VR: 2, ui.FOLLOW_PHOTO: 1})
        fx.call(int(self.rows['og_rows'][2], 16), (0,))
        self.assertEqual(fx.props[ui.EVR], 0)
        before = len(fx.calls)
        for mode in (ui.STANDARD, ui.ENHANCED, ui.NATIVE, ui.STOCK_ON):
            self.assertEqual(fx.call(self.fn['gyro_commit'], [mode]), 0)
            self.assertEqual(fx.word(RESULT), 9)
            self.assertEqual(fx.props[ui.EVR], 0)
        self.assertEqual(len(fx.calls), before)
        info = self.f['gyro_evr_control']
        strip = info['native']['imenu']
        fx.map(0xC2019A40, 32)
        fx.map(native.STRIP, 128)
        fx.u.mem_write(native.STRIP + 16, native.pack(RAM))
        for addr in (0x103dfeac, 0x104c1002, self.fn['text'], int(strip['bind'], 16),
                     0x103e00dc, 0x103dff9e, 0x1042e196):
            fx.u.hook_add(UC_HOOK_CODE, lambda *_: fx.ret(0), begin=addr, end=addr)
        icons, titles = [], []

        def capture_icons(u, *_):
            count = u.reg_read(arm.UC_ARM_REG_R0)
            pointer = u.reg_read(arm.UC_ARM_REG_R1)
            icons.append(struct.unpack(f'<{count}H', u.mem_read(pointer, count * 2)))

        def capture_title(u, *_):
            titles.append(u.reg_read(arm.UC_ARM_REG_R0))

        for addr, hook in ((0x103dff2e, capture_icons), (int(strip['title'], 16), capture_title)):
            fx.u.hook_add(UC_HOOK_CODE, hook, begin=addr, end=addr)
        fx.u.mem_write(native.IMENU, bytes([2]))
        for start, target, expected in ((0, 1, 0x103), (1, 2, 0x103), (1, 0, 3)):
            fx.call(int(strip['setup'], 16), [0])
            self.assertEqual(fx.word(info['state_offset'] + 12), 257 + start)
            self.assertEqual(titles[-1], 5 if start else 0)
            self.assertEqual(len(icons[-1]), 2)
            self.assertEqual(fx.u.mem_read(native.IMENU + 0x84, 4), native.pack(start))
            fx.u.mem_write(RAM + 8, native.pack(target))
            fx.call(int(strip['finish'], 16))
            self.assertEqual(fx.call(self.fn['gyro_choice']), expected)
            self.assertEqual(fx.props[ui.EVR], 0)
            self.assertEqual(fx.preset(), self.cw.FULL_PRESET)
        fx.call(int(self.rows['wraps'][0], 16), (0,))
        self.assertEqual(fx.call(self.fn['gyro_commit'], [ui.ENHANCED]), 1)
        self.assertEqual(fx.props[ui.EVR], 1)
        fx.call(int(strip['setup'], 16), [0])
        self.assertEqual(len(icons[-1]), 6)
        self.assertEqual(icons[0], (icons[-1][0], icons[-1][5]))
        self.assertEqual(titles[-1], 3)


class Rows(MovieMenu):
    def test_a_row_sets_the_choice_and_any_other_row_ends_it(self):
        hq = [int(a, 16) for a in self.rows['hq']['rows']]
        og = [int(a, 16) for a in self.rows['og_rows']]
        wraps = [int(a, 16) for a in self.rows['wraps']]
        first = int(self.rows['icon_remap']['hq_first'], 16)
        files = {}
        fx = self.boot(files)
        self.assertEqual((fx.on(), fx.preset()), (0, 0))           # off until chosen
        for i, row in enumerate(hq):
            for other, preset, target in ((og[i], self.cw.FULL_PRESET, i), (wraps[0], 0, 0), (wraps[7], 0, 7)):
                fx.stock_calls.clear()
                fx.call(row, (0x50040000,))
                self.assertEqual((fx.on(), fx.preset()), (1, 0))
                self.assertEqual(fx.stock_calls, [(i, 0x50040000)])        # the stock 4K row of the same rate
                self.assertEqual(fx.cells(), self.cw.og_compact(first))
                self.assertEqual(self.boot(files).on(), 1)                  # after power-off
                fx.call(other, (0x50040000,))
                self.assertEqual((fx.on(), fx.preset()), (0, preset))
                self.assertEqual(fx.stock_calls[1:], [(target, 0x50040000)])
                self.assertNotEqual(fx.cells(), self.cw.og_compact(first))
                self.assertEqual(self.boot(files).on(), 0)
        fx.call(og[0], (0,))
        fx.call(hq[1], (0,))
        self.assertEqual((fx.on(), fx.preset()), (1, 0))           # straight from Open gate

    def test_open_gate_disables_only_electronic_vr(self):
        from z30_extensions.features.gyro import ui as vr
        fx = self.boot({})
        for i, row in enumerate(self.rows['og_rows']):
            fx.props.update({vr.EVR: 1, vr.MOVIE_VR: 2, vr.FOLLOW_PHOTO: 1})
            fx.call(int(row, 16), (0,))
            self.assertEqual((fx.preset(), fx.size), (self.cw.FULL_PRESET, i))
            fx.call(vr.EVR_ON_FN)
            self.assertEqual([fx.props[k] for k in (vr.EVR, vr.MOVIE_VR, vr.FOLLOW_PHOTO)], [0, 2, 1])
            fx.call(int(self.rows['wraps'][i], 16), (0,))
            self.assertEqual(fx.props[vr.EVR], 0)
            fx.call(vr.EVR_ON_FN)
            self.assertEqual(fx.props[vr.EVR], 1)
            fx.call(int(self.rows['hq']['rows'][i], 16), (0,))
            self.assertEqual(fx.props[vr.EVR], 1)

    def test_failed_vr_off_does_not_change_size_or_leave_hq(self):
        from unicorn import UC_HOOK_CODE
        from z30_extensions.features.gyro import ui as vr
        fx = self.boot({})
        fx.call(int(self.rows['hq']['rows'][1], 16), (0,))
        fx.props[vr.EVR] = 1
        fx.u.hook_add(UC_HOOK_CODE, lambda *_: fx.ret(0), begin=vr.EVR_OFF_FN, end=vr.EVR_OFF_FN)
        fx.call(int(self.rows['og_rows'][0], 16), (0,))
        self.assertEqual((fx.on(), fx.preset(), fx.size), (1, 0, 1))
        self.assertEqual(len(fx.stock_calls), 1)

    def test_saved_only_when_it_changes(self):
        fx = self.boot({})
        hq = [int(a, 16) for a in self.rows['hq']['rows']]
        writes = lambda: fx.calls.count('0x102c8a6a')
        fx.call(hq[0], (0,))
        before = writes()
        self.assertGreater(before, 0)
        fx.call(hq[2], (0,))
        fx.call(hq[2], (0,))
        self.assertEqual(writes(), before)

    def test_the_i_menu_size_cell_is_locked_only_while_it_would_lie(self):
        step = int(self.rows['imenu']['step'], 16)
        fx = self.boot({})

        def blocked():
            """0 from our stub, or on to the stock step handler."""
            from unicorn import UC_HOOK_CODE
            reached = []
            hook = fx.u.hook_add(UC_HOOK_CODE, lambda *_: (reached.append(1), fx.u.emu_stop()),
                                 begin=self.cw.IMENU_STEP + 10, end=self.cw.IMENU_STEP + 10)
            try:
                result = fx.call(step, (1, 0x46, 2, 3))
            except Exception:
                result = None
            fx.u.hook_del(hook)
            return not reached and result == 0

        def reaches(entry, stops, kind=0x40):
            """Where the code at a hooked site goes for the size cell (0x40)."""
            from unicorn import UC_HOOK_CODE
            seen = []
            hooks = [fx.u.hook_add(UC_HOOK_CODE, lambda *_, a=a: (seen.append(a), fx.u.emu_stop()), begin=a, end=a)
                     for a in stops]
            stack = fx.u.reg_read(arm.UC_ARM_REG_SP)
            fx.u.mem_write(stack - 0x100, struct.pack('<10I', *range(1, 10), stops[0] | 1))
            for reg, value in dict(R0=kind if entry == 0x1042E098 else 1, R4=kind, R9=1, SP=stack - 0x100).items():
                fx.u.reg_write(getattr(arm, 'UC_ARM_REG_' + reg), value)
            fx.u.emu_start(entry | 1, 0, count=20000)
            fx.u.reg_write(arm.UC_ARM_REG_SP, stack)
            for hook in hooks:
                fx.u.hook_del(hook)
            return seen[0]
        sites = ((self.cw.IMENU_OK_ROUTE, (0x50040100, 0x103DF7B2)), (0x1042E098, (0x1042E18C, 0x1042E0C2)))
        fx.map(0x50040000, 0x1000)
        for entry, stops in sites:
            self.assertEqual(reaches(entry, stops), stops[1])
        self.assertFalse(blocked())
        fx.call(int(self.rows['hq']['rows'][1], 16), (0,))
        self.assertTrue(blocked())
        for entry, stops in sites:
            self.assertEqual(reaches(entry, stops), stops[0])
            self.assertEqual(reaches(entry, stops, 0x41), stops[1])
        fx.size = 7                 # the size was reset to 1080p elsewhere
        self.assertFalse(blocked())
        self.assertEqual(fx.on(), 0)
        fx.call(int(self.rows['og_rows'][1], 16), (0,))
        for entry, stops in sites:
            self.assertEqual(reaches(entry, stops, 0x40), stops[0])
            self.assertEqual(reaches(entry, stops, 0x41), stops[0])

    def test_the_list_has_the_rows_and_marked_1080_icons(self):
        from z30_extensions.features.menu.images import FIRST_IMAGE, IMAGE_TABLE, MASK
        from z30_extensions.platform.z30_120 import StockImage
        cw = self.cw
        im = StockImage(self.stock)
        im.data = self.image
        tail = lambda a, n: bytes(self.plan.tail[a - self.TAIL:a - self.TAIL + n])
        header = im.words(int(self.rows['source'], 16), 7)
        self.assertEqual(header[5] & 0xffff, 19)
        first = int(self.rows['icon_remap']['hq_first'], 16)
        ids = [int(i, 16) for i in self.rows['ids']]
        self.assertEqual(len(set(ids)), 6)
        for i in range(3):
            stock = struct.unpack('<7I', tail(header[3] + i * 28, 28))
            entry = struct.unpack('<7I', tail(header[3] + (16 + i) * 28, 28))
            self.assertEqual(entry[:4] + entry[5:], (cw.HQ_SLOT + i, *stock[1:4], first + i, ids[3 + i]))
        table = int(self.f['images']['table'], 16)
        seen = set()
        for i, source in enumerate(cw.HQ_STOCK_ICONS):
            entry = tail(table + (first + i - FIRST_IMAGE) * 20, 20)
            self.assertEqual(entry[:4], MASK)
            size, pointer = struct.unpack_from('<I8xI', entry, 4)
            ours = tail(pointer, size)
            seen.add(ours)
            stock = im.read(IMAGE_TABLE + source * 20, 20)
            w, h, pixels = cw._icon_pixels(ours)
            sw, sh, plain = cw._icon_pixels(im.read(struct.unpack_from('<I', stock, 16)[0],
                                                    struct.unpack_from('<I', stock, 4)[0]))
            self.assertEqual((w, h), (sw, sh))
            half = {72: 44, 64: 38, 68: 42}[w]
            top = 8 if w != 68 else 10
            self.assertTrue(all(a[half:] == b[half:] for a, b in zip(pixels, plain)))          # the rate badge
            if w != 68:                 # the outlined ones get their edge anew
                self.assertTrue(all(a[:half] == b[:half] for a, b in zip(pixels[top:], plain[top:])))
            self.assertNotEqual(pixels[:top], plain[:top])
        self.assertEqual(len(seen), 18)

    def test_the_live_view_and_shooting_menu_icons_follow(self):
        cw = self.cw
        fx = self.boot({})
        first = int(self.rows['icon_remap']['hq_first'], 16)
        og = int(self.rows['icons'][0], 16)
        full = self.og['state_offset'] + self.og['preset_offset']
        site = {edit.name: edit for edit in self.plan.edits}
        for name, address, regs, end in (
                ('Open gate: select live-view movie fill and outline IDs', cw.HUD_PAIR_SITE, {}, cw.HUD_PAIR_SITE + 10),
                ('Open gate: select movie shooting menu summary icon', cw.MOVIE_MENU_SITE,
                 {'R1': cw.MOVIE_MENU_TABLES[0]}, cw.MOVIE_MENU_SITE + 10)):
            self.assertIn(name, site)
            for on, preset, base in ((0, 0, None), (1, 0, first), (0, cw.FULL_PRESET, og)):
                fx.u.mem_write(self.og['hq_flag'], struct.pack('<I', on))
                fx.set(full, preset)
                for row in range(5):
                    fx.u.reg_write(arm.UC_ARM_REG_R0, row)
                    for reg, value in regs.items():
                        fx.u.reg_write(getattr(arm, 'UC_ARM_REG_' + reg), value)
                    fx.u.emu_start(address | 1, end, count=4000)
                    if regs:
                        got = (fx.u.reg_read(arm.UC_ARM_REG_R0),)
                        stock = (struct.unpack('<I', self.stock_read(cw.MOVIE_MENU_TABLES[0] + 8 * row + 4, 4))[0],)
                        ours = (cw.FRAME_ICONS[row],) if row < 3 else ()
                    else:
                        pointer = fx.u.reg_read(arm.UC_ARM_REG_R2)
                        got = struct.unpack('<2H', fx.u.mem_read(pointer, 4))
                        stock = struct.unpack('<2H', self.stock_read(cw.HUD_PAIRS + 4 * row, 4))
                        ours = stock
                    want = tuple(base + cw.MOVIE_ICONS.index(i) for i in ours) if base and row < 3 else stock
                    self.assertEqual(got, want, (name, on, preset, row))

    def stock_read(self, address, size):
        return self.plan.image.read(address, size)

    def test_the_list_opens_on_the_chosen_row(self):
        from unicorn import UC_HOOK_CODE
        fx = self.boot({})
        ids = [int(i, 16) for i in self.rows['ids']]
        focused, page = [], 0x50040000
        fx.map(page, 0x1000)

        def stub(address, action):
            fx.u.hook_add(UC_HOOK_CODE, lambda *_: fx.ret(action() or 0), begin=address, end=address)
        stub(0x10460B34, lambda: 0)
        stub(0x1045D54C, lambda: None)
        stub(0x1045F7C8, lambda: focused.append(fx.u.reg_read(arm.UC_ARM_REG_R1)))
        for on, preset, offset in ((1, 0, 3), (0, self.cw.FULL_PRESET, 0), (0, 0, None)):
            fx.u.mem_write(self.og['hq_flag'], struct.pack('<I', on))
            fx.set(self.og['state_offset'] + self.og['preset_offset'], preset)
            for row in range(5):
                focused.clear()
                fx.u.mem_write(page + 22, struct.pack('<2H', row, 0))
                fx.call(int(self.rows['og_focus'], 16), (page,))
                self.assertEqual(focused, [ids[row + offset]] if offset is not None and row < 3 else [])

    def test_needs_open_gate(self):
        from z30_extensions.build import build
        with self.assertRaisesRegex(ValueError, 'add open-gate'):
            build(b'', ['oversampled-1080p'], card=True, tail_base=self.TAIL, menu_tab=True)


del OversampledCopy         # imported to inherit from; its own module runs it

if __name__ == '__main__':
    unittest.main()
