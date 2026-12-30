# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Run the built photo LV hook and stock timing math, stopping before hardware I/O."""
import json
import os
from pathlib import Path
import struct
import sys
import unittest

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_SP, UC_ARM_REG_PC
except ImportError:
    Uc = None

from z30_extensions.build import build, resolve_presets
from z30_extensions.features.liveview import starlight as star
from z30_extensions.features.liveview.custom_disp import HIST_DRAW_SITE, HIST_DRAW_CONTINUE
from z30_extensions.features.menu.layout import MAGIC, STATE_ANCHOR
from z30_extensions.features.photo import fn_zebra as fn
from z30_extensions.platform.z30_120 import BASE

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
EG = os.environ.get('Z30_STOCK_EG')
HEAP, STACK = 0xC2100000, 0xC2300000
END = 0x10117CEC  # before native device submission
STOP = 0x10000010
TRACE = ROOT / 'build/research/slow-p0.jsonl'


class PresetTest(unittest.TestCase):
    def test_in_full(self):
        self.assertIn('starlight', resolve_presets('full')[1])
        with self.assertRaisesRegex(ValueError, 'same timing hook'):
            build(b'', 'starlight', slow_preview=True)


@unittest.skipUnless(Uc and (EG or SOURCE.exists()), 'requires Unicorn and Z30 C 1.20')
class StarlightTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        cls.stock = Path(EG).read_bytes() if EG else extract_eg(SOURCE.read_bytes())
        cls.image, report = build(cls.stock, ['full', 'starlight'],
                                  menu_tab=True)
        cls.features = report['features']
        cls.star = cls.features['starlight']
        cls.slot = HEAP + cls.star['state_offset']
        cls.f = {k: int(v, 16) for k, v in cls.star['functions'].items()}

    def setUp(self):
        self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        self.u.mem_map(0x10000000, 0x3000000)
        self.u.mem_write(BASE, self.image)
        self.u.mem_map(0xC1800000, 0x1000000)
        self.put(STATE_ANCHOR + 16, HEAP)
        self.put(HEAP + 56, MAGIC)
        self.put(star.PHOTO_BACKEND, 1)
        self.put(star.UI_SERVICE_PHASE, 1, 'B')
        # P0 photo type 9, unit 192, setting 4. Only the necessary input fields.
        self.put(star.REQUEST, 9, 'B')
        self.put(star.REQUEST + 0x5f, 4, 'B')
        self.put(star.REQUEST + 0x10, 192)
        self.put(star.REQUEST + 0x14, 1134)
        self.put(star.MESSAGE + 8, 192)
        self.put(star.MESSAGE + 12, 1134)
        self.put(star.MESSAGE + 0x24, 4, 'B')
        self.put(star.MESSAGE + 0x26, 50, 'B')
        self.put(star.MESSAGE + 0x30, 1, 'B')
        self.put(star.MESSAGE + 0x32, 11, 'H')
        # Partial calibration fixture: 490 ticks per row, 30 ticks fine offset.
        self.put(0xC18E5000, 0xC2000000)
        self.put(0xC20E0302, 490, 'H')
        self.put(0xC20E030A, 30, 'H')

    def put(self, addr, value, fmt='I'):
        self.u.mem_write(addr, struct.pack('<' + fmt, value))

    def read(self, addr, fmt='I'):
        return struct.unpack('<' + fmt, self.u.mem_read(addr, struct.calcsize('<' + fmt)))[0]

    def run_to(self, entry, end, arg=0, lr=STOP | 1):
        self.u.reg_write(UC_ARM_REG_SP, STACK)
        self.u.reg_write(UC_ARM_REG_R0, arg)
        self.u.reg_write(UC_ARM_REG_LR, lr)
        self.u.emu_start(entry | 1, end, count=12000)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_PC), end)
        return self.u.reg_read(UC_ARM_REG_R0)

    def test_real_timing_and_return(self):
        # Substitute only the final device submit. All stock Tv, frame length and
        # shutter-start calculations, prologue and epilogue run in the emulator.
        self.u.mem_write(0x10117B9C, bytes.fromhex('00207047'))
        original = self.u.mem_read(star.MESSAGE, 60)
        for mode, tv, lines, shutter in ((0, 1134, 4902, 1226), (1, 750, 9804, 2),
                                         (2, 576, 19610, 622), (3, 384, 39222, 1244),
                                         (0, 1134, 4902, 1226)):
            self.put(self.slot, mode)
            self.run_to(star.SITE, star.CALLER & ~1, star.MESSAGE, star.CALLER)
            self.assertEqual(self.u.reg_read(UC_ARM_REG_SP), STACK)
            self.assertEqual(self.u.mem_read(star.MESSAGE, 60), original)
            req = star.REQUEST
            self.assertEqual((self.read(req+20), self.read(req+160), self.read(req+168, 'H'),
                              self.read(req+184, 'H')), (tv, lines, 490, shutter))

    @unittest.skipUnless(TRACE.is_file(), 'optional local photo LV trace')
    def test_photo_trace(self):
        # Each record is independent. Keep the recorded alternation of line counts.
        with TRACE.open(encoding='utf8') as records:
            index = 0
            for index, line in enumerate(records, 1):
                sample = json.loads(line)
                original = bytes.fromhex(sample['message_raw'])
                req = bytes.fromhex(sample['request_raw'])
                for mode, tv, lines, start in ((0, 1134, 4902, 1226), (1, 750, 9804, 2),
                                               (2, 576, 19610, 622), (3, 384, 39222, 1244)):
                    self.u.mem_write(star.REQUEST, req)
                    self.u.mem_write(star.MESSAGE, original)
                    self.put(self.slot, mode)
                    self.run_to(star.SITE, END, star.MESSAGE, star.CALLER)
                    self.assertEqual(self.u.mem_read(star.MESSAGE, 60), original[:60])
                    self.assertEqual(self.read(star.REQUEST+20), tv)
                    pair = self.read(star.REQUEST+160), self.read(star.REQUEST+184, 'H')
                    self.assertIn(pair, ((lines, start), (lines+2, start+1)), index)
            self.assertGreater(index, 0)

    def test_transition_out_of_magnification_and_press(self):
        self.put(self.slot, 3)
        self.put(star.UI_SERVICE_PHASE, 2, 'B')
        self.put(star.MESSAGE + 0x24, 2, 'B')
        for ui, button, expected in ((7, 0, 384), (7, 1 << 31, 1134), (7, 3 << 30, 1134),
                                     (0, 0, 384), (3, 0, 1134), (0, 0, 384)):
            self.put(star.VIEW_KIND, ui, 'B')
            self.put(star.SW0, button)
            self.run_to(star.SITE, END, star.MESSAGE, star.CALLER)
            self.assertEqual(self.read(star.REQUEST + 20), expected)
            self.assertEqual(self.read(star.REQUEST + 160), 39222 if expected == 384 else 2450)

    def test_menu_selection_and_off(self):
        obj = HEAP + 0x60000
        page_return = int(self.features['menu_framework']['functions']['page_return'], 16) & ~1
        for row in (1, 2, 3, 0):
            self.put(obj+22, row, 'H')
            self.run_to(self.f['star_action'], page_return, obj)
            self.assertEqual(self.read(self.slot), row)
        self.run_to(self.f['star_toggle'], STOP)
        self.assertEqual(self.read(self.slot), 3)

    def test_guards(self):
        self.put(self.slot, 2)
        cases = [(star.REQUEST, t, 'B') for t in (0, 1, 5, 6, 7, 8, 10, 11, 12)]
        cases += [(star.MESSAGE + 0x24, 6, 'B'), (star.MESSAGE + 0x38, 1, 'B'),
                  (star.MESSAGE + 8, 96, 'I'), (star.REC, 1, 'B'),
                  (star.SNAPSHOT + 0x44, 1, 'B'), (star.VIEW_KIND, 3, 'B'),
                  (star.PHOTO_BACKEND, 0, 'I'), (star.UI_SERVICE_PHASE, 0, 'B'),
                  (star.SW0, 0x80000000, 'I'), (star.SW0, 0x40000000, 'I'),
                  (self.slot, 4, 'I'), (STATE_ANCHOR+16, 0, 'I')]
        for addr, value, fmt in cases:
            with self.subTest(addr=hex(addr), value=value):
                before = self.read(addr, fmt)
                self.put(addr, value, fmt)
                self.run_to(star.SITE, star.RESUME, star.MESSAGE, star.CALLER)
                self.assertEqual(self.u.reg_read(UC_ARM_REG_R0), star.MESSAGE)
                self.assertEqual(self.u.reg_read(UC_ARM_REG_SP), STACK - 24)
                self.put(addr, before, fmt)
        for lr, msg, tv in ((STOP | 1, star.MESSAGE, 1134), (star.CALLER, star.MESSAGE+128, 1134),
                            (star.CALLER, star.MESSAGE, 384), (star.CALLER, star.MESSAGE, -1),
                            (star.CALLER, star.MESSAGE, 0x7FFFFFFF)):
            self.put(msg + 12, tv, 'i')
            self.assertEqual(self.run_to(star.SITE, star.RESUME, msg, lr), msg)

    def test_toggle_and_graph(self):
        self.run_to(self.f['star_toggle'], STOP)
        self.assertEqual(self.read(self.slot), 2)
        self.assertEqual(self.run_to(HIST_DRAW_SITE, STOP), 1)
        self.run_to(self.f['star_toggle'], STOP)
        self.assertEqual(self.read(self.slot), 0)
        self.run_to(HIST_DRAW_SITE, HIST_DRAW_CONTINUE)
        self.put(self.slot + 8, 3)
        self.run_to(self.f['star_toggle'], STOP)
        self.assertEqual(self.read(self.slot), 3)
        self.put(star.REC, 1, 'B')
        self.run_to(HIST_DRAW_SITE, HIST_DRAW_CONTINUE)

    def test_portrait_owns_graph_even_when_stock_widget_is_hidden(self):
        self.check_portrait_graph(self.features)

    def test_portrait_without_custom_disp_guards_stock_graph(self):
        image, report = build(self.stock, 'portrait-ui')
        self.u.mem_write(BASE, image)
        self.check_portrait_graph(report['features'])

    def check_portrait_graph(self, features):
        from z30_extensions.features.portrait.layout import H_SAVED
        control = features['portrait_ui_control']
        saved = HEAP + control['state_offset'] + control['histogram_offset'] + H_SAVED
        widget = HEAP + 0x80000
        self.put(widget + 0x28, 0)
        self.put(saved, 1)
        self.assertEqual(self.run_to(HIST_DRAW_SITE, STOP, widget), 1)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_SP), STACK)
        self.put(saved, 0)
        self.run_to(HIST_DRAW_SITE, HIST_DRAW_CONTINUE, widget)

    def test_fn_assignment_and_reboot(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        self.addCleanup(sys.path.pop, 0)
        from verify_sound_settings import Fixture

        def boot(files, props):
            ctx = Fixture(self.stock, self.image, {'features': self.features}, files, properties=props)
            ctx.map(fn.MODE, 0x48)
            for addr in (0x1045F732, 0x1045F74C, 0x1045D54C, 0x10453FAC, 0x10368402,
                         int(self.features['menu_framework']['functions']['labels'], 16) & ~1):
                ctx.u.hook_add(UC_HOOK_CODE, lambda *args: ctx.ret(0), begin=addr, end=addr)
            return ctx

        keys = self.features['fn_zebra']
        star_offset = self.star['state_offset']
        fn_offset = self.features['fn_zebra_control']['state_offset']
        for i, button in enumerate(fn.BUTTONS):
            with self.subTest(button=i+1):
                props = {0x1141: 9, 0x1144: 9, 0x1182: 1}
                ctx = boot({}, props)
                def choose(key):
                    row = next(r for r in keys['rows'] if r['button'] == f'Fn{i+1}' and r['key'] == key)
                    ctx.call(int(row['choose'], 16))
                choose('star')
                self.assertEqual((props[button['key']], ctx.word(fn_offset+12)), (0, i+1))
                ctx.call(button['press'], (0x28 if i else 0x0b,))
                self.assertEqual(ctx.word(star_offset), 2)
                ctx = boot(dict(ctx.files), props)
                self.assertEqual((ctx.word(star_offset), ctx.word(fn_offset+12)), (0, i+1))
                choose('plut')
                self.assertEqual((ctx.word(fn_offset+8), ctx.word(fn_offset+12)), (i+1, 0))
                choose('star')
                self.assertEqual((ctx.word(fn_offset+8), ctx.word(fn_offset+12)), (0, i+1))
                choose('zebra')
                self.assertEqual((ctx.word(fn_offset), ctx.word(fn_offset+12)), (i+1, 0))
