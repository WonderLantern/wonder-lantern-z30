# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Mod developer tools (O6): tools/new_mod.py, tools/build_mod.py --check, tools/gen_sdk_docs.py."""
import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'tools'))

import build_mod  # noqa: E402
import gen_sdk_docs  # noqa: E402
import new_mod  # noqa: E402
from z30_extensions import card, mod_set  # noqa: E402
from z30_extensions.features.card import core_api  # noqa: E402

try:
    build_mod.find_toolchain()
    HAS_GCC = True
except FileNotFoundError:
    HAS_GCC = False


class SdkDocsTests(unittest.TestCase):
    def test_api_md_is_current(self):
        self.assertEqual((ROOT / 'sdk' / 'API.md').read_text(encoding='utf-8'), gen_sdk_docs.render(),
                         'sdk/API.md is out of date: run python tools/gen_sdk_docs.py')

    def test_every_header_and_key_declaration_is_documented(self):
        text = gen_sdk_docs.render()
        for header in (ROOT / 'sdk' / 'include').glob('*.h'):
            self.assertIn(f'## {header.name}', text)
        for name in ('wl_core_api_t', 'wl_menu_page_t', 'wl_jpeg_frame_t', 'wl_lease_t', 'wl_file_ops_t',
                     'wl_register_tick', 'wl_get_service', 'WL_CORE_FLAG_MENU', 'WL_MOD_META(...)'):
            self.assertIn(name, text)

    def test_parser(self):
        items = gen_sdk_docs.parse(
            '/*\n * Intro text.\n */\n\n#define A 1u   /* one */\n#define B(x) \\\n    ((x) | 2)\n\n'
            '/* The thing. */\ntypedef struct t {\n    uint32_t a;   /* field a */\n    /* about b */\n'
            '    int (*b)(void);\n} t_t;\n\n/* Helper. */\nstatic inline int f(int x) {\n    return x;\n}\n')
        self.assertEqual(items[0], ('text', 'Intro text.'))
        self.assertEqual(items[1], ('defines', [('A', '1u', 'one'), ('B(x)', '((x) | 2)', '')]))
        self.assertEqual(items[2], ('struct', ('t_t', 'The thing.', [('uint32_t a;', 'field a'),
                                                                     ('int (*b)(void);', 'about b')])))
        self.assertEqual(items[3], ('decl', ('static inline int f(int x);', 'Helper.')))


class NewModTests(unittest.TestCase):
    def test_names_and_text_are_checked(self):
        for bad in ('Night', '9grid', 'a-b', 'x' * 25):
            with self.assertRaises(ValueError):
                new_mod.render(bad)
        with self.assertRaises(ValueError):
            new_mod.render('ok', title='x' * 32)
        with self.assertRaises(ValueError):
            new_mod.render('ok', author='a"b')
        self.assertEqual(new_mod.cfg_tag('night_grid'), 'NIGH')
        self.assertEqual(new_mod.cfg_tag('ab'), 'ABXX')

    def test_template_text(self):
        text = new_mod.render('night_grid', title='Night grid', author='Me')
        self.assertIn('.mod_id = "wl.user.night_grid"', text)
        self.assertIn('.min_core_api = 3', text)
        self.assertIn('WL_CORE_FLAG_MENU', text)
        self.assertIn("WL_TAG('N', 'I', 'G', 'H')", text)
        self.assertIn('NIGHT_GR.PAT', text)
        plain = new_mod.render('plain_one', menu=False)
        self.assertNotIn('wl_register_menu', plain)
        self.assertIn('.required_caps = WL_CORE_FLAG_TICK_BUS,', plain)

    def test_create_refuses_existing_and_clashing_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = new_mod.create('night_grid', tmp)
            self.assertEqual(target, Path(tmp) / 'night_grid' / 'night_grid.c')
            with self.assertRaisesRegex(ValueError, 'already exists'):
                new_mod.create('night_grid', tmp)
        # heavy_example is HEAVY_EX.PAT in mods/: another heavy_ex... would collide on the card
        with self.assertRaisesRegex(ValueError, 'HEAVY_EX.PAT on the card, like heavy_example'):
            new_mod.create('heavy_exam', None)
        self.assertFalse((mod_set.CATALOG_DIR / 'heavy_exam').exists())

    @unittest.skipUnless(HAS_GCC, 'needs arm-none-eabi-gcc')
    def test_templates_build_warning_free_and_check_ok(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, menu in (('night_grid', True), ('plain_one', False)):
                source = new_mod.create(name, tmp, menu=menu)
                patch, blob, report = build_mod.compile_mod([source], extra_cflags=['-Werror', '-Wno-override-init'])  # WL_MOD_META overrides its defaults
                self.assertEqual(report['mod_id'], f'wl.user.{name}')
                lines, problems = build_mod.check(patch, blob, mod_set.short_name(name))
                self.assertEqual(problems, [])
                self.assertIn('  edits         0', lines)


@unittest.skipUnless(HAS_GCC, 'needs arm-none-eabi-gcc')
class BuildModCheckTests(unittest.TestCase):
    def test_check_prints_meta_and_edits(self):
        m900 = mod_set.load('m900')
        lines, problems = build_mod.check(card.parse(m900.blob), m900.blob, m900.name)
        self.assertEqual(problems, [])
        self.assertEqual(lines[1], '  mod_id        wl.m900')
        self.assertIn('  edits         0', lines)
        self.assertEqual(lines[lines.index('  sites         1') + 1:], ['    prop.read_flag  8 B  jump',
                                                                    '  imports       1', '    prop.read_flag +9'])

    def test_cli_on_a_pat_file_and_problems(self):
        menu = mod_set.load('menu_example')
        with tempfile.TemporaryDirectory() as tmp:
            pat = Path(tmp) / 'MENU_EXA.PAT'
            pat.write_bytes(menu.blob)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(build_mod.main(['--check', str(pat)]), 0)
            self.assertIn('required_caps 0x200 (MENU)', out.getvalue())
            self.assertTrue(out.getvalue().rstrip().endswith('OK'))
        patch = card.parse(menu.blob)
        v = core_api.API_VERSION
        newer = card.ModMeta(**{**patch.meta.__dict__, 'min_core_api': v + 1, 'required_caps': 1 << 20})
        patch.meta = newer
        _, problems = build_mod.check(patch, menu.blob, 'MENU_EXA.PAT')
        self.assertEqual(problems, [f'needs Core API v{v + 1}; this program builds v{v}',
                                    'requires capabilities no Core offers: 0x100000'])

    def test_out_is_required_without_check(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            build_mod.main([str(ROOT / 'mods' / 'm900' / 'm900.c')])


if __name__ == '__main__':
    unittest.main()
