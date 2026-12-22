# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Tests for the standalone Cloud Color (.NP3 -> 1 KiB Direct-ISP .YF4) builder module."""
import math
import re
import shutil
import struct
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from z30_extensions import card, gui
from z30_extensions.host import np3
from z30_extensions.host.cloud_np3 import compiler, service


def _tlv(tag, payload):
    return struct.pack('>II', tag, len(payload)) + payload


class BuiltinRecipeTests(unittest.TestCase):
    def test_every_recipe_is_supported_and_listed(self):
        from z30_extensions.host import builtin_np3
        presets = builtin_np3.list_presets()
        self.assertEqual(len({p['id'] for p in presets}), 16)
        self.assertEqual({p.name for p in builtin_np3.FOLDER.iterdir()}, {p['id'] + '.np3' for p in presets})
        for p in presets:
            with self.subTest(p['id']):
                service.read_supported_np3(builtin_np3.resolve(p['ref']))
                self.assertEqual(service._clean_title(p['title']), p['title'])      # ASCII, fits a slot
                self.assertTrue(p['author'] and p['zh'] and p['en'])
        self.assertEqual(builtin_np3.resolve(' C:/x/My.NP3 '), 'C:/x/My.NP3')
        for bad in ('builtin:nope', 'builtin:../assets/kaiji_fc_assets'):
            with self.assertRaises(ValueError):
                builtin_np3.resolve(bad)

    def test_api_previews_and_converts_a_recipe(self):
        from z30_extensions import gui
        api = gui.Api()
        self.assertTrue(api.preview_lut('file', 'builtin:filmic')['ok'])
        self.assertFalse(api.preview_lut('file', 'builtin:nope')['ok'])
        with tempfile.TemporaryDirectory() as td:
            res = api.convert_cloud_np3('builtin:filmic', td, 3, 'Filmic')
            self.assertTrue(res['ok'], res)
            self.assertEqual((res['title'], Path(res['file']).stat().st_size), ('Filmic', 1024))
            self.assertEqual(api.convert_cloud_np3('builtin:nope', td, 4)['key'], 'np3_failed')


def make_np3(name='CloudTest', version='0310', base_id=0x20):
    parts = [
        np3.NP3_MAGIC,
        _tlv(np3.TAG_VERSION, version.encode('ascii')),
        _tlv(np3.TAG_NAME, name.encode('ascii')[:20].ljust(20, b'\x00')),
        _tlv(np3.TAG_BASE, struct.pack('>H', base_id)),
        _tlv(0x00000600, bytes([128 + 4, 0x04])),
        b'\x00\x00\x00\x00',
    ]
    return b''.join(parts)


def make_yf4(title='Test Title', size=compiler.RGB65_FILE_BYTES, flags=None, rg01=None):
    if flags is None:
        flags = compiler.MIPU_FLAG_VALID | compiler.MIPU_FLAG_DIRECT_ISP | compiler.MIPU_FLAG_RGB65
    mipu = dict(
        flags=flags,
        cmat=[1024, 0, 0, 0, 1024, 0, 0, 0, 1024],
        tone_r=[min(4096, i * 256) for i in range(17)],
        tone_g=[min(4096, i * 256) for i in range(17)],
        tone_b=[min(4096, i * 256) for i in range(17)],
        y2c=[1024, 1024, 1024, 1024, 1024],
    )
    hs01 = dict(flags=0, sectors=[])
    if rg01 is None:
        if (flags & compiler.MIPU_FLAG_RGB65) and size >= compiler.YF4_HEADER_BYTES + compiler.RGB65_BLOCK_BYTES:
            id65 = [min(4095, round(i * 4095 / 64)) for i in range(compiler.RGB65_POINTS)]
            rg01 = dict(flags=compiler.RGB65_FLAG_VALID, rgb_r=id65, rgb_g=id65, rgb_b=id65)
        else:
            rg01 = dict(flags=0)
    header = bytearray(size)
    if size >= 16:
        struct.pack_into('<4I', header, 0, compiler.YF4_MAGIC, 1, compiler.YF4_HEADER_BYTES, 0)
    if size >= 80:
        header[48:80] = title.encode('ascii', 'replace')[:31].ljust(32, b'\0')
    if size >= compiler.MIPU_BLOCK_OFFSET + compiler.MIPU_BLOCK_BYTES:
        header[compiler.MIPU_BLOCK_OFFSET:compiler.MIPU_BLOCK_OFFSET + compiler.MIPU_BLOCK_BYTES] = compiler.pack_mipu_block(mipu)
    if size >= compiler.HSL_BLOCK_OFFSET + compiler.HSL_BLOCK_BYTES:
        header[compiler.HSL_BLOCK_OFFSET:compiler.HSL_BLOCK_OFFSET + compiler.HSL_BLOCK_BYTES] = compiler.pack_hs01_block(hs01)
    if size >= compiler.YF4_HEADER_BYTES + compiler.RGB65_BLOCK_BYTES:
        header[compiler.YF4_HEADER_BYTES:compiler.YF4_HEADER_BYTES + compiler.RGB65_BLOCK_BYTES] = compiler.pack_rg01_block(rg01)
    return bytes(header)


class CardNp3SlotsTest(unittest.TestCase):
    def test_empty_folder(self):
        with tempfile.TemporaryDirectory() as td:
            slots = card.inspect_np3_slots(Path(td))
            self.assertEqual(len(slots), 16)
            self.assertEqual([s['slot'] for s in slots], list(range(1, 17)))
            self.assertEqual(slots[0]['rel'], 'Z30/NP3/B01.YF4')
            self.assertEqual(slots[15]['rel'], 'Z30/NP3/B16.YF4')
            self.assertTrue(all(not s['exists'] and not s['valid'] and not s['isp_only'] for s in slots))
            self.assertEqual(card.NP3_DIR.as_posix(), 'Z30/NP3')
            self.assertEqual(card.np3_slot_filename(1), 'B01.YF4')
            self.assertEqual(card.np3_slot_filename(16), 'B16.YF4')

    def test_valid_canonical_and_legacy_slots(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            np3_dir = root / card.NP3_DIR
            np3_dir.mkdir(parents=True)
            (np3_dir / card.np3_slot_filename(1)).write_bytes(make_yf4('Cloud One'))
            (np3_dir / 'B2.YF4').write_bytes(make_yf4('Legacy B2'))
            (np3_dir / 'C3.YF4').write_bytes(
                make_yf4('Legacy C3', size=compiler.YF4_HEADER_BYTES,
                         flags=compiler.MIPU_FLAG_VALID | compiler.MIPU_FLAG_DIRECT_ISP)
            )
            slots = card.inspect_np3_slots(root)
            s1 = slots[0]
            self.assertTrue(s1['exists'] and s1['valid'] and s1['isp_only'])
            self.assertEqual(s1['bytes'], 1024)
            self.assertEqual(s1['title'], 'Cloud One')
            self.assertEqual(s1['rel'], 'Z30/NP3/B01.YF4')
            s2 = slots[1]
            self.assertTrue(s2['exists'] and s2['valid'])
            self.assertEqual(s2['rel'], 'Z30/NP3/B2.YF4')
            self.assertEqual(s2['title'], 'Legacy B2')
            s3 = slots[2]
            self.assertTrue(s3['exists'] and s3['valid'])
            self.assertEqual(s3['rel'], 'Z30/NP3/C3.YF4')
            self.assertEqual(s3['title'], 'Legacy C3')

    def test_invalid_and_corrupt_files_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            np3_dir = root / card.NP3_DIR
            np3_dir.mkdir(parents=True)
            (np3_dir / 'B04.YF4').write_bytes(b'\x00' * 1024)
            (np3_dir / 'B05.YF4').write_bytes(make_yf4('Bad Size', size=600))
            (np3_dir / 'B06.YF4').write_bytes(make_yf4('Not ISP', flags=compiler.MIPU_FLAG_VALID))
            (np3_dir / 'B07.YF4').write_bytes(b'ZYF4tiny')
            slots = card.inspect_np3_slots(root)
            for idx in (4, 5, 6, 7):
                s = slots[idx - 1]
                self.assertTrue(s['exists'], f'slot {idx} exists')
                self.assertFalse(s['valid'], f'slot {idx} should be invalid')
                self.assertFalse(s['isp_only'])
            self.assertGreater(slots[4]['bytes'], 0)

    def test_rgb65_second_sector_validation(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            np3_dir = root / card.NP3_DIR
            np3_dir.mkdir(parents=True)
            (np3_dir / 'B01.YF4').write_bytes(make_yf4('Trunc512', size=compiler.YF4_HEADER_BYTES))
            (np3_dir / 'B02.YF4').write_bytes(
                make_yf4('ZeroRG01', size=compiler.RGB65_FILE_BYTES, rg01=dict(flags=0))
            )
            (np3_dir / 'B03.YF4').write_bytes(
                make_yf4('Legacy512', size=compiler.YF4_HEADER_BYTES,
                         flags=compiler.MIPU_FLAG_VALID | compiler.MIPU_FLAG_DIRECT_ISP)
            )
            slots = card.inspect_np3_slots(root)
            self.assertTrue(slots[0]['exists'])
            self.assertFalse(slots[0]['valid'])
            self.assertFalse(slots[0]['isp_only'])
            self.assertTrue(slots[1]['exists'])
            self.assertFalse(slots[1]['valid'])
            self.assertFalse(slots[1]['isp_only'])
            self.assertTrue(slots[2]['exists'])
            self.assertTrue(slots[2]['valid'])
            self.assertTrue(slots[2]['isp_only'])


class CompilerTest(unittest.TestCase):
    def test_v7_compiler_constants_hs01_cap_and_phase(self):
        self.assertAlmostEqual(compiler.HSL_PHASE_OFFSET, -0.75)
        self.assertAlmostEqual(compiler.HSL_MAX_NORM, 1.50)
        # Hyper-saturated synthetic 17^3 LUT normalized to 65^3 must keep |A,B| <= 384 Q8.
        xs = np.linspace(0.0, 1.0, 17)
        b, g, r = np.meshgrid(xs, xs, xs, indexing='ij')
        rgb = np.stack((r, g, b), axis=-1).reshape(-1, 3)
        y = 0.299 * rgb[:, 0] + 0.587 * rgb[:, 1] + 0.114 * rgb[:, 2]
        sat = np.clip(y[:, None] + 2.2 * (rgb - y[:, None]), 0.0, 1.0)
        g65 = compiler.resample_to_65_u16(17, [tuple(p) for p in sat])
        _, hs01, _ = compiler.compile_grid65_to_rgb65_isp(g65)
        max_ab = max(math.hypot(a, b_) for a, b_, _, _ in hs01['sectors'])
        self.assertLessEqual(max_ab, 384.0)

    def test_compile_grid65_pure_gray_vs_subtle_sepia(self):
        xs = np.linspace(0.0, 1.0, 65)
        b, g, r = np.meshgrid(xs, xs, xs, indexing='ij')
        rgb = np.stack((r, g, b), axis=-1)
        luma = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
        gray = np.repeat(luma[..., None], 3, axis=-1)
        gray_u16 = np.floor(np.clip(gray, 0.0, 1.0) * 65535.0 + 0.5).astype(np.uint16)
        mp_gray, _, _ = compiler.compile_grid65_to_rgb65_isp(gray_u16)
        self.assertTrue(mp_gray['flags'] & compiler.MIPU_FLAG_BW)
        self.assertEqual(mp_gray['y2c'], [0, 0, 0, 0, 0])

        sepia = np.clip(luma[..., None] + 0.012 * np.sin(np.pi * luma)[..., None] * np.array([1.0, 0.0, -1.0]), 0.0, 1.0)
        sepia_u16 = np.floor(sepia * 65535.0 + 0.5).astype(np.uint16)
        mp_sepia, _, _ = compiler.compile_grid65_to_rgb65_isp(sepia_u16)
        self.assertFalse(mp_sepia['flags'] & compiler.MIPU_FLAG_BW)
        self.assertTrue(any(mp_sepia['y2c']))


class GuiCloudNp3Test(unittest.TestCase):
    def test_api_env_inspect_convert_delete(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            np3_path = root / 'GuiLook.NP3'
            np3_path.write_bytes(make_np3('GuiLook'))
            api = gui.Api()
            api._base = root
            missing = api.inspect_np3_slots(str(root / 'missing'))
            self.assertFalse(missing['ok'])
            self.assertEqual(missing['np3_slots'], [])
            before = api.inspect_np3_slots(str(root))
            self.assertTrue(before['ok'])
            self.assertEqual(len(before['np3_slots']), 16)

            info = api.inspect_np3_file(str(np3_path))
            self.assertTrue(info['ok'])
            self.assertEqual(info['version'], '0310')
            self.assertEqual(info['name'], 'GuiLook.NP3')
            self.assertEqual(info['stem'], 'GuiLook')
            self.assertEqual(info['base_name'], 'Flexible (Standard)')
            self.assertFalse(info['monochrome'])
            self.assertFalse(info['has_curve'])
            bad = root / 'bad.NP3'
            bad.write_bytes(b'nope')
            self.assertFalse(api.inspect_np3_file(str(bad))['ok'])
            self.assertFalse(api.inspect_np3_file('')['ok'])

            for bad_slot in (0, 17, 'x'):
                r = api.convert_cloud_np3(str(np3_path), str(root), bad_slot)
                self.assertFalse(r['ok'])
            r = api.convert_cloud_np3(str(np3_path), str(root), 1, title='GuiTitle')
            self.assertTrue(r['ok'], r)
            self.assertEqual(r['slot'], 1)
            self.assertEqual(r['rel'], 'Z30/NP3/B01.YF4')
            self.assertEqual(r['title'], 'GuiTitle')
            self.assertEqual(r['bytes'], 1024)
            self.assertIsInstance(r['elapsed_s'], float)
            target = root / 'Z30' / 'NP3' / 'B01.YF4'
            self.assertTrue(target.is_file())
            self.assertEqual(target.stat().st_size, 1024)
            slot1 = next(s for s in r['np3_slots'] if s['slot'] == 1)
            self.assertTrue(slot1['exists'] and slot1['valid'])
            self.assertEqual(slot1['title'], 'GuiTitle')

            dup = api.convert_cloud_np3(str(np3_path), str(root), 1, title='GuiTitle', overwrite=False)
            self.assertFalse(dup['ok'])
            self.assertEqual(dup['key'], 'np3_exists')

            np3_dir = root / 'Z30' / 'NP3'
            (np3_dir / 'B2.YF4').write_bytes(make_yf4('Legacy2'))
            (np3_dir / 'C3.YF4').write_bytes(make_yf4('Legacy3'))
            d2 = api.delete_cloud_np3_slot(str(root), 2)
            self.assertTrue(d2['ok'])
            self.assertFalse((np3_dir / 'B2.YF4').exists())
            d3 = api.delete_cloud_np3_slot(str(root), 3)
            self.assertTrue(d3['ok'])
            self.assertFalse((np3_dir / 'C3.YF4').exists())
            d1 = api.delete_cloud_np3_slot(str(root), 1)
            self.assertTrue(d1['ok'])
            self.assertFalse(target.exists())
            self.assertTrue(all(not s['exists'] for s in d1['np3_slots']))
            self.assertFalse(api.delete_cloud_np3_slot(str(root), 0)['ok'])
            self.assertFalse(api.delete_cloud_np3_slot('', 1)['ok'])
            self.assertFalse(api.delete_cloud_np3_slot(str(root / 'missing'), 1)['ok'])

    def test_delete_cloud_np3_slot_sequential_legacy_surfacing(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            np3_dir = root / 'Z30' / 'NP3'
            np3_dir.mkdir(parents=True)
            (np3_dir / 'B01.YF4').write_bytes(make_yf4('Canon B01'))
            (np3_dir / 'B1.YF4').write_bytes(make_yf4('Legacy B1'))
            (np3_dir / 'C1.YF4').write_bytes(
                make_yf4('Legacy C1', size=compiler.YF4_HEADER_BYTES,
                         flags=compiler.MIPU_FLAG_VALID | compiler.MIPU_FLAG_DIRECT_ISP)
            )
            api = gui.Api()
            init_s1 = card.inspect_np3_slots(root)[0]
            self.assertEqual(init_s1['rel'], 'Z30/NP3/B01.YF4')
            self.assertEqual(init_s1['title'], 'Canon B01')

            r1 = api.delete_cloud_np3_slot(str(root), 1)
            self.assertTrue(r1['ok'])
            self.assertFalse((np3_dir / 'B01.YF4').exists())
            self.assertTrue((np3_dir / 'B1.YF4').exists())
            self.assertTrue((np3_dir / 'C1.YF4').exists())
            s1_after_1 = r1['np3_slots'][0]
            self.assertTrue(s1_after_1['exists'] and s1_after_1['valid'])
            self.assertEqual(s1_after_1['rel'], 'Z30/NP3/B1.YF4')
            self.assertEqual(s1_after_1['title'], 'Legacy B1')

            r2 = api.delete_cloud_np3_slot(str(root), 1)
            self.assertTrue(r2['ok'])
            self.assertFalse((np3_dir / 'B1.YF4').exists())
            self.assertTrue((np3_dir / 'C1.YF4').exists())
            s1_after_2 = r2['np3_slots'][0]
            self.assertTrue(s1_after_2['exists'] and s1_after_2['valid'])
            self.assertEqual(s1_after_2['rel'], 'Z30/NP3/C1.YF4')
            self.assertEqual(s1_after_2['title'], 'Legacy C1')

            r3 = api.delete_cloud_np3_slot(str(root), 1)
            self.assertTrue(r3['ok'])
            self.assertFalse((np3_dir / 'C1.YF4').exists())
            s1_after_3 = r3['np3_slots'][0]
            self.assertFalse(s1_after_3['exists'])
            self.assertFalse(s1_after_3['valid'])
            self.assertEqual(s1_after_3['rel'], 'Z30/NP3/B01.YF4')


class PageNp3Test(unittest.TestCase):
    def test_page_has_np3_tab_and_valid_script(self):
        page = (Path(__file__).resolve().parents[1] / 'src' / 'wl_builder' / 'page.html').read_text(encoding='utf-8')
        for token in ('data-tab=np3', 'id="tab-np3"', 'convert_cloud_np3', 'np3_unsupported',
                      'inspect_np3_slots', 'delete_cloud_np3_slot', 'choose_np3',
                      'np3SlotAuto', 'np3CheckTicket',
                      'np3FileList', 'np3Slots', 'goNp3', 'np3Target'):
            self.assertIn(token, page, token)
        zh_start = page.index('zh: {')
        en_start = page.index('en: {', zh_start)
        zh_block = page[zh_start:en_start]
        en_block = page[en_start:]
        self.assertIn('tab_np3:', zh_block)
        self.assertIn('tab_np3:', en_block)
        self.assertIn('云创色彩', zh_block)
        self.assertIn('Cloud Color', en_block)
        self.assertNotIn('\\u4e91', page)
        scripts = re.findall(r'<script>(.*?)</script>', page, flags=re.S)
        self.assertTrue(scripts)
        script = scripts[-1]
        node = shutil.which('node')
        if node:
            with tempfile.TemporaryDirectory() as td:
                js = Path(td) / 'page.js'
                js.write_text(script, encoding='utf-8')
                proc = subprocess.run([node, '--check', str(js)], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 0, proc.stderr)
        else:
            self._check_balance(script)

    @staticmethod
    def _check_balance(script):
        pairs = {')': '(', ']': '[', '}': '{'}
        stack = []
        i, n = 0, len(script)

        def skip_string(i, quote):
            i += 1
            while i < n:
                if script[i] == '\\':
                    i += 2
                    continue
                if script[i] == quote:
                    return i + 1
                i += 1
            raise AssertionError('unterminated string literal')

        def scan_template(i):
            while i < n:
                ch = script[i]
                if ch == '\\':
                    i += 2
                    continue
                if ch == '`':
                    return i + 1, False
                if ch == '$' and i + 1 < n and script[i + 1] == '{':
                    return i + 2, True
                i += 1
            raise AssertionError('unterminated template literal')

        def prev_char(idx):
            j = idx - 1
            while j >= 0 and script[j] in ' \t\r\n':
                j -= 1
            return script[j] if j >= 0 else ''

        def prev_word(idx):
            j = idx - 1
            while j >= 0 and script[j] in ' \t\r\n':
                j -= 1
            end = j + 1
            while j >= 0 and (script[j].isalnum() or script[j] in '_$'):
                j -= 1
            return script[j + 1:end]

        while i < n:
            ch = script[i]
            if ch in ('"', "'"):
                i = skip_string(i, ch)
                continue
            if ch == '`':
                i, interp = scan_template(i + 1)
                if interp:
                    stack.append('`')
                continue
            if ch == '/' and i + 1 < n and script[i + 1] == '/':
                j = script.find('\n', i)
                i = n if j < 0 else j + 1
                continue
            if ch == '/' and i + 1 < n and script[i + 1] == '*':
                j = script.find('*/', i + 2)
                if j < 0:
                    raise AssertionError('unterminated block comment')
                i = j + 2
                continue
            if ch == '/':
                pc = prev_char(i)
                pw = prev_word(i)
                is_regex = (pc == '' or pc in '([{:;,=!?&|+-*%^~<>'
                            or pw in ('return', 'typeof', 'case', 'in', 'of', 'new', 'delete', 'void', 'throw', 'else', 'do'))
                if is_regex:
                    i += 1
                    in_class = False
                    while i < n:
                        c = script[i]
                        if c == '\\':
                            i += 2
                            continue
                        if c == '[':
                            in_class = True
                        elif c == ']':
                            in_class = False
                        elif c == '/' and not in_class:
                            i += 1
                            break
                        elif c == '\n':
                            raise AssertionError('unterminated regex literal')
                        i += 1
                    continue
            if ch in '([{':
                stack.append(ch)
            elif ch in ')]}':
                if stack and stack[-1] == '`' and ch == '}':
                    stack.pop()
                    i, interp = scan_template(i + 1)
                    if interp:
                        stack.append('`')
                    continue
                if not stack or stack[-1] != pairs[ch]:
                    raise AssertionError(f'Unbalanced {ch} at offset {i}')
                stack.pop()
            i += 1
        if stack:
            raise AssertionError(f'Unclosed delimiters: {stack}')


if __name__ == '__main__':
    unittest.main()
