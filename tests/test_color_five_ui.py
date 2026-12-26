# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Five-tile picker registration, asset rendering and build guards."""

import io
import struct
import tempfile
import unittest
from pathlib import Path

from z30_extensions.build import build, resolve_presets
from z30_extensions.features.photo import color_five_ui as ui


def write_recipes(folder, stem):
    for i in range(1, 17):
        buf = bytearray(1024)
        for offset, tag in [
            (0, b'ZYF4'),
            (48, f'Recipe {i}'.encode()),
            (96, b'MP01'),
            (240, b'HS01'),
            (512, b'RG01'),
        ]:
            buf[offset : offset + len(tag)] = tag
        (folder / f'{stem}{i:02d}.YF4').write_bytes(buf)


class ColorFiveTests(unittest.TestCase):
    def test_dependencies_and_opt_in(self):
        self.assertNotIn('color-five-ui', resolve_presets('full')[1])
        self.assertEqual(resolve_presets('color-five-ui')[1], ['imenu-page2', 'photo-lut', 'color-five-ui'])
        for feature in ('imenu-page2', 'photo-lut', 'color-five-ui'):
            self.assertEqual(resolve_presets(['full', 'color-five-ui'])[1].count(feature), 1)

    def test_reject_silent_fallback(self):
        with self.assertRaisesRegex(ValueError, 'requires --card'):
            build(b'', 'color-five-ui', color_five_dir=Path('.'))
        with self.assertRaisesRegex(ValueError, '--color-five-dir'):
            build(b'', 'color-five-ui', card=True)
        with self.assertRaisesRegex(ValueError, 'requires color-five-ui'):
            build(b'', 'full', color_five_dir=Path('.'))

    def test_missing_and_invalid_slots(self):
        with tempfile.TemporaryDirectory() as tmp:
            for prefix, filename in [('B', 'B01.YF4'), ('L', 'LUT01.YF4')]:
                with self.assertRaisesRegex(ValueError, 'Missing .*' + filename):
                    ui._render_yf4_rows(prefix, Path(tmp))
                (Path(tmp) / filename).write_bytes(b'ZYF4')
                with self.assertRaisesRegex(ValueError, 'Unsupported .*' + filename):
                    ui._render_yf4_rows(prefix, Path(tmp))

    def test_render_recipe_names_and_images(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            for prefix, stem in [('B', 'B'), ('L', 'LUT')]:
                write_recipes(Path(tmp), stem)
                rows = ui._render_yf4_rows(prefix, Path(tmp))
                self.assertEqual(len(rows), 17)
                self.assertEqual(rows[0][:2], ('OFF', 'OFF'))
                self.assertEqual(rows[16][:2], (prefix + '16', 'Recipe 16'))
                self.assertNotEqual(rows[1][2], rows[0][2])
                for _, _, png in rows:
                    with Image.open(io.BytesIO(png)) as image:
                        self.assertEqual(image.size, (102, 76))
                        image.verify()


try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_R0, UC_ARM_REG_PC, UC_ARM_REG_LR, UC_ARM_REG_SP
except ImportError:
    Uc = None

SOURCE = Path(__file__).resolve().parents[1] / 'Z_30_0120.bin'
TAIL, STATE, PANEL, STACK, RET = 0x20000000, 0x28001000, 0x28002000, 0x28008000, 0x28009000


@unittest.skipUnless(Uc and SOURCE.is_file(), 'needs Unicorn and stock C 1.20')
class PickerTests(unittest.TestCase):
    """Run linked Thumb hooks, modelling stock widgets, preview and config I/O."""

    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg

        with tempfile.TemporaryDirectory() as tmp:
            for directory, stem in [('NP3', 'B'), ('LUT', 'LUT')]:
                folder = Path(tmp) / directory
                folder.mkdir()
                write_recipes(folder, stem)
            cls.plan, _ = build(
                extract_eg(SOURCE.read_bytes()),
                'color-five-ui',
                card=True,
                tail_base=TAIL,
                resident=dict(cjk_font_table=0x10001000),
                menu_tab=True,
                color_five_dir=Path(tmp),
            )

    def setUp(self):
        u = self.u = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        u.mem_map(0x10000000, 0x2000000)
        u.mem_map(TAIL, (len(self.plan.tail) + 4095) & ~4095)
        u.mem_write(TAIL, bytes(self.plan.tail))
        for edit in self.plan.edits:
            u.mem_write(0x10020000 + edit.offset, edit.replacement)
        u.mem_map(0x28000000, 0x10000)
        features = self.plan.features
        self.flag = int(features['color_five_ui']['flag'], 16)
        self.entry = self.word(int(features['imenu_page2']['ok_five_cell'], 16))
        self.calls = []

        def stub(address, result):
            def respond(cpu, pc, *_):
                self.calls.append(pc)
                cpu.reg_write(UC_ARM_REG_R0, result)
                cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

            u.hook_add(UC_HOOK_CODE, respond, begin=address & ~1, end=address & ~1)

        stub(0x103CD254, PANEL)
        stub(0x103CD2D8, 0)
        stub(ui.STOCK_TITLE_REFRESH, 0)
        stub(int(features['menu_framework']['functions']['ensure'], 16), 1)
        for name, prefix, state, offset in [
            ('cloud_np3_control', 'np3', STATE + 256, 4),
            ('photo_lut_control', 'plut', STATE, 16),
        ]:
            control = features[name]
            stub(int(control['functions'][prefix + '_get'], 16), state)
            stub(int(control['functions'][prefix + '_save'], 16), 1)
            callback = state + 0x400
            u.mem_write(int(control['core_cell'], 16), struct.pack('<I', callback))
            stub(callback + offset, 1)

    def word(self, address):
        return struct.unpack('<I', self.u.mem_read(address, 4))[0]

    def run_hook(self, start, arg=0, stop=RET):
        self.u.reg_write(UC_ARM_REG_R0, arg)
        self.u.reg_write(UC_ARM_REG_SP, STACK)
        self.u.reg_write(UC_ARM_REG_LR, RET | 1)
        self.u.emu_start(start | 1, stop, count=500)
        self.assertEqual(self.u.reg_read(UC_ARM_REG_PC), stop)
        return self.u.reg_read(UC_ARM_REG_R0)

    def test_stock_passthrough(self):
        self.assertEqual(self.run_hook(self.entry, 0x1F), 0)
        self.assertEqual(self.word(self.flag), 0)
        self.run_hook(ui.SITE_INPUT[0], 0x1B, ui.SITE_INPUT[0] + 8)
        self.assertEqual(self.calls, [0x103CD254])

    def test_strength_cancel(self):
        self.u.mem_write(STATE, struct.pack('<I', 1))
        self.assertEqual(self.run_hook(self.entry, ui.LUT_CODE), 1)
        self.u.mem_write(PANEL + 22, struct.pack('<HH', 1, 0))
        self.run_hook(ui.SITE_INPUT[0], 0x47)
        self.assertEqual(self.word(STATE + 64), 1)
        self.assertIn(ui.STOCK_TITLE_REFRESH, self.calls)
        self.run_hook(ui.SITE_EXIT[0], stop=0x10456BA6)
        self.assertEqual(self.word(STATE + 64), 0)
        self.assertEqual(self.word(self.flag), 0)

    def test_touch_confirm_last_page(self):
        self.assertEqual(self.run_hook(self.entry, ui.CLOUD_CODE), 1)
        self.u.mem_write(PANEL + 22, struct.pack('<HH', 1, 15))
        self.run_hook(ui.SITE_INPUT[0], 0x1B, ui.SITE_INPUT[0] + 8)
        self.assertEqual(self.word(STATE + 256), 16)
        self.assertEqual(self.word(self.flag + 16), 1)
        self.run_hook(ui.SITE_EXIT[0], stop=0x10456BA6)
        self.assertEqual(self.word(STATE + 256), 16)
        self.assertEqual(self.word(self.flag), 0)

    def test_dial_crosses_page_and_ok_saves_strength(self):
        self.u.mem_write(STATE, struct.pack('<I', 4))
        self.assertEqual(self.run_hook(self.entry, ui.LUT_CODE), 1)
        self.u.mem_write(PANEL + 22, struct.pack('<HH', 4, 0))
        self.run_hook(ui.SITE_INPUT[0], 0x46, ui.SITE_INPUT[0] + 8)
        self.assertEqual(self.word(STATE), 5)
        self.u.mem_write(PANEL + 22, struct.pack('<HH', 0, 5))
        for _ in range(4):
            self.run_hook(ui.SITE_INPUT[0], 5)
        self.assertEqual(self.word(STATE + 64), 3)
        self.run_hook(ui.SITE_INPUT[0], 0x1B, ui.SITE_INPUT[0] + 8)
        save = self.plan.features['photo_lut_control']['functions']['plut_save']
        self.assertIn(int(save, 16) & ~1, self.calls)
        self.run_hook(ui.SITE_EXIT[0], stop=0x10456BA6)
        self.assertEqual(self.word(STATE + 64), 3)
        self.assertEqual(self.word(STATE), 5)

    def test_thumbnail_lookup_scope(self):
        from z30_extensions.features.menu import images
        from unicorn.arm_const import UC_ARM_REG_R1

        self.u.mem_map(images.RESOURCES & ~4095, 4096)
        self.u.mem_write(images.RESOURCES + 0x28, struct.pack('<I', images.IMAGE_TABLE))
        seen = []

        def clamp(cpu, pc, *_):
            seen.append(self.word(STATE))
            cpu.reg_write(UC_ARM_REG_PC, cpu.reg_read(UC_ARM_REG_LR))

        self.u.hook_add(UC_HOOK_CODE, clamp, begin=images.IMAGE_CLAMP, end=images.IMAGE_CLAMP)
        first, count = self.plan.unclamped_image_range
        self.assertEqual(count, 33)
        for ident in [1, first - 1, first, first + 32, first + 33]:
            self.u.mem_write(STATE, struct.pack('<I', ident))
            self.u.reg_write(UC_ARM_REG_R1, PANEL)
            self.run_hook(images.IMAGE_LOOKUP, STATE)
            if first <= ident < first + count:
                self.assertEqual(self.u.mem_read(self.word(PANEL + 16), 8), images.PNG_SIGNATURE)
        self.assertEqual(seen, [1, first - 1, first + 33])
