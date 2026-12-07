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
PAGE2_DEFAULTS = [0x07, 0x0B, 0x18, 0x06, 0x19, 0x13, 0x0D, 0x03, 0x1D, 0x11, 0x28, 0x29]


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
                    fx.u.reg_write(UC_ARM_REG_R5 if name == 'imenu_f1_icons' else UC_ARM_REG_R0, entry)
                    fx.block(site, site + 10)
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
        self.assertEqual(list(self.items()), ['aspect', 'grain', 'plut', 'stamp'])
        first = int(self.report['features']['menu_tab']['first_image'], 16) + 6   # after the tab icon
        self.assertEqual([int(i['image'], 16) for i in self.items().values()], [first, first + 1, first + 2, first + 3])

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
        for index, expected in ((0, 0x0C), (1, 0x21), (2, 0x1A), (3, PAGE2_DEFAULTS[3])):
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
            self.assertEqual(rows, 35 + 4)                  # our rows on both pages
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
        self.assertEqual(len(thunks), 4)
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
        for bad in (0x07, 0x54, 0x60, 0xFF):                  # a stock item, not an item of this build, beyond
            codes = list(good)
            codes[11] = bad
            fx = self.fixture({CFG_CAMERA_PATH: unified_record(codes, magic=ip.MAGIC1)}, {})
            self.assertEqual(self.overrides(fx), [0] * 12, hex(bad))
            self.assertEqual(self.codes(fx), PAGE2_DEFAULTS)

    def test_page1_lends(self):
        fx = self.fixture({}, {})
        u = fx.u
        a = self.aspect()
        overrides = [0] * 12
        overrides[4] = 0x50
        u.mem_write(self.state(fx) + ip.OVERRIDES, bytes(overrides))
        self.set_page(fx, 0)
        u.reg_write(UC_ARM_REG_R4, DESCRIPTOR_PHOTO)
        u.reg_write(UC_ARM_REG_R5, 0)
        fx.block(ip.BUILD[0], ip.BUILD[0] + 10)
        self.assertEqual(fx.word(self.offset + ip.LENT) & a['bit'], a['bit'])
        slot = ip.SUB_DESCRIPTORS + 0x34 * 4
        self.assertEqual(struct.unpack('<I', u.mem_read(slot, 4))[0], int(a['descriptor'], 16))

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


    def test_ok_lends_the_sub_page_to_the_date_stamp(self):
        fx = self.fixture({}, {})
        u = fx.u
        slot = ip.SUB_DESCRIPTORS + ip.STAMP_KIND * 4
        stock_descriptor = struct.unpack('<I', u.mem_read(slot, 4))[0]
        ours = int(self.feature['borrows']['stamp']['descriptor'], 16)
        from test_fn_zebra import Image
        im = Image(self.image)
        words = im.words(ours, 6)
        self.assertEqual(words[:3], (ip.STAMP_KIND, ip.VKEY_STAMP, ip.VKEY_STAMP))
        self.assertEqual(im.words(words[3], 4)[1:], (2, ip.STAMP_KIND, ip.VKEY_STAMP))
        full, stock_words = im.words(ours, 8), im.words(stock_descriptor, 8)
        self.assertEqual(full[4:7], stock_words[4:7])   # handler and the +0x18 callback
        self.assertEqual(full[7], 0)                    # no +0x1C value callback
        # The stock handler after the replayed prologue: record that it was reached (r5 = cell).
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.log.append(('stock', u.reg_read(UC_ARM_REG_R5))),
                                                      u.reg_write(UC_ARM_REG_R0, 0x77),
                                                      u.reg_write(UC_ARM_REG_PC, ip.OK[0] + 0x136 | 1)),
                   begin=ip.OK[0] + 10, end=ip.OK[0] + 10)
        codes = list(PAGE2_DEFAULTS)
        codes[2] = 0x53
        u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
        for page, substate, cell in itertools.product((0, 1), (0, 0x30), (2, 3, 4)):
            self.set_page(fx, page)
            u.mem_write(ip.IMENU + 1, bytes([substate]))
            u.mem_write(slot, struct.pack('<I', 0xDEAD))
            fx.cursor, fx.log = cell, []
            self.assertEqual(fx.call(ip.OK[0]), 0x77)
            self.assertEqual(fx.log, [('stock', cell)])
            lent = page == 1 and substate == 0 and cell == 2
            self.assertEqual(struct.unpack('<I', u.mem_read(slot, 4))[0], ours if lent else stock_descriptor,
                             (page, substate, cell))
        # The next grid build decides the lend for the whole grid (test_lend_follows_the_page).
        self.set_page(fx, 0)
        u.mem_write(slot, struct.pack('<I', ours))
        u.reg_write(UC_ARM_REG_R4, DESCRIPTOR_PHOTO)
        u.reg_write(UC_ARM_REG_R5, 0)
        fx.block(ip.BUILD[0], ip.BUILD[0] + 10)
        self.assertEqual(struct.unpack('<I', u.mem_read(slot, 4))[0], stock_descriptor)

    def test_lend_follows_the_page(self):
        properties = {}
        fx = self.fixture({}, properties)
        u = fx.u
        slot = ip.SUB_DESCRIPTORS + ip.STAMP_KIND * 4
        stock_descriptor = struct.unpack('<I', u.mem_read(slot, 4))[0]
        ours = int(self.feature['borrows']['stamp']['descriptor'], 16)
        title = int(self.feature['borrows']['stamp']['title_entry'], 16)
        cell = int(self.feature['borrows']['stamp']['cell_images'], 16)
        refs = int(self.feature['borrows']['stamp']['refs'], 16)
        widgets = [struct.unpack('<3I', u.mem_read(refs + 12 * k, 12)) for k in range(self.feature['borrows']['stamp']['ref_count'])]
        self.assertEqual(len(widgets), 8)
        self.assertTrue(all(struct.unpack('<2I', u.mem_read(w, 8)) == (table, n) for w, table, n in widgets))
        stamp_slot = self.items()['stamp']['slot']
        stock = (stock_descriptor, (0x24, 1, 0x557), tuple((table, n) for _, table, n in widgets))
        self.assertEqual(tuple(struct.unpack('<3I', u.mem_read(title, 12))), stock[1])

        def build(page, codes, language=26, descriptor=DESCRIPTOR_PHOTO, cell_index=0):
            properties[0x1400] = language
            self.set_page(fx, page)
            u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
            u.reg_write(UC_ARM_REG_R4, descriptor)
            u.reg_write(UC_ARM_REG_R5, cell_index)
            fx.block(ip.BUILD[0], ip.BUILD[0] + 10)
            strips.append(struct.unpack('<2H', u.mem_read(0xC1871D20, 4)))
            return (struct.unpack('<I', u.mem_read(slot, 4))[0], struct.unpack('<3I', u.mem_read(title, 12)),
                    tuple(struct.unpack('<2I', u.mem_read(w, 8)) for w, _, _ in widgets))
        strips = []
        with_stamp = list(PAGE2_DEFAULTS)
        with_stamp[5] = 0x53
        lent = lambda kind: (ours, (0x24, kind, stamp_slot), tuple((cell, 2) for _ in widgets))
        self.assertEqual(build(1, with_stamp), lent(3))
        self.assertEqual(build(1, with_stamp, language=3), lent(2))
        self.assertEqual(build(0, with_stamp), stock)                        # page 1 is stock
        self.assertEqual(build(1, with_stamp, language=27), lent(3))
        self.assertEqual(build(1, PAGE2_DEFAULTS), stock)                    # no date stamp on page 2
        both = list(with_stamp)
        both[6] = 0x1A
        self.assertEqual(build(1, both), stock)                              # a real carrier item cell
        self.assertEqual(build(1, with_stamp), lent(3))
        self.assertEqual(build(0, with_stamp, cell_index=3), lent(3))        # only the first cell decides
        self.assertEqual(build(0, with_stamp, descriptor=0x1074A188 + 48), lent(3))   # not the photo grid
        self.assertEqual(build(0, with_stamp), stock)
        ours = int(self.feature['borrows']['stamp']['images'], 16)
        self.assertEqual(strips[0], (ours, ours + 1))           # the dial strip of the date stamp
        self.assertEqual(strips[-1], (0x10DE, 0x10E1))

    def test_cell_routine_runs_with_the_lent_descriptor(self):
        # 0x1042C55C(kind) runs for every grid cell and calls the descriptor's +0x1C callback
        # when there is one; with the lent copy it must behave exactly as with the stock one.
        results = []
        for lent in (False, True):
            fx = self.fixture({}, {ip.STAMP_KIND_KEY: 1, ip.VKEY_STAMP: 1})   # same value either way
            slot = ip.SUB_DESCRIPTORS + ip.STAMP_KIND * 4
            if lent:
                fx.u.mem_write(slot, struct.pack('<I', int(self.feature['borrows']['stamp']['descriptor'], 16)))
            results.append(fx.call(0x1042C55C, (ip.STAMP_KIND,)))
        self.assertEqual(results[0], results[1])

    def test_aspect_cell_value_follows_the_profile(self):
        # 0x1042C55C(kind) gives each grid cell its value; with the lent aspect descriptor it
        # must be the selected profile (exposure delay's own callback would answer 0x1A2E).
        for profile in range(7):
            fx = self.fixture({}, {ip.VKEY_ASPECT: profile, 0x1A2E: 3})
            fx.u.mem_write(ip.SUB_DESCRIPTORS + 0x34 * 4, struct.pack('<I', int(self.aspect()['descriptor'], 16)))
            self.assertEqual(fx.call(0x1042C55C, (0x34,)), profile)

    def test_virtual_key_is_the_date_stamp(self):
        files = {}
        fx = self.fixture(files, {0x529: 1})
        u = fx.u
        stamp = self.report['features']['date_stamp_control']['state_offset']
        get = lambda: fx.call(ip.SETTING_GET[0], (ip.VKEY_STAMP,))
        put = lambda value: fx.call(ip.SETTING_SET[0], (ip.VKEY_STAMP, value))
        self.assertEqual(get(), 0)                         # date stamp OFF by default
        self.assertEqual(put(1), 1)
        self.assertEqual((fx.word(stamp), get()), (1, 1))   # first ON: Y M D
        self.assertIn(CFG_CAMERA_PATH, files)
        self.assertIn(0x31544457, unpack_config(files[CFG_CAMERA_PATH]))
        fx.set(stamp, 4)                                    # the user picked D M Y in the menu
        self.assertEqual(put(0), 1)
        self.assertEqual((fx.word(stamp), get()), (0, 0))
        self.assertEqual(put(1), 1)
        self.assertEqual(fx.word(stamp), 4)                 # the remembered format comes back
        self.assertEqual(put(1), 1)
        self.assertEqual(fx.word(stamp), 4)                 # ON while on: unchanged
        # Any other key still goes to the stock read (its validity check, then the store).
        fx.log = []
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.log.append(('check', u.reg_read(UC_ARM_REG_R0))), fx.ret(0)),
                   begin=ip.SETTING_GET_CHECK, end=ip.SETTING_GET_CHECK)
        fx.call(ip.SETTING_GET[0], (0x529,))
        self.assertEqual(fx.log, [('check', 0x529)])
    # --- photo aspect ---------------------------------------------------------------

    def aspect(self):
        return self.feature['borrows']['aspect']

    def test_aspect_lend_and_draw(self):
        fx = self.fixture({}, {})
        u = fx.u
        a = self.aspect()
        slot = ip.SUB_DESCRIPTORS + 0x34 * 4
        stock_descriptor = struct.unpack('<I', u.mem_read(slot, 4))[0]
        title = int(a['title_entry'], 16)
        codes = list(PAGE2_DEFAULTS)
        codes[0] = 0x50

        def build(page, codes):
            self.set_page(fx, page)
            u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
            u.reg_write(UC_ARM_REG_R4, DESCRIPTOR_PHOTO)
            u.reg_write(UC_ARM_REG_R5, 0)
            fx.block(ip.BUILD[0], ip.BUILD[0] + 10)
            return (struct.unpack('<I', u.mem_read(slot, 4))[0], struct.unpack('<3I', u.mem_read(title, 12)),
                    fx.word(self.offset + ip.LENT) & a['bit'])
        self.assertEqual(build(1, codes), (int(a['descriptor'], 16), (0x22, 2, self.items()['aspect']['slot']), a['bit']))   # English: ASCII slot
        both = list(codes)
        both[1] = 0x0C                                      # a real exposure delay mode cell
        self.assertEqual(build(1, both), (stock_descriptor, (0x22, 1, 522), 0))
        self.assertEqual(build(0, codes), (stock_descriptor, (0x22, 1, 522), 0))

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
        build(1, codes)
        self.assertEqual(draw(0x22), (int(a['cell_images'], 16), 7))
        self.assertEqual(draw(0x21), (0x1111, 6))
        build(0, codes)
        self.assertEqual(draw(0x22), (0x1111, 6))
        from test_fn_zebra import Image
        im = Image(self.image)
        options = im.words(int(a['descriptor'], 16) + 12, 1)[0]
        self.assertEqual(im.words(options, 4)[1:], (7, 0x34, ip.VKEY_ASPECT))      # the dial reaches all seven
        self.assertEqual(im.words(im.words(options, 1)[0], 14), tuple(v for k in range(7) for v in (k, k)))
        table = int(a['cell_images'], 16)
        self.assertEqual([im.words(table + 20 * k, 3) for k in range(7)],
                         [(k, 0, int(a['images'], 16) + k) for k in range(7)])

    def test_aspect_ok_cycles_the_profiles(self):
        files, properties = {}, {0x501: 0, 0x188C: 0}
        fx = self.fixture(files, properties)
        u = fx.u
        aspect_state = self.report['features']['aspect_profiles']['functions']
        codes = list(PAGE2_DEFAULTS)
        codes[3] = 0x50
        u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
        self.set_page(fx, 1)
        u.mem_write(ip.IMENU + 1, b'\0')
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.log.append(('stock',)), u.reg_write(UC_ARM_REG_R0, 0x77),
                                                      u.reg_write(UC_ARM_REG_PC, ip.OK[0] + 0x136 | 1)),
                   begin=ip.OK[0] + 10, end=ip.OK[0] + 10)
        get = lambda: fx.call(ip.SETTING_GET[0], (ip.VKEY_ASPECT,))
        seen = []
        for _ in range(8):
            fx.cursor, fx.log = 3, []
            properties[ip.CURSOR_KEY] = 9
            self.assertEqual(fx.call(ip.OK[0]), 0)
            self.assertEqual(fx.log, [('rebuild', 0)])
            self.assertEqual(properties[ip.CURSOR_KEY], 3)      # the rebuilt grid keeps this cell
            seen.append((get(), properties[0x501]))
        self.assertEqual(seen, [(1, 2), (2, 2), (3, 2), (4, 2), (5, 2), (6, 2), (0, 0), (1, 2)])
        self.assertIn(CFG_CAMERA_PATH, files)
        self.assertIn(0x32414C57, unpack_config(files[CFG_CAMERA_PATH]))
        # Another cell: the stock handler.
        fx.cursor, fx.log = 4, []
        self.assertEqual(fx.call(ip.OK[0]), 0x77)
        self.assertEqual(fx.log, [('stock',)])
        # Movie mode: refused, the key is still taken and nothing redraws.
        properties[0x188C] = 1
        fx.cursor, fx.log = 3, []
        self.assertEqual(fx.call(ip.OK[0]), 0)
        self.assertEqual((fx.log, get()), ([], 1))

    def test_aspect_dials_step_both_ways(self):
        files, properties = {}, {0x501: 0, 0x188C: 0}
        fx = self.fixture(files, properties)
        u = fx.u
        codes = list(PAGE2_DEFAULTS)
        codes[3] = 0x50
        u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
        self.set_page(fx, 1)
        u.mem_write(ip.IMENU + 1, b'\0')
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (fx.log.append(('allowed',)), fx.ret(0)),
                   begin=ip.DIAL_ALLOWED, end=ip.DIAL_ALLOWED)
        get = lambda: fx.call(ip.SETTING_GET[0], (ip.VKEY_ASPECT,))
        for (site, _, delta), expected in zip(ip.DIALS, (6, 0, 1, 0)):
            fx.cursor, fx.log = 3, []
            self.assertEqual(fx.call(site), 0)
            self.assertEqual((fx.log, get()), ([('rebuild', 0)], expected), hex(site))
        # Another cell, or page 1: the stock dial handler (its check, here refusing).
        for page, cell in ((1, 4), (0, 3)):
            self.set_page(fx, page)
            for site, _, _ in ip.DIALS:
                fx.cursor, fx.log = cell, []
                self.assertEqual(fx.call(site), 0)
                self.assertEqual((fx.log, get()), ([('allowed',)], 0), (hex(site), page, cell))
    # --- film grain -----------------------------------------------------------------

    def test_grain_ok_and_dials_switch_the_style(self):
        files = {}
        fx = self.fixture(files, {})
        u = fx.u
        grain = self.report['features']['film_grain_control']
        codes = list(PAGE2_DEFAULTS)
        codes[5] = 0x51
        u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
        self.set_page(fx, 1)
        u.mem_write(ip.IMENU + 1, b'\0')
        fx.set(grain['strength_offset'], 4)                              # strength code 4 (strength 1)
        get = lambda: fx.call(ip.SETTING_GET[0], (int(self.feature['borrows']['grain']['vkey'], 16),))
        styles = []
        for site in [ip.OK[0]] * 3 + [ip.DIALS[0][0], ip.DIALS[1][0]]:     # OK x3, dial back, dial forward
            fx.cursor, fx.log = 5, []
            self.assertEqual(fx.call(site), 0)
            self.assertEqual(fx.log, [('rebuild', 0)])
            styles.append((fx.word(grain['state_offset']), get()))
        self.assertEqual(styles, [(1, 1), (2, 2), (0, 0), (2, 2), (0, 0)])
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

    def test_lut_ok_and_dials_step_the_slot(self):
        files = {}
        fx = self.fixture(files, {})
        u = fx.u
        lut = self.report['features']['photo_lut_control']
        core = struct.unpack('<I', u.mem_read(int(lut['core_cell'], 16) & ~1, 4))[0]
        calls = []
        # The instant MIPU preview apply (+16) of the LUT core: recorded, not run.
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (calls.append('preview'), fx.ret(1)),
                   begin=core + 16, end=core + 16)
        # The core's next LUT on the card (+24): modelled as every slot present.
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: fx.ret((u.reg_read(UC_ARM_REG_R0) + (
            1 if u.reg_read(UC_ARM_REG_R1) < 0x80000000 else -1)) % ip.LUT_SLOTS), begin=core + 24, end=core + 24)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (calls.append(('refresh', u.reg_read(UC_ARM_REG_R0),
                                                                   u.reg_read(UC_ARM_REG_R1))), fx.ret(1)),
                   begin=ip.LV_REFRESH, end=ip.LV_REFRESH)
        u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: (calls.append(('commit', u.reg_read(UC_ARM_REG_R0))), fx.ret(0)),
                   begin=ip.LV_COMMIT, end=ip.LV_COMMIT)
        codes = list(PAGE2_DEFAULTS)
        codes[7] = 0x52
        u.mem_write(self.state(fx) + ip.CODES, bytes(codes))
        self.set_page(fx, 1)
        u.mem_write(ip.IMENU + 1, b'\0')
        vkey = int(self.feature['borrows']['plut']['vkey'], 16)
        seen = []
        # OK x17 (1..16 -> 0), dial back (0 -> 16), dial forward (16 -> 0)
        steps = [ip.OK[0]] * ip.LUT_SLOTS + [ip.DIALS[3][0], ip.DIALS[2][0]]
        for site in steps:
            fx.cursor, fx.log = 7, []
            self.assertEqual(fx.call(site), 0)
            self.assertEqual(fx.log, [('rebuild', 0)])
            seen.append((fx.word(lut['state_offset']), fx.call(ip.SETTING_GET[0], (vkey,))))
        expected = [(i, i) for i in range(1, ip.LUT_SLOTS)] + [(0, 0), (ip.LUT_SLOTS - 1, ip.LUT_SLOTS - 1), (0, 0)]
        self.assertEqual(seen, expected)
        self.assertEqual(calls, ['preview'] * len(steps))
        self.assertIn(CFG_CAMERA_PATH, files)
        self.assertIn(0x314C5057, unpack_config(files[CFG_CAMERA_PATH]))
        self.assertEqual(list(self.feature['borrows']), ['plut'])
        self.assertFalse(self.feature['lut_picker'])              # no overlay hook in this build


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
        self.assertEqual(frame(target=1), [])                  # another layer: nothing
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
        resume = ip.CLEAR_SITE[0] + len(ip.CLEAR_SITE[1])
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
        u.reg_write(UC_ARM_REG_R4, r4_buf)
        u.reg_write(UC_ARM_REG_R5, 0x87654321)
        u.reg_write(UC_ARM_REG_SP, sp_addr)
        u.emu_start(ip.CLEAR_SITE[0] | 1, resume, count=2000)
        self.assertEqual(clear_calls, [1])
        self.assertEqual(drawn, [rect])
        self.assertEqual(struct.unpack('<I', u.mem_read(r4_buf + 0x18, 4))[0], 0x87654321)
        # Second CLEAR: already erased, no extra VG_RECT.
        drawn.clear()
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
