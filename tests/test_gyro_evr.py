# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The built-in gyro e-VR feature (gyro-evr, part of full)."""
import hashlib
import runpy
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / 'Z_30_0120.bin'
try:
    import unicorn  # noqa: F401
except ImportError:  # pragma: no cover
    unicorn = None


class GyroEvrPayloadTest(unittest.TestCase):
    def test_payload_integrity_and_presets(self):
        from z30_extensions.features.gyro.payload import CODE, SHA256, SIZE
        from z30_extensions.build import PRESETS, resolve_presets
        from z30_extensions.features.gyro.builtin import BUILTIN_MAX
        self.assertEqual(len(CODE), SIZE)
        self.assertEqual(hashlib.sha256(CODE).hexdigest(), SHA256)
        self.assertTrue(0 < SIZE <= BUILTIN_MAX and SIZE % 4 == 0)
        self.assertIn('gyro-evr', PRESETS)
        self.assertIn('gyro-evr', resolve_presets('full')[1])
        # the Gyro e-VR menu page lives in the extension menu framework
        self.assertEqual(resolve_presets(['gyro-evr'])[1], ['gyro-evr'])

    def test_payload_matches_source(self):
        # The committed payload is only reproducible with the pinned compiler
        # (tools/build_gyro_evr.py GCC_VERSION); other versions emit other code.
        tool = runpy.run_path(str(ROOT / 'tools' / 'build_gyro_evr.py'), run_name='build_gyro_evr')
        if not (shutil.which('arm-none-eabi-gcc') and shutil.which('sh')):
            self.skipTest('needs arm-none-eabi-gcc and sh')
        found = tool['compiler_version']()
        if found != tool['GCC_VERSION']:
            self.skipTest(f"needs arm-none-eabi-gcc {tool['GCC_VERSION']} (found {found})")
        result = subprocess.run([sys.executable, str(ROOT / 'tools' / 'build_gyro_evr.py'), '--check'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


@unittest.skipUnless(FIRMWARE.exists() and unicorn, 'needs Z_30_0120.bin and Unicorn')
class GyroEvrFirmwareTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import build
        cls.stock = extract_eg(FIRMWARE.read_bytes())
        cls.image, cls.report = build(cls.stock, 'gyro-evr')

    def test_dormant_cells_and_report(self):
        from z30_extensions.features.modules import evr_hook, imu_hook
        from z30_extensions.features.gyro import builtin as evr_builtin
        from z30_extensions.platform.z30_120 import BASE
        self.assertIn('gyro-evr', self.report['enabled_features'])
        self.assertNotIn('rec_hook', self.report['features'])
        from z30_extensions.features.gyro import ui as gyro_ui
        for name in ('gyro_evr', 'evr_builtin', 'evr_hook', 'imu_hook', 'gyro_evr_control'):
            self.assertIn(name, self.report['features'])
        control = self.report['features']['gyro_evr_control']
        self.assertEqual(control['rows'], list(gyro_ui.LABELS))
        self.assertEqual(control['default'], 'Standard')
        self.assertEqual(control['settings_file'], 'WL-GYRO.CFG')
        self.assertIsNotNone(self.report['features']['evr_builtin']['property_shim'])
        for site in (evr_hook.SITE, evr_hook.SITE2, imu_hook.SITE):
            self.assertNotEqual(self.image[site - BASE:site - BASE + 8], self.stock[site - BASE:site - BASE + 8])
        # the cells live in RAM: nothing in the image may pre-arm them
        for cell in (evr_hook.HOOK_CELL, imu_hook.IMU_CELL, evr_builtin.AUTO_CELL):
            self.assertLess(cell, BASE) if cell < BASE else self.assertGreaterEqual(cell, 0xC0000000)

    def test_research_hook_flags_conflict(self):
        from z30_extensions.build import build
        with self.assertRaises(ValueError):
            build(self.stock, ['gyro-evr', 'shutter-sound'], module_host=True, evr_hook=True)
        with self.assertRaises(ValueError):
            build(self.stock, ['gyro-evr'], module_host=True, imu_hook=True)

    def test_linked_settings_and_save_failure(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        from verify_sound_settings import Fixture
        from z30_extensions.features.gyro import ui
        info = self.report['features']['gyro_evr_control']
        commit = int(info['functions']['gyro_commit'], 16)
        props = {ui.EVR: 0, ui.MOVIE_VR: 2, ui.FOLLOW_PHOTO: 1}
        files = {}
        fx = Fixture(self.stock, self.image, self.report, files, properties=props)
        for command in (ui.STANDARD, ui.ENHANCED, ui.NATIVE):
            self.assertEqual(fx.call(commit, [command]), 1)
            self.assertEqual(fx.call(fx.f['gyro_choice']), command)
            self.assertEqual(props, {ui.EVR: 1, ui.MOVIE_VR: 2, ui.FOLLOW_PHOTO: 1})
        self.assertEqual(fx.call(commit, [ui.FLOW_ON]), 1)
        self.assertEqual(props, {ui.EVR: 0, ui.MOVIE_VR: 0, ui.FOLLOW_PHOTO: 0})
        restored = Fixture(self.stock, self.image, self.report, files, properties=props)
        self.assertEqual(restored.call(commit, [99]), 0)
        self.assertEqual(restored.call(restored.f['gyro_choice']), 0x103)
        restored.short_write = True
        self.assertEqual(restored.call(commit, [ui.ENHANCED]), 0)
        self.assertEqual(restored.call(restored.f['gyro_choice']), 0x103)
        self.assertEqual(props[ui.EVR], 0)
        restored.short_write = False
        self.assertEqual(restored.call(commit, [ui.ENHANCED]), 1)
        self.assertEqual(restored.call(restored.f['gyro_choice']), ui.ENHANCED)
        self.assertEqual(props[ui.EVR], 1)

    def test_movie_strip(self):
        sys.path.insert(0, str(ROOT / 'tools'))
        from verify_sound_settings import Fixture
        from native_runtime import RAM
        from z30_extensions.features.gyro import native, ui
        info = self.report['features']['gyro_evr_control']
        strip = info['native']['imenu']
        props = {ui.EVR: 0, ui.MOVIE_VR: 2, ui.FOLLOW_PHOTO: 1}
        fx = Fixture(self.stock, self.image, self.report, {}, properties=props)
        u = fx.u
        fx.map(0xC2019A40, 32)  # strip descriptor & title callbacks
        fx.map(native.STRIP, 128)
        # Use the real stock item -> kind lookup on the movie grid. The
        # raw cell number, kind and property key are three different values.
        props[0x188c] = 1
        fx.map(0xc201d440, 0x300)
        u.mem_write(0xc201d440, bytes([2]))
        u.mem_write(0xc182dc4c + 12, native.pack(0))
        u.mem_write(0xc201d6b4, native.pack(native.MOVIE_ITEM))
        self.assertEqual(fx.call(0x1042b700), native.KIND)
        from unicorn.arm_const import UC_ARM_REG_R0
        def enter(uc, a, size, data):
            self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 2)
            uc.mem_write(native.IMENU, bytes([2]))
            fx.ret(0)
        u.hook_add(unicorn.UC_HOOK_CODE, enter, begin=0x103dd60a, end=0x103dd60a)
        for addr in (0x1042bbec, 0x10438b28):
            u.hook_add(unicorn.UC_HOOK_CODE, lambda u, a, n, d: fx.ret(0), begin=addr, end=addr)
        self.assertEqual(fx.call(0x103df6b4, [0, 0, 0, 0]), 0)
        self.assertEqual(u.mem_read(native.IMENU, 1), bytes([2]))
        u.mem_write(native.STRIP + 16, native.pack(RAM))
        # Leave the stock lookup, initial cursor, step dispatcher and drawing
        # descriptor intact. Stub only the live UI and selected cell.
        for addr, result in ((0x103dfeac, 0), (0x104c1002, 0), (fx.f['text'] & ~1, 0),
                             (int(strip['bind'], 16), 0),
                             (0x103e00dc, 0), (0x103dff9e, 0)):
            u.hook_add(unicorn.UC_HOOK_CODE, lambda u, a, n, d, r=result: fx.ret(r), begin=addr, end=addr)
        finish = int(strip['finish'], 16)
        pending = info['state_offset'] + 12
        for start, target, expected, evr in ((0, 3, 1, 1), (3, 4, 2, 1), (4, 5, 0x103, 0),
                                             (5, 1, 3, 1), (1, 2, 0, 1), (2, 0, 3, 0)):
            fx.call(0x103e3dec, [0])
            self.assertEqual(fx.word(pending), start + 1)
            self.assertEqual(u.mem_read(native.IMENU + 0x84, 4), native.pack(start))
            before = props.copy()
            self.assertEqual(fx.call(0x1042e234, [0x46, 1, 0, RAM+16]), 1)
            self.assertEqual(u.mem_read(RAM+16, 4), native.pack(1))
            self.assertEqual(props, before)
            u.mem_write(RAM+8, native.pack(target))
            fx.call(finish)
            self.assertEqual(fx.word(pending), 0)
            self.assertEqual(fx.call(fx.f['gyro_choice']), expected)
            self.assertEqual(props[ui.EVR], evr)
        before = len(fx.calls)
        for target in (0, 6, 0xffffffff, 4):
            fx.call(0x103e3dec, [0])
            u.mem_write(RAM+8, native.pack(target))
            if target == 4:
                fx.call(0x1042e27c, [native.STRIP + 24, 1])
            fx.call(finish)
            fx.call(finish)
            self.assertEqual(len(fx.calls), before)
            self.assertEqual(fx.word(pending), 0)

    def test_builtin_autostart_in_emulator(self):
        script = runpy.run_path(str(ROOT / 'research' / 'evr' / 'emulate_builtin.py'))
        path = ROOT / 'analysis' / 'eg_gyro_evr_test.bin'
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(self.image)
        try:
            script['main'](str(path), int(self.report['features']['gyro_evr_control']['choice'], 16))
        finally:
            path.unlink()
