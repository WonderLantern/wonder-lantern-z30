# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from z30_extensions.build import PRESETS, resolve_presets
from z30_extensions.cli import choose_presets, main


# Everything 'full' enables, in build order (skin-soften / soft-focus since 79bec10; custom-disp
# replaces liveview-dual and level-type-a, which stay opt-in).
FULL = ['custom-disp', 'red-night', 'm900', 'shutter-sound', 'mtp-fast', 'video-rot', 'bitrate-slowmo-uncap',
        'aspect-profiles', 'photo-zebra', 'imenu-page2', 'wifi-5ghz', 'skin-soften', 'soft-focus', 'photo-lut',
        'film-grain', 'date-stamp', 'portrait-ui', 'gyro-evr', '3d-tracking', 'af-frame-colour', 'af-enhance', 'mf-assist',
        'focus-lock', 'iso-double-click', 'focal-length', 'nef-menu', 'starlight', 'pre-capture',
        'live-photo', 'open-gate', 'oversampled-1080p', 'tone-mode', 'mode-look-memory', 'high-speed-burst']


class PresetTests(unittest.TestCase):
    def test_wifi_5ghz_is_in_full_and_composes_without_duplicates(self):
        self.assertIn('wifi-5ghz', PRESETS)
        self.assertEqual(resolve_presets('wifi-5ghz')[1], ['wifi-5ghz'])
        self.assertIn('wifi-5ghz', resolve_presets('full')[1])
        self.assertEqual(resolve_presets(['wifi-5ghz', 'full', 'wifi-5ghz'])[1],
                         resolve_presets('full')[1])
        with patch('builtins.input', return_value='12'), patch('sys.stdout', new=io.StringIO()):
            self.assertEqual(choose_presets(), ['wifi-5ghz'])

    def test_date_stamp_is_in_full_and_brings_the_menu_framework(self):
        self.assertIn('date-stamp', PRESETS)
        self.assertIn('date-stamp', resolve_presets('full')[1])
        self.assertEqual(resolve_presets('date-stamp')[1], ['date-stamp'])
        self.assertEqual(resolve_presets(['full', 'date-stamp'])[1], resolve_presets('full')[1])
        with patch('builtins.input', return_value='13'), patch('sys.stdout', new=io.StringIO()):
            self.assertEqual(choose_presets(), ['date-stamp'])

    def test_photo_zebra_is_in_full_and_composes_without_duplicates(self):
        self.assertIn('photo-zebra', PRESETS)
        self.assertIn('photo-zebra', resolve_presets('full')[1])
        self.assertEqual(resolve_presets('photo-zebra')[1], ['photo-zebra'])
        self.assertEqual(resolve_presets(['full', 'photo-zebra', 'photo-zebra'])[1],
                         resolve_presets('full')[1])

    def test_aspect_profiles_is_in_full_and_composes_without_duplicates(self):
        self.assertIn('aspect-profiles', PRESETS)
        self.assertIn('aspect-profiles', resolve_presets('full')[1])
        self.assertEqual(resolve_presets('aspect-profiles')[1], ['aspect-profiles'])
        self.assertEqual(resolve_presets(['aspect-profiles','full'])[1],
                         resolve_presets('full')[1])
    def test_module_host_is_not_a_patcher_preset(self):
        self.assertNotIn('module-host', PRESETS)
        self.assertNotIn('modular', PRESETS)
        for selection in ('module-host', ['full', 'module-host']):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                resolve_presets(selection)
        self.assertNotIn('module-host', resolve_presets('full')[1])

    def test_aliases_and_duplicates_have_stable_order(self):
        selected, features = resolve_presets(['shutter-sound', 'full', 'm900', 'full'])
        self.assertEqual(selected, ['shutter-sound', 'full', 'm900'])
        self.assertEqual(features, FULL)
        # modular brings liveview-dual, which custom-disp in full replaces: refused.
        with self.assertRaises(ValueError):
            resolve_presets(['modular', 'full'])

    def test_full_enables_all_features_and_modular_keeps_its_scope(self):
        self.assertEqual(resolve_presets('full')[1],
                         FULL)
        self.assertEqual(resolve_presets('modular')[1],
                         ['liveview-dual', 'm900', 'shutter-sound'])
        self.assertEqual(resolve_presets(['full', 'mtp-fast'])[1], resolve_presets('full')[1])

    def test_custom_disp_replaces_liveview_dual_and_level_type_a(self):
        full = resolve_presets('full')[1]
        self.assertIn('custom-disp', full)
        for old in ('liveview-dual', 'level-type-a'):
            self.assertNotIn(old, full)
            with self.subTest(old=old), self.assertRaises(ValueError):
                resolve_presets(['custom-disp', old])

    def test_independent_combination(self):
        self.assertEqual(resolve_presets(['m900', 'liveview-dual'])[1],
                         ['liveview-dual', 'm900'])
        self.assertEqual(resolve_presets(['mtp-fast', 'full'])[1],
                         FULL)

    def test_portrait_ui_is_in_full_and_brings_the_menu_framework(self):
        self.assertIn('portrait-ui', PRESETS)
        self.assertIn('portrait-ui', resolve_presets('full')[1])
        self.assertEqual(resolve_presets('portrait-ui')[1], ['portrait-ui'])
        self.assertIn('portrait-ui', resolve_presets(['portrait-ui', 'full'])[1])

    def test_invalid_and_empty_selection(self):
        for selection in ([], 'unknown', ['full', 'unknown']):
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                resolve_presets(selection)

    def test_video_rot_is_in_full_and_composes_in_stable_order(self):
        self.assertIn('video-rot', resolve_presets()[1])
        self.assertNotIn('video-rot', resolve_presets('modular')[1])
        self.assertEqual(resolve_presets('video-rot')[1], ['video-rot'])
        self.assertEqual(resolve_presets(['video-rot', 'full', 'video-rot'])[1],
                         resolve_presets('full')[1])
        self.assertEqual(resolve_presets(['full', 'video-rot'])[1],
                         resolve_presets(['video-rot', 'full'])[1])
        with patch('builtins.input', return_value='8'), patch('sys.stdout', new=io.StringIO()):
            self.assertEqual(choose_presets(), ['video-rot'])

    def test_bitrate_slowmo_uncap_is_in_full_and_composes_in_stable_order(self):
        self.assertIn('bitrate-slowmo-uncap', resolve_presets()[1])
        self.assertNotIn('bitrate-slowmo-uncap', resolve_presets('modular')[1])
        self.assertEqual(resolve_presets('bitrate-slowmo-uncap')[1], ['bitrate-slowmo-uncap'])
        self.assertEqual(resolve_presets(['bitrate-slowmo-uncap', 'video-rot'])[1],
                         ['video-rot', 'bitrate-slowmo-uncap'])
        with patch('builtins.input', return_value='9'), patch('sys.stdout', new=io.StringIO()):
            self.assertEqual(choose_presets(), ['bitrate-slowmo-uncap'])

    def test_interactive_numbers_names_and_retry(self):
        with patch('builtins.input', side_effect=['0', '2, m900 2']), patch('sys.stdout', new=io.StringIO()):
            self.assertEqual(choose_presets(), ['liveview-dual', 'm900'])
        with patch('builtins.input', return_value=''), patch('sys.stdout', new=io.StringIO()):
            self.assertEqual(choose_presets(), ['full'])

    def test_cli_combination_and_noninteractive_default(self):
        for selection in ([], ['liveview-dual', 'm900'], ['date-stamp'], ['video-rot'], ['full', 'video-rot']):
            with self.subTest(selection=selection), tempfile.TemporaryDirectory() as folder:
                source = Path(folder) / 'stock.bin'
                output = Path(folder) / 'EG209020.BIN'
                source.write_bytes(b'stock')
                with patch('sys.stdin.isatty', return_value=False), \
                     patch('z30_extensions.cli.extract_eg', return_value=b'eg'), \
                     patch('z30_extensions.cli.build', return_value=(b'patched', {'sha256': 'test'})) as builder, \
                     patch('sys.stdout', new=io.StringIO()):
                    self.assertEqual(main(selection + ['--source', str(source), '--output', str(output)]), 0)
                builder.assert_called_once_with(b'eg', selection or ['full'])
                self.assertEqual(output.read_bytes(), b'patched')
                self.assertEqual(json.loads(output.with_suffix('.json').read_text())['input_kind'], 'stock_container')

    def test_cli_interactive_selection(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'stock.bin'
            source.write_bytes(b'eg')
            with patch('sys.stdin.isatty', return_value=True), \
                 patch('builtins.input', return_value='2 6'), \
                 patch('z30_extensions.cli.build', return_value=(b'patched', {'sha256': 'test'})) as builder, \
                 patch('sys.stdout', new=io.StringIO()):
                main(['--extracted-eg', '--source', str(source), '--output', str(Path(folder) / 'out.bin')])
            builder.assert_called_once_with(b'eg', ['liveview-dual', 'm900'])


if __name__ == '__main__':
    unittest.main()
