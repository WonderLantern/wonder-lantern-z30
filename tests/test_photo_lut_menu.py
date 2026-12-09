"""The extension menu's Photo LUT page as a scrolling choice list (photo/photo_lut_ui.py).

Unicorn, optional: the real page code, framework state block and settings file; the LUT core
(card scan, next LUT, names, preview) and the stock menu services are modelled.
"""
import struct
import sys
import unittest
from pathlib import Path

from z30_extensions.build import build
from z30_extensions.features.photo import photo_lut_ui as pl

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1
except ImportError:  # pragma: no cover
    UC_HOOK_CODE = None

ON_CARD = (1, 2, 5, 7, 9, 10, 11, 12, 14, 16)   # slots with a LUT file: 11 rows with OFF
NAMES = {slot: f'FILM {slot}' for slot in ON_CARD}
PAGE_OBJECT = 0x50007000


@unittest.skipUnless(UC_HOOK_CODE and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class LutMenuTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ROOT / 'tools'))
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['shutter-sound', 'photo-lut'], menu_tab=True)
        cls.control = cls.report['features']['photo_lut_control']
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.control['functions'].items()}
        cls.framework = {k: int(v, 16) & ~1 for k, v in cls.report['features']['menu_framework']['functions'].items()}

    def fixture(self, files=None):
        from verify_sound_settings import Fixture
        fx = Fixture(self.stock, self.image, self.report, {} if files is None else files, properties={})
        u = fx.u
        core = struct.unpack('<I', u.mem_read(int(self.control['core_cell'], 16), 4))[0]
        fx.texts, fx.log = {}, []
        names = 0x50006000
        fx.map(names, 0x1000)
        fx.map(PAGE_OBJECT, 0x100)
        for slot, name in NAMES.items():
            u.mem_write(names + slot * 64, name.encode() + b'\0')

        def hook(address, action):
            u.hook_add(UC_HOOK_CODE, lambda uc, a, s, d: action(), begin=address, end=address)

        def next_slot():
            cur, delta = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
            later = [s for s in ON_CARD if s > cur]
            fx.ret(later[0] if delta == 1 and later else 0)
        hook(core + 12, lambda: fx.ret(len(ON_CARD)))                         # scan
        hook(core + 16, lambda: (fx.log.append(('preview', u.reg_read(UC_ARM_REG_R1))), fx.ret(1)))
        hook(core + 20, lambda: fx.ret(names + u.reg_read(UC_ARM_REG_R0) * 64))
        hook(core + 24, next_slot)

        def text_ascii():
            fx.texts[u.reg_read(UC_ARM_REG_R1)] = bytes(u.mem_read(u.reg_read(UC_ARM_REG_R0), 48)).split(b'\0')[0].decode()
            fx.ret(0)
        hook(self.framework['text_ascii'], text_ascii)
        hook(self.framework['text'], lambda: (fx.texts.__setitem__(u.reg_read(UC_ARM_REG_R1), 'text'), fx.ret(0)))
        hook(0x1045F732, lambda: fx.ret(0))

        def move(step):
            # The stock list: the cursor moves one row and the window follows it (no wrap here).
            page = u.reg_read(UC_ARM_REG_R0)
            cursor, first = struct.unpack('<2H', u.mem_read(page + 22, 4))
            total, shown = struct.unpack('<2H', u.mem_read(struct.unpack('<I', u.mem_read(page + 40, 4))[0] + 20, 4))
            row = min(max(cursor + first + step, 0), total - 1)
            first = min(max(first, row - shown + 1), row)
            u.mem_write(page + 22, struct.pack('<2H', row - first, first))
            fx.log.append(('move', step))
            fx.ret(0)
        hook(0x1045FA64, lambda: move(-1))
        hook(0x1045FA70, lambda: move(1))
        hook(0x1045D54C, lambda: (fx.log.append(('focus', u.reg_read(UC_ARM_REG_R1))), fx.ret(0)))
        hook(0x10453FAC, lambda: (fx.log.append('redraw'), fx.ret(0)))
        hook(self.framework['page_return'], lambda: (fx.log.append('return'), fx.ret(0)))
        return fx

    def page(self, fx):
        return fx.state + self.control['page_offset']

    def window(self, fx):
        cursor, first = struct.unpack('<2H', fx.u.mem_read(self.page(fx) + 22, 4))
        return cursor, first

    def rows(self, fx):
        """The eight rows on screen: (label, mark) from the slots of rows first..first+7."""
        first = self.window(fx)[1]
        return [(fx.texts[pl.ROW_SLOTS[r][0]], fx.texts[pl.ROW_SLOTS[r][1]]) for r in range(first, first + 8)]

    def slot(self, fx):
        return fx.word(self.control['state_offset'])

    def act(self, fx, row):
        first = min(self.window(fx)[1], row)
        fx.u.mem_write(self.page(fx) + 22, struct.pack('<2H', row - first, first))
        fx.log = []
        return fx.call(self.fn['plut_action'], (self.page(fx),))

    def test_slots_on_screen_differ(self):
        for first in range(len(pl.ROW_SLOTS) - 7):
            shown = [slot for row in pl.ROW_SLOTS[first:first + 8] for slot in row]
            self.assertEqual(len(set(shown)), 16)
        self.assertNotIn(287, [slot for row in pl.ROW_SLOTS for slot in row])   # the i menu's LUT title

    def test_list_sized_to_the_card_and_scrolls(self):
        fx = self.fixture()
        fx.call(self.fn['plut_open'])
        page, header = self.page(fx), fx.state + self.control['state_offset'] + pl.HEADER
        self.assertEqual(struct.unpack('<I', fx.u.mem_read(page + 40, 4))[0], header)
        self.assertEqual(struct.unpack('<2H', fx.u.mem_read(header + 20, 4)), (11, 8))   # 11 rows, 8 a screen
        self.assertEqual(self.window(fx), (0, 0))
        self.assertEqual(self.rows(fx), [('OFF', '*'), ('01 FILM 1', ''), ('02 FILM 2', ''), ('05 FILM 5', ''),
                                         ('07 FILM 7', ''), ('09 FILM 9', ''), ('10 FILM 10', ''), ('11 FILM 11', '')])
        for _ in range(8):                               # down past the last row on screen
            fx.call(self.fn['plut_down'], (page,))
        self.assertEqual(self.window(fx), (7, 1))
        self.assertEqual(self.rows(fx)[-1], ('12 FILM 12', ''))
        self.assertEqual(self.rows(fx)[0], ('01 FILM 1', ''))
        for _ in range(9):
            fx.call(self.fn['plut_up'], (page,))
        self.assertEqual(self.window(fx), (0, 0))
        self.assertEqual(self.rows(fx)[0], ('OFF', '*'))

    def test_choose_and_reopen(self):
        files = {}
        fx = self.fixture(files)
        fx.call(self.fn['plut_open'])
        self.act(fx, 10)                                # 16 FILM 16
        self.assertEqual((self.slot(fx), fx.log), (16, [('preview', 16), 'return']))
        self.assertTrue(files)
        self.act(fx, 11)                                # past the list: nothing chosen
        self.assertEqual(self.slot(fx), 16)
        # Reopened: on the 8-row screen holding LUT 16 (first=8, cursor=2), focused and marked.
        fx.log = []
        fx.call(self.fn['plut_open'])
        self.assertEqual(self.window(fx), (2, 8))
        self.assertEqual(self.rows(fx)[:3], [('12 FILM 12', ''), ('14 FILM 14', ''), ('16 FILM 16', '*')])
        self.assertEqual(self.rows(fx)[3:], [('', '')] * 5)
        self.assertEqual(fx.log[-1][0], 'focus')
        self.act(fx, 0)                                 # back to OFF
        self.assertEqual((self.slot(fx), fx.log), (0, [('preview', 0), 'return']))


if __name__ == '__main__':
    unittest.main()
