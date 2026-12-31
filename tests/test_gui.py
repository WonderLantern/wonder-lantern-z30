# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import base64
import errno
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from z30_extensions import gui, sound_wav
from z30_extensions.features.card import loader as card_loader
from z30_extensions.cli import build_to_files


class GuiHelperTests(unittest.TestCase):
    def test_check_source(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'fw.bin'
            self.assertEqual(gui.check_source(path), 'missing')
            path.write_bytes(b'abc')
            self.assertEqual(gui.check_source(path), 'bad')
            with patch.object(gui, 'CONTAINER_SIZE', 3):
                self.assertEqual(gui.check_source(path), 'bad')
                with patch.object(gui, 'CONTAINER_SHA256', hashlib.sha256(b'abc').hexdigest()):
                    self.assertEqual(gui.check_source(path), 'ok')

    def test_selected_presets(self):
        self.assertEqual(gui.selected_presets({'full': True, 'm900': True}), ['full'])
        self.assertEqual(gui.selected_presets({'full': True, 'date-stamp': True}), ['full'])
        self.assertEqual(gui.OPT_IN_PRESETS, ('liveview-dual', 'level-type-a', 'nef-uncompressed', 'nef-compressed',
                                             'battery-percent', 'net-priority', 'af-priority', 'subject-shield', 'track-recover', 'face-v2', 'bird-v1', 'color-five-ui'))
        self.assertEqual(gui.selected_presets({'full': True, 'portrait-ui': True}), ['full'])
        self.assertEqual(gui.selected_presets({'full': True, 'nef-menu': True}), ['full'])
        self.assertEqual(gui.selected_presets({'full': True, 'nef-compressed': True}), ['full', 'nef-compressed'])
        self.assertEqual(gui.selected_presets({'nef-menu': True, 'm900': True}), ['m900', 'nef-menu'])
        self.assertEqual(gui.selected_presets({'wifi-5ghz': True, 'm900': True}), ['m900', 'wifi-5ghz'])
        self.assertEqual(gui.selected_presets({}), [])

    def test_next_free_kit(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            self.assertEqual(gui.next_free_kit(folder).name, 'card')
            (folder / 'card').mkdir()
            self.assertEqual(gui.next_free_kit(folder).name, 'card-2')

    def test_output_problem(self):
        with tempfile.TemporaryDirectory() as folder:
            kit = Path(folder) / 'card'
            self.assertIsNone(gui.output_problem('loader', kit))
            # A card file needs no loader folder: it is built for this program's loader EG.
            self.assertIsNone(gui.output_problem('patch', kit))
            self.assertEqual(gui.has_resident(kit), 'none')
            (kit / 'Z30').mkdir(parents=True)
            (kit / 'Z30' / 'WL.PATCH').write_bytes(b'')
            self.assertIsNone(gui.output_problem('loader', kit))
            (kit / 'EG209020.BIN').write_bytes(b'')
            self.assertEqual(gui.output_problem('loader', kit)[0], 'kit_exists')
            (kit / 'Z30' / 'WL.PATCH').rename(kit / 'old.PATCH')
            self.assertEqual(gui.output_problem('patch', kit)[0], 'half_resident')
            (kit / 'old.PATCH').rename(kit / 'Z30' / 'WL.PATCH')
            (kit / 'EG209020.json').write_text('')
            self.assertEqual(gui.has_resident(kit), 'both')
            self.assertEqual(gui.output_problem('patch', kit)[0], 'kit_exists')
            (kit / 'Z30' / 'WL.PATCH').unlink()
            self.assertIsNone(gui.output_problem('patch', kit))
            self.assertEqual(gui.latest_kit(Path(folder)), kit)

    def test_every_preset_has_titles(self):
        for language in ('zh', 'en'):
            self.assertEqual(set(gui.PRESET_TITLES[language]), set(gui.PRESETS))

    def test_every_preset_has_english_label(self):
        self.assertEqual(set(gui.PRESET_LABELS_EN), set(gui.PRESETS))

    def test_run_build_always_uses_the_menu_tab(self):
        kit = dict(written=[], resident_sha256='x', resident=SimpleNamespace(identity=1), patch_bytes=1,
                   resident_from='built')
        for mode in gui.MODES:
            with patch('z30_extensions.card.write_kit', return_value=kit) as write_kit:
                gui.run_build(mode, Path('eg.bin'), ['focal-length'], Path('out'))
            self.assertIs(write_kit.call_args.kwargs['menu_tab'], True)
            self.assertIs(write_kit.call_args.kwargs['rebuild_resident'], mode == 'patch')

    def test_run_build_passes_mods_except_for_the_loader(self):
        kit = dict(written=[], resident_sha256='x', resident=SimpleNamespace(identity=1), patch_bytes=1,
                   resident_from='built', mods=[dict(file='M900.PAT')], restore=['card code: OK'])
        for mode in gui.MODES:
            with patch('z30_extensions.card.write_kit', return_value=kit) as write_kit:
                result = gui.run_build(mode, Path('eg.bin'), ['focal-length'], Path('out'), mods=['m900'])
            self.assertEqual(write_kit.call_args.kwargs.get('mods'), None if mode == 'loader' else ['m900'])
            self.assertEqual((result['mods'], result['restore']), (['M900.PAT'], ['card code: OK']))

    def test_available_mods_offers_prebuilt_pat_files(self):
        from z30_extensions import card
        with tempfile.TemporaryDirectory() as folder:
            mods = Path(folder) / 'mods'
            mods.mkdir()
            meta = card.ModMeta('wl.t.pre', name='Prebuilt')
            (mods / 'pre.pat').write_bytes(card.pack(card.CardPatch(0, bytes(16), [], meta=meta)))
            (mods / 'junk.pat').write_bytes(b'not a patch')
            with patch.dict(os.environ, {gui.MODS_ENV: ''}):
                self.assertEqual(gui.available_mods(Path(folder)), [])     # frozen: hidden by default
            with patch('z30_extensions.mod_set.catalog', return_value={}),                     patch.dict(os.environ, {gui.MODS_ENV: '1'}):
                offered = gui.available_mods(Path(folder))
            self.assertEqual(offered, [dict(id=str(mods / 'pre.pat'), file='PRE.PAT', title='Prebuilt')])
            with patch('z30_extensions.mod_set.catalog', return_value={'m900': Path('m900.c')}),                     patch.object(gui, 'has_mod_toolchain', return_value=False),                     patch.dict(os.environ, {gui.MODS_ENV: '1'}):
                self.assertEqual(len(gui.available_mods(Path(folder))), 1)     # no gcc: no catalog
            api = gui.Api()
            api._base = Path(folder)
            with patch.object(gui, 'check_source', return_value='ok'):
                result = api.build('patch', 'eg.bin', {'full': True}, folder, mods=['../evil.c'])
            self.assertEqual((result['ok'], result['detail']), (False, 'Unknown mod: ../evil.c'))

    def test_patch_folder_skips_used_kits(self):
        with tempfile.TemporaryDirectory() as folder:
            api = gui.Api()
            api._base = Path(folder)
            self.assertEqual(api.patch_folder().name, 'card')
            kit = Path(folder) / 'output' / 'card'
            kit.mkdir(parents=True)
            (kit / 'EG209020.BIN').write_bytes(b'')
            (kit / 'EG209020.json').write_text('')
            self.assertEqual(api.patch_folder(), kit)
            (kit / 'Z30').mkdir()
            (kit / 'Z30' / 'WL.PATCH').write_bytes(b'')
            self.assertEqual(api.patch_folder().name, 'card-2')

    def test_build_to_files_refuses_existing_output(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'eg.bin'
            source.write_bytes(b'eg')
            output = Path(folder) / 'out.BIN'
            output.write_bytes(b'old')
            with patch('z30_extensions.cli.build', return_value=(b'new', {'sha256': 'x'})), \
                    self.assertRaises(FileExistsError):
                build_to_files(source, ['m900'], output, extracted_eg=True)
            self.assertEqual(output.read_bytes(), b'old')
            self.assertFalse(output.with_suffix('.json').exists())

    def test_sound_wav_encode_validate_and_examples(self):
        pcm = b'\x00\x00\xff\x7f\x00\x80'
        wav = sound_wav.encode_canonical_wav(pcm)
        self.assertEqual(len(wav), 44 + len(pcm))
        self.assertEqual(sound_wav.validate_canonical_wav(wav), len(pcm))
        with self.assertRaises(ValueError):
            sound_wav.encode_canonical_wav(b'')
        with self.assertRaises(ValueError):
            sound_wav.encode_canonical_wav(b'\x00')
        with self.assertRaises(ValueError):
            sound_wav.encode_canonical_wav(b'\x00' * (sound_wav.MAX_DATA_BYTES + 2))
        with self.assertRaises(ValueError):
            sound_wav.validate_canonical_wav(wav[:24] + b'\x44\xac\x00\x00' + wav[28:])
        for slot in (1, 2, 3, 4):
            ex = sound_wav.example_wav(slot)
            self.assertGreater(sound_wav.validate_canonical_wav(ex), 0)

    def test_api_sound_endpoints(self):
        with tempfile.TemporaryDirectory() as folder:
            api = gui.Api()
            api._base = Path(folder)
            init = api.initial()
            self.assertIn('sound', init['outputs'])

            ex = api.example_sound(2)
            self.assertTrue(ex['ok'])
            raw_wav = base64.b64decode(ex['data_b64'])
            self.assertGreater(sound_wav.validate_canonical_wav(raw_wav), 0)
            self.assertFalse(api.example_sound(9)['ok'])

            pcm = raw_wav[44:]
            pcm_b64 = base64.b64encode(pcm).decode('ascii')
            out_dir = Path(folder) / 'sound_out'

            # Save to root slot SHUTTER.WAV
            r1 = api.save_sound(str(out_dir), 'root', pcm_b64, overwrite=False)
            self.assertTrue(r1['ok'])
            self.assertEqual(r1['rel'], 'SHUTTER.WAV')
            self.assertEqual((out_dir / 'SHUTTER.WAV').read_bytes(), raw_wav)

            # Refuse overwrite by default
            r2 = api.save_sound(str(out_dir), 'root', pcm_b64, overwrite=False)
            self.assertFalse(r2['ok'])
            self.assertEqual(r2['key'], 'sound_exists')

            # Allow overwrite when requested
            r3 = api.save_sound(str(out_dir), 'root', pcm_b64, overwrite=True)
            self.assertTrue(r3['ok'])

            # Save to numbered slot SHUTTER/3.WAV
            r4 = api.save_sound(str(out_dir), '3', pcm_b64, overwrite=False)
            self.assertTrue(r4['ok'])
            self.assertEqual(r4['rel'], 'SHUTTER/3.WAV')
            self.assertEqual((out_dir / 'SHUTTER' / '3.WAV').read_bytes(), raw_wav)

            # Exporting a cue never opts the camera in or overwrites a shot.
            self.assertEqual(init['half_sound_path'], 'SHUTTER/HALF.WAV')
            half = api.save_sound(str(out_dir), 'half', pcm_b64)
            self.assertTrue(half['ok'])
            self.assertEqual(half['rel'], init['half_sound_path'])
            self.assertEqual((out_dir / half['rel']).read_bytes(), raw_wav)
            self.assertEqual(api.save_sound(str(out_dir), 'half', pcm_b64)['key'], 'sound_exists')
            self.assertEqual((out_dir / 'SHUTTER.WAV').read_bytes(), raw_wav)
            self.assertFalse((out_dir / 'Z30' / 'WL.CFG').exists())

            self.assertEqual(api.save_sound('', 'root', pcm_b64)['key'], 'need_folder')
            self.assertEqual(api.save_sound(str(out_dir), '9', pcm_b64)['key'], 'sound_failed')
            self.assertEqual(api.save_sound(str(out_dir), '1', '!!!not-b64!!!')['key'], 'sound_failed')

    def test_sound_wav_reads_a_slot_and_measures_any_wav(self):
        import struct
        wav = sound_wav.example_wav(1)                       # 0.12 s, canonical
        self.assertEqual(sound_wav.wav_duration_ms(wav), 120)
        # 16 kHz、data 前多一个 LIST 块：块是遍历出来的，不假定 44 字节头
        tone = bytes(1600)
        head = (b'RIFF' + struct.pack('<I', 4) + b'WAVE'
                + b'LIST' + struct.pack('<I', 5) + b'INFO\x00'
                + b'fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, 16000, 32000, 2, 16))
        self.assertEqual(sound_wav.wav_duration_ms(head + b'data' + struct.pack('<I', len(tone)) + tone), 50)
        # data 块声称的长度超过文件实际长度：按实际字节算
        short = head + b'data' + struct.pack('<I', 0x100000) + tone[:100]
        self.assertEqual(sound_wav.wav_duration_ms(short), 3)
        for broken in (b'', b'not a wav', b'RIFF\x00\x00\x00\x00WAVE', head):
            self.assertIsNone(sound_wav.wav_duration_ms(broken))
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(FileNotFoundError):
                sound_wav.read_slot(folder, 'root')
            with self.assertRaises(ValueError):
                sound_wav.read_slot(folder, '9')
            (Path(folder) / 'SHUTTER.WAV').write_bytes(wav)
            self.assertEqual(sound_wav.read_slot(folder, 'root'), (wav, 120))
            with self.assertRaises(ValueError):
                sound_wav.read_slot(folder, 'root', max_bytes=10)

    def test_read_slot_rejects_oversized_files_before_reading(self):
        # 默认上限下超限的卡上文件（可能是别人拷进来的任意大文件）：先看大小再读，
        # 不把整个文件读进内存——read_bytes 一旦在大小检查前被调用即失败
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / 'SHUTTER.WAV').write_bytes(b'\x00' * (sound_wav.MAX_READ_BYTES + 1))
            with patch.object(Path, 'read_bytes',
                              side_effect=AssertionError('read_bytes called before the size check')):
                with self.assertRaises(ValueError):
                    sound_wav.read_slot(folder, 'root')

    def test_wav_duration_ms_caps_absurd_durations(self):
        # 损坏头的 byte_rate 极小时按公式会算出荒诞时长（小时级）：超过合理上界
        # 按解析失败处理，格子回落「已有」不给时长，与宽容降级语义一致
        import struct
        head = (b'RIFF' + struct.pack('<I', 148) + b'WAVE'
                + b'fmt ' + struct.pack('<IHHIIHH', 16, 1, 1, 8000, 1, 1, 16))
        absurd = head + b'data' + struct.pack('<I', 131072) + bytes(131072)
        self.assertIsNone(sound_wav.wav_duration_ms(absurd))

    def test_api_sound_slot_inspect_and_read(self):
        with tempfile.TemporaryDirectory() as folder:
            api = gui.Api()
            api._base = Path(folder)
            out = Path(folder) / 'sound_out'
            out.mkdir()
            empty = [dict(slot=s, exists=False) for s in ('root', '1', '2', '3', '4', 'half')]
            self.assertEqual(api.inspect_sound_slots(str(out)), dict(ok=True, folder=str(out), sound_slots=empty))
            self.assertEqual(api.inspect_sound_slots(''), dict(ok=False, sound_slots=[]))
            self.assertEqual(api.read_sound(str(out), 'root')['key'], 'sound_missing')

            wav = sound_wav.example_wav(2)                   # 0.19 s
            saved = api.save_sound(str(out), 'root', base64.b64encode(wav[44:]).decode('ascii'))
            (out / 'SHUTTER').mkdir()
            (out / 'SHUTTER' / '2.WAV').write_bytes(b'not a wav')   # 有文件但读不出时长
            (out / 'SHUTTER' / 'HALF.WAV').write_bytes(wav)
            self.assertEqual(api.inspect_sound_slots(str(out))['sound_slots'], [
                dict(slot='root', exists=True, duration_ms=saved['duration_ms']),
                dict(slot='1', exists=False), dict(slot='2', exists=True),
                dict(slot='3', exists=False), dict(slot='4', exists=False),
                dict(slot='half', exists=True, duration_ms=190)])

            r = api.read_sound(str(out), 'root')
            self.assertEqual((r['ok'], r['rel'], r['duration_ms']), (True, 'SHUTTER.WAV', saved['duration_ms']))
            self.assertEqual(base64.b64decode(r['data_b64']), wav)
            half = api.read_sound(str(out), 'half')
            self.assertEqual(half['rel'], 'SHUTTER/HALF.WAV')
            self.assertEqual(base64.b64decode(half['data_b64']), wav)
            self.assertTrue(api.read_sound(str(out), '2')['ok'])             # 原样返回，时长 None
            self.assertIsNone(api.read_sound(str(out), '2')['duration_ms'])
            self.assertEqual(api.read_sound(str(out), '3')['key'], 'sound_missing')
            self.assertEqual(api.read_sound('', 'root')['key'], 'need_folder')
            self.assertEqual(api.read_sound(str(out), '9')['key'], 'sound_failed')

            # 超过默认读取上限的文件：inspect 记「已有」不给时长，read_sound 报 sound_failed
            (out / 'SHUTTER' / '4.WAV').write_bytes(b'\x00' * (sound_wav.MAX_READ_BYTES + 1))
            slots = {e['slot']: e for e in api.inspect_sound_slots(str(out))['sound_slots']}
            self.assertEqual(slots['4'], dict(slot='4', exists=True))
            self.assertEqual(api.read_sound(str(out), '4')['key'], 'sound_failed')

    def test_saved_source_persists_in_user_config(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cfg = root / 'settings.json'
            fw = root / 'Z_30_0120.bin'
            fw.write_bytes(b'abc')
            with patch.object(gui, 'user_config_file', return_value=cfg), \
                 patch.object(gui, 'CONTAINER_SIZE', 3), \
                 patch.object(gui, 'CONTAINER_SHA256', hashlib.sha256(b'abc').hexdigest()):
                api = gui.Api()
                api._base = root / 'new-exe-folder'
                self.assertEqual(api.check_source(str(fw)), 'ok')
                self.assertTrue(cfg.is_file())
                # A fresh Api in a completely different exe folder automatically finds fw
                api2 = gui.Api()
                api2._base = root / 'another-exe-folder'
                self.assertEqual(api2.initial()['source'], str(fw.resolve()))

    def test_api_card_loader_check_and_lut_endpoints(self):
        from z30_extensions import card
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            api = gui.Api()
            api._base = root
            self.assertIsInstance(api.list_drives(), list)

            # Card loader mismatch blocks direct patch write when check_loader=True
            card_dir = root / 'sd'
            (card_dir / 'Z30').mkdir(parents=True)
            (card_dir / card.LOG_PATH).write_text(
                'WL.PATCH S=01 B=C4100000 T=00001000 E=00000010 K=000A V=0203 R=DEADBEEF\r\n',
                encoding='ascii')
            fake_res = SimpleNamespace(identity=0x12345678)
            with patch.object(gui, 'check_source', return_value='ok'), \
                 patch.object(gui, 'expected_resident_for', return_value=fake_res):
                inspected = api.inspect_card(str(card_dir), 'fw.bin')
                self.assertTrue(inspected['ok'])
                self.assertEqual(inspected['status'], 'mismatch')
                blocked = api.build('patch', 'fw.bin', {'full': True}, str(card_dir),
                                    overwrite=True, check_loader=True)
                self.assertFalse(blocked['ok'])
                self.assertEqual(blocked['key'], 'loader_mismatch')

                # Matching loader succeeds
                (card_dir / card.LOG_PATH).write_text(
                    'WL.PATCH S=01 B=C4100000 T=00001000 E=00000010 K=000A '
                    f'V={card_loader.VERSION_CODE:04X} R=12345678\r\n',     # the loader this program builds
                    encoding='ascii')
                self.assertEqual(api.inspect_card(str(card_dir), 'fw.bin')['status'], 'match')
                fake_out = dict(kind='patch', folder=str(card_dir), files=[str(card_dir / card.PATCH_PATH)],
                                resident_from='program', sha256='x', resident_id='0x12345678',
                                patch=str(card_dir / card.PATCH_PATH), patch_bytes=123)
                with patch.object(gui, 'run_build', return_value=fake_out) as rb:
                    ok = api.build('patch', 'fw.bin', {'full': True}, str(card_dir),
                                   overwrite=True, check_loader=True)
                self.assertTrue(ok['ok'])
                self.assertTrue(rb.call_args.kwargs['overwrite'])

            # LUT converter inspect & write
            cube = root / 'warm.cube'
            lines = ['TITLE "Warm"', 'LUT_3D_SIZE 17']
            for b in range(17):
                for g in range(17):
                    for r in range(17):
                        lines.append(f'{r / 16:.4f} {g / 16:.4f} {b / 16:.4f}')
            cube.write_text('\n'.join(lines) + '\n', encoding='utf-8')
            info = api.inspect_cube(str(cube))
            self.assertTrue(info['ok'])
            self.assertEqual(info['size'], 17)
            self.assertEqual(info['stem'], 'warm')

            def fake_build_yf4(cube_path, out_path, title=None, *, precise):
                out_path = Path(out_path)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                hdr = bytearray(1024)
                hdr[0:4] = b'ZYF4'
                hdr[96:100] = b'MP01'
                hdr[240:244] = b'HS01'
                hdr[512:516] = b'RG01'
                out_path.write_bytes(bytes(hdr))
                return dict(source=str(cube_path), output=str(out_path), source_size=17,
                            bytes=67109376, payload_sha256='a' * 64, mipu=dict(flags=1))

            with patch('z30_extensions.host.photo_lut.build_yf4_file', side_effect=fake_build_yf4) as convert:
                r_lut = api.convert_lut(str(cube), str(card_dir), 2, title='Warm', overwrite=False)
                self.assertFalse(convert.call_args.kwargs['precise'])
                self.assertTrue(r_lut['ok'])
                self.assertEqual(r_lut['rel'], 'Z30/LUT/LUT02.YF4')
                self.assertTrue((card_dir / 'Z30' / 'LUT' / 'LUT02.YF4').is_file())
                self.assertTrue((card_dir / 'Z30' / 'LUT' / 'LUT02.PNG').is_file())
                # Refuse overwrite when overwrite=False
                r_dup = api.convert_lut(str(cube), str(card_dir), 2, title='Warm', overwrite=False)
                self.assertFalse(r_dup['ok'])
                self.assertEqual(r_dup['key'], 'lut_exists')
                # Allow overwrite when overwrite=True
                r_ov = api.convert_lut(str(cube), str(card_dir), 2, title='Warm', overwrite=True, precise=True)
                self.assertTrue(convert.call_args.kwargs['precise'])
                self.assertTrue(r_ov['ok'])

    @unittest.skipUnless(sys.platform == 'win32', 'drive letters')
    def test_list_drives_skips_an_empty_card_reader(self):
        import ctypes
        from unittest.mock import MagicMock
        roots = 'C:\\\0F:\\\0G:\\\0'
        k32 = MagicMock()

        def strings(size, buf):
            buf[:len(roots)] = roots
            return len(roots)
        k32.GetLogicalDriveStringsW.side_effect = strings
        k32.GetDriveTypeW.side_effect = lambda root: 3 if root == 'C:\\' else 2
        k32.GetVolumeInformationW.side_effect = lambda root, *rest: root == 'G:\\'
        with patch.object(ctypes, 'windll', SimpleNamespace(kernel32=k32)), \
                patch.object(gui, '_drive_flags', return_value=dict(has_loader_info=False, has_z30=False, has_dcim=False)):
            self.assertEqual([d['path'] for d in gui.list_drives()], ['G:\\'])

    def test_inspect_card_legacy_log_and_drive_flags(self):
        from z30_extensions import card
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'Z30').mkdir()
            # Pre-v2.2 WL.LOG without V= / R= fields -> treated as mismatch (needs firmware update)
            (root / card.LOG_PATH).write_text(
                'WL.PATCH S=01 B=C4100000 T=00001000 E=00000010 K=000A\r\n',
                encoding='ascii')
            expected = SimpleNamespace(identity=0x12345678)
            info = card.inspect_card_loader(root, expected)
            self.assertEqual(info['status'], 'mismatch')
            self.assertEqual(info['source'], 'WL.LOG (legacy)')
            self.assertEqual(info['last_load_status'], 1)
            self.assertEqual(info['last_load_status_text'], 'loaded')

            # Even without stock firmware selected, legacy log or wrong version_code is mismatch
            info_no_src = card.inspect_card_loader(root, None)
            self.assertEqual(info_no_src['status'], 'mismatch')

            flags = gui._drive_flags(root)
            self.assertTrue(flags['has_z30'])
            self.assertTrue(flags['has_loader_info'])
            self.assertFalse(flags['has_patch'])
            self.assertFalse(flags['has_dcim'])

    def test_builtin_luts_archive_and_api(self):
        from z30_extensions.host import builtin_luts, photo_lut

        presets = builtin_luts.list_presets()
        self.assertEqual(len(presets), 34)
        self.assertEqual(len({p['id'] for p in presets}), 34)
        for p in presets:
            self.assertTrue(p['title'].isascii())
            self.assertLessEqual(len(p['title']), photo_lut.LUT_NAME_BYTES)
            text = builtin_luts.read_preset_cube_text(p['id'])
            size, rows = photo_lut.parse_cube_text(text)
            self.assertEqual(size, p['size'])
            self.assertEqual(len(rows), size ** 3)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            api = gui.Api()
            api._base = root
            init = api.initial()
            self.assertEqual(len(init['builtin_luts']), 34)
            self.assertTrue(init['lut_precise'])

            def fake_build_from_text(cube_text, out_path, title=None, source='<cube>', *, precise):
                size, _ = photo_lut.parse_cube_text(cube_text)
                out_path = Path(out_path)
                out_path.parent.mkdir(parents=True, exist_ok=True)
                hdr = bytearray(1024)
                hdr[0:4] = b'ZYF4'
                hdr[48:80] = (title or '').encode('ascii', 'replace')[:32].ljust(32, b'\0')
                hdr[96:100] = b'MP01'
                hdr[240:244] = b'HS01'
                hdr[512:516] = b'RG01'
                out_path.write_bytes(bytes(hdr))
                return dict(source=source, output=str(out_path), source_size=size,
                            bytes=photo_lut.YF4_FILE_BYTES, payload_sha256='b' * 64, mipu=dict(flags=1))

            with patch('z30_extensions.host.photo_lut.build_dltp_from_cube_text', side_effect=fake_build_from_text) as convert:
                r1 = api.convert_builtin_lut('fuji-nc', str(root), 1, overwrite=False)
                self.assertFalse(convert.call_args.kwargs['precise'])
                self.assertTrue(r1['ok'])
                self.assertEqual(r1['rel'], 'Z30/LUT/LUT01.YF4')
                self.assertTrue((root / 'Z30' / 'LUT' / 'LUT01.PNG').is_file())
                self.assertEqual(r1['source_size'], 33)
                self.assertEqual(r1['title'], 'Fuji Classic Neg')

                # 32^3 built-in preset also converts cleanly
                r2 = api.convert_builtin_lut('sony-fl-film', str(root), 16, overwrite=False, precise=True)
                self.assertTrue(convert.call_args.kwargs['precise'])
                self.assertTrue(r2['ok'])
                self.assertEqual(r2['rel'], 'Z30/LUT/LUT16.YF4')
                self.assertEqual(r2['source_size'], 32)

                # Refuse overwrite when overwrite=False
                r_dup = api.convert_builtin_lut('fuji-nc', str(root), 1, overwrite=False)
                self.assertFalse(r_dup['ok'])
                self.assertEqual(r_dup['key'], 'lut_exists')

                # Invalid preset / slot
                self.assertEqual(api.convert_builtin_lut('no-such-lut', str(root), 1)['key'], 'lut_failed')
                self.assertEqual(api.convert_builtin_lut('fuji-nc', str(root), 17)['key'], 'lut_failed')

    def test_delete_lut_slot_removes_the_displayed_file_then_legacy(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lut_dir = root / 'Z30' / 'LUT'
            lut_dir.mkdir(parents=True)
            (lut_dir / 'LUT01.YF4').write_bytes(b'canon1')
            (lut_dir / 'LUT1.YF4').write_bytes(b'legacy1')
            (lut_dir / 'LUT2.YF4').write_bytes(b'legacy2')
            (lut_dir / 'LUT16.YF4').write_bytes(b'canon16')
            (lut_dir / 'LUT03.YF4').write_bytes(b'keep3')
            api = gui.Api()
            r = api.delete_lut_slot(str(root), 1)  # New name is deleted first; the legacy name surfaces afterwards
            self.assertTrue(r['ok'], r)
            self.assertFalse((lut_dir / 'LUT01.YF4').exists())
            self.assertEqual((r['lut_slots'][0]['exists'], r['lut_slots'][0]['rel']), (True, 'Z30/LUT/LUT1.YF4'))
            r2 = api.delete_lut_slot(str(root), 1)  # Only the legacy name remains: delete it
            self.assertTrue(r2['ok'], r2)
            self.assertFalse((lut_dir / 'LUT1.YF4').exists())
            self.assertFalse(r2['lut_slots'][0]['exists'])
            for slot, name in ((2, 'LUT2.YF4'), (16, 'LUT16.YF4')):
                self.assertTrue(api.delete_lut_slot(str(root), slot)['ok'])
                self.assertFalse((lut_dir / name).exists())
            self.assertTrue(api.delete_lut_slot(str(root), 5)['ok'])  # Empty slot: no error
            self.assertTrue((lut_dir / 'LUT03.YF4').exists())  # Other slots are untouched
            for bad in (0, 17, 'x'):
                self.assertEqual(api.delete_lut_slot(str(root), bad)['key'], 'delete_failed')
            self.assertEqual(api.delete_lut_slot('', 1)['key'], 'need_folder')
            self.assertEqual(api.delete_lut_slot(str(root / 'missing'), 1)['key'], 'need_folder')

    def test_delete_slot_errors_are_named(self):
        for method, keep in (('delete_lut_slot', 'LUT/LUT01.YF4'), ('delete_cloud_np3_slot', 'NP3/B01.YF4')):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                for rel in ('LUT/LUT01.YF4', 'NP3/B01.YF4'):
                    (root / 'Z30' / rel).parent.mkdir(parents=True, exist_ok=True)
                    (root / 'Z30' / rel).write_bytes(b'x')
                api = gui.Api()
                args = (str(root), 1)
                with patch.object(Path, 'unlink', side_effect=PermissionError(13, 'denied')):
                    self.assertEqual(getattr(api, method)(*args), dict(ok=False, key='delete_denied', detail=''))
                with patch.object(Path, 'unlink', side_effect=OSError(errno.EROFS, 'read-only')):
                    self.assertEqual(getattr(api, method)(*args)['key'], 'delete_denied')
                with patch.object(Path, 'unlink', side_effect=OSError('disk')):
                    self.assertEqual(getattr(api, method)(*args), dict(ok=False, key='delete_failed', detail='disk'))
                self.assertTrue((root / 'Z30' / keep).exists())  # Failures leave the card untouched

    def test_slot_previews_follow_moves_swaps_and_deletes(self):
        from z30_extensions.host import color_previews

        api = gui.Api()
        for sub, prefix, move, delete in (
                ('NP3', 'B', api.move_cloud_np3_slot, api.delete_cloud_np3_slot),
                ('LUT', 'LUT', api.move_lut_slot, api.delete_lut_slot)):
            with self.subTest(sub=sub), tempfile.TemporaryDirectory() as folder:
                root = Path(folder) / 'Z30' / sub
                root.mkdir(parents=True)
                a, b, c = [root / f'{prefix}{i:02}.PNG' for i in range(1, 4)]
                (root / f'{prefix}1.YF4').write_bytes(b'A')
                b.with_suffix('.YF4').write_bytes(b'B')
                a.write_bytes(b'A')
                c.write_bytes(b'stale')
                with patch.object(color_previews, 'render', side_effect=lambda path: path.read_bytes()):
                    self.assertTrue(move(folder, 1, 2)['swapped'])
                    self.assertEqual((a.read_bytes(), b.read_bytes()), (b'B', b'A'))
                    self.assertTrue(move(folder, 2, 3)['ok'])
                    self.assertFalse(b.exists())
                    self.assertEqual(c.read_bytes(), b'A')
                self.assertTrue(delete(folder, 3)['ok'])
                self.assertFalse(c.exists())
                self.assertFalse(c.with_suffix('.YF4').exists())
                with patch.object(color_previews, 'render', side_effect=ValueError('unsupported')):
                    self.assertTrue(move(folder, 1, 2)['ok'])
                self.assertEqual(b.with_suffix('.YF4').read_bytes(), b'B')
                self.assertFalse(a.exists() or b.exists())

    def test_move_lut_slot_moves_or_swaps_and_refreshes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lut_dir = root / 'Z30' / 'LUT'
            lut_dir.mkdir(parents=True)
            (lut_dir / 'LUT03.YF4').write_bytes(b'A')
            (lut_dir / 'LUT05.YF4').write_bytes(b'B')
            api = gui.Api()
            r = api.move_lut_slot(str(root), 3, 5)  # 互换
            self.assertEqual((r['ok'], r['swapped'], len(r['lut_slots'])), (True, True, 16))
            self.assertEqual(((lut_dir / 'LUT03.YF4').read_bytes(), (lut_dir / 'LUT05.YF4').read_bytes()), (b'B', b'A'))
            r2 = api.move_lut_slot(str(root), 3, 8)  # 移到空槽
            self.assertEqual((r2['ok'], r2['swapped']), (True, False))
            self.assertEqual(((lut_dir / 'LUT08.YF4').read_bytes(), (lut_dir / 'LUT05.YF4').read_bytes(),
                              (lut_dir / 'LUT03.YF4').exists()), (b'B', b'A', False))
            self.assertFalse(r2['lut_slots'][2]['exists'])

    def test_move_slot_errors_are_named(self):
        for method, rel in (('move_lut_slot', 'LUT/LUT03.YF4'), ('move_cloud_np3_slot', 'NP3/B03.YF4')):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / 'Z30' / rel).parent.mkdir(parents=True)
                (root / 'Z30' / rel).write_bytes(b'x')
                api = gui.Api()
                args = (str(root), 3, 5)
                with patch.object(Path, 'rename', side_effect=PermissionError(13, 'denied')):
                    self.assertEqual(getattr(api, method)(*args), dict(ok=False, key='move_denied', detail=''))
                with patch.object(Path, 'rename', side_effect=OSError(errno.EROFS, 'read-only')):
                    self.assertEqual(getattr(api, method)(*args)['key'], 'move_denied')
                with patch.object(Path, 'rename', side_effect=OSError('disk')):
                    self.assertEqual(getattr(api, method)(*args), dict(ok=False, key='move_failed', detail='disk'))
                with patch.object(Path, 'rename', side_effect=gui.card.MoveStuck('WLMV0305.TMP')):
                    self.assertEqual(getattr(api, method)(*args),
                                     dict(ok=False, key='move_stuck', detail='WLMV0305.TMP'))
                self.assertTrue((root / 'Z30' / rel).exists())  # 第 ① 步就失败：卡没动
                for a, b in ((0, 5), (3, 17), (3, 3), (7, 5), ('x', 5)):
                    self.assertEqual(getattr(api, method)(str(root), a, b)['key'], 'move_failed', (method, a, b))
                self.assertEqual(getattr(api, method)('', 3, 5)['key'], 'need_folder')
                self.assertEqual(getattr(api, method)(str(root / 'missing'), 3, 5)['key'], 'need_folder')

    def test_move_slot_leaves_a_slot_with_two_files_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lut_dir = root / 'Z30' / 'LUT'
            lut_dir.mkdir(parents=True)
            (lut_dir / 'LUT01.YF4').write_bytes(b'new')
            (lut_dir / 'LUT1.YF4').write_bytes(b'legacy')
            r = gui.Api().move_lut_slot(str(root), 1, 5)
            self.assertEqual((r['ok'], r['key']), (False, 'move_failed'))
            self.assertIn('slot 1 has 2 files', r['detail'])
            self.assertEqual(((lut_dir / 'LUT01.YF4').read_bytes(), (lut_dir / 'LUT1.YF4').read_bytes()),
                             (b'new', b'legacy'))

    def test_move_slot_refuses_while_writing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lut_dir = root / 'Z30' / 'LUT'
            lut_dir.mkdir(parents=True)
            (lut_dir / 'LUT03.YF4').write_bytes(b'A')
            api = gui.Api()
            self.assertTrue(api._busy.acquire(blocking=False))
            try:
                self.assertEqual(api.move_lut_slot(str(root), 3, 5), dict(ok=False, key='move_busy', detail=''))
                self.assertTrue((lut_dir / 'LUT03.YF4').exists())  # 拿不到锁：不碰卡
            finally:
                api._busy.release()
            self.assertTrue(api.move_lut_slot(str(root), 3, 5)['ok'])  # 写入锁释放后照常

    def test_delete_slot_refuses_while_writing(self):
        # 交换 / 写入正拿着写锁时删除必须拒绝且不碰卡：否则删除会插进 move_slot_file 的
        # 三步换名中间（SRC->临时、DST->SRC、临时->DST），把刚移到 SRC 的别人的配方删掉。
        for method, keep in (('delete_lut_slot', 'LUT/LUT01.YF4'), ('delete_cloud_np3_slot', 'NP3/B01.YF4')):
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / 'Z30' / keep).parent.mkdir(parents=True)
                (root / 'Z30' / keep).write_bytes(b'x')
                api = gui.Api()
                self.assertTrue(api._busy.acquire(blocking=False))
                try:
                    self.assertEqual(getattr(api, method)(str(root), 1), dict(ok=False, key='delete_busy', detail=''))
                    self.assertTrue((root / 'Z30' / keep).exists())  # 拿不到锁：不碰卡
                finally:
                    api._busy.release()
                self.assertTrue(getattr(api, method)(str(root), 1)['ok'])  # 写入锁释放后照常

    def test_fat32_pat_detection_and_inspection(self):
        from z30_extensions import card
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / 'Z30').mkdir()
            (root / card.PATCH_PATH).write_bytes(b'NEW_PATCH')

            # FAT32 without WL.PAT -> fat32_pat_sync == 'missing'
            with patch.object(card, 'volume_filesystem', return_value='FAT32'):
                self.assertTrue(card.needs_fat32_pat(root))
                outs = card.kit_outputs(root, patch_only=True)
                self.assertIn(root / card.PAT_PATH, outs)
                info = card.inspect_card_loader(root, None, include_luts=False)
                self.assertTrue(info['is_fat32'])
                self.assertEqual(info['fat32_pat_sync'], 'missing')
                self.assertFalse(info['has_pat'])
                self.assertTrue(info['has_patch'])

                # Stale WL.PAT -> fat32_pat_sync == 'mismatch'
                (root / card.PAT_PATH).write_bytes(b'OLD_PATCH')
                info2 = card.inspect_card_loader(root, None, include_luts=False)
                self.assertEqual(info2['fat32_pat_sync'], 'mismatch')

                # Synced WL.PAT -> fat32_pat_sync == 'ok'
                (root / card.PAT_PATH).write_bytes(b'NEW_PATCH')
                info3 = card.inspect_card_loader(root, None, include_luts=False)
                self.assertEqual(info3['fat32_pat_sync'], 'ok')
                self.assertTrue(info3['has_pat'])

            # exFAT with existing WL.PAT -> needs_fat32_pat stays True so updates stay synced
            with patch.object(card, 'volume_filesystem', return_value='EXFAT'):
                self.assertTrue(card.needs_fat32_pat(root))
                (root / card.PAT_PATH).unlink()
                self.assertFalse(card.needs_fat32_pat(root))

    def test_slot_commit_failure_preserves_recipe_and_original_preview(self):
        from z30_extensions.host import color_previews

        with tempfile.TemporaryDirectory() as td, patch.object(color_previews, 'render', return_value=b'new'):
            target = Path(td) / 'B01.YF4'
            png = target.with_suffix('.PNG')
            target.write_bytes(b'old')
            png.write_bytes(b'original')
            replace = Path.replace

            def fail_commit(src, dst):
                if dst == target or (fail_restore and src.name == png.name):
                    raise OSError('failed replace')
                return replace(src, dst)

            for fail_restore in (False, True):
                with patch.object(Path, 'replace', fail_commit), self.assertRaises(OSError):
                    gui._write_slot_with_preview(target, lambda tmp: tmp.write_bytes(b'new'))
                self.assertEqual(target.read_bytes(), b'old')
                original = next(Path(td).glob('.slot_*/B01.PNG')) if fail_restore else png
                self.assertEqual(original.read_bytes(), b'original')

    def test_slot_cleanup_failure_keeps_committed_pair(self):
        from z30_extensions.host import color_previews

        with tempfile.TemporaryDirectory() as td, patch.object(color_previews, 'render', return_value=b'new'):
            target = Path(td) / 'B01.YF4'
            png = target.with_suffix('.PNG')
            target.write_bytes(b'old')
            png.write_bytes(b'old')
            with patch('shutil.rmtree'):  # Stale backup cannot be removed.
                gui._write_slot_with_preview(target, lambda tmp: tmp.write_bytes(b'new'))
            self.assertEqual((target.read_bytes(), png.read_bytes()), (b'new', b'new'))

    def test_gui_color_five_ui_auto_include_backfill_and_rollback(self):
        from z30_extensions.host import color_previews

        api = gui.Api()
        # Resolve auto-includes color-five-ui whenever photo-lut is active.
        r_full = api.resolve({'full': True})
        self.assertTrue(r_full['ok'])
        self.assertIn('color-five-ui', r_full['features'])
        r_lut = api.resolve({'photo-lut': True})
        self.assertTrue(r_lut['ok'])
        self.assertIn('color-five-ui', r_lut['features'])
        self.assertNotIn('imenu-page2', r_lut['features'])
        self.assertIn('imenu-page2', r_full['features'])
        self.assertIn('imenu-page2', api.resolve({'photo-lut': True, 'imenu-page2': True})['features'])
        r_other = api.resolve({'focal-length': True})
        self.assertTrue(r_other['ok'])
        self.assertNotIn('color-five-ui', r_other['features'])

        # run_build('patch', ...) auto-includes color-five-ui and backfills missing PNGs; loader does not.
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            z30 = root / 'Z30'
            np3 = z30 / 'NP3'
            np3.mkdir(parents=True)
            (z30 / 'WL.PATCH').write_bytes(b'PATCH_BYTES_FIXED')
            valid = bytearray(1024)
            for off, tag in ((0, b'ZYF4'), (96, b'MP01'), (240, b'HS01'), (512, b'RG01')):
                valid[off : off + len(tag)] = tag
            (np3 / 'B01.YF4').write_bytes(valid)

            fake_kit = dict(written=[z30 / 'WL.PATCH'], resident_from='folder',
                            resident_sha256='0' * 64, resident=SimpleNamespace(identity=1), patch_bytes=16)
            with patch.object(gui.card, 'write_kit', return_value=fake_kit) as wk:
                res = gui.run_build('patch', Path('eg.bin'), ['full'], root)
                self.assertEqual(wk.call_args.args[1], ['full', 'color-five-ui'])
                self.assertTrue((np3 / 'B01.PNG').is_file())
                self.assertIn(str(np3 / 'B01.PNG'), res['files'])

            with patch.object(gui.card, 'write_kit', return_value=fake_kit) as wk:
                gui.run_build('loader', Path('eg.bin'), ['full'], root)
                self.assertEqual(wk.call_args.args[1], ['full'])

            # Real Cloud Color import writes paired YF4 + PNG without touching WL.PATCH or slot 1.
            patch_before = (z30 / 'WL.PATCH').read_bytes()
            b01_before = (np3 / 'B01.PNG').read_bytes()
            r_imp = api.convert_cloud_np3('builtin:filmic', str(root), 2, title='Filmic2', overwrite=True)
            self.assertTrue(r_imp['ok'])
            self.assertTrue((np3 / 'B02.YF4').is_file())
            self.assertTrue((np3 / 'B02.PNG').is_file())
            self.assertLess((np3 / 'B02.PNG').stat().st_size, color_previews.PNG_CAPACITY)
            self.assertEqual((z30 / 'WL.PATCH').read_bytes(), patch_before)
            self.assertEqual((np3 / 'B01.PNG').read_bytes(), b01_before)

            # Rollback test: if PNG replace fails before YF4 is replaced, old YF4 + PNG are preserved.
            old_yf4 = (np3 / 'B02.YF4').read_bytes()
            old_png = (np3 / 'B02.PNG').read_bytes()
            orig_replace = Path.replace

            def fail_png_replace(self_p, target_p):
                if Path(target_p).suffix.upper() == '.PNG':
                    raise OSError('simulated disk full on PNG replace')
                return orig_replace(self_p, target_p)

            with patch.object(Path, 'replace', autospec=True, side_effect=fail_png_replace):
                r_fail = api.convert_cloud_np3('builtin:filmic', str(root), 2, title='Broken', overwrite=True)
            self.assertFalse(r_fail['ok'])
            self.assertEqual(r_fail['key'], 'np3_failed')
            self.assertEqual((np3 / 'B02.YF4').read_bytes(), old_yf4)
            self.assertEqual((np3 / 'B02.PNG').read_bytes(), old_png)

            # Delete cleans up both B02.YF4 and B02.PNG without touching B01 or WL.PATCH.
            r_del = api.delete_cloud_np3_slot(str(root), 2)
            self.assertTrue(r_del['ok'])
            self.assertFalse((np3 / 'B02.YF4').exists())
            self.assertFalse((np3 / 'B02.PNG').exists())
            self.assertTrue((np3 / 'B01.YF4').is_file())
            self.assertTrue((np3 / 'B01.PNG').is_file())
            self.assertEqual((z30 / 'WL.PATCH').read_bytes(), patch_before)


if __name__ == '__main__':
    unittest.main()
