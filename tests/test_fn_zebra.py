"""Fn zebra key (fn-zebra, experimental): presets, page registration and an offline
run of both Fn press handlers, stock against patched (Unicorn, optional).

A press is taken only in photo mode, with the stock function of that button None
and the extension page set to that button; then the zebra switch flips, 0x1182 is
nudged like the zebra page does, the switch is saved and the handler returns 0
without any stock call. Every other case must make the same calls with the same
arguments and return the same value as the unmodified handler.
"""
import itertools
import struct
import unittest
from pathlib import Path

from z30_extensions.build import build, resolve_presets, FULL_FEATURES
from z30_extensions.features.photo import fn_zebra as fz
from z30_extensions.platform.z30_120 import BASE, SCATTER

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5,
                                   UC_ARM_REG_R6, UC_ARM_REG_SP, UC_ARM_REG_PC, UC_ARM_REG_LR,
                                   UC_ARM_REG_CPSR)
except ImportError:  # pragma: no cover
    Uc = None


class PresetTest(unittest.TestCase):
    def test_experimental_and_brings_photo_zebra(self):
        self.assertNotIn('fn-zebra', FULL_FEATURES)
        self.assertIn('fn-zebra', resolve_presets(['full', 'fn-zebra'])[1])
        self.assertEqual(resolve_presets('fn-zebra')[1], ['photo-zebra', 'fn-zebra'])

    def test_page_sits_in_the_photo_category(self):
        from z30_extensions.features.menu.framework import CATEGORIES
        self.assertIn('fnkey', dict((key, members) for key, _, members in CATEGORIES)['photo'])

    def test_slots_are_owned_and_rows_fit(self):
        from z30_extensions.features.menu.slots import BLOCKS, STOCK_SLOTS
        slots = ([fz.TITLE_SLOT, fz.ROOT_SLOT, fz.CURRENT_SLOT] + list(range(fz.LABEL_SLOT, fz.LABEL_SLOT + fz.ROWS))
                 + list(range(fz.MARK_SLOT, fz.MARK_SLOT + fz.ROWS)))
        owned = {s for name in ('fnkey', 'fnkey2', 'fnkey3', 'fnkey4')
                 for base, size in [BLOCKS[name]] for s in range(base, base + size)}
        self.assertEqual(sorted(slots), sorted(owned))
        self.assertFalse(STOCK_SLOTS & owned)


GET, SET = fz.GET, fz.SET
STUBS = {0x1036845A: 'zoom', 0x10368B6E: 'fn4d', 0x10368402: 'timer'}
STOP, STACK = 0x30000000, 0x2000F000


class Machine:
    """One image in Unicorn with the settings store and the callees modelled."""

    def __init__(self, image, services=()):
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(BASE, (len(image) + 0xFFFF) & ~0xFFFF)
        uc.mem_write(BASE, image)
        uc.mem_map(0xC1800000, 0x900000)
        source, destination, size, _ = SCATTER
        uc.mem_write(destination, image[source - BASE:source - BASE + size])
        uc.mem_map(0x20000000, 0x10000)
        uc.mem_map(STOP, 0x1000)
        self.services = dict(services)
        self.stubs = {GET: 'get', SET: 'set', **STUBS, **{a: n for n, a in self.services.items()}}
        uc.hook_add(UC_HOOK_CODE, self.hook)

    def hook(self, uc, address, size, _):
        if address == STOP:
            uc.emu_stop()
            return
        name = self.stubs.get(address)
        if name is None:
            return
        r0, r1 = uc.reg_read(UC_ARM_REG_R0), uc.reg_read(UC_ARM_REG_R1)
        result = 0
        if name == 'get':
            result = self.settings.get(r0, 0)
        elif name == 'set':
            self.settings[r0] = r1
            self.calls.append(('set', r0, r1))
        elif name in ('fnkey_get', 'zebra_get'):
            result = self.cells[name]
        elif name == 'ensure':
            self.calls.append(('ensure',))
            result = 0x20008000
        elif name == 'zebra_save':
            self.calls.append(('save', struct.unpack('<I', uc.mem_read(0x20004000, 4))[0]))
            result = 1
        else:
            self.calls.append((name, r0, r1))
            result = 0x77
        uc.reg_write(UC_ARM_REG_R0, result)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def run(self, entry, action, mode, settings, choice, zebra):
        uc = self.uc
        self.settings, self.calls = dict(settings), []
        uc.mem_write(fz.MODE + 0x44, bytes([mode]))
        # fnkey state at 0x20004100, zebra switch at 0x20004000; None models no state block.
        self.cells = dict(fnkey_get=0 if choice is None else 0x20004100,
                          zebra_get=0 if zebra is None else 0x20004000)
        uc.mem_write(0x20004100, struct.pack('<I', choice or 0))
        uc.mem_write(0x20004000, struct.pack('<I', zebra or 0))
        uc.reg_write(UC_ARM_REG_CPSR, 0x30)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        for reg, value in ((UC_ARM_REG_R1, 0x1111), (UC_ARM_REG_R2, 0x2222), (UC_ARM_REG_R3, 0x3333),
                           (UC_ARM_REG_R4, 0x4444), (UC_ARM_REG_R5, 0x5555), (UC_ARM_REG_R6, 0x6666)):
            uc.reg_write(reg, value)
        uc.reg_write(UC_ARM_REG_R0, action)
        uc.emu_start(entry | 1, STOP, count=5000)
        if uc.reg_read(UC_ARM_REG_PC) != STOP or uc.reg_read(UC_ARM_REG_SP) != STACK:
            raise AssertionError('Handler did not return with a balanced stack')
        saved = tuple(uc.reg_read(r) for r in (UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R6))
        if saved != (0x4444, 0x5555, 0x6666):
            raise AssertionError('Callee-saved registers changed')
        return uc.reg_read(UC_ARM_REG_R0), self.calls, struct.unpack('<I', uc.mem_read(0x20004000, 4))[0]


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class HandlerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['photo-zebra', 'fn-zebra'])
        features = cls.report['features']
        services = {name: int(features[table]['functions'][name], 16) & ~1 for table, name in (
            ('menu_framework', 'ensure'), ('fn_zebra_control', 'fnkey_get'),
            ('photo_zebra_control', 'zebra_get'), ('photo_zebra_control', 'zebra_save'))}
        cls.original = Machine(cls.stock)
        cls.patched = Machine(cls.image, services)

    def test_report(self):
        handlers = self.report['features']['fn_zebra']['handlers']
        self.assertEqual([h['site'] for h in handlers], ['0x1036938c', '0x103693ee'])
        self.assertFalse(self.report['features']['fn_zebra']['stock_setting_written'])

    def test_every_case_matches_stock_or_is_taken(self):
        taken = passed = 0
        for handler, mode, function, choice, zebra, highlight in itertools.product(
                fz.HANDLERS, (0, 1), (0, 1, 9, 0x19, 0x4D), (None, 0, 1, 2, 3), (None, 0, 1), (0, 1, 2, 5)):
            button = handler['button']
            photo_key, movie_key = handler['keys']
            for action in ((0x0B, 0xB0) if button == 1 else (0x28, 0xB1)):
                settings = {photo_key: function, movie_key: function, 0x1182: highlight,
                            photo_key + 1: 2, movie_key + 1: 2}
                case = (handler['site'], action, mode, settings, choice, zebra)
                result, calls, switch = self.patched.run(*case)
                if mode == 0 and function == 0 and choice == button:
                    expected_calls = [('ensure',)]
                    if zebra is not None:
                        flipped = 1 if zebra == 0 else 0
                        if highlight <= 2:
                            expected_calls += [('set', 0x1182, 1 if highlight == 0 else 0), ('set', 0x1182, highlight)]
                        expected_calls.append(('save', flipped))
                        self.assertEqual(switch, flipped)
                    self.assertEqual((result, calls), (0, expected_calls), case)
                    taken += 1
                else:
                    stock_result, stock_calls, _ = self.original.run(*case)
                    self.assertEqual((result, [c for c in calls if c[0] != 'ensure']),
                                     (stock_result, stock_calls), case)
                    self.assertEqual(switch, zebra or 0, case)
                    passed += 1
        self.assertGreater(taken, 0)
        self.assertGreater(passed, taken)


@unittest.skipUnless(Uc and SOURCE.exists(), 'needs unicorn and Z_30_0120.bin')
class EndToEndTest(unittest.TestCase):
    """Real framework, page, hook and save code; only file I/O and the settings store modelled."""

    @classmethod
    def setUpClass(cls):
        import sys
        sys.path.insert(0, str(ROOT / 'tools'))
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['full', 'fn-zebra'], menu_tab=True)

    def fixture(self, files, properties):
        from verify_sound_settings import Fixture
        fixture = Fixture(self.stock, self.image, self.report, files, properties=properties)
        fixture.map(fz.MODE, 0x48)
        # Native page navigation, focus and redraw are UI frontiers (as in verify_menu_categories).
        labels = int(self.report['features']['menu_framework']['functions']['labels'], 16) & ~1
        for address in (labels, 0x1045F732, 0x1045F74C, 0x1045D54C, 0x10453FAC):
            fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: fixture.ret(0), begin=address, end=address)
        # Callees of the stock Fn handler (compared against stock in HandlerTest).
        fixture.stock_calls = []
        def stock_callee(u, address, size, data):
            fixture.stock_calls.append(address)
            fixture.ret(0)
        for address in STUBS:
            fixture.u.hook_add(UC_HOOK_CODE, stock_callee, begin=address, end=address)
        return fixture

    def test_choose_fn2_then_press_toggles_and_both_settings_survive_a_restart(self):
        files, properties = {}, {0x1144: 0, 0x1141: 9, 0x1182: 1}
        fixture = self.fixture(files, properties)
        framework = self.report['features']['menu_framework']
        page = fixture.state + framework['page_offsets'][str(fz.PAGE_INDEX)]
        fixture.u.mem_write(page + 22, struct.pack('<2H', 2, 0))   # row 2: Fn2
        # OK on a feature-page row goes through the framework's route hook (page, event).
        fixture.call(int(framework['functions']['route'], 16), (page, 0x25B))
        self.assertIn('A:\\WL-FNKEY.CFG', files)
        zebra = self.report['features']['photo_zebra_control']['state_offset']
        self.assertEqual(fixture.word(zebra), 0)
        # Fn2 press in photo mode: taken, the switch flips and is saved, 0x1182 ends as it was.
        fixture.u.mem_write(fz.MODE + 0x44, b'\0')
        self.assertEqual(fixture.call(fz.HANDLERS[1]['site'], (0x28,)), 0)
        self.assertEqual(fixture.word(zebra), 1)
        self.assertIn('A:\\WL-ZEBRA.CFG', files)
        self.assertEqual(properties[0x1182], 1)
        # Fn1 has a stock function: the press goes to the stock handler and the switch stays.
        # (0x1036925E reads the setting through the modelled store; 9 asks for the timer reset.)
        fixture.call(fz.HANDLERS[0]['site'], (0x0B,))
        self.assertEqual(fixture.word(zebra), 1)
        self.assertEqual(fixture.stock_calls, [0x10368402])
        # A fresh boot restores both choices on the first press.
        again = self.fixture(dict(files), dict(properties))
        state = again.state
        self.assertEqual(again.word(self.report['features']['fn_zebra_control']['state_offset']), 2)
        self.assertEqual(again.word(zebra), 1)
        again.u.mem_write(fz.MODE + 0x44, b'\0')
        self.assertEqual(again.call(fz.HANDLERS[1]['site'], (0x28,)), 0)
        self.assertEqual((again.state, again.word(zebra)), (state, 0))


if __name__ == '__main__':
    unittest.main()
