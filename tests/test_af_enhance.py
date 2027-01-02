# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Exercise the AF settings page in the linked card build."""

import struct
import unittest

from tests import test_subject_shield as shield
from z30_extensions import gui
from z30_extensions.build import AF_COMPONENTS, build, resolve_presets
from z30_extensions.container import extract_eg
from z30_extensions.features.photo import af_enhance_ui as ui
from z30_extensions.host.config import CFG_CAMERA_PATH, pack_config, unpack_config


class BuilderTests(unittest.TestCase):
    def test_single_option(self):
        self.assertIn('af-enhance', gui.PRESETS)
        for table in (gui.PRESETS, gui.PRESET_LABELS, gui.PRESET_LABELS_EN, *gui.PRESET_TITLES.values()):
            self.assertTrue(set(AF_COMPONENTS).isdisjoint(table))
        self.assertEqual(gui.PRESET_TITLES['zh']['af-enhance'], '对焦增强')
        self.assertEqual(resolve_presets(['af-enhance', *AF_COMPONENTS])[1], ['af-enhance'])


@unittest.skipUnless(shield.Uc and shield.SOURCE.exists(), 'needs Unicorn and C 1.20')
class IntegratedTests(unittest.TestCase):
    boot = shield.MenuTests.boot

    @classmethod
    def setUpClass(cls):
        import sys

        sys.path.insert(0, str(shield.ROOT / 'tools'))
        cls.addClassCleanup(sys.path.pop, 0)
        cls.stock = extract_eg(shield.SOURCE.read_bytes())
        cls.plan, cls.report = build(
            cls.stock,
            ['shutter-sound', '3d-tracking', 'af-enhance', 'mf-assist'],
            card=True,
            menu_tab=True,
            tail_base=shield.TAIL,
            resident=dict(cjk_font_table=0x10001000),
        )
        features = cls.report['features']
        cls.control = features['af_enhance_control']
        cls.menu = features['menu_framework']
        cls.picker = features['choice_picker']
        cls.fn = {k: int(v, 16) & ~1 for k, v in cls.menu['functions'].items()}
        cls.fn.update({k: int(v, 16) & ~1 for k, v in cls.control['functions'].items()})
        image = bytearray(cls.plan.image.data)
        for e in cls.plan.edits:
            image[e.offset : e.offset + len(e.replacement)] = e.replacement
        cls.image = bytes(image)

    def select(self, fx, row, choice):
        page = fx.state + self.control['page_offset']
        fx.u.mem_write(page + 22, struct.pack('<HH', row, 0))
        fx.call(self.fn['aftrk_action'], (page,))
        picker = fx.state + self.picker['page_offset']
        self.assertEqual(fx.u.mem_read(picker + 4, 4), struct.pack('<I', page))
        fx.u.mem_write(picker + 22, struct.pack('<HH', choice, 0))
        fx.call(int(self.picker['functions']['picker_action'], 16) & ~1, (picker,))

    def state(self, fx):
        off = self.control['state_offset']
        return (
            fx.word(off),
            fx.word(off + 8),
            fx.word(off + 12),
            fx.call(self.fn['aftrk_choice']),
            *(fx.word(off + i) for i in (ui.JUMP, ui.SHIELD, ui.RECOVER)),
        )

    def test_menu_save_and_restore(self):
        files = {}
        fx = self.boot(files)
        self.assertTrue({'aftrk', 'mfassist'} <= self.menu['menu_paths'].keys())
        self.assertTrue({'shield', 'jumpcf', 'trkrec'}.isdisjoint(self.menu['menu_paths']))
        fx.call(self.fn['aftrk_labels'])
        self.assertEqual((fx.slots[257], fx.slots[262]), ('AF enhancement', 'ON'))
        self.assertEqual(self.state(fx), (ui.ON, 3, 3, 1, 1, 0, 0))
        self.select(fx, 3, 1)
        self.select(fx, 4, 1)
        self.select(fx, 2, 0)
        self.assertEqual(self.state(fx), (ui.CUSTOM, 13, 13, 1, 0, 1, 1))
        self.select(fx, 0, 0)
        self.assertEqual(self.state(fx), (ui.OFF, 13, 0, 0, 0, 0, 0))
        fx = self.boot(files)
        self.assertEqual(self.state(fx), (ui.OFF, 13, 0, 0, 0, 0, 0))
        self.select(fx, 0, 1)
        self.assertEqual(self.state(fx), (ui.ON, 13, 3, 1, 1, 0, 0))
        self.select(fx, 0, 2)
        self.assertEqual(self.state(fx), (ui.CUSTOM, 13, 13, 1, 0, 1, 1))
        self.assertEqual(unpack_config(files[CFG_CAMERA_PATH])[ui.MAGIC], (13, 2, 0, 0))
        self.assertEqual(self.state(self.boot(files)), self.state(fx))

    def test_failed_save_is_not_published(self):
        files = {}
        fx = self.boot(files)
        before = self.state(fx)
        fx.short_write = True
        self.select(fx, 1, 0)
        self.assertEqual(fx.errors, 1)
        self.assertEqual(self.state(fx), before)
        self.assertEqual(self.state(self.boot(files)), before)

    def test_migration_and_3d_priority(self):
        files = {CFG_CAMERA_PATH: pack_config({ui.tracker.MAGIC: (0, 1, 0, 0), ui.shield.MAGIC: (0, 1, 0, 0)})}
        fx = self.boot(files)
        self.assertEqual(self.state(fx), (ui.CUSTOM, 4, 4, 0, 0, 1, 0))
        self.select(fx, 1, 1)
        self.assertEqual(self.state(fx)[3], 1)
        offset = self.report['features']['tracking3d_control']['state_offset']
        fx.set(offset, 1)
        self.assertEqual(self.state(fx)[3], 0)
        fx.set(offset, 0)
        self.assertEqual(self.state(fx)[3], 1)
