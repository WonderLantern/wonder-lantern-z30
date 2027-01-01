# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""imenu-page2 (experimental): a second page of 12 photo i-menu cells.

Offline only (Unicorn, optional): the real framework state block, WL-IMENU.CFG save
and restore, the slot reads, the page flips and the f1 list choice run as built;
the settings store, file I/O and the stock UI callees (navigation, rebuild, f1 grid
redraw and mover) are modelled. Every case that is not a flip must make the same
calls and return the same value as the stock handler. The i menu itself cannot be
opened in QEMU (docs/portrait-ui.md v21), so drawing is for the camera.
"""
import itertools
import struct
import sys
import unittest
from pathlib import Path

from z30_extensions.build import build, resolve_presets, FULL_FEATURES
from z30_extensions.features.photo import imenu_page2 as ip
from z30_extensions.host.config import CFG_CAMERA_PATH, pack_config, unpack_config

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4,
                                   UC_ARM_REG_R5, UC_ARM_REG_R11, UC_ARM_REG_PC, UC_ARM_REG_SP)
except ImportError:  # pragma: no cover
    UC_HOOK_CODE = None

PATH = 'A:\\WL-IMENU.CFG'
NAVIGATE = 0x1051B654
DESCRIPTOR_PHOTO = 0x1074A188 + 24      # kind 1: the photo i menu in shooting
STOCK_DEFAULTS = [0x1F, 0x15, 0x0E, 0x26, 0x20, 0x01, 0x24, 0x16, 0x1B, 0x00, 0x23, 0x0F]
FAKE_ROWS = 0x50007000
# The first 12 list items not on page 1 and not a carrier our items borrow (0x06 / 0x13 since
# soft focus and skin softening, 79bec10): imenu_page2.page2_defaults().
PAGE2_DEFAULTS = [0x07, 0x0B, 0x18, 0x19, 0x0D, 0x03, 0x1D, 0x11, 0x28, 0x29, 0x2A, 0x08]


def record(codes, magic=ip.MAGIC):
    words = struct.unpack('<3I', bytes(codes))
    check = ~(magic ^ words[0] ^ words[1] ^ words[2]) & 0xFFFFFFFF
    return struct.pack('<4I', magic, *words) + struct.pack('<I', check)


def unified_record(codes, magic=ip.MAGIC):
    words = struct.unpack('<3I', bytes(codes))
    return pack_config({magic: (*words, 0)})


class PresetTest(unittest.TestCase):
    def test_experimental(self):
        self.assertIn('imenu-page2', FULL_FEATURES)
        self.assertEqual(resolve_presets('imenu-page2')[1], ['imenu-page2'])
        self.assertIn('imenu-page2', resolve_presets('full')[1])

    def test_list_codes(self):
        codes = [code for _, code in ip.LIST]
        self.assertEqual(len(set(codes)), ip.LIST_ROWS)
        self.assertTrue(set(STOCK_DEFAULTS) <= set(codes) and set(PAGE2_DEFAULTS) <= set(codes))
        self.assertFalse(set(STOCK_DEFAULTS) & set(PAGE2_DEFAULTS))


@unittest.skipUnless(UC_HOOK_CODE and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class PageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['full', 'imenu-page2'], menu_tab=True)
        features = cls.report['features']
        cls.feature = features['imenu_page2']
        cls.offset = features['imenu_page2_state']['state_offset']
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.feature['functions'].items()}

    # --- fixture --------------------------------------------------------------------

    def fixture(self, files, properties, image=None):
        from verify_sound_settings import Fixture
        fx = Fixture(self.stock, image or self.image, self.report, files, properties=properties,
                     initialize=image is None)
        fx.map(ip.NAV_BLOCK, 4)
        fx.log = []
        fx.cursor = 0
        fx.wraps = False
        fx.texts = []
        u = fx.u

        def stub(address, action):
            u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: action(), begin=address, end=address)

        def navigate():
            direction = u.reg_read(UC_ARM_REG_R0)
            fx.log.append(('navigate', direction))
            if fx.wraps:                       # portrait 4x3: every move lands somewhere else
                fx.cursor = (fx.cursor + 1) % 12
            elif direction == 0 and fx.cursor >= 6:
                fx.cursor -= 6
            elif direction == 1 and fx.cursor < 6:
                fx.cursor += 6
            fx.ret(1)
        # dly_tsk(ms): the native live-view aspect switch waits once between two custom areas.
        stub(0x1021994A, lambda: (fx.log.append(('sleep', u.reg_read(UC_ARM_REG_R0))), fx.ret(0)))
        stub(ip.CURRENT, lambda: fx.ret(fx.cursor))
        stub(NAVIGATE, navigate)
        stub(ip.GRID_SUBSTATE, lambda: fx.ret(0))
        stub(ip.REBUILD, lambda: (fx.log.append(('rebuild', u.reg_read(UC_ARM_REG_R0))), fx.ret(0)))
        stub(ip.ACTIVE_PAGE, lambda: fx.ret(0x50004000))
        stub(ip.F1_ICONS, lambda: (fx.log.append(('icons', u.reg_read(UC_ARM_REG_R0))), fx.ret(0)))
        stub(ip.F1_MOVE, lambda: (fx.log.append(('move', u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1),
                                                 u.reg_read(UC_ARM_REG_R2))), fx.ret(0x55)))
        # Stock item rows: (code, name text 0x1000 + code, image, list rows) at FAKE_ROWS + code * 16.
        for code in range(0x60):
            u.mem_write(FAKE_ROWS + code * 16, struct.pack('<4I', code, 0x1000 + code, 0x2000 + code, 0x25482548))
        stub(ip.LOOKUP, lambda: fx.ret(FAKE_ROWS + u.reg_read(UC_ARM_REG_R0) * 16))
        text = int(self.report['features']['menu_framework']['functions']['text'], 16) & ~1
        stub(text, lambda: (fx.texts.append(u.reg_read(UC_ARM_REG_R1)), fx.ret(0)))
        # Text and widget services (f1 labels and title).
        fx.widget = 0x50005000
        stub(ip.FIND_CONTROL, lambda: (fx.log.append(('find', u.reg_read(UC_ARM_REG_R0))), fx.ret(fx.widget)))

        def widget_set():
            w, ident, kind = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
            fx.log.append(('set', ident, kind))
            u.mem_write(w + 12, struct.pack('<I', kind))
            fx.ret(0)
        stub(ip.WIDGET_SET, widget_set)
        return fx

    def state(self, fx):
        return fx.state + self.offset

    # Dynamic carriers (badbc8d): every photo grid build (its first cell) lends each of our
    # items on the grid a free stock carrier of CARRIER_POOL; a carrier record is
    # (code, index, kind, slot_address, stock_descriptor, title_entry, stock_title, refs, ref_count, flags).
    def carriers(self, fx):
        table = int(self.feature['carrier_table'], 16)
        return [struct.unpack('<10I', fx.u.mem_read(table + 40 * k, 40)) for k in range(len(self.feature['carrier_pool']))]

    def build_grid(self, fx, page, codes=None, overrides=None, descriptor=DESCRIPTOR_PHOTO, cell_index=0):
        if codes is not None:
            fx.u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
        if overrides is not None:
            fx.u.mem_write(self.state(fx) + ip.OVERRIDES, bytes(overrides))
        self.set_page(fx, page)
        fx.u.reg_write(UC_ARM_REG_R4, descriptor)
        fx.u.reg_write(UC_ARM_REG_R5, cell_index)
        fx.block(ip.BUILD[0], ip.BUILD[0] + 10)
        return fx.u.reg_read(UC_ARM_REG_R0)

    def lent(self, fx):
        """{item key: its carrier record} for the items lent a carrier now."""
        bits = fx.word(self.offset + ip.LENT)
        slots = list(fx.u.mem_read(self.state(fx) + ip.LENT_CARRIER, len(ip.EXTENSIONS)))
        records = self.carriers(fx)
        out = {}
        for key, b in self.feature['borrows'].items():
            if bits & b['bit']:
                self.assertNotEqual(slots[b['ext_idx']], 0, key)
                out[key] = records[slots[b['ext_idx']] - 1]
            else:
                self.assertEqual(slots[b['ext_idx']], 0, key)
        return out

    def page(self, fx):
        return fx.word(self.offset + ip.PAGE)

    def set_page(self, fx, page):
        fx.set(self.offset + ip.PAGE, page)

    def codes(self, fx):
        return list(fx.u.mem_read(self.state(fx) + ip.CODES, 12))

    # --- state and file -------------------------------------------------------------

    def test_defaults_without_a_file_and_round_trip(self):
        files = {}
        fx = self.fixture(files, {})
        self.assertEqual((self.page(fx), self.codes(fx)), (0, PAGE2_DEFAULTS))
        mine = [0x31, 0x2A, 0x00, 0x1F, 0x07, 0x05, 0x04, 0x26, 0x22, 0x1E, 0x09, 0x0C]
        fx.u.mem_write(self.state(fx) + ip.CODES, bytes(mine))
        save = int(self.report['features']['imenu_page2_state']['functions']['imenu_save'], 16)
        self.assertEqual(fx.call(save), 1)
        self.assertEqual(files[CFG_CAMERA_PATH], unified_record(mine))
        again = self.fixture(dict(files), {})
        self.assertEqual((self.page(again), self.codes(again)), (0, mine))

    def test_bad_files_leave_the_defaults(self):
        good = record(PAGE2_DEFAULTS[::-1])
        for payload in (b'', good[:-1], good + b'X', good[:-1] + b'\0', record(PAGE2_DEFAULTS, magic=ip.MAGIC ^ 1),
                        record([0x2B] + PAGE2_DEFAULTS[1:]), record([0x40] + PAGE2_DEFAULTS[1:])):
            fx = self.fixture({PATH: payload}, {})
            self.assertEqual(self.codes(fx), PAGE2_DEFAULTS, payload.hex())
        self.assertEqual(self.codes(self.fixture({PATH: good}, {})), PAGE2_DEFAULTS[::-1])

    # --- reads ----------------------------------------------------------------------

    def test_slot_reads(self):
        properties = {ip.FIRST_KEY + i: STOCK_DEFAULTS[i] for i in range(12)}
        properties.update({0x1134: 0x77, 0x1141: 0x66})
        fx = self.fixture({}, properties)
        for page in (0, 1):
            self.set_page(fx, page)
            for key in range(0x1134, 0x1142):
                expected = PAGE2_DEFAULTS[key - ip.FIRST_KEY] if page and ip.FIRST_KEY <= key < 0x1141 else properties[key]
                self.assertEqual(fx.call(self.fn['imenu_get'], (key,)), expected, (page, hex(key)))
                # The four stock sites, run from their first byte to their continuation.
                index = key - ip.FIRST_KEY
                if not 0 <= index < 12:
                    continue
                fx.u.reg_write(UC_ARM_REG_R4, DESCRIPTOR_PHOTO)
                fx.u.reg_write(UC_ARM_REG_R5, index)
                fx.block(ip.BUILD[0], ip.BUILD[0] + 10)
                self.assertEqual(fx.u.reg_read(UC_ARM_REG_R0), expected, ('build', page, index))
                entry = ip.DEFAULTS_TABLE + index * 12
                for name, (site, _) in ip.F1_READS.items():
                    if name == 'imenu_f1_title':   # the whole tail of its function: test_title
                        continue
                    if name == 'imenu_f1_icons':
                        fx.u.reg_write(UC_ARM_REG_R5, entry)
                        resume = 0x103D3048
                    else:
                        fx.u.reg_write(UC_ARM_REG_R1, entry)
                        fx.u.reg_write(UC_ARM_REG_R0, 0)
                        resume = 0x103D30B0
                    fx.block(site, resume)
                    self.assertEqual(fx.u.reg_read(UC_ARM_REG_R0), FAKE_ROWS + expected * 16, (name, page, index))
        # No state block yet: always the stock settings.
        bare = self.fixture({}, properties, image=self.image)
        self.assertEqual(bare.call(self.fn['imenu_get'], (ip.FIRST_KEY,)), STOCK_DEFAULTS[0])

    # --- i-menu flips ---------------------------------------------------------------

    def run_handler(self, fx, site, substate, nav_state, count, cursor, wraps):
        fx.u.mem_write(ip.IMENU + 1, bytes([substate]))
        fx.u.mem_write(ip.NAV_STATE, bytes([nav_state]))
        fx.u.mem_write(ip.NAV_BLOCK, struct.pack('<I', count))
        fx.cursor, fx.wraps, fx.log = cursor, wraps, []
        return fx.call(site), fx.log, fx.cursor

    def test_imenu_up_down(self):
        properties = {}
        fx = self.fixture({}, properties)
        stock = self.fixture({}, {}, image=self.stock)
        flips = same = 0
        for (site, _), substate, nav_state, count, cursor, wraps in itertools.product(
                (ip.UP, ip.DOWN), (0, 0x30), (0, 3), (12, 7), range(12), (False, True)):
            up = site == ip.UP[0]
            self.set_page(fx, 0)
            properties.pop(ip.CURSOR_KEY, None)
            case = (hex(site), substate, nav_state, count, cursor, wraps)
            result, log, after = self.run_handler(fx, site, substate, nav_state, count, cursor, wraps)
            edge = cursor < 6 if up else cursor >= 6
            if substate == 0 and nav_state == 0 and count == 12 and edge and not wraps:
                self.assertEqual((result, log[-1], self.page(fx)), (0, ('rebuild', 0), 1), case)
                self.assertEqual(properties[ip.CURSOR_KEY], cursor + 6 if up else cursor - 6, case)
                flips += 1
            else:
                expected = self.run_handler(stock, site, substate, nav_state, count, cursor, wraps)
                self.assertEqual((result, log, after), expected, case)
                self.assertEqual((self.page(fx), properties.get(ip.CURSOR_KEY)), (0, None), case)
                same += 1
        self.assertEqual(flips, 2 * 6 * 1)
        self.assertGreater(same, flips)

    def test_imenu_flip_toggles_back(self):
        fx = self.fixture({}, {})
        self.run_handler(fx, ip.DOWN[0], 0, 0, 12, 8, False)
        self.assertEqual(self.page(fx), 1)
        self.run_handler(fx, ip.UP[0], 0, 0, 12, 2, False)
        self.assertEqual(self.page(fx), 0)

    # --- f1 grid flips --------------------------------------------------------------

    def test_f1_up_down(self):
        fx = self.fixture({}, {})
        for (site, _), cell in itertools.product((ip.F1_UP, ip.F1_DOWN), range(-1, 13)):
            up = site == ip.F1_UP[0]
            self.set_page(fx, 0)
            fx.u.mem_write(ip.F1_CELL, struct.pack('<h', cell))
            fx.log = []
            result = fx.call(site)
            edge = 0 <= cell < 12 and (cell < 6 if up else cell >= 6)
            stock_delta = -6 if up else 6
            if edge:
                self.assertEqual(fx.log, [('icons', 0x50004000), ('move', ip.F1_CELL, -stock_delta & 0xFFFFFFFF, 0)], cell)
                self.assertEqual(self.page(fx), 1)
            else:
                self.assertEqual(fx.log, [('move', ip.F1_CELL, stock_delta & 0xFFFFFFFF, 0)], cell)
                self.assertEqual(self.page(fx), 0)
            self.assertEqual(result, 0x55)

    # --- f1 item list ---------------------------------------------------------------

    def test_list_events_point_at_thunks(self):
        from test_fn_zebra import Image
        im, original = Image(self.image), Image(self.stock + b'\0\0')
        header = im.words(im.words(0xC1832D24 + ip.LIST_PAGE * 44, 11)[10], 7)
        stock_header = original.words(original.words(0xC1832D24 + ip.LIST_PAGE * 44, 11)[10], 7)
        self.assertEqual(header[4], int(self.feature['list_events'], 16))
        self.assertEqual(header[3], int(self.feature['list_tables']['ascii'], 16))
        self.assertEqual(header[:3] + header[5:], stock_header[:3] + stock_header[5:])
        for row, ((callback, code), thunk) in enumerate(zip(ip.LIST, self.feature['thunks'])):
            new, old = im.words(header[4] + row * 4, 1)[0], original.words(stock_header[4] + row * 4, 1)[0]
            for k in range(12):
                a, b = list(im.words(new + k * 16, 4)), list(original.words(old + k * 16, 4))
                if b[1] == callback | 1:
                    b[1] = int(thunk, 16)
                self.assertEqual(a, b, (row, k))

    def test_choose(self):
        for (callback, code), thunk in zip(ip.LIST, self.feature['thunks']):
            for page, cell in ((0, 3), (1, 3), (1, 11), (1, 14)):
                files = {}
                properties = {ip.FIRST_KEY + i: STOCK_DEFAULTS[i] for i in range(12)}
                fx = self.fixture(files, properties)
                self.set_page(fx, page)
                fx.u.mem_write(ip.F1_CELL, struct.pack('<h', cell))
                result = fx.call(int(thunk, 16))
                target = cell if cell < 12 else 0
                if page == 0:
                    self.assertEqual(properties[ip.FIRST_KEY + target], code)
                    self.assertEqual(self.codes(fx), PAGE2_DEFAULTS)
                    self.assertNotIn(CFG_CAMERA_PATH, files)
                else:
                    self.assertEqual([properties[ip.FIRST_KEY + i] for i in range(12)], STOCK_DEFAULTS)
                    codes = list(PAGE2_DEFAULTS)
                    codes[target] = code
                    self.assertEqual(self.codes(fx), codes)
                    self.assertEqual(files[CFG_CAMERA_PATH], unified_record(codes))
                self.assertEqual(result, 1, (hex(callback), page, cell))


    # --- extension items ------------------------------------------------------------

    def items(self):
        return {item['key']: item for item in self.feature['items']}

    def test_items_follow_the_build(self):
        self.assertEqual(list(self.items()), ['aspect', 'grain', 'plut', 'stamp', 'soft', 'skin', 'np3'])
        first = int(self.report['features']['menu_tab']['first_image'], 16) + 6   # after the tab icon
        self.assertEqual([int(i['image'], 16) for i in self.items().values()], [first + n for n in range(7)])

    def test_lookup_icons_and_mark(self):
        fx = self.fixture({}, {})
        entries = int(self.feature['lookup_entries'], 16)
        for n, item in enumerate(self.items().values()):
            code = int(item['code'], 16)
            entry = fx.call(self.fn['imenu_lookup'], (code,))
            self.assertEqual(entry, entries + 16 * n)
            self.assertEqual(struct.unpack('<4I', fx.u.mem_read(entry, 16)),
                             (code, item['slot'], int(item['image'], 16), 0x25480000 | int(item['control_id'], 16)))
        self.assertEqual(fx.call(self.fn['imenu_lookup'], (0x07,)), FAKE_ROWS + 0x07 * 16)
        self.assertEqual(fx.call(self.fn['imenu_lookup'], (0,)), FAKE_ROWS)

    def test_placeholder_in_the_live_i_menu(self):
        fx = self.fixture({}, {})
        codes = list(PAGE2_DEFAULTS)
        codes[0:3] = [0x50, 0x51, 0x53]
        fx.u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
        self.set_page(fx, 1)
        # The first free carriers of CARRIER_POOL in order (0x0C, 0x1A, then 0x06: the date stamp
        # needs a carrier with a generic sub-page); the first cell's build makes the lends.
        for index, expected in ((0, 0x0C), (1, 0x1A), (2, 0x06), (3, PAGE2_DEFAULTS[3])):
            fx.u.reg_write(UC_ARM_REG_R4, DESCRIPTOR_PHOTO)
            fx.u.reg_write(UC_ARM_REG_R5, index)
            fx.block(ip.BUILD[0], ip.BUILD[0] + 10)
            self.assertEqual(fx.u.reg_read(UC_ARM_REG_R0), expected, index)

    def test_title(self):
        properties = {ip.FIRST_KEY + i: STOCK_DEFAULTS[i] for i in range(12)}
        fx = self.fixture({}, properties)
        fx.u.mem_write(fx.widget + 12, struct.pack('<I', 1))
        codes = list(PAGE2_DEFAULTS)
        codes[0] = 0x50
        fx.u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
        aspect = self.items()['aspect']

        def title(page, cell):
            # 0x103D2DE4(page): the hook replaces the tail after it picks the focused cell.
            self.set_page(fx, page)
            fx.u.mem_write(ip.F1_CELL, struct.pack('<h', cell))
            fx.log = []
            fx.u.mem_write(0x50006002, struct.pack('<H', ip.F1_PAGE))
            fx.call(0x103D2DE4, (0x50006000,))
            return fx.log
        find = ('find', ip.TITLE_CONTROL)
        self.assertEqual(title(0, 0), [find, ('set', 0x1000 + 0x1F, 1)])           # stock item, its own kind
        self.assertEqual(title(1, 0), [find, ('set', 0, 0), ('set', aspect['slot'], 2)])
        self.assertEqual(fx.word(self.offset + ip.TITLE_KIND), 1)
        self.assertEqual(title(1, 1), [find, ('set', 0, 0), ('set', 0x1000 + PAGE2_DEFAULTS[1], 1)])
        self.assertEqual(title(0, 1), [find, ('set', 0x1000 + 0x15, 1)])

    def test_labels_rows_and_language(self):
        from test_fn_zebra import Image
        properties = {}
        fx = self.fixture({}, properties)
        header = 0xC18728C0
        tables = self.feature['list_tables']
        for page, language in itertools.product((0, 1), (3, 26, 27)):
            properties[0x1400] = language
            self.set_page(fx, page)
            fx.texts = []
            fx.call(self.fn['imenu_labels'])
            controls = struct.unpack('<I', fx.u.mem_read(header + 12, 4))[0]
            rows = struct.unpack('<H', fx.u.mem_read(header + 20, 2))[0]
            self.assertEqual(controls, int(tables['ascii' if language == 3 else 'unicode'], 16))
            self.assertEqual(rows, 35 + len(self.items()))  # our rows on both pages
            self.assertEqual(fx.texts, [i['slot'] for i in self.items().values()])
        im, original = Image(self.image), Image(self.stock + b'\0\0')
        stock_controls = original.read(original.words(header, 7)[3], 35 * 28)
        for flags, table in ((0x1201, tables['ascii']), (0x3001, tables['unicode'])):
            table = int(table, 16)
            self.assertEqual(im.read(table, 35 * 28), stock_controls)
            for n, item in enumerate(self.items().values()):
                row = struct.unpack('<7I', im.read(table + (35 + n) * 28, 28))
                self.assertEqual((row[0], row[4], row[5], row[6]),
                                 (item['slot'], flags, int(item['image'], 16), int(item['control_id'], 16)))

    def test_choose_our_rows(self):
        thunks = self.feature['thunks'][ip.LIST_ROWS:]
        self.assertEqual(len(thunks), len(self.items()))
        for item, thunk in zip(self.items().values(), thunks):
            for page in (0, 1):
                files = {}
                fx = self.fixture(files, {})
                self.set_page(fx, page)
                fx.u.mem_write(ip.F1_CELL, struct.pack('<h', 4))
                self.assertEqual(fx.call(int(thunk, 16)), 1)
                codes, overrides = list(PAGE2_DEFAULTS), [0] * 12
                if page:
                    codes[4] = int(item['code'], 16)
                    self.assertEqual(files[CFG_CAMERA_PATH], unified_record(codes))
                    self.assertEqual(self.codes(self.fixture(dict(files), {})), codes)   # passes the restore check
                else:
                    # Page 1: the cell's extension item (WIM1); page 2 and the stock setting unchanged.
                    overrides[4] = int(item['code'], 16)
                    self.assertEqual(files[CFG_CAMERA_PATH], unified_record(overrides, magic=ip.MAGIC1))
                    self.assertEqual(self.overrides(self.fixture(dict(files), {})), overrides)
                self.assertEqual((self.codes(fx), self.overrides(fx)), (codes, overrides))

    def overrides(self, fx):
        return list(fx.u.mem_read(self.state(fx) + ip.OVERRIDES, 12))

    def test_page1_extension_items(self):
        properties = {ip.FIRST_KEY + i: STOCK_DEFAULTS[i] for i in range(12)}
        files = {}
        fx = self.fixture(files, properties)
        overrides = [0] * 12
        overrides[2], overrides[9] = 0x50, 0x52
        fx.u.mem_write(self.state(fx) + ip.OVERRIDES, bytes(overrides))
        self.set_page(fx, 0)
        reads = [fx.call(self.fn['imenu_get'], (ip.FIRST_KEY + i,)) for i in range(12)]
        expected = list(STOCK_DEFAULTS)
        expected[2], expected[9] = 0x50, 0x52
        self.assertEqual(reads, expected)
        self.set_page(fx, 1)                                  # page 2 is not affected
        self.assertEqual([fx.call(self.fn['imenu_get'], (ip.FIRST_KEY + i,)) for i in range(12)], PAGE2_DEFAULTS)
        # A stock row chosen for that cell on page 1: the extension item goes, the stock callback runs.
        self.set_page(fx, 0)
        callback, code = ip.LIST[3]
        fx.u.mem_write(ip.F1_CELL, struct.pack('<h', 2))
        self.assertEqual(fx.call(int(self.feature['thunks'][3], 16)), 1)
        overrides[2] = 0
        self.assertEqual(self.overrides(fx), overrides)
        self.assertEqual(properties[ip.FIRST_KEY + 2], code)
        self.assertEqual(files[CFG_CAMERA_PATH], unified_record(overrides, magic=ip.MAGIC1))
        # A stock row on a cell without an extension item: stock only, nothing written.
        files.clear()
        fx.u.mem_write(ip.F1_CELL, struct.pack('<h', 5))
        self.assertEqual(fx.call(int(self.feature['thunks'][3], 16)), 1)
        self.assertEqual((properties[ip.FIRST_KEY + 5], files), (code, {}))

    def test_page1_bad_records_are_ignored(self):
        good = [0] * 12
        good[0] = 0x51
        self.assertEqual(self.overrides(self.fixture({CFG_CAMERA_PATH: unified_record(good, magic=ip.MAGIC1)}, {})), good)
        for bad in (0x07, 0x57, 0x60, 0xFF):                  # a stock item, not an item of this build, beyond
            codes = list(good)
            codes[11] = bad
            fx = self.fixture({CFG_CAMERA_PATH: unified_record(codes, magic=ip.MAGIC1)}, {})
            self.assertEqual(self.overrides(fx), [0] * 12, hex(bad))
            self.assertEqual(self.codes(fx), PAGE2_DEFAULTS)

    def test_page1_lends(self):
        fx = self.fixture({}, {})
        overrides = [0] * 12
        overrides[4] = 0x50
        self.build_grid(fx, 0, overrides=overrides)
        a = self.aspect()
        lent = self.lent(fx)
        self.assertEqual(list(lent), ['aspect'])
        self.assertEqual(fx.word(self.offset + ip.LENT), a['bit'])
        record = lent['aspect']
        copy = self.state(fx) + ip.EXT_DESCS + 48 * a['ext_idx']
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(record[3], 4))[0], copy)

    def test_our_cells_are_always_available(self):
        properties = {ip.FIRST_KEY + i: STOCK_DEFAULTS[i] for i in range(12)}
        fx = self.fixture({}, properties)
        u = fx.u
        fx.map(ip.PANEL, 0x400)
        # The stock routine (after the replayed prologue): marks every cell unavailable.
        def stock():
            cell = u.reg_read(UC_ARM_REG_R5)
            u.mem_write(ip.PANEL + ip.UNAVAILABLE + 8 * cell, struct.pack('<I', 1))
            sp = u.reg_read(UC_ARM_REG_SP)                 # pop {r3-r7,pc}
            saved = struct.unpack('<6I', u.mem_read(sp, 24))
            for reg, value in zip((UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6, UC_ARM_REG_R7), saved):
                u.reg_write(reg, value)
            u.reg_write(UC_ARM_REG_PC, saved[5])
            u.reg_write(UC_ARM_REG_SP, sp + 24)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: stock(), begin=ip.AVAIL[0] + 8, end=ip.AVAIL[0] + 8)
        overrides = [0] * 12
        overrides[1] = 0x51
        u.mem_write(self.state(fx) + ip.OVERRIDES, bytes(overrides))
        codes = list(PAGE2_DEFAULTS)
        codes[6] = 0x53
        u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
        for page, kind in itertools.product((0, 1), (0, 1, 2)):
            self.set_page(fx, page)
            u.mem_write(ip.PANEL, bytes([kind]))
            for cell in range(12):
                fx.call(ip.AVAIL[0], (cell,))
                state = struct.unpack('<I', u.mem_read(ip.PANEL + ip.UNAVAILABLE + 8 * cell, 4))[0]
                ours = kind < 2 and cell == (6 if page else 1)
                self.assertEqual(state, 0 if ours else 1, (page, kind, cell))


    def test_ok_on_our_cells(self):
        # OK on a cell of ours (aspect, grain, the date stamp, ...) enters our native State-2
        # strip, never a lent stock sub-page; stock cells run the stock handler.
        fx = self.fixture({}, {})
        u = fx.u
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: fx.ret(0), begin=0x1042B65E, end=0x1042B65E)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: fx.ret(0), begin=ip.OK_NEXT_CALL, end=ip.OK_NEXT_CALL)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.log.append(('stock', u.reg_read(UC_ARM_REG_R5))),
                                                      u.reg_write(UC_ARM_REG_R0, 0x77),
                                                      u.reg_write(UC_ARM_REG_PC, ip.OK[0] + 0x136 | 1)),
                   begin=ip.OK_HOOK[0] + len(ip.OK_HOOK[1]), end=ip.OK_HOOK[0] + len(ip.OK_HOOK[1]))
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.log.append(('strip', u.reg_read(UC_ARM_REG_R0))), fx.ret(0)),
                   begin=ip.STRIP_ENTER, end=ip.STRIP_ENTER)
        codes = list(PAGE2_DEFAULTS)
        codes[0:3] = [0x50, 0x51, 0x53]
        u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
        for page, substate, cell in itertools.product((0, 1), (0, 0x30), (0, 1, 2, 3)):
            self.set_page(fx, page)
            u.mem_write(ip.IMENU + 1, bytes([substate]))
            fx.cursor, fx.log = cell, []
            strip = page == 1 and substate == 0 and cell < 3
            self.assertEqual(fx.call(ip.OK[0]), 0 if strip else 0x77, (page, substate, cell))
            self.assertEqual(fx.log, [('strip', 2)] if strip else [('stock', cell)], (page, substate, cell))

    def test_lut_title_is_the_lut_name_slot(self):
        # The LUT cell's title entry points at the dynamic name slot (287), and every grid build
        # writes the current LUT there, so stock title redraws (grid focus and the dial strip)
        # show the LUT name, not the item name.
        fx = self.fixture({}, {})
        u = fx.u
        writes = []
        text_ascii = int(self.report['features']['menu_framework']['functions']['text_ascii'], 16) & ~1
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (
            writes.append((bytes(u.mem_read(u.reg_read(UC_ARM_REG_R0), 16)).split(b'\0')[0], u.reg_read(UC_ARM_REG_R1))),
            fx.ret(0)), begin=text_ascii, end=text_ascii)
        codes = list(PAGE2_DEFAULTS)
        codes[0] = 0x52
        self.build_grid(fx, 1, codes)
        lent = self.lent(fx)
        self.assertIn('plut', lent)
        self.assertEqual(struct.unpack('<3I', u.mem_read(lent['plut'][5], 12))[2], ip.PLUT_TITLE_SLOT)
        self.assertIn((b'LUT: OFF', ip.PLUT_TITLE_SLOT), writes)
        writes.clear()
        self.build_grid(fx, 1, PAGE2_DEFAULTS)                               # LUT not on the grid
        self.assertEqual(writes, [])

    def test_lend_follows_the_page(self):
        properties = {}
        fx = self.fixture({}, properties)
        u = fx.u
        stock_records = self.carriers(fx)
        borrows = self.feature['borrows']

        def snapshot():
            out = []
            for rec in self.carriers(fx):
                refs = [struct.unpack('<3I', u.mem_read(rec[7] + 12 * k, 12)) for k in range(rec[8])]
                out.append((struct.unpack('<I', u.mem_read(rec[3], 4))[0], struct.unpack('<3I', u.mem_read(rec[5], 12)),
                            tuple(struct.unpack('<2I', u.mem_read(w, 8)) for w, _, _ in refs)))
            return out
        stock = snapshot()
        for rec, (descriptor, title, widgets) in zip(stock_records, stock):
            self.assertEqual(descriptor, rec[4])
            self.assertEqual(title[1:], (1, rec[6]))                         # stock title kind and text
            self.assertTrue(widgets)

        def build(page, codes, language=26, **kw):
            properties[0x1400] = language
            self.build_grid(fx, page, codes, **kw)
            return self.lent(fx)
        with_items = list(PAGE2_DEFAULTS)
        with_items[5], with_items[6], with_items[7] = 0x53, 0x50, 0x51
        lent = build(1, with_items)
        self.assertEqual(sorted(lent), ['aspect', 'grain', 'stamp'])
        visible = set(with_items)
        self.assertEqual(len({rec[0] for rec in lent.values()}), 3)          # distinct carriers
        self.assertFalse({rec[0] for rec in lent.values()} & visible)        # none shown as itself
        items = self.items()
        for key, rec in lent.items():
            b = borrows[key]
            copy = self.state(fx) + ip.EXT_DESCS + 48 * b['ext_idx']
            self.assertEqual(struct.unpack('<I', u.mem_read(rec[3], 4))[0], copy, key)
            words = struct.unpack('<8I', u.mem_read(copy, 32))
            self.assertEqual(words[:3], (rec[2], int(b['vkey'], 16), int(b['vkey'], 16)), key)
            self.assertEqual(words[7], 0, key)                                # no +0x1C value callback
            self.assertEqual(struct.unpack('<3I', u.mem_read(rec[5], 12))[1:], (3, items[key]['slot']), key)
            for w, _, _ in (struct.unpack('<3I', u.mem_read(rec[7] + 12 * k, 12)) for k in range(rec[8])):
                self.assertEqual(struct.unpack('<2I', u.mem_read(w, 8))[0], int(b['cell_images'], 16), key)
        self.assertEqual(struct.unpack('<3I', u.mem_read(lent['aspect'][5], 12))[1], 3)
        build(1, with_items, language=3)                                     # English: the ASCII kind
        self.assertEqual(struct.unpack('<3I', u.mem_read(lent['aspect'][5], 12))[1], 2)
        self.assertEqual(build(0, with_items), {})                           # page 1 has none of ours
        self.assertEqual(snapshot(), stock)                                  # everything given back
        build(1, with_items)
        self.assertEqual(build(1, PAGE2_DEFAULTS), {})
        self.assertEqual(snapshot(), stock)
        # A real carrier item on the grid: that carrier is not lent.
        both = list(with_items)
        both[8] = 0x0C
        self.assertNotIn(0x0C, {rec[0] for rec in build(1, both).values()})
        # Only the first cell decides; a non-photo (movie) grid restores lent descriptors (issue #123).
        build(1, with_items)
        self.assertEqual(sorted(build(0, with_items, cell_index=3)), ['aspect', 'grain', 'stamp'])
        self.assertEqual(build(0, with_items, descriptor=0x1074A188 + 48), {})
        self.assertEqual(snapshot(), stock)
        self.assertEqual(sorted(build(1, with_items)), ['aspect', 'grain', 'stamp'])
        self.assertEqual(build(0, with_items), {})

    def test_cell_routine_runs_with_the_lent_descriptor(self):
        # 0x1042C55C(kind) runs for every grid cell and calls the descriptor's +0x1C callback
        # when there is one; the lent copy has none, so a lent cell reads our virtual key
        # (the fixture models the settings store below the virtual-key hook).
        codes = list(PAGE2_DEFAULTS)
        codes[0] = 0x53
        for on in range(ip.STAMP_FORMATS):
            fx = self.fixture({}, {ip.VKEY_STAMP: on})
            self.build_grid(fx, 1, codes)
            kind = self.lent(fx)['stamp'][2]
            self.assertEqual(fx.call(0x1042C55C, (kind,)), on)

    def test_aspect_cell_value_follows_the_profile(self):
        # 0x1042C55C(kind) gives each grid cell its value; with the lent aspect descriptor it
        # must be the selected profile (exposure delay's own callback would answer 0x1A2E).
        codes = list(PAGE2_DEFAULTS)
        codes[0] = 0x50
        for profile in range(7):
            fx = self.fixture({}, {ip.VKEY_ASPECT: profile, 0x1A2E: 3})
            self.build_grid(fx, 1, codes)
            self.assertEqual(fx.call(0x1042C55C, (self.lent(fx)['aspect'][2],)), profile)

    def test_virtual_key_is_the_date_stamp(self):
        files = {}
        fx = self.fixture(files, {0x529: 1})
        u = fx.u
        stamp = self.report['features']['date_stamp_control']['state_offset']
        get = lambda: fx.call(ip.SETTING_GET[0], (ip.VKEY_STAMP,))
        put = lambda value: fx.call(ip.SETTING_SET[0], (ip.VKEY_STAMP, value))
        self.assertEqual(get(), 0)                         # date stamp OFF by default
        for fmt in (1, 4, 5, 6, 0):                           # the format itself, as the date stamp page
            self.assertEqual(put(fmt), 1)
            self.assertEqual((fx.word(stamp), get()), (fmt, fmt))
            if fmt == 6:
                self.assertEqual(self.fixture(files, {0x529: 1}).word(stamp), 6)
        self.assertIn(CFG_CAMERA_PATH, files)
        self.assertIn(0x31544457, unpack_config(files[CFG_CAMERA_PATH]))
        self.assertEqual(put(ip.STAMP_FORMATS), 1)         # beyond the formats: refused
        self.assertEqual(fx.word(stamp), 0)
        fx.set(stamp, 3)                                   # chosen in the menu page
        self.assertEqual(get(), 3)
        # Any other key still goes to the stock read (its validity check, then the store).
        fx.log = []
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.log.append(('check', u.reg_read(UC_ARM_REG_R0))), fx.ret(0)),
                   begin=ip.SETTING_GET_CHECK, end=ip.SETTING_GET_CHECK)
        fx.call(ip.SETTING_GET[0], (0x529,))
        self.assertEqual(fx.log, [('check', 0x529)])
    def test_grid_build_writes_the_labels(self):
        # The grid title of our cells reads our text slots. A photo grid build writes them
        # itself: right after power-on on page 1 (no flip, no f1 yet) and in the current language.
        slots = [i['slot'] for i in self.items().values()]
        for language in (3, 26, 27):
            fx = self.fixture({}, {0x1400: language})
            overrides = [0] * 12
            overrides[2] = 0x53
            fx.texts = []
            self.build_grid(fx, 0, overrides=overrides)
            self.assertEqual(fx.texts[:len(slots)], slots, language)
            self.assertIn('stamp', self.lent(fx))

    def test_color_strip_failed_save_restores_both_engines(self):
        # #93. Run the actual cache previews and WCL1 save, with a short SD write.
        from z30_extensions.features.photo import photo_lut as pl
        from z30_extensions.features.menu.layout import RESULT
        features = self.report['features']
        lut, cloud = [features[k + '_control']['state_offset'] for k in ('photo_lut', 'cloud_np3')]
        cases = (('plut', 1, 0, 'dial'), ('plut', 0, 1, 'dial'), ('np3', 1, 0, 'dial'),
                 ('np3', 0, 0, 'dial'), ('plut', 1, 0, 'strength'), ('np3', 1, 0, 'lost_cache'))
        for key, old_lut, old_np3, edit in cases:
            with self.subTest(key=key, lut=old_lut, cloud=old_np3, edit=edit):
                props = {pl.PICTURE_CONTROL_KEY: 4}
                fx = self.fixture({}, props)
                u = fx.u
                for addr in (self.fn['imenu_plut_title'], self.fn['imenu_np3_title'],
                             ip.STRIP_REFRESH_DIM, 0x1044E68C):
                    u.hook_add(UC_HOOK_CODE, lambda *_: fx.ret(0), begin=addr, end=addr)
                fx.map(ip.STRIP_TOP, 60)
                fx.map(pl.VG_UI_PHASE, 1)
                u.mem_write(pl.VG_UI_PHASE, b'\x01')
                buffers = []
                layout, _ = pl.ram_layout()
                base = fx.state + features['photo_lut_control']['ram_offset']
                for prefix in ('', 'np3_'):
                    cache = base + layout[prefix + 'cache']
                    buffers.append(base + layout[prefix + 'mipu_buf'])
                    u.mem_write(cache, struct.pack('<I', 1 | (2 << 8)))
                    for i in range(2):
                        entry = cache + 4 + i * pl.CACHE_ENTRY_BYTES
                        u.mem_write(entry, struct.pack('<I', 3))
                        u.mem_write(entry + 40, struct.pack('<I', i + 1))
                fx.set(lut + 64, 1)
                if old_lut or old_np3:
                    self.assertEqual(fx.call(self.fn['imenu_setting_set'], (0xFE04 if old_lut else 0xFE07, 1)), 1)

                def current():
                    return (fx.word(lut), fx.word(lut + 64), fx.word(cloud), props[pl.PICTURE_CONTROL_KEY],
                            *(bytes(u.mem_read(a, 8)) if any(u.mem_read(a, 4)) else None for a in buffers))

                before = current()
                self.assertEqual(before[:3], (old_lut, 1, old_np3))
                fx.short_write = True
                fx.calls.clear()
                fx.set(self.offset + ip.STRIP_EXT, int(self.items()[key]['code'], 16))
                fx.set(self.offset + ip.STRIP_CNT, 3)
                u.mem_write(self.state(fx) + ip.STRIP_VALS, bytes([0, 1, 2]))
                if edit != 'strength':
                    for idx in (2, 1, 2):
                        fx.call(self.fn['imenu_strip_cb0'], (idx, 0))
                    self.assertEqual(fx.word(lut if key == 'plut' else cloud), 2)
                if key == 'plut':
                    fx.call(self.fn['imenu_strip_cb1'], (2, 3))
                    self.assertEqual(fx.word(lut + 64), 3)
                if edit == 'lost_cache':
                    u.mem_write(base + layout['cache'], bytes(4))
                self.assertNotIn('0x102c8a6a', fx.calls)
                for _ in range(2):
                    u.reg_write(UC_ARM_REG_SP, 0x5000F000)
                    u.emu_start(self.fn['imenu_strip_exit'] | 1, ip.STRIP_EXIT[0] + 10, count=100000)
                    self.assertEqual(u.reg_read(UC_ARM_REG_PC), ip.STRIP_EXIT[0] + 10)
                self.assertEqual(fx.calls.count('0x102c8a6a'), 1)
                self.assertEqual(fx.word(RESULT), 8)
                expected = (0, 1, 0, 4, None, None) if edit == 'lost_cache' else before
                self.assertEqual(current(), expected)
                self.assertEqual(fx.call(self.fn['imenu_setting_set'], (0xFE04 if key == 'plut' else 0xFE07, 2)), 0)
                self.assertEqual(current(), expected)

    def test_lut_strip_rejected_strength_is_not_saved(self):
        fx = self.fixture({}, {})
        lut = self.report['features']['photo_lut_control']['state_offset']
        fx.map(ip.STRIP_TOP, 40)
        fx.set(self.offset + ip.STRIP_EXT, 0x52)
        fx.set(self.offset + ip.STRIP_CNT, 2)
        fx.set(lut, 1)  # no cached LUT in this fixture
        fx.set(lut + 64, 2)
        fx.call(self.fn['imenu_strip_cb1'], (1, 3))
        self.assertEqual(fx.word(lut + 64), 2)
        self.assertEqual(fx.word(self.offset + ip.STRIP_DIRTY), 0)
        self.assertEqual([fx.u.mem_read(ip.STRIP_TOP + i + 8, 1)[0] for i in (0, 20)], [2, 2])

    def test_stamp_double_row_strip(self):
        # OK on the date stamp cell opens our own double-row State-2 strip (no lent stock
        # sub-page): the bottom row is the format (rear dial), the top row the style, 4 colors
        # then the same 4 with glow (front dial), dimmed while the stamp is OFF. Both apply at
        # once and are saved when the strip closes (STRIP_DIRTY bit 4).
        self.assertIn('stamp', self.feature['double_row_strips'])
        fx = self.fixture({}, {})
        u = fx.u
        fns = {k: int(v, 16) & ~1 for k, v in self.feature['functions'].items()}
        stamp = self.report['features']['date_stamp_control']
        code = int(self.items()['stamp']['code'], 16)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.log.append(('dim',)), fx.ret(0)),
                   begin=ip.STRIP_REFRESH_DIM, end=ip.STRIP_REFRESH_DIM)
        fx.map(ip.STRIP_TOP, 20 * ip.STAMP_FORMATS)
        state = self.offset
        fx.set(state + ip.STRIP_EXT, code)
        top_dimmed = lambda: fx.call(fns['imenu_strip_cb4'])
        self.assertEqual(top_dimmed(), 1)                                   # OFF: the style row is dim
        fx.call(fns['imenu_strip_cb0'], (4,))                                  # D M Y
        self.assertEqual((fx.word(stamp['state_offset']), fx.log), (4, [('dim',)]))
        self.assertEqual(top_dimmed(), 0)
        fx.call(fns['imenu_strip_cb0'], (6,))  # YYYY-MM-DD
        fx.call(fns['imenu_strip_cb0'], (ip.STAMP_FORMATS,))                   # beyond: refused
        self.assertEqual(fx.word(stamp['state_offset']), 6)
        for style in (2, 2 | stamp['glow_flag'], 0):
            fx.call(fns['imenu_strip_cb1'], (0, style))
            self.assertEqual(fx.word(stamp['color_offset']), style)
            self.assertEqual([struct.unpack('<I', u.mem_read(ip.STRIP_TOP + 20 * k + 8, 4))[0]
                              for k in range(ip.STAMP_FORMATS)], [style] * ip.STAMP_FORMATS)
        fx.call(fns['imenu_strip_cb1'], (0, ip.STAMP_STYLES))                 # beyond: refused
        self.assertEqual(fx.word(stamp['color_offset']), 0)
        self.assertEqual(fx.word(state + ip.STRIP_DIRTY) & 16, 16)

    # --- photo aspect ---------------------------------------------------------------

    def aspect(self):
        return self.feature['borrows']['aspect']

    def test_aspect_lend_and_draw(self):
        fx = self.fixture({}, {})
        u = fx.u
        a = self.aspect()
        codes = list(PAGE2_DEFAULTS)
        codes[0] = 0x50
        self.build_grid(fx, 1, codes)
        record = self.lent(fx)['aspect']

        # The draw loop: our table for the carrier's cells while lent, else the stock one.
        widget, frame = 0x50008000, 0x50009000
        u.mem_write(frame + 0x6C, struct.pack('<I', 0x5000A000))

        def draw(index):
            u.mem_write(widget, struct.pack('<3I', 0, 0x1111, 6))
            u.reg_write(UC_ARM_REG_R3, index)
            u.reg_write(UC_ARM_REG_R5, widget)
            u.reg_write(UC_ARM_REG_R11, frame)
            fx.block(ip.DRAW[0], ip.DRAW[0] + 10)
            self.assertEqual(u.reg_read(UC_ARM_REG_R1), 0x5000A000)   # the replayed loads
            return struct.unpack('<2I', u.mem_read(widget + 4, 8))
        self.assertEqual(draw(record[1]), (int(a['cell_images'], 16), 7))
        self.assertEqual(draw(0x21), (0x1111, 6))
        self.build_grid(fx, 0, codes)
        self.assertEqual(draw(record[1]), (0x1111, 6))
        from test_fn_zebra import Image
        im = Image(self.image)
        table = int(a['cell_images'], 16)
        self.assertEqual([im.words(table + 20 * k, 3) for k in range(7)],
                         [(k, 0, int(a['images'], 16) + k) for k in range(7)])

    def test_aspect_value_through_the_virtual_key(self):
        # OK on the cell opens the native State-2 strip (test_ok_on_our_cells); the strip reads
        # and writes the profile through the virtual key.
        files, properties = {}, {0x501: 0, 0x188C: 0}
        fx = self.fixture(files, properties)
        get = lambda: fx.call(ip.SETTING_GET[0], (ip.VKEY_ASPECT,))
        for previous, profile in zip((0, 3, 6, 0), (3, 6, 0, 1)):
            fx.log = []
            self.assertEqual(fx.call(ip.SETTING_SET[0], (ip.VKEY_ASPECT, profile)), 1)
            self.assertEqual(get(), profile)
            # Native live view: one custom area to another goes through the stock area and waits once.
            self.assertEqual(fx.log.count(('sleep', 50)), int(bool(previous and profile)), (previous, profile))
        self.assertIn(CFG_CAMERA_PATH, files)
        self.assertIn(0x32414C57, unpack_config(files[CFG_CAMERA_PATH]))

    def test_dials_on_the_grid_are_stock(self):
        # The dials step our items only inside the State-2 strip (imenu_strip_dial_step,
        # test_imenu_lut_name_and_freezes); on the grid every cell gets the stock dial handler.
        files, properties = {}, {0x501: 0, 0x188C: 0}
        fx = self.fixture(files, properties)
        u = fx.u
        codes = list(PAGE2_DEFAULTS)
        codes[3] = 0x50
        u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
        u.mem_write(ip.IMENU + 1, b'\0')
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.log.append(('allowed',)), fx.ret(0)),
                   begin=ip.DIAL_ALLOWED, end=ip.DIAL_ALLOWED)
        get = lambda: fx.call(ip.SETTING_GET[0], (ip.VKEY_ASPECT,))
        for page, cell in ((1, 3), (1, 4), (0, 3)):
            self.set_page(fx, page)
            for site, _, _ in ip.DIALS:
                fx.cursor, fx.log = cell, []
                self.assertEqual(fx.call(site), 0)
                self.assertEqual((fx.log, get()), ([('allowed',)], 0), (hex(site), page, cell))
    # --- film grain -----------------------------------------------------------------

    def test_grain_style_through_the_virtual_key(self):
        files = {}
        fx = self.fixture(files, {})
        grain = self.report['features']['film_grain_control']
        fx.set(grain['strength_offset'], 4)                              # strength code 4 (strength 1)
        vkey = int(self.feature['borrows']['grain']['vkey'], 16)
        get = lambda: fx.call(ip.SETTING_GET[0], (vkey,))
        styles = []
        for style in (1, 2, 0, 3):                                       # 3: beyond, refused
            self.assertEqual(fx.call(ip.SETTING_SET[0], (vkey, style)), 1)
            styles.append((fx.word(grain['state_offset']), get()))
        self.assertEqual(styles, [(1, 1), (2, 2), (0, 0), (0, 0)])
        self.assertEqual(fx.word(grain['strength_offset']), 4)          # the strength is not touched
        self.assertIn(CFG_CAMERA_PATH, files)
        self.assertIn(0x31464C57, unpack_config(files[CFG_CAMERA_PATH]))
        a = self.feature['borrows']['grain']
        from test_fn_zebra import Image
        im = Image(self.image)
        self.assertEqual([im.words(int(a['cell_images'], 16) + 20 * k, 3) for k in range(3)],
                         [(k, 0, int(a['images'], 16) + k) for k in range(3)])

@unittest.skipUnless(UC_HOOK_CODE and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class LutTest(unittest.TestCase):
    """The photo LUT item, on a build that has photo-lut (experimental, not in full)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['shutter-sound', 'photo-lut', 'imenu-page2'], menu_tab=True)
        features = cls.report['features']
        cls.feature = features['imenu_page2']
        cls.offset = features['imenu_page2_state']['state_offset']
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.feature['functions'].items()}

    fixture, state, page, set_page, codes = (PageTest.fixture, PageTest.state, PageTest.page,
                                             PageTest.set_page, PageTest.codes)

    def test_lut_slot_through_the_virtual_key(self):
        # OK on the LUT cell opens the native double-row State-2 strip (badbc8d); the strip
        # reads and writes the slot through the virtual key.
        files = {}
        fx = self.fixture(files, {})
        lut = self.report['features']['photo_lut_control']
        vkey = int(self.feature['borrows']['plut']['vkey'], 16)
        self.assertEqual(fx.call(ip.SETTING_GET[0], (vkey,)), fx.word(lut['state_offset']))
        self.assertEqual(list(self.feature['borrows']), ['plut', 'np3'])
        self.assertFalse(self.feature['lut_picker'])
        self.assertIn('plut', self.feature['double_row_strips'])

@unittest.skipUnless(UC_HOOK_CODE and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class PickerTest(unittest.TestCase):
    """The LUT picker and the page badge: builds with the overlay draw hook (here the flash QEMU
    test variant of the ready banner, which calls the same overlay extras as card builds)."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['shutter-sound', 'photo-lut', 'imenu-page2'], menu_tab=True,
                                      ready_banner='qemu-test')
        features = cls.report['features']
        cls.feature = features['imenu_page2']
        cls.offset = features['imenu_page2_state']['state_offset']
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.feature['functions'].items()}

    fixture, state, page, set_page, codes = (PageTest.fixture, PageTest.state, PageTest.page,
                                             PageTest.set_page, PageTest.codes)

    def picker_fixture(self, cell_of_lut=3):
        files = {}
        fx = self.fixture(files, {})
        u = fx.u
        lut = self.report['features']['photo_lut_control']
        core = struct.unpack('<I', u.mem_read(int(lut['core_cell'], 16) & ~1, 4))[0]
        fx.ev, fx.picker = [], False
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.ev.append('preview'), fx.ret(1)), begin=core + 16, end=core + 16)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.ev.append(('next', u.reg_read(UC_ARM_REG_R0),
                                                                       u.reg_read(UC_ARM_REG_R1))),
                                                      fx.ret((u.reg_read(UC_ARM_REG_R0) + (1 if u.reg_read(UC_ARM_REG_R1) < 0x80000000 else -1)) % 17)),
                   begin=core + 24, end=core + 24)

        def draw():
            slot = u.reg_read(UC_ARM_REG_R0)
            slot = slot - (1 << 32) if slot >= 0x80000000 else slot
            fx.ev.append(('picker', slot))
            fx.picker = slot >= 0
            fx.ret(0)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: draw(), begin=core + 40, end=core + 40)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: fx.ret(int(fx.picker)), begin=core + 44, end=core + 44)
        overrides = [0] * 12
        overrides[cell_of_lut] = 0x52                    # the LUT on page 1
        u.mem_write(self.state(fx) + ip.OVERRIDES, bytes(overrides))
        self.set_page(fx, 0)
        u.mem_write(ip.IMENU + 1, b'\0')
        u.mem_write(ip.NAV_STATE, b'\0')
        fx.lut = lut
        return fx, files

    @unittest.skip('LUT picker superseded by the native double-row State-2 strip (badbc8d): lut_picker is always False')
    def test_ok_opens_and_closes_the_picker(self):
        fx, _ = self.picker_fixture()
        self.assertTrue(self.feature['lut_picker'])
        fx.set(fx.lut['state_offset'], 5)
        fx.cursor, fx.log = 3, []
        self.assertEqual(fx.call(ip.OK[0]), 0)
        self.assertEqual((fx.ev, fx.log), ([('picker', 5)], [('rebuild', 0)]))
        fx.ev, fx.log = [], []
        self.assertEqual(fx.call(ip.OK[0]), 0)
        self.assertEqual((fx.ev, fx.log), ([('picker', -1)], [('rebuild', 0)]))
        self.assertEqual(fx.word(fx.lut['state_offset']), 5)        # OK never changes the LUT

    @unittest.skip('LUT picker superseded by the native double-row State-2 strip (badbc8d): lut_picker is always False')
    def test_left_right_choose_with_the_picker(self):
        fx, files = self.picker_fixture()
        fx.cursor = 3
        fx.call(ip.OK[0])
        vkey = int(self.feature['borrows']['plut']['vkey'], 16)
        seen = []
        for site, step in ((ip.RIGHT[0], 1), (ip.RIGHT[0], 1), (ip.LEFT[0], -1), (ip.LEFT[0], -1), (ip.LEFT[0], -1)):
            fx.ev, fx.log, fx.cursor = [], [], 3
            self.assertEqual(fx.call(site), 0)
            slot = fx.word(fx.lut['state_offset'])
            self.assertEqual(fx.ev, [('next', (slot - step) % 17, step & 0xFFFFFFFF), 'preview', ('picker', slot)])
            self.assertEqual(fx.log, [('rebuild', 0)])
            seen.append((slot, fx.call(ip.SETTING_GET[0], (vkey,))))
        self.assertEqual(seen, [(1, 1), (2, 2), (1, 1), (0, 0), (16, 16)])
        self.assertIn(0x314C5057, unpack_config(files[CFG_CAMERA_PATH]))
        # The dials step too, and keep the picker on the new LUT.
        fx.ev, fx.cursor = [], 3
        self.assertEqual(fx.call(ip.DIALS[2][0]), 0)
        self.assertEqual(fx.ev, [('next', 16, 1), 'preview', ('picker', 0)])

    def test_keys_without_the_picker_are_stock(self):
        fx, _ = self.picker_fixture()
        stock = self.fixture({}, {}, image=self.stock)
        for site in (ip.LEFT[0], ip.RIGHT[0]):
            for cursor in (3, 4):
                fx.cursor, fx.log, fx.ev = cursor, [], []
                stock.cursor, stock.log = cursor, []
                for f in (fx, stock):
                    f.u.mem_write(ip.IMENU + 1, b'\0')
                    f.u.mem_write(ip.NAV_STATE, b'\0')
                self.assertEqual((fx.call(site), fx.log, fx.cursor), (stock.call(site), stock.log, stock.cursor))
                self.assertEqual(fx.ev, [])

    @unittest.skip('LUT picker superseded by the native double-row State-2 strip (badbc8d): lut_picker is always False')
    def test_picker_closes_on_other_keys(self):
        fx, _ = self.picker_fixture()
        fx.cursor = 3
        fx.call(ip.OK[0])
        # Up / down: close, no page flip.
        for site in (ip.UP[0], ip.DOWN[0]):
            fx.call(ip.OK[0]) if not fx.picker else None
            fx.ev, fx.log, fx.cursor = [], [], 3
            self.assertEqual(fx.call(site), 0)
            self.assertEqual((fx.ev, fx.log, self.page(fx)), ([('picker', -1)], [('rebuild', 0)], 0))
        # Touch moved the cursor to another cell: left closes the picker, then moves as stock.
        fx.cursor = 3
        fx.call(ip.OK[0])
        fx.ev, fx.log, fx.cursor = [], [], 4
        fx.call(ip.LEFT[0])
        self.assertEqual(fx.ev, [('picker', -1)])
        self.assertEqual(fx.log, [('navigate', 3)])

    def test_badge(self):
        fx, _ = self.picker_fixture()
        u = fx.u
        from z30_extensions.features.photo.photo_lut import VG_IMAGE, VG_RECT, VG_GETI, VG_SETI
        fx.map(ip.VIEW_KIND, 4)
        fx.map(ip.TARGET, 4)
        u.mem_write(ip.UI_SERVICE_PHASE, b'\1')                # the UI service is up (e83b416)
        drawn = []

        def copy():
            dst, src, n = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2))
            u.mem_write(dst, bytes(u.mem_read(src, n)))
            fx.ret(dst)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: copy(), begin=0x10199BDC, end=0x10199BDC)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (drawn.append(('image',) + struct.unpack(
            '<I', u.mem_read(u.reg_read(UC_ARM_REG_R0) + 8, 4)) + struct.unpack('<4h', u.mem_read(u.reg_read(UC_ARM_REG_R0) + 0x18, 8))), fx.ret(0)),
            begin=VG_IMAGE, end=VG_IMAGE)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (drawn.append(('rect',) + struct.unpack(
            '<4i', u.mem_read(u.reg_read(UC_ARM_REG_R0), 16))), fx.ret(0)), begin=VG_RECT, end=VG_RECT)
        for address in (VG_GETI, VG_SETI):
            u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: fx.ret(0), begin=address, end=address)

        def frame(target=2, view=3, state=0, substate=0, nav=0, page=0):
            u.mem_write(ip.TARGET, bytes([target]))
            u.mem_write(ip.VIEW_KIND, bytes([view]))
            u.mem_write(ip.IMENU, bytes([state, substate]))
            u.mem_write(ip.NAV_STATE, bytes([nav]))
            self.set_page(fx, page)
            drawn.clear()
            fx.call(self.fn['imenu_badge'])
            return list(drawn)
        box = (ip.BADGE_X, ip.BADGE_Y, ip.BADGE_X + ip.BADGE_W, ip.BADGE_Y + ip.BADGE_H)
        rect = ('rect', ip.BADGE_X, 480 - ip.BADGE_Y - ip.BADGE_H, ip.BADGE_W, ip.BADGE_H)
        one, two = frame()[0], frame(page=1)[0]
        self.assertEqual((one[0], one[2:]), ('image', box))
        self.assertEqual((two[0], two[2:]), ('image', box))
        self.assertNotEqual(one[1], two[1])                    # "1/2" and "2/2"
        self.assertEqual(frame(page=1), [])                    # throttled within BADGE_REDRAW_MS: no redundant VG_IMAGE
        u.mem_write(ip.MS_CLOCK, struct.pack('<I', ip.BADGE_REDRAW_MS + 10))
        self.assertEqual(len(frame(page=1)), 1)                # after BADGE_REDRAW_MS: refreshed once
        self.assertEqual(frame(target=1), [])                  # another layer: nothing
        u.mem_write(ip.UI_SERVICE_PHASE, b'\0')
        self.assertEqual(frame(), [])                          # before the UI service: nothing
        u.mem_write(ip.UI_SERVICE_PHASE, b'\1')
        self.assertEqual(frame(view=0), [rect])
        self.assertEqual(frame(view=0), [])                    # cleared once
        frame()
        self.assertEqual(frame(nav=3), [rect])                 # a setting page opened from the i menu
        frame()
        self.assertEqual(frame(state=2), [rect])               # State-2 dial strip
        frame()
        self.assertEqual(frame(state=3), [rect])               # closed i menu
        frame()
        self.assertEqual(frame(substate=0x30), [rect])         # the movie grid
        # Graphics dispatcher CLEAR hook: erases the badge on CLEAR outside the photo i-menu grid,
        # even when no VG_IMAGE draw follows (e.g. closing i-menu to a clean live view).
        clear_calls = []
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (clear_calls.append(1), fx.ret(0)),
                   begin=ip.VG_CLEAR, end=ip.VG_CLEAR)
        # Resume point after CLEAR_SITE (0x103BC19C): stop emulation cleanly.
        resume = ip.CLEAR_RESUME
        frame()                                                # badge is now on screen
        u.mem_write(ip.TARGET, bytes([2]))
        u.mem_write(ip.VIEW_KIND, bytes([3]))
        u.mem_write(ip.IMENU, bytes([0, 0]))
        u.mem_write(ip.NAV_STATE, bytes([0]))
        drawn.clear()
        clear_calls.clear()
        r4_buf = 0x80002000
        fx.map(r4_buf, 0x2000)
        sp_addr = r4_buf + 0x1800
        u.reg_write(UC_ARM_REG_R0, r4_buf)
        u.reg_write(UC_ARM_REG_R4, r4_buf)
        u.reg_write(UC_ARM_REG_R5, 0x12345678)
        u.reg_write(UC_ARM_REG_SP, sp_addr)
        u.emu_start(ip.CLEAR_SITE[0] | 1, resume, count=2000)
        self.assertEqual(clear_calls, [1])
        self.assertEqual(drawn, [])                            # still on photo i-menu grid: keep badge
        self.assertEqual(struct.unpack('<I', u.mem_read(r4_buf + 0x18, 4))[0], 0x12345678)
        # Now exit to live view (VIEW_KIND=0) and run CLEAR: badge is erased immediately.
        u.mem_write(ip.VIEW_KIND, bytes([0]))
        drawn.clear()
        clear_calls.clear()
        u.reg_write(UC_ARM_REG_R0, r4_buf)
        u.reg_write(UC_ARM_REG_R4, r4_buf)
        u.reg_write(UC_ARM_REG_R5, 0x87654321)
        u.reg_write(UC_ARM_REG_SP, sp_addr)
        u.emu_start(ip.CLEAR_SITE[0] | 1, resume, count=2000)
        self.assertEqual(clear_calls, [1])
        self.assertEqual(drawn, [rect])
        self.assertEqual(struct.unpack('<I', u.mem_read(r4_buf + 0x18, 4))[0], 0x87654321)
        # Second CLEAR: already erased, no extra VG_RECT.
        drawn.clear()
        u.reg_write(UC_ARM_REG_R0, r4_buf)
        u.reg_write(UC_ARM_REG_SP, sp_addr)
        u.emu_start(ip.CLEAR_SITE[0] | 1, resume, count=2000)
        self.assertEqual(drawn, [])
        # The two pictures: opaque, the page-2 one yellow.
        from test_fn_zebra import Image
        im = Image(self.image)
        pixels = [struct.unpack('<I', im.read(two[1] + 4 * k, 4))[0] for k in (0, ip.BADGE_W + 1)]
        self.assertEqual(pixels[1], 0xFF00D2FF)
        self.assertTrue(all(p >> 24 == 0xFF for p in pixels))


if __name__ == '__main__':
    unittest.main()
