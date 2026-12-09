"""fn-zebra (experimental): "Highlight display" as a Fn1 / Fn2 function in the stock
f2 lists. Presets and tables, an offline run of both Fn press handlers stock against
patched, and the stock-list choice end to end (Unicorn, optional). The list drawing,
keys and f2 overview are checked in QEMU (tools/probe_fn_list_qemu.py,
tools/probe_fn_row_qemu.py).

A press is taken only in photo mode, with the stock function of that button None
and the record naming that button; then the zebra switch flips, 0x1182 is nudged
like the zebra page does, the switch is saved and the handler returns 0 without any
stock call. Every other case must make the same calls with the same arguments and
return the same value as the unmodified handler.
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
        self.assertIn('photo-zebra', FULL_FEATURES)
        self.assertEqual(resolve_presets('fn-zebra')[1], ['photo-zebra'])
        self.assertEqual(resolve_presets(['full', 'fn-zebra'])[1], resolve_presets('full')[1])

    def test_the_choice_lives_in_the_stock_lists_not_in_the_extension_menu(self):
        from z30_extensions.features.menu.framework import CATEGORIES
        self.assertFalse(any('fnkey' in members for _, _, members in CATEGORIES))

    def test_slots_are_owned_and_rows_fit(self):
        from z30_extensions.features.menu.slots import BLOCKS, STOCK_SLOTS
        slots = ([fz.TITLE_SLOT, fz.ROOT_SLOT, fz.CURRENT_SLOT] + list(range(fz.LABEL_SLOT, fz.LABEL_SLOT + fz.ROWS))
                 + list(range(fz.MARK_SLOT, fz.MARK_SLOT + fz.ROWS)))
        owned = {s for name in ('fnkey', 'fnkey2', 'fnkey3', 'fnkey4')
                 for base, size in [BLOCKS[name]] for s in range(base, base + size)}
        self.assertEqual(sorted(slots), sorted(owned))
        self.assertFalse(STOCK_SLOTS & owned)


class Image:
    """Reads a composed image by runtime address (scatter RAM maps back to its source)."""

    def __init__(self, data):
        self.data = data

    def read(self, address, size):
        source, destination, length, _ = SCATTER
        if destination <= address < destination + length:
            address = source + address - destination
        return self.data[address - BASE:address - BASE + size]

    def words(self, address, count):
        return struct.unpack(f'<{count}I', self.read(address, count * 4))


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
        feature = self.report['features']['fn_zebra']
        self.assertEqual([h['site'] for h in feature['handlers']], ['0x1036938c', '0x103693ee'])
        self.assertFalse(feature['stock_setting_written'])

    def test_tables(self):
        im = Image(self.image)
        feature = self.report['features']['fn_zebra']
        ids = [int(r['control_id'], 16) for r in feature['rows']]
        for b, ident, row in zip(fz.BUTTONS, ids, feature['rows']):
            obj = im.words(0xC1832D24 + b['page'] * 44, 11)
            header = im.words(obj[10], 7)
            self.assertEqual(header[5] & 0xFFFF, 43)
            control = struct.unpack('<7I', im.read(header[3] + 42 * 28, 28))
            self.assertEqual((control[0], control[5], control[6]), (fz.HIGHLIGHT_TEXT, fz.HIGHLIGHT_ICON, ident))
            info = int(row['info'], 16)
            self.assertEqual(im.read(info, 42 * 20), im.read(b['info'], 42 * 20))
            self.assertEqual(struct.unpack('<2H', im.read(info + 42 * 20 + 16, 4))[0], fz.NEW_SCREEN)
        steps1 = int(feature['steps'], 16)
        steps2 = int(feature['steps_fn2'], 16)
        row = lambda tbl, base, i: struct.unpack('<Hhh', im.read(tbl + base + i * 6, 6))
        for tbl, base, ident in ((steps1, 0, ids[0]), (steps2, fz.STOCK_ROWS * 6, ids[1])):
            self.assertEqual(row(tbl, base, 41)[1:], (-1, 1))     # None: down to the new row
            self.assertEqual(row(tbl, base, 42), (ident, -1, 2))  # new row: up to None, down wraps to row 1
            self.assertEqual(row(tbl, base, 1)[1:], (-2, 1))      # row 1: up wraps to the new row
        names = int(feature['names'], 16)
        self.assertEqual(struct.unpack('<3I', im.read(names + 47 * 12, 12)),
                         (fz.PSEUDO, fz.HIGHLIGHT_TEXT, fz.HIGHLIGHT_ICON))
        for screens in feature['screens']:
            self.assertEqual([struct.unpack('<2I', im.read(int(screens, 16) + i * 8, 8)) for i in range(7)],
                             [(i, 7 * i) for i in range(7)])

    def test_every_case_matches_stock_or_is_taken(self):
        taken = passed = 0
        for handler, mode, function, choice, zebra, highlight in itertools.product(
                fz.BUTTONS, (0, 1), (0, 1, 9, 0x19, 0x4D), (None, 0, 1, 2, 3), (None, 0, 1), (0, 1, 2, 5)):
            button = handler['button']
            photo_key, movie_key = handler['key'], handler['key'] + 0x2F
            for action in ((0x0B, 0xB0) if button == 1 else (0x28, 0xB1)):
                settings = {photo_key: function, movie_key: function, 0x1182: highlight,
                            photo_key + 1: 2, movie_key + 1: 2}
                case = (handler['press'], action, mode, settings, choice, zebra)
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

    def test_choose_in_the_stock_list_press_restart_and_clear(self):
        files, properties = {}, {0x1144: 9, 0x1141: 9, 0x1182: 1}
        fixture = self.fixture(files, properties)
        feature = self.report['features']['fn_zebra']
        shadow = int(feature['functions']['fn_key_shadow'], 16)
        record = self.report['features']['fn_zebra_control']['state_offset']
        zebra = self.report['features']['photo_zebra_control']['state_offset']
        # OK on the new Fn2 row: the stock None row runs (Fn2 -> 0), then the record and its file.
        from z30_extensions.host.config import CFG_CAMERA_PATH, unpack_config
        fixture.call(int(feature['rows'][1]['choose'], 16))
        self.assertEqual((properties[0x1144], fixture.word(record)), (0, 2))
        self.assertIn(CFG_CAMERA_PATH, files)
        self.assertIn(fz.MAGIC, unpack_config(files[CFG_CAMERA_PATH]))
        self.assertEqual((fixture.call(shadow, (0x1144,)), fixture.call(shadow, (0x1141,))), (fz.PSEUDO, 0))
        # Fn2 press in photo mode: taken, the switch flips and is saved, 0x1182 ends as it was.
        fixture.u.mem_write(fz.MODE + 0x44, b'\0')
        self.assertEqual(fixture.call(fz.BUTTONS[1]['press'], (0x28,)), 0)
        self.assertEqual(fixture.word(zebra), 1)
        recs = unpack_config(files[CFG_CAMERA_PATH])
        self.assertIn(fz.MAGIC, recs)
        self.assertIn(0x315A4C57, recs)  # WLZ1 (photo-zebra)
        self.assertEqual(properties[0x1182], 1)
        # Fn1 has a stock function: the press goes to the stock handler and the switch stays.
        # (0x1036925E reads the setting through the modelled store; 9 asks for the timer reset.)
        fixture.call(fz.BUTTONS[0]['press'], (0x0B,))
        self.assertEqual(fixture.word(zebra), 1)
        self.assertEqual(fixture.stock_calls, [0x10368402])
        # A fresh boot restores both on the first press.
        props = dict(properties)
        again = self.fixture(dict(files), props)
        self.assertEqual((again.word(record), again.word(zebra)), (2, 1))
        again.u.mem_write(fz.MODE + 0x44, b'\0')
        self.assertEqual(again.call(fz.BUTTONS[1]['press'], (0x28,)), 0)
        self.assertEqual(again.word(zebra), 0)
        # A stock function chosen for Fn2 (its AF-ON row, 0x103D92F8) clears the record and its file.
        saved = dict(again.files)
        again.call(0x103D92F8)
        self.assertEqual((props[0x1144], again.word(record), again.call(shadow, (0x1144,))), (9, 0, 0))
        self.assertNotEqual(again.files[CFG_CAMERA_PATH], saved[CFG_CAMERA_PATH])
        third = self.fixture(dict(again.files), {0x1144: 0, 0x1141: 9, 0x1182: 1})
        self.assertEqual(third.word(record), 0)

    def test_fn_hold_dial_cycles_lut_and_refreshes_preview(self):
        from z30_extensions.features.photo import photo_lut as pl
        from z30_extensions.host.photo_lut import MIPU_BLOCK_BYTES, MIPU_BLOCK_OFFSET, MIPU_MAGIC, YF4_HEADER_BYTES, YF4_MAGIC
        hdr = bytearray(YF4_HEADER_BYTES)
        struct.pack_into('<4I', hdr, 0, YF4_MAGIC, 1, YF4_HEADER_BYTES, 64 * 1024 * 1024)
        hdr[48:48 + 12] = b'Fuji Velvia\0'
        struct.pack_into('<I', hdr, MIPU_BLOCK_OFFSET, MIPU_MAGIC)
        files = {'A:\\Z30\\LUT\\LUT02.YF4': bytes(hdr)}
        properties = {0x1144: 9, 0x1141: 9}
        fixture = self.fixture(files, properties)
        fixture.map(0x20146000, 0x1000)   # DISP1 overlay regs
        fixture.map(0xC18EB000, 0x1000)   # MS_CLOCK (0xC18EB098)
        fixture.map(fz.FN1_HOLD_ADDR & ~0xFFF, 0x1000)  # live key-hold struct (0xC200A7A0)
        vram_color, vram_alpha = 0xCE000000, 0xCE100000
        fixture.map(vram_color, 0x100000)
        fixture.map(vram_alpha, 0x80000)
        fixture.u.mem_write(pl.LCD_OVERLAY_EN, struct.pack('<I', 1))
        fixture.u.mem_write(pl.LCD_COLOR_STRIDE, struct.pack('<I', 0x5A0))
        fixture.u.mem_write(pl.LCD_ALPHA_STRIDE, struct.pack('<I', 0x2D0))
        fixture.u.mem_write(pl.LCD_COLOR_ADDR, struct.pack('<I', vram_color))
        fixture.u.mem_write(pl.LCD_ALPHA_ADDR, struct.pack('<I', vram_alpha))
        fixture.u.mem_write(pl.MS_CLOCK, struct.pack('<I', 5000))
        lv_calls, raw_fds = [], {}
        def raw_open(u, a, s, d):
            from unicorn.arm_const import UC_ARM_REG_R0
            p = bytes(u.mem_read(u.reg_read(UC_ARM_REG_R0), 32)).split(b'\0')[0].decode()
            if p in files:
                raw_fds[9] = files[p]
                fixture.ret(9)
            else:
                fixture.ret(0xFFFFFFFF)
        def raw_read(u, a, s, d):
            from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3
            fd, buf, n, got = (u.reg_read(r) for r in (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
            data = raw_fds[fd][:n]
            u.mem_write(buf, data)
            u.mem_write(got, struct.pack('<I', len(data)))
            fixture.ret(0)
        fixture.u.hook_add(UC_HOOK_CODE, raw_open, begin=pl.FS_OPEN, end=pl.FS_OPEN)
        fixture.u.hook_add(UC_HOOK_CODE, raw_read, begin=pl.FS_READ, end=pl.FS_READ)
        fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: fixture.ret(0), begin=pl.FS_CLOSE, end=pl.FS_CLOSE)
        fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: fixture.ret(0), begin=fz.UI_STATE_FN, end=fz.UI_STATE_FN)
        vg_calls = []
        fixture.map(pl.VG_TARGET & ~0xFFF, 0x1000)
        fixture.map(pl.VG_VIEW_KIND & ~0xFFF, 0x1000)
        fixture.map(pl.VG_UI_PHASE & ~0xFFF, 0x1000)
        fixture.u.mem_write(pl.VG_TARGET, bytes([pl.VG_OSD_TARGET]))
        fixture.u.mem_write(pl.VG_VIEW_KIND, bytes([0]))
        fixture.u.mem_write(pl.VG_UI_PHASE, bytes([1]))
        fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: (vg_calls.append('image'), fixture.ret(0)), begin=pl.VG_IMAGE, end=pl.VG_IMAGE)
        fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: (vg_calls.append('rect'), fixture.ret(0)), begin=pl.VG_RECT, end=pl.VG_RECT)
        fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: fixture.ret(0x2001), begin=pl.VG_GETI, end=pl.VG_GETI)
        fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: fixture.ret(0), begin=pl.VG_SETI, end=pl.VG_SETI)
        fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: fixture.ret(0), begin=pl.CACHE_CLEAN_INVALIDATE, end=pl.CACHE_CLEAN_INVALIDATE)
        fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: fixture.ret(0), begin=pl.CACHE_CLEAN, end=pl.CACHE_CLEAN)
        fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: fixture.ret(0), begin=pl.RTOS_SLEEP, end=pl.RTOS_SLEEP)
        fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: fixture.ret(1), begin=0x1044FC20, end=0x1044FC20)
        fixture.u.hook_add(UC_HOOK_CODE, lambda u, a, s, d: fixture.ret(0), begin=fz.KEY_MAP_FN, end=fz.KEY_MAP_FN)
        properties[pl.PICTURE_CONTROL_KEY] = 1
        orig_set_hook = None

        feature = self.report['features']['fn_zebra']
        plut_row_fn2 = next(r for r in feature['rows'] if r['key'] == 'plut' and r['button'] == 'Fn2')
        shadow = int(feature['functions']['fn_key_shadow'], 16)
        plut_state = self.report['features']['photo_lut_control']['state_offset']
        def ram(name):
            # v105 flash builds: photo_lut's buffers are in the menu block (photo_lut.ram_layout).
            control = self.report['features']['photo_lut_control']
            if control.get('ram_offset') is None:
                return int(self.report['features']['photo_lut'][name], 16)
            block = struct.unpack('<I', fixture.u.mem_read(pl.MENU_BLOCK_CELL, 4))[0]
            offset = control['ram_offset'] + pl.ram_layout()[0][name]
            if name == 'hud_pixels':
                return (block + offset + 255) & ~255
            return block + offset
        mipu_buf = None  # read after the menu block exists
        hud_tick = int(self.report['features']['photo_lut']['hud_tick'], 16)

        # Assign Fn2 -> Photo LUT in f2 list.
        fixture.call(int(plut_row_fn2['choose'], 16))
        self.assertEqual(properties[0x1144], 0)
        self.assertEqual(fixture.call(shadow, (0x1144,)), fz.PLUT_PSEUDO)
        # The camera has been up for 5 s: the first hud_tick (IMU task, BOOT_LOAD_AFTER_MS) has
        # filled the slot cache, so the UI paths below never scan the card.
        fixture.call(hud_tick)
        self.assertEqual(vg_calls, [])
        # Hold Fn2 + main dial forward (0x46) in photo live view -> switches OFF -> slot 2, updates MP01 + LV refresh + draws HUD.
        fixture.u.mem_write(fz.MODE + 0x44, b'\0')
        fixture.u.mem_write(fz.FN2_HOLD_ADDR, struct.pack('<H', fz.FN_HOLD_MASK))
        self.assertEqual(fixture.call(fz.ACTION_FILTER, (0x46,)), 0)
        self.assertEqual(fixture.word(plut_state), 2)
        mipu_buf = ram('mipu_buf')
        self.assertEqual(bytes(fixture.u.mem_read(mipu_buf, 4)), struct.pack('<I', MIPU_MAGIC))
        self.assertEqual(properties[pl.PICTURE_CONTROL_KEY], 1)
        # OpenVG HUD pill was rendered into 256B-aligned RGBA8888 hud_pixels, drawn by VG_IMAGE, and erased after 3000 ms.
        hud_pixels = ram('hud_pixels')
        hud_state = ram('hud_state')
        self.assertEqual(hud_pixels % 256, 0)
        self.assertEqual(struct.unpack('<I', fixture.u.mem_read(hud_state, 4))[0], pl.HUD_SHOWING)
        self.assertTrue(any(fixture.u.mem_read(hud_pixels, 256)))
        # Direct builds: hud_tick first loads the boot LUT preview once (e83b416) and draws
        # nothing before that; this camera has been up for a while, so that is done.
        fixture.u.mem_write(hud_state + 8, struct.pack('<I', 1))
        fixture.call(hud_tick)
        self.assertEqual(vg_calls, ['image'])
        fixture.u.mem_write(pl.MS_CLOCK, struct.pack('<I', 8500))
        fixture.call(hud_tick)
        self.assertEqual(vg_calls, ['image', 'rect'])
        self.assertEqual(struct.unpack('<I', fixture.u.mem_read(hud_state, 4))[0], pl.HUD_IDLE)
        # Hold Fn2 + main dial backward (0x45) -> switches slot 2 -> OFF, clears MP01 + LV refresh.
        lv_calls.clear()
        self.assertEqual(fixture.call(fz.ACTION_FILTER, (0x45,)), 0)
        self.assertEqual(fixture.word(plut_state), 0)
        self.assertEqual(bytes(fixture.u.mem_read(mipu_buf, 4)), b'\0\0\0\0')
        self.assertEqual(properties[pl.PICTURE_CONTROL_KEY], 1)
        # Release Fn2 + main dial forward (0x46) -> passes through to stock (returns 1 from resume stub).
        lv_calls.clear()
        fixture.u.mem_write(fz.FN2_HOLD_ADDR, struct.pack('<H', 0))
        self.assertEqual(fixture.call(fz.ACTION_FILTER, (0x46,)), 1)
        self.assertEqual(fixture.call(fz.DIAL_MAP_FN, (0x46, 0)), 1)
        self.assertEqual(fixture.word(plut_state), 0)
        self.assertEqual(lv_calls, [])
        # Hold Fn2 + main dial forward through multi-key mapper DIAL_MAP_FN (0x103063D0) -> returns 0xBB and switches LUT.
        fixture.u.mem_write(fz.FN2_HOLD_ADDR, struct.pack('<H', fz.FN_HOLD_MASK))
        self.assertEqual(fixture.call(fz.DIAL_MAP_FN, (0x46, 0)), 0xBB)
        self.assertEqual(fixture.word(plut_state), 2)
        self.assertEqual(properties[pl.PICTURE_CONTROL_KEY], 1)


if __name__ == '__main__':
    unittest.main()
