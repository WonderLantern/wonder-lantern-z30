# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""The bundled white-box Flexible Color engine is the only .NP3 converter (Cloud Color and Photo LUT)."""
import hashlib
import os
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from z30_extensions import gui
from z30_extensions.host import np3, photo_lut
from z30_extensions.host.cloud_np3 import compiler, nonfc_ops, service

ROOT = Path(__file__).resolve().parents[1]


def _tlv(tag, payload):
    return struct.pack('>II', tag, len(payload)) + payload


def make_np3(version='0310', base_id=0x20, extra=()):
    return b''.join([np3.NP3_MAGIC, _tlv(np3.TAG_VERSION, version.encode()),
                     _tlv(np3.TAG_NAME, b'White'.ljust(20, b'\0')), _tlv(np3.TAG_BASE, struct.pack('>H', base_id)),
                     *(_tlv(tag, payload) for tag, payload in extra), bytes(4)])


CLASSIC = make_np3('0300', 1)
OTHER_BASE = make_np3('0310', 195)
HUE = make_np3(extra=[(0x0B00, bytes([128 + 3, 4]))])


class PackagingTest(unittest.TestCase):
    def test_asset_is_the_pinned_one_and_is_packaged(self):
        self.assertEqual(hashlib.sha256(service.WHITEBOX_ASSETS.read_bytes()).hexdigest(),
                         '758a241fcf89912cdd9aaaea74f62c95434be14d68d36007098c5dff13f3a36a')
        build = (ROOT / 'tools' / 'build_gui_exe.py').read_text(encoding='utf-8')
        self.assertIn("'kaiji_fc_assets.npz'", build)
        self.assertIn('Z30-Direct-ISP-Tool-Whitebox-MIT-NC.txt', build)

    def test_licence_is_carried(self):
        text = (ROOT / 'licenses' / 'Z30-Direct-ISP-Tool-Whitebox-MIT-NC.txt').read_text(encoding='utf-8')
        self.assertIn('Copyright (c) 2026 Miku-Z', text)
        notices = (ROOT / 'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8')
        for token in ('MIT-NC', 'kaiji_fc_assets.npz', 'whitebox_fc.py'):
            self.assertIn(token, notices)

    def test_no_external_module_is_loaded(self):
        with mock.patch.dict(os.environ, {'KAIII_NONFC_SPATIAL_MODULE': 'json'}):
            self.assertFalse(nonfc_ops.spatial_model_status()['available'])
        self.assertNotIn('importlib', Path(nonfc_ops.__file__).read_text(encoding='utf-8'))


class SupportTest(unittest.TestCase):
    def test_reasons(self):
        for raw, word in ((make_np3(), ''), (CLASSIC, '0300'), (OTHER_BASE, 'Vivid'), (HUE, 'Hue')):
            reason = service.unsupported_reason(np3.parse_np3_bytes(raw))
            self.assertEqual(bool(reason), bool(word))
            self.assertIn(word, reason)
        # NX Studio renders these three legacy sliders as no-ops on Flexible Color (checked 2026-12-22).
        sliders = make_np3(extra=[(tag, bytes([128 + 8, 4])) for tag in (0x0800, 0x0900, 0x0A00)])
        self.assertEqual(service.unsupported_reason(np3.parse_np3_bytes(sliders)), '')

    def test_unsupported_files_are_refused_everywhere_and_write_nothing(self):
        api = gui.Api()
        for raw in (CLASSIC, OTHER_BASE, HUE):
            with tempfile.TemporaryDirectory() as td:
                root = Path(td)
                src = root / 'a.NP3'
                src.write_bytes(raw)
                info = api.inspect_np3_file(str(src))
                self.assertEqual((info['ok'], info['key']), (False, 'np3_unsupported'))
                self.assertEqual(api.convert_cloud_np3(str(src), td, 1)['key'], 'np3_failed')
                with self.assertRaises(ValueError):
                    photo_lut.build_yf4_from_np3(src, root / 'x.YF4')
                self.assertEqual([p.name for p in root.rglob('*') if p.is_file()], ['a.NP3'])


class ConvertTest(unittest.TestCase):
    def _convert(self, raw):
        with tempfile.TemporaryDirectory() as td:
            src, cloud, photo = (Path(td) / n for n in ('a.NP3', 'B01.YF4', 'LUT01.YF4'))
            src.write_bytes(raw)
            res = service.convert_np3_to_yf4(src, cloud, title='Same')
            self.assertEqual((res['bytes'], res['title']), (1024, 'Same'))
            self.assertEqual(photo_lut.build_yf4_from_np3(src, photo, title='Same')['compiler'], 'whitebox')
            blob = cloud.read_bytes()
            self.assertEqual(blob, photo.read_bytes())
        flags = struct.unpack_from('<I', blob, 0x64)[0]
        # A pure B&W table has no hue sectors.
        hs01 = bytes(4) if flags & compiler.MIPU_FLAG_BW else b'HS01'
        self.assertEqual((blob[:4], blob[0x60:0x64], blob[0xF0:0xF4], blob[512:516]),
                         (b'ZYF4', b'MP01', hs01, b'RG01'))
        self.assertTrue(flags & compiler.MIPU_FLAG_DIRECT_ISP and flags & compiler.MIPU_FLAG_RGB65)
        return flags

    def test_colour_recipe(self):
        self.assertFalse(self._convert(make_np3()) & compiler.MIPU_FLAG_BW)

    def test_curve_without_control_points_is_refused(self):
        samples = struct.pack('>257H', *(i * 127 for i in range(257)))
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / 'a.NP3'
            src.write_bytes(make_np3(extra=[(np3.TAG_CURVE, b'I0' + bytes(62) + samples)]))
            with self.assertRaisesRegex(ValueError, 'control points'):
                service.convert_np3_to_yf4(src, Path(td) / 'x.YF4')

    def test_fully_desaturated_recipe_is_black_and_white(self):
        raw = make_np3(extra=[(0x1E00, struct.pack('<H', 0x0180 - 100))])
        self.assertTrue(self._convert(raw) & compiler.MIPU_FLAG_BW)

    def test_rg01_black_point_stays_anchored_and_neutral(self):
        from z30_extensions.host.cloud_np3 import whitebox_compiler as wc
        import numpy as np

        presets_dir = ROOT / 'src' / 'z30_extensions' / 'host' / 'cloud_np3' / 'presets'
        assets = wc.wfc.load_assets()
        pre_blk = wc.invert_stock_to_pre_lin(np.zeros((1, 3), dtype=np.float64))
        for fname in ('hidamari.np3', 'japanesque-film.np3'):
            src = presets_dir / fname
            self.assertTrue(src.is_file(), f'missing bundled preset: {src}')
            ev = wc.WhiteboxDirectEvaluator(src, assets=assets)
            tgt0 = ev(np.zeros((1, 3), dtype=np.float64))[0] * 255.0
            mp, hs, rg, _fit = wc.compile_eval_fn_to_rgb65_isp(ev, joint=True)
            r0, g0, b0 = rg['rgb_r'][0], rg['rgb_g'][0], rg['rgb_b'][0]
            self.assertLessEqual(max(r0, g0, b0) - min(r0, g0, b0), 40, fname)
            c65 = np.array([rg['rgb_r'], rg['rgb_g'], rg['rgb_b']], dtype=np.float64) / 4095.0
            cm = mp['cmat']
            cm6 = [cm[1] / 1024, cm[2] / 1024, cm[3] / 1024, cm[5] / 1024, cm[6] / 1024, cm[7] / 1024]
            y2c5 = [v / 1024 for v in mp['y2c']]
            sim0 = wc.b16_forward_rgb65_hsl(pre_blk, c65, cm6, y2c5, np.array(hs['sectors'], dtype=np.float64))[0] * 255.0
            self.assertLessEqual(float(np.max(np.abs(sim0 - tgt0))), 3.0, f'{fname}: tgt0={tgt0} sim0={sim0}')

        # Intentional tinted black lift must be preserved rather than forced neutral.
        blk_tint = np.array([10.0, 15.0, 28.0]) / 255.0
        mp, hs, rg, _fit = wc.compile_eval_fn_to_rgb65_isp(
            lambda rgb: blk_tint + (1.0 - blk_tint) * np.asarray(rgb, dtype=np.float64), joint=True
        )
        c65 = np.array([rg['rgb_r'], rg['rgb_g'], rg['rgb_b']], dtype=np.float64) / 4095.0
        cm = mp['cmat']
        cm6 = [cm[1] / 1024, cm[2] / 1024, cm[3] / 1024, cm[5] / 1024, cm[6] / 1024, cm[7] / 1024]
        y2c5 = [v / 1024 for v in mp['y2c']]
        sim_tint = wc.b16_forward_rgb65_hsl(pre_blk, c65, cm6, y2c5, np.array(hs['sectors'], dtype=np.float64))[0] * 255.0
        self.assertLessEqual(float(np.max(np.abs(sim_tint - blk_tint * 255.0))), 2.5, f'tinted sim0={sim_tint}')

    def test_hsl_sector_mapping_cardinal_axes_and_continuity(self):
        import numpy as np
        from z30_extensions.host.cloud_np3 import whitebox_compiler as wc

        self.assertEqual(sorted(wc.HSL_HUE_TO_HW), list(range(wc.HSL_SECTORS)))
        self.assertEqual(wc.HSL_PHASE_OFFSET, 0.0)
        # Cardinal axes in EXPEED 6 2's-complement quadrant mirroring:
        # 0 deg -> hw=8, 90 deg -> hw=24, 180 deg -> hw=0, 270 deg -> hw=16.
        self.assertEqual(
            (wc.HSL_HUE_TO_HW[0], wc.HSL_HUE_TO_HW[8], wc.HSL_HUE_TO_HW[16], wc.HSL_HUE_TO_HW[24]),
            (8, 24, 0, 16),
        )

        # Exact positive-scale-invariant BT.601 -> unnormalized BT.709 L1 equivalence, including neutral grey.
        rng = np.random.default_rng(20261226)
        rgb = np.vstack((np.zeros((1, 3)), np.full((1, 3), 0.5), rng.uniform(0.0, 1.0, size=(256, 3))))
        cb6 = -0.168736 * rgb[:, 0] - 0.331264 * rgb[:, 1] + 0.5 * rgb[:, 2]
        cr6 = 0.5 * rgb[:, 0] - 0.418688 * rgb[:, 1] - 0.081312 * rgb[:, 2]
        y7 = 0.2126 * rgb[:, 0] + 0.7152 * rgb[:, 1] + 0.0722 * rgb[:, 2]
        cb7_ref, cr7_ref = rgb[:, 2] - y7, rgb[:, 0] - y7
        h0, h1, fr = wc._hsl_sector_index(cb6, cr6)
        self.assertTrue(np.all(np.isfinite(fr)))
        self.assertTrue(np.all((fr >= 0.0) & (fr < 1.0)))
        self.assertTrue(np.all((h0 >= 0) & (h0 < wc.HSL_SECTORS)))
        self.assertTrue(np.all((h1 >= 0) & (h1 < wc.HSL_SECTORS)))
        self.assertLess(float(np.max(np.abs((1.890188 * cb6 + 0.212685 * cr6) - cb7_ref))), 1e-5)
        self.assertLess(float(np.max(np.abs((0.118188 * cb6 + 1.614685 * cr6) - cr7_ref))), 1e-5)

        # Bilateral continuity across all four cardinal axes without cross-quadrant jumps.
        inv_m = np.linalg.inv(np.array([[1.890188, 0.212685], [0.118188, 1.614685]], dtype=np.float64))
        for deg, expected_hw in ((0.0, 8), (90.0, 24), (180.0, 0), (270.0, 16)):
            weights = []
            for eps in (-1e-4, 0.0, 1e-4):
                rad = np.radians(deg + eps)
                cb_t, cr_t = inv_m @ np.array([np.cos(rad), np.sin(rad)])
                i0, i1, f = wc._hsl_sector_index(np.array([cb_t]), np.array([cr_t]))
                hw0, hw1, fv = wc.HSL_HUE_TO_HW[int(i0[0])], wc.HSL_HUE_TO_HW[int(i1[0])], float(f[0])
                dom_hw = hw0 if fv < 0.5 else hw1
                self.assertEqual(dom_hw, expected_hw, f'deg={deg}+{eps}: hw0={hw0} hw1={hw1} fr={fv}')
                w_exp = (1.0 - fv if hw0 == expected_hw else 0.0) + (fv if hw1 == expected_hw else 0.0)
                weights.append(w_exp)
            self.assertTrue(all(w > 0.999 for w in weights), f'deg={deg}: axis weights={weights}')


if __name__ == '__main__':
    unittest.main()
