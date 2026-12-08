"""The extension menu's Photo LUT page as a choice list (photo/photo_lut_ui.py).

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

ON_CARD = (2, 5, 9, 10, 11, 12, 14)          # slots with a LUT file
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
        hook(0x1045D54C, lambda: (fx.log.append(('focus', u.reg_read(UC_ARM_REG_R1))), fx.ret(0)))
        hook(self.framework['page_return'], lambda: (fx.log.append('return'), fx.ret(0)))
        return fx

    def rows(self, fx):
        return [(fx.texts[label], fx.texts[mark]) for label, mark in zip(pl.CHOICE_LABEL_SLOTS, pl.CHOICE_MARK_SLOTS)]

    def slot(self, fx):
        return fx.word(self.control['state_offset'])

    def act(self, fx, row):
        fx.u.mem_write(PAGE_OBJECT + 22, struct.pack('<2H', row, 0))
        fx.log = []
        return fx.call(self.fn['plut_action'], (PAGE_OBJECT,))

    def down(self, fx):
        """Down on the last row (Strength) shows the next page of LUTs (badbc8d)."""
        fx.u.mem_write(PAGE_OBJECT + 22, struct.pack('<2H', pl.NEXT_ROW, 0))
        fx.log = []
        return fx.call(self.fn['plut_down'], (PAGE_OBJECT,))

    def test_list_and_pages(self):
        fx = self.fixture()
        fx.call(self.fn['plut_open'])
        self.assertEqual(self.rows(fx), [('OFF', '*'), ('02 FILM 2', ''), ('05 FILM 5', ''), ('09 FILM 9', ''),
                                         ('10 FILM 10', ''), ('11 FILM 11', ''), ('12 FILM 12', '')])
        self.assertEqual(fx.texts[pl.NEXT_VALUE_SLOT], '100% 1/2')     # Strength row: strength and page
        self.down(fx)
        self.assertEqual(self.rows(fx), [('14 FILM 14', '')] + [('', '')] * 6)
        self.assertEqual(fx.texts[pl.NEXT_VALUE_SLOT], '100% 2/2')
        self.assertEqual(fx.log, [('focus', fx.log[-1][1])])           # row 0 of the new page
        self.down(fx)                                   # wraps to the first page
        self.assertEqual(fx.texts[pl.NEXT_VALUE_SLOT], '100% 1/2')
        # OK on the Strength row steps 100% -> 75% -> 50% -> 25% -> 100%.
        for shown in ('75%', '50%', '25%', '100%'):
            self.act(fx, pl.NEXT_ROW)
            self.assertEqual(fx.texts[pl.NEXT_VALUE_SLOT], f'{shown} 1/2')

    def test_choose_and_reopen(self):
        files = {}
        fx = self.fixture(files)
        fx.call(self.fn['plut_open'])
        self.down(fx)
        self.act(fx, 0)                                 # 14 FILM 14
        self.assertEqual((self.slot(fx), fx.log), (14, [('preview', 14), 'return']))
        self.assertTrue(files)
        self.act(fx, 3)                                 # an empty row: nothing chosen
        self.assertEqual(self.slot(fx), 14)
        # Reopened: the page holding LUT 14, its row focused and marked.
        fx.log = []
        fx.call(self.fn['plut_open'])
        self.assertEqual(self.rows(fx)[0], ('14 FILM 14', '*'))
        ids = [fx.log[-1][1]]
        # Back to OFF.
        self.down(fx)
        self.act(fx, 0)
        self.assertEqual((self.slot(fx), fx.log), (0, [('preview', 0), 'return']))
        self.assertTrue(ids[0])


if __name__ == '__main__':
    unittest.main()
