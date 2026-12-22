# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Tests for the standalone Cloud Color (.NP3 -> 1 KiB Direct-ISP .YF4) builder module."""
import base64
import inspect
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
from z30_extensions.host.cloud_np3 import compiler, hald, service


def _tlv(tag, payload):
    return struct.pack('>II', tag, len(payload)) + payload


def make_np3(name='CloudTest', version='0300', base_id=1):
    parts = [
        np3.NP3_MAGIC,
        _tlv(np3.TAG_VERSION, version.encode('ascii')),
        _tlv(np3.TAG_NAME, name.encode('ascii')[:20].ljust(20, b'\x00')),
        _tlv(np3.TAG_BASE, struct.pack('>H', base_id)),
        _tlv(0x00000600, bytes([128 + 4, 0x04])),
        _tlv(0x00000A00, bytes([128 + 3, 0x04])),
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


class NxFallbackTest(unittest.TestCase):
    """'auto' picks NX Studio when it is installed; a refused render must not lose the conversion."""

    def _convert(self, engine, render):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        np3_path = root / 'CloudTest.NP3'
        np3_path.write_bytes(make_np3('CloudTest'))
        with mock.patch.object(service, 'find_nx_studio', return_value=root / 'NXStudio.exe'), \
                mock.patch.object(service, '_find_saveprocess', return_value=root / 'SaveProcess.exe'), \
                mock.patch.object(service, 'find_hald_nef', return_value=str(root / 'hald.NEF')), \
                mock.patch.object(service, '_render_grid65_via_nx', side_effect=render):
            return service.convert_np3_to_yf4(np3_path, root / 'B01.YF4', engine=engine), root / 'B01.YF4'

    def test_auto_falls_back_to_math_and_says_why(self):
        refused = RuntimeError('NX Studio headless export failed for CloudTest.NP3: FINISH ERROR_NotSupported')
        res, out = self._convert('auto', refused)
        self.assertEqual(res['engine_used'], 'math')
        self.assertIn('ERROR_NotSupported', res['nx_error'])
        self.assertEqual(out.stat().st_size, 1024)

    def test_explicit_nx_still_reports_the_failure(self):
        with self.assertRaises(RuntimeError):
            self._convert('nx', RuntimeError('FINISH ERROR_NotSupported'))

    def _flexible(self, engine, render, nx_installed=True):
        from tests.test_np3_and_direct_isp import _make_np3
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        root = Path(td.name)
        np3_path = root / 'Flex.NP3'
        np3_path.write_bytes(_make_np3(version='0310', name='Flex'))
        with mock.patch.object(service, 'find_nx_studio', return_value=root / 'NXStudio.exe'), \
                mock.patch.object(service, '_find_saveprocess', return_value=(root / 'SaveProcess.exe') if nx_installed else None), \
                mock.patch.object(service, 'find_hald_nef', return_value=str(root / 'hald.NEF')), \
                mock.patch.object(service, '_render_grid65_via_nx', side_effect=render):
            res = service.convert_np3_to_yf4(np3_path, root / 'B01.YF4', engine=engine)
        return res, np3_path, root / 'B01.YF4'

    def test_flexible_color_renders_with_nx(self):
        grid = np.zeros((65, 65, 65, 3), dtype=np.uint16)
        axis = np.round(np.linspace(0, 65535, 65)).astype(np.uint16)
        grid[..., 0], grid[..., 1], grid[..., 2] = axis[:, None, None], axis[None, :, None], axis[None, None, :]
        res, _np3, _out = self._flexible('auto', lambda *a, **k: grid)
        self.assertEqual((res['engine_used'], res['nx_error']), ('nx', ''))

    def test_flexible_color_without_nx_uses_the_photo_lut_basis(self):
        from z30_extensions.host import photo_lut
        render = mock.Mock()
        for engine, installed, refused in (('auto', False, None), ('math', True, None),
                                           ('auto', True, RuntimeError('FINISH ERROR_NotSupported'))):
            render.side_effect = refused
            res, np3_path, out = self._flexible(engine, render, nx_installed=installed)
            self.assertEqual(res['engine_used'], 'flexible_basis')
            self.assertEqual(bool(res['nx_error']), refused is not None)
            ref = photo_lut.build_yf4_from_np3(np3_path, out.with_name('photo_lut.YF4'))
            self.assertEqual(ref['compiler'], 'flexible_basis')
            cloud, photo = out.read_bytes(), out.with_name('photo_lut.YF4').read_bytes()
            self.assertEqual(cloud[:48], photo[:48])     # magic, sizes and the tables' SHA-256
            self.assertEqual(cloud[80:], photo[80:])     # MP01 + HS01 + RG01

    def test_auto_sharpness_gets_the_values_nx_studio_writes(self):
        from z30_extensions.host.cloud_np3 import nx_sidecar
        from tests.test_np3_and_direct_isp import _make_np3

        def with_auto(raw):
            out = bytearray(raw)
            for tag in nx_sidecar.FLEXIBLE_AUTO_SHARPNESS:
                at = raw.find(struct.pack('>II', tag, 2))
                if at >= 0:
                    out[at + 8] = 0xFF
            return bytes(out)

        flex = with_auto(_make_np3(version='0310'))
        fixed = nx_sidecar.resolve_auto_sharpness(flex)
        for tag, value in nx_sidecar.FLEXIBLE_AUTO_SHARPNESS.items():
            at = fixed.find(struct.pack('>II', tag, 2))
            self.assertEqual(fixed[at + 8], value)
        self.assertEqual(sum(a != b for a, b in zip(flex, fixed)), 3)
        explicit = _make_np3(version='0310')
        self.assertEqual(nx_sidecar.resolve_auto_sharpness(explicit), explicit)
        classic = with_auto(_make_np3(version='0300', base_id=1))
        self.assertEqual(nx_sidecar.resolve_auto_sharpness(classic), classic)
        xml = nx_sidecar.inject_np3_into_nksc(
            '&lt;ExportData&gt;x&lt;/ExportData&gt;&lt;ExportDataSize&gt;1&lt;/ExportDataSize&gt;'
            '&lt;CustomData&gt;x&lt;/CustomData&gt;&lt;CustomDataSize&gt;1&lt;/CustomDataSize&gt;', flex)
        self.assertIn(base64.b64encode(fixed).decode()[:60], xml)

    def test_page_shows_the_fallback(self):
        from wl_builder import app as wl_app
        page = (Path(wl_app.__file__).with_name('page.html')).read_text(encoding='utf-8')
        self.assertIn("t('np3_nx_fallback', {d: r.nx_error})", page)


class HaldNefDownloadTest(unittest.TestCase):
    """The master Hald NEF comes from one pinned release and is kept only if its SHA-256 matches."""

    BODY = b'hald-nef-test-body' * 4096

    def _response(self, body):
        resp = mock.MagicMock()
        resp.__enter__.return_value = resp
        chunks = [body[i:i + 1024 * 1024] for i in range(0, len(body), 1024 * 1024)] + [b'']
        resp.read.side_effect = chunks
        return resp

    def _pin(self, body):
        import hashlib
        return mock.patch.multiple(service, HALD_NEF_SHA256=hashlib.sha256(body).hexdigest(),
                                   HALD_NEF_BYTES=len(body), _verified={})

    def test_one_pinned_url_with_its_digest(self):
        from z30_extensions.host.cloud_np3 import nx_sidecar
        self.assertEqual(service.HALD_NEF_URL,
                         'https://github.com/Miku-Z/z30-direct-isp-tool/releases/download/v6.0/Z30_HaldMaster_v2.NEF')
        self.assertRegex(service.HALD_NEF_SHA256, r'^[0-9a-f]{64}$')
        self.assertEqual(service.HALD_NEF_BYTES, 38380160)
        self.assertFalse(hasattr(nx_sidecar, 'HALD_NEF_URLS'))
        self.assertNotIn('releases/latest', inspect.getsource(nx_sidecar))

    def test_download_keeps_only_a_matching_file(self):
        with tempfile.TemporaryDirectory() as td, self._pin(self.BODY):
            dest = Path(td)
            for body in (self.BODY[:-1] + b'X', self.BODY[:-5]):
                with mock.patch.object(service.urllib.request, 'urlopen', return_value=self._response(body)):
                    with self.assertRaises(ValueError):
                        service.download_hald_nef(dest)
                self.assertEqual(list(dest.iterdir()), [])
            with mock.patch.object(service.urllib.request, 'urlopen', return_value=self._response(self.BODY)) as get:
                final = service.download_hald_nef(dest)
            get.assert_called_once_with(service.HALD_NEF_URL, timeout=180)
            self.assertEqual(final, dest / service.HALD_NEF_NAME)
            self.assertEqual(final.read_bytes(), self.BODY)
            self.assertEqual(sorted(p.name for p in dest.iterdir()), [service.HALD_NEF_NAME])

    def test_cached_file_must_match(self):
        with tempfile.TemporaryDirectory() as td, self._pin(self.BODY), \
                mock.patch.object(service, 'default_cache_dir', return_value=Path(td)):
            cached = Path(td) / service.HALD_NEF_NAME
            cached.write_bytes(self.BODY[:-1] + b'X')
            self.assertEqual(service.find_hald_nef(), '')
            cached.write_bytes(self.BODY)
            self.assertEqual(service.find_hald_nef(), str(cached))

    def test_program_carried_nef_comes_before_the_cache(self):
        with tempfile.TemporaryDirectory() as td, self._pin(self.BODY):
            root = Path(td)
            program = root / 'program' / 'z30_extensions' / 'host' / 'cloud_np3' / 'assets'
            program.mkdir(parents=True)
            cache = root / 'cache'
            cache.mkdir()
            (cache / service.HALD_NEF_NAME).write_bytes(self.BODY)
            carried = program / service.HALD_NEF_NAME
            carried.write_bytes(self.BODY[:-1] + b'X')
            with mock.patch.object(service, 'default_cache_dir', return_value=cache), \
                    mock.patch.object(service, 'bundled_assets_dir', return_value=root / 'downloaded-src'), \
                    mock.patch.object(service.sys, '_MEIPASS', str(root / 'program'), create=True):
                self.assertEqual(service.find_hald_nef(), str(cache / service.HALD_NEF_NAME))
                carried.write_bytes(self.BODY)
                self.assertEqual(service.find_hald_nef(), str(carried))

    def test_packaged_builder_carries_the_checked_nef_and_its_licence(self):
        root = Path(service.__file__).resolve().parents[4]
        build = (root / 'tools' / 'build_gui_exe.py').read_text(encoding='utf-8')
        self.assertIn('hald_nef = hald_master_nef()', build)
        self.assertIn('service.is_genuine_hald_nef(path)', build)
        self.assertIn("'Z30-Direct-ISP-Tool-MIT.txt'", build)
        self.assertTrue((root / 'licenses' / 'Z30-Direct-ISP-Tool-MIT.txt').is_file())
        self.assertIn('licenses/Z30-Direct-ISP-Tool-MIT.txt', (root / 'THIRD_PARTY_NOTICES.md').read_text(encoding='utf-8'))

    def test_sidecar_download_goes_through_the_checked_path(self):
        from z30_extensions.host.cloud_np3 import nx_sidecar
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / 'assets' / 'Z30_HaldMaster_v2.NEF'
            with mock.patch.object(service, 'download_hald_nef', return_value=target) as down:
                self.assertEqual(nx_sidecar.ensure_hald_master_nef(target), target)
            down.assert_called_once_with(dest_path=target)
            with mock.patch.object(service, 'download_hald_nef', side_effect=ValueError('digest')):
                with self.assertRaises(FileNotFoundError):
                    nx_sidecar.ensure_hald_master_nef(target)


class ServiceConvertTest(unittest.TestCase):
    def test_detect_environment_shape_and_asset_paths(self):
        env = service.detect_environment()
        self.assertTrue(env['ok'])
        for key in ('nx_available', 'nx_path', 'hald_nef_ready', 'hald_nef_path', 'hald_nef_url', 'cache_dir'):
            self.assertIn(key, env)
        self.assertEqual(service.NP3_SLOTS, 16)
        self.assertEqual(service.HALD_NEF_NAME, 'Z30_HaldMaster_v2.NEF')
        self.assertIn('/releases/download/v6.0/Z30_HaldMaster_v2.NEF', service.HALD_NEF_URL)
        self.assertTrue((service.bundled_assets_dir() / 'z30_hald_v2_template.nksc').is_file())
        self.assertTrue((service.bundled_assets_dir() / 'z30_std_v2_base.npz').is_file())
        self.assertEqual(service.default_cache_dir().name, 'cloud_np3_cache')

    def test_convert_np3_math_produces_valid_1kib_yf4(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            np3_path = root / 'CloudTest.NP3'
            np3_path.write_bytes(make_np3('CloudTest'))
            out = root / 'out' / 'B01.YF4'
            res = service.convert_np3_to_yf4(np3_path, out, title='MyTitle', engine='math')
            self.assertEqual(res['bytes'], 1024)
            self.assertEqual(res['title'], 'MyTitle')
            self.assertEqual(res['engine_used'], 'math')
            self.assertEqual(res['file'], str(out))
            self.assertIsInstance(res['elapsed_s'], float)
            raw = out.read_bytes()
            self.assertEqual(len(raw), 1024)
            self.assertEqual(struct.unpack_from('<I', raw, 0)[0], compiler.YF4_MAGIC)
            self.assertEqual(struct.unpack_from('<I', raw, 0x60)[0], compiler.MIPU_MAGIC)
            flags = struct.unpack_from('<I', raw, 0x64)[0]
            self.assertTrue(flags & compiler.MIPU_FLAG_DIRECT_ISP)
            self.assertTrue(flags & compiler.MIPU_FLAG_RGB65)
            self.assertEqual(struct.unpack_from('<I', raw, 0xF0)[0], compiler.HSL_MAGIC)
            self.assertEqual(struct.unpack_from('<I', raw, 512)[0], compiler.RGB65_MAGIC)
            self.assertEqual(raw[48:80].split(b'\0', 1)[0].decode('ascii'), 'MyTitle')
            with self.assertRaises(ValueError):
                service.convert_np3_to_yf4(np3_path, root / 'x.YF4', engine='bogus')
            with mock.patch.object(service, 'default_cache_dir', return_value=root / 'empty_cache'):
                with self.assertRaises(ValueError):
                    service.convert_np3_to_yf4(np3_path, root / 'y.YF4', engine='nx', hald_nef_path='')

    def test_custom_nx_dir_detection(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            empty_dir = root / 'empty_nx'
            empty_dir.mkdir()
            env_bad = service.detect_environment(custom_nx_dir=str(empty_dir))
            self.assertFalse(env_bad['nx_available'])
            self.assertEqual(env_bad['nx_path'], '')

            odd_dir = root / 'WeirdPath' / 'NikonCustom'
            odd_dir.mkdir(parents=True)
            sp = odd_dir / 'SaveProcess.exe'
            sp.write_bytes(b'MZ')
            env_ok = service.detect_environment(custom_nx_dir=str(odd_dir))
            self.assertTrue(env_ok['nx_available'])
            self.assertEqual(Path(env_ok['nx_path']), sp)
            self.assertEqual(Path(env_ok['nx_dir']), odd_dir)

            env_exe = service.detect_environment(custom_nx_dir=str(sp))
            self.assertTrue(env_exe['nx_available'])
            self.assertEqual(Path(env_exe['nx_dir']), odd_dir)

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

    def test_v7_camera_standard_baseline_disables_cam2nx_by_default(self):
        self.assertFalse(inspect.signature(hald.tiff_to_cube_text).parameters['apply_cam2nx'].default)
        x_base, sp_std = hald.load_or_build_base(service.bundled_assets_dir() / 'z30_std_v2_base.npz', None)
        self.assertEqual(x_base.shape, (4930, 3))
        self.assertEqual(sp_std.shape, (4930,))
        mid_gray_idx = 8 * 289 + 8 * 17 + 8
        self.assertGreater(float(x_base[mid_gray_idx].mean()), 0.476)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            hald_nef = root / 'Hald.NEF'
            hald_nef.write_bytes(b'NEF')
            np3_path = root / 'Test.NP3'
            np3_path.write_bytes(make_np3('Test'))
            seen = {}

            def fake_tiff(src_tif, title, base_cache, apply_cam2nx=False):
                seen['apply_cam2nx'] = apply_cam2nx
                cube = 'LUT_3D_SIZE 2\n' + '\n'.join(f'{r} {g} {b}' for b in (0, 1) for g in (0, 1) for r in (0, 1)) + '\n'
                return cube, None, ''

            with mock.patch.object(service, 'find_nx_studio', return_value='NX'), \
                 mock.patch.object(service, '_find_saveprocess', return_value=Path('SaveProcess.exe')), \
                 mock.patch('z30_extensions.host.cloud_np3.nx_sidecar.render_np3_hald_headless'), \
                 mock.patch('z30_extensions.host.cloud_np3.hald.tiff_to_cube_text', side_effect=fake_tiff):
                service._render_grid65_via_nx(np3_path, hald_nef, 'Test')
            self.assertIs(seen.get('apply_cam2nx'), False)

    def test_np3_color_grading_balance_expands_highlights_when_positive(self):
        rec_hi = np3.parse_np3_bytes(make_np3('BalPos'))
        rec_hi['color_grading'] = {
            'zones': [
                {'hue': 0, 'chroma': 0, 'brightness': -40},
                {'hue': 180, 'chroma': 0, 'brightness': 0},
                {'hue': 0, 'chroma': 0, 'brightness': 40},
            ],
            'blending': 50,
            'balance': 80,
        }
        rec_lo = dict(rec_hi, color_grading=dict(rec_hi['color_grading'], balance=-80))
        mid = np.array([[0.45, 0.45, 0.45]], dtype=np.float64)
        out_hi = np3.evaluate_np3_rgb(mid, rec_hi)[0]
        out_lo = np3.evaluate_np3_rgb(mid, rec_lo)[0]
        self.assertGreater(float(out_hi.mean()), float(out_lo.mean()))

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
            env = api.cloud_np3_env()
            self.assertTrue(env['ok'])
            self.assertIn('hald_nef_url', env)
            self.assertEqual(api.cloud_np3_env(str(root / 'missing.nef'))['hald_nef_ready'], False)
            missing = api.inspect_np3_slots(str(root / 'missing'))
            self.assertFalse(missing['ok'])
            self.assertEqual(missing['np3_slots'], [])
            before = api.inspect_np3_slots(str(root))
            self.assertTrue(before['ok'])
            self.assertEqual(len(before['np3_slots']), 16)

            info = api.inspect_np3_file(str(np3_path))
            self.assertTrue(info['ok'])
            self.assertEqual(info['version'], '0300')
            self.assertEqual(info['name'], 'GuiLook.NP3')
            self.assertEqual(info['stem'], 'GuiLook')
            self.assertEqual(info['base_name'], 'Standard')
            self.assertFalse(info['monochrome'])
            self.assertFalse(info['has_curve'])
            bad = root / 'bad.NP3'
            bad.write_bytes(b'nope')
            self.assertFalse(api.inspect_np3_file(str(bad))['ok'])
            self.assertFalse(api.inspect_np3_file('')['ok'])

            for bad_slot in (0, 17, 'x'):
                r = api.convert_cloud_np3(str(np3_path), str(root), bad_slot, engine='math')
                self.assertFalse(r['ok'])
            r = api.convert_cloud_np3(str(np3_path), str(root), 1, title='GuiTitle', engine='math')
            self.assertTrue(r['ok'], r)
            self.assertEqual(r['slot'], 1)
            self.assertEqual(r['rel'], 'Z30/NP3/B01.YF4')
            self.assertEqual(r['title'], 'GuiTitle')
            self.assertEqual(r['bytes'], 1024)
            self.assertEqual(r['engine_used'], 'math')
            self.assertIsInstance(r['elapsed_s'], float)
            target = root / 'Z30' / 'NP3' / 'B01.YF4'
            self.assertTrue(target.is_file())
            self.assertEqual(target.stat().st_size, 1024)
            slot1 = next(s for s in r['np3_slots'] if s['slot'] == 1)
            self.assertTrue(slot1['exists'] and slot1['valid'])
            self.assertEqual(slot1['title'], 'GuiTitle')

            dup = api.convert_cloud_np3(str(np3_path), str(root), 1, title='GuiTitle', engine='math', overwrite=False)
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
        for token in ('data-tab=np3', 'id=tab-np3', 'convert_cloud_np3', 'cloud_np3_env',
                      'inspect_np3_slots', 'delete_cloud_np3_slot', 'download_hald_nef',
                      'choose_np3', 'choose_hald_nef', 'choose_nx_dir',
                      'np3DetectEnv', 'np3PickNx', 'np3ResetNx',
                      'np3SlotAuto', 'np3CheckTicket',
                      'np3DownloadNef', 'np3PickNef',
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
