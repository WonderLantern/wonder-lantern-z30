# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unit and Unicorn emulation tests for the unified Z30/WL.CFG settings store."""
import importlib
import os
import struct
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from z30_extensions.build import build
from z30_extensions.host.config import (
    CFG_CAMERA_PATH,
    CFG_FALLBACK_PATH,
    HEADER_BYTES,
    KNOWN_TAGS,
    MAGIC,
    MAX_RECORDS,
    RECORD_BYTES,
    pack_config,
    unpack_config,
)

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'Z_30_0120.bin'
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

try:
    from unicorn import Uc  # noqa: F401
except ImportError:  # pragma: no cover
    Uc = None


class UnifiedConfigFormatTests(unittest.TestCase):
    def test_menu_tags_are_unique_and_named(self):
        from z30_extensions.features.menu import diag, layout
        from z30_extensions.features.photo import bird_area, mode_look_memory
        from z30_extensions.features.research import cmos_window

        tags = [layout.CONFIG_MAGIC, diag.DIAG_CFG_TAG, bird_area.AREA_TAG, cmos_window.HQ_MAGIC,
                *mode_look_memory.TAGS]
        # Include mutually exclusive builds (in particular both bird pages).
        features = ROOT / 'src' / 'z30_extensions' / 'features'
        for path in sorted(features.glob('*/*.py')):
            if 'save=Save(' not in path.read_text(encoding='utf-8') or path.name == 'page.py':
                continue
            module = importlib.import_module(f'z30_extensions.features.{path.parent.name}.{path.stem}')
            tag = module.PAGE.save.magic
            self.assertNotIn(tag, tags, f'{path.name}: duplicate {tag:#010x}')
            tags.append(tag)
        self.assertFalse(set(tags) - KNOWN_TAGS.keys())

    def test_pack_unpack_roundtrip(self):
        records = {
            0x31534C57: (1, 3, 0, 0),
            0x324D4957: (0x01020304, 0x05060708, 0x090A0B0C, 0),
            0x314C5057: (0, 2, 0, 0),
        }
        blob = pack_config(records)
        self.assertEqual(len(blob), HEADER_BYTES + len(records) * RECORD_BYTES)
        self.assertEqual(unpack_config(blob), records)

    def test_rejects_corrupt_header_or_checksum(self):
        good = pack_config({0x315A4C57: (1, 0, 0, 0)})
        for bad in (
            b'',
            good[:4],
            b'XXXX' + good[4:],
            good + b'\x00',
            good[:-1],
            good[:-1] + bytes([good[-1] ^ 1]),
            struct.pack('<2I', MAGIC, MAX_RECORDS + 1),
        ):
            with self.assertRaises(ValueError):
                unpack_config(bad)


@unittest.skipUnless(Uc and SOURCE.is_file(), 'requires Unicorn and stock Z_30_0120.bin')
class UnifiedConfigEmulationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if str(ROOT / 'tools') not in sys.path:
            sys.path.insert(0, str(ROOT / 'tools'))
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.image, cls.report = build(cls.stock, ['shutter-sound', 'photo-zebra', 'fn-zebra', 'nef-menu',
                                                 'imenu-page2', 'soft-focus'])
        cls.fw = cls.report['features']['menu_framework']
        cls.cfg_read = int(cls.fw['functions']['cfg_read'], 16)
        cls.cfg_write = int(cls.fw['functions']['cfg_write'], 16)

    def _fixture(self, files):
        from verify_sound_settings import Fixture
        fx = Fixture(self.stock, self.image, self.report, files, properties={})
        fx.call(int(self.fw['functions']['ensure'], 16))
        return fx

    def test_multiple_features_share_one_file_and_update_in_place(self):
        files = {}
        fx = self._fixture(files)
        scratch = 0x50003000

        # Write three distinct feature tags
        fx.u.mem_write(scratch, struct.pack('<4I', 1, 2, 0, 0))
        self.assertEqual(fx.call(self.cfg_write, (0x315A4C57, scratch)), 1)
        fx.u.mem_write(scratch, struct.pack('<4I', 0, 3, 0, 0))
        self.assertEqual(fx.call(self.cfg_write, (0x314E4C57, scratch)), 1)
        fx.u.mem_write(scratch, struct.pack('<4I', 0x11223344, 0x55667788, 0x99AABBCC, 0))
        self.assertEqual(fx.call(self.cfg_write, (0x324D4957, scratch)), 1)

        self.assertEqual(list(files.keys()), [CFG_CAMERA_PATH])
        recs = unpack_config(files[CFG_CAMERA_PATH])
        self.assertEqual(recs, {
            0x315A4C57: (1, 2, 0, 0),
            0x314E4C57: (0, 3, 0, 0),
            0x324D4957: (0x11223344, 0x55667788, 0x99AABBCC, 0),
        })

        # Update an existing tag in place (file size must not grow)
        size_before = len(files[CFG_CAMERA_PATH])
        fx.u.mem_write(scratch, struct.pack('<4I', 0, 1, 0, 0))
        self.assertEqual(fx.call(self.cfg_write, (0x315A4C57, scratch)), 1)
        self.assertEqual(len(files[CFG_CAMERA_PATH]), size_before)

        # Read back on a fresh boot
        fx2 = self._fixture(dict(files))
        for tag, expected in (
            (0x315A4C57, (0, 1, 0, 0)),
            (0x314E4C57, (0, 3, 0, 0)),
            (0x324D4957, (0x11223344, 0x55667788, 0x99AABBCC, 0)),
        ):
            self.assertEqual(fx2.call(self.cfg_read, (tag, scratch)), 1)
            self.assertEqual(struct.unpack('<4I', fx2.u.mem_read(scratch, 16)), expected)
        self.assertEqual(fx2.call(self.cfg_read, (0xDEADBEEF, scratch)), 0)

    def test_legacy_file_fallback_restores_on_upgrade(self):
        # Legacy 16-byte WL-ZEBRA.CFG (enabled=0, selected=1)
        magic = 0x315A4C57
        chk = (~(magic ^ 0 ^ 1)) & 0xFFFFFFFF
        legacy = struct.pack('<4I', magic, 0, 1, chk)
        fx = self._fixture({'A:\\WL-ZEBRA.CFG': legacy})
        zebra_offset = self.report['features']['photo_zebra_control']['state_offset']
        self.assertEqual(fx.word(zebra_offset), 1)

    def test_failed_replacement_keeps_other_settings_and_allows_retry(self):
        from z30_extensions.features.photo import soft_focus_ui as soft, zebra_ui as zebra

        new, backup = (CFG_CAMERA_PATH.replace('WL.CFG', name) for name in ('WLCF.NEW', 'WLCF.BAK'))
        records = {soft.MAGIC: (2, 0, 0, 0), zebra.MAGIC: (0, 0, 0, 0)}
        original = pack_config(records)
        for failure in ('short', 'close', 'readback', 'create', 'backup', 'publish', 'rollback'):
            with self.subTest(failure=failure):
                files = {CFG_CAMERA_PATH: original}
                fx = self._fixture(files)
                fx.short_write = failure == 'short'
                fx.close_error = failure == 'close'
                if failure == 'readback':
                    fx.bad_readback.add(new)
                if failure == 'create':
                    fx.deny_create.add(new)
                if failure == 'backup':
                    fx.deny_rename.add((CFG_CAMERA_PATH, backup))
                if failure in ('publish', 'rollback'):
                    fx.deny_rename.add((new, CFG_CAMERA_PATH))
                if failure == 'rollback':
                    fx.deny_rename.add((backup, CFG_CAMERA_PATH))
                fx.set(self.report['features']['photo_zebra_control']['state_offset'], 1)
                self.assertEqual(fx.call(fx.f['zebra_save']), 0)
                self.assertEqual(files, {backup if failure == 'rollback' else CFG_CAMERA_PATH: original})
                fresh = self._fixture(files)
                self.assertEqual(fresh.word(self.report['features']['soft_focus_control']['level_offset']), 2)
                fx.short_write = fx.close_error = False
                fx.bad_readback.clear()
                fx.deny_create.clear()
                fx.deny_rename.clear()
                self.assertEqual(fx.call(fx.f['zebra_save']), 1)
                self.assertEqual(files, {CFG_CAMERA_PATH: pack_config({**records, zebra.MAGIC: (0, 1, 0, 0)})})

    def test_fallback_and_corrupt_primary_do_not_silently_replace_settings(self):
        from z30_extensions.features.photo import soft_focus_ui as soft

        new = CFG_CAMERA_PATH.replace('WL.CFG', 'WLCF.NEW')
        fallback = pack_config({soft.MAGIC: (1, 1, 0, 0)})
        for primary in (pack_config({soft.MAGIC: (2, 0, 0, 0)}), fallback[:-1]):
            files = {CFG_CAMERA_PATH: primary, CFG_FALLBACK_PATH: fallback}
            fx = self._fixture(files)
            self.assertEqual(fx.word(self.report['features']['soft_focus_control']['state_offset']), 0)
            if primary != fallback[:-1]:
                fx.deny_create.add(new)
            self.assertEqual(fx.call(fx.f['zebra_save']), 0)
            self.assertEqual(files, {CFG_CAMERA_PATH: primary, CFG_FALLBACK_PATH: fallback})
        files = {}
        fx = self._fixture(files)
        fx.deny_create.add(new)
        self.assertEqual(fx.call(fx.f['zebra_save']), 1)
        fx = self._fixture(files)
        self.assertEqual(fx.call(fx.f['soft_save']), 1)
        self.assertEqual(list(files), [CFG_FALLBACK_PATH])
        self.assertIn(soft.MAGIC, unpack_config(files[CFG_FALLBACK_PATH]))
        files[CFG_CAMERA_PATH] = fallback
        before = dict(files)
        self.assertEqual(fx.call(fx.f['zebra_save']), 0)
        self.assertEqual(files, before)

    def test_full_table_short_reads_and_rejected_append(self):
        records = {i: (1, i, 3, 4) for i in range(MAX_RECORDS)}
        files = {CFG_CAMERA_PATH: pack_config(records)}
        fx = self._fixture(files)
        fx.max_read = 37
        addr = 0x50003000
        records[63] = (5, 6, 7, 8)
        fx.u.mem_write(addr, struct.pack('<4I', *records[63]))
        self.assertEqual(fx.call(self.cfg_write, (63, addr)), 1)
        self.assertEqual(fx.call(self.cfg_write, (64, addr)), 0)
        self.assertEqual(unpack_config(files[CFG_CAMERA_PATH]), records)

    def test_reduced_fn_menu_preserves_other_button_and_clears_reassigned_button(self):
        from z30_extensions.features.photo import fn_zebra

        files = {CFG_CAMERA_PATH: pack_config({fn_zebra.MAGIC: (0, 0, 2, 0)})}
        fx = self._fixture(files)
        fx.set(self.report['features']['fn_zebra_control']['state_offset'], 1)
        self.assertEqual(fx.call(fx.f['fnkey_save']), 1)
        self.assertEqual(unpack_config(files[CFG_CAMERA_PATH])[fn_zebra.MAGIC], (0, 1, 2, 0))
        fx = self._fixture(files)
        fx.call(int(self.report['features']['fn_zebra']['functions']['fn_clear'], 16), (2,))
        self.assertEqual(unpack_config(files[CFG_CAMERA_PATH])[fn_zebra.MAGIC], (0, 1, 0, 0))

    def test_imenu_preserves_absent_cells_until_explicit_reassignment(self):
        from z30_extensions.features.photo import imenu_page2 as im

        state = self.report['features']['imenu_page2_state']
        original = [0x54, 0x51]  # soft focus installed, grain absent
        defaults = [int(value, 16) for value in state['page2_defaults']]
        for page, tag, field, base, save in ((0, im.MAGIC1, im.OVERRIDES, [0] * 12, 'imenu_save1'),
                                             (1, im.MAGIC, im.CODES, defaults, 'imenu_save')):
            with self.subTest(page=page):
                codes = bytes(original + base[2:])
                files = {CFG_CAMERA_PATH: pack_config({tag: (*struct.unpack('<3I', codes), 0)})}
                fx = self._fixture(files)
                offset = state['state_offset']
                self.assertEqual(bytes(fx.u.mem_read(fx.state + offset + field, 12)), bytes([0x54] + base[1:]))
                self.assertEqual(fx.call(int(state['functions'][save], 16)), 1)
                self.assertEqual(files[CFG_CAMERA_PATH][12:24], codes)
                fx.set(offset + im.PAGE, page)
                fx.map(im.F1_CELL, 2)
                choose = int(self.report['features']['imenu_page2']['functions']['imenu_choose_ext'], 16)
                for cell in (2, 1):
                    fx.u.mem_write(im.F1_CELL, struct.pack('<H', cell))
                    fx.call(choose, (0, 0x54))
                    codes = codes[:cell] + bytes([0x54]) + codes[cell + 1:]
                    self.assertEqual(files[CFG_CAMERA_PATH][12:24], codes)

    def test_sound_file_change_keeps_soft_focus_off_after_reboot(self):
        from z30_extensions.features.menu.layout import CONFIG_MAGIC, SELECTED
        from z30_extensions.features.photo import soft_focus_ui as soft

        # v0.9.0 interpreted the file index as the style, even with sound off.
        offset = self.report['features']['soft_focus_control']['state_offset']
        files = {}
        fx = self._fixture(files)
        for slot in (1, 2):
            with self.subTest(slot=slot):
                fx.set(SELECTED, slot)
                self.assertEqual(fx.call(fx.f['save_settings']), 1)
                fx = self._fixture(files)
                self.assertEqual((fx.word(SELECTED), fx.word(offset)), (slot, 0))
                self.assertEqual(fx.call(fx.f['soft_pick_style'], (0, 0)), 1)
                records = unpack_config(files[CFG_CAMERA_PATH])
                self.assertEqual(records[CONFIG_MAGIC][:2], (0, slot))
                self.assertEqual(records[soft.MAGIC][1], 0)

    def test_legacy_sound_does_not_enable_soft_focus(self):
        from z30_extensions.features.menu.layout import CONFIG_MAGIC, SELECTED, VOLUME
        from z30_extensions.features.photo import soft_focus_ui as soft

        sound = (0, 2, 4, 0)
        files = {CFG_CAMERA_PATH: pack_config({CONFIG_MAGIC: sound})}
        offset = self.report['features']['soft_focus_control']['state_offset']
        fx = self._fixture(files)
        self.assertEqual(fx.word(offset), 0)
        fx.set(offset, 1)
        fx.set(offset + soft.LEVEL_FIELD, 2)
        self.assertEqual(fx.call(fx.f['soft_save']), 1)
        self.assertEqual(unpack_config(files[CFG_CAMERA_PATH]), {CONFIG_MAGIC: sound, soft.MAGIC: (2, 1, 0, 0)})
        fx = self._fixture(files)
        self.assertEqual((fx.word(SELECTED), fx.word(VOLUME)), (2, 4))
        self.assertEqual((fx.word(offset), fx.word(offset + soft.LEVEL_FIELD)), (1, 2))

        legacy = struct.pack('<4I', CONFIG_MAGIC, 2, 1, ~(CONFIG_MAGIC ^ 2 ^ 1) & 0xffffffff)
        fx = self._fixture({'A:\\WL-SOFT.CFG': legacy})
        self.assertEqual((fx.word(offset), fx.word(offset + soft.LEVEL_FIELD)), (1, 2))

    def test_bird_and_bitrate_round_trip_independently(self):
        from verify_sound_settings import Fixture
        from z30_extensions.features.menu import framework
        from z30_extensions.features.photo import bird_v1_ui
        from z30_extensions.features.video import bitrate_ui
        from z30_extensions.plan import Plan

        # Build the menu alone so the SD fixture can run both pages without a detector.
        plan = Plan(self.stock)
        with patch.dict(os.environ, WL_BIRD_320=''):
            framework.add(plan, sound=False, bitrate=True, birdv1=True)
        image, report = plan.finish()
        files = {CFG_CAMERA_PATH: pack_config({bitrate_ui.MAGIC: (0, 2, 0, 0)})}
        bird = report['features']['bird_v1_control']['state_offset']
        rate = report['features']['bitrate_profiles']['state_offset']
        fx = Fixture(self.stock, image, report, files)
        self.assertEqual((fx.word(bird), fx.word(rate)), (0, 2))
        fx.set(bird, 1)
        self.assertEqual(fx.call(fx.f['birdv1_save']), 1)
        self.assertEqual(unpack_config(files[CFG_CAMERA_PATH])[bird_v1_ui.MAGIC], (0, 1, 0, 0))
        fx = Fixture(self.stock, image, report, files)
        self.assertEqual((fx.word(bird), fx.word(rate)), (1, 2))

    def test_module_state_survives_config_io(self):
        from verify_sound_settings import Fixture
        from z30_extensions.features.modules import host

        image, report = build(self.stock, ['shutter-sound', 'bitrate-slowmo-uncap'], module_host=True)
        fw = report['features']['menu_framework']
        self.assertGreaterEqual(fw['cfg_buf_offset'], host.ALLOCATION_SIZE)
        self.assertGreaterEqual(report['features']['bitrate_profiles']['page_offset'], fw['cfg_lock_offset'] + 64)
        fx = Fixture(self.stock, image, report, {}, properties={})
        before = bytes(range(256)) + bytes(host.STATE_BYTES - 256)
        addr = fx.state + host.STATE_OFFSET
        fx.u.mem_write(addr, before)
        self.assertEqual(fx.call(fx.f['bitrate_save']), 1)
        self.assertEqual(fx.u.mem_read(addr, len(before)), before)

    def test_minimal_cards_dispatch_registered_ticks(self):
        for preset, key in [('red-night', 'red_night'), ('net-priority', 'net_priority')]:
            with self.subTest(preset=preset):
                _, report = build(self.stock, preset, card=True, ready_banner=False, tail_base=0xc3430000,
                                  resident=dict(cjk_font_table=0x10001000))
                features = report['features']
                self.assertEqual(features['imu_hook']['every_tick'], [hex(int(features[key]['tick'], 16) & ~1)])
        _, report = build(self.stock, 'photo-lut', card=True, tail_base=0xc3430000,
                          resident=dict(cjk_font_table=0x10001000))
        features = report['features']
        for key, tick in [('photo_lut', 'boot_nudge'), ('cloud_np3', 'guard')]:
            self.assertIn(hex(int(features[key][tick], 16) & ~1), features['imu_hook']['every_tick'])

    def test_full_card_with_both_detector_pages_fits(self):
        # Assemble all menu code without needing the unpublished detector weights.
        with patch.dict(os.environ, WL_BIRD_320=''), patch('z30_extensions.features.photo.face_v2.add'):
            _, report = build(self.stock, ['full', 'face-v2', 'bird-v1'], menu_tab=True, card=True,
                              tail_base=0xc3430000, resident=dict(cjk_font_table=0x10001000))
        self.assertIn('bird_v1_control', report['features'])

    def test_fallback_path_when_z30_dir_absent(self):
        # Verify cfg_read reads A:\WL.CFG if A:\Z30\WL.CFG is missing
        blob = pack_config({0x315A4C57: (0, 1, 0, 0)})
        fx = self._fixture({CFG_FALLBACK_PATH: blob})
        zebra_offset = self.report['features']['photo_zebra_control']['state_offset']
        self.assertEqual(fx.word(zebra_offset), 1)


class CardLoaderVersionTests(unittest.TestCase):
    def test_parse_loader_log_with_version_and_resident_id(self):
        from z30_extensions import card
        line = 'WL.PATCH S=01 B=C4100000 T=00012345 E=00000042 K=000A V=0202 R=1A2B3C4D\r\n'
        parsed = card.parse_loader_log(line)
        self.assertEqual(parsed['status_code'], 1)
        self.assertEqual(parsed['version_code'], 0x0202)
        self.assertEqual(parsed['loader_version'], '2.2')
        self.assertEqual(parsed['resident_id'], 0x1A2B3C4D)

    def test_inspect_card_loader_match_mismatch_and_unknown(self):
        import json
        import tempfile
        from types import SimpleNamespace
        from z30_extensions import card
        expected = SimpleNamespace(identity=0x1A2B3C4D)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Empty card -> unknown
            info = card.inspect_card_loader(root, expected)
            self.assertEqual(info['status'], 'unknown')
            self.assertEqual(info['source'], 'none')
            self.assertEqual(len(info['lut_slots']), 16)

            # WL-LOADER.JSON matching -> match
            (root / 'Z30').mkdir()
            (root / card.LOADER_INFO_PATH).write_text(
                json.dumps(card.loader_info_payload(expected, 'test')), encoding='utf-8')
            info = card.inspect_card_loader(root, expected)
            self.assertEqual(info['status'], 'match')
            self.assertEqual(info['source'], 'WL-LOADER.JSON')
            self.assertEqual(info['card_resident_id'], '0x1a2b3c4d')

            # Camera WL.LOG with different resident_id overrides WL-LOADER.JSON -> mismatch
            (root / card.LOG_PATH).write_text(
                'WL.PATCH S=05 B=00000000 T=00000000 E=00000000 K=000A V=0202 R=DEADBEEF\r\n',
                encoding='ascii')
            info = card.inspect_card_loader(root, expected)
            self.assertEqual(info['status'], 'mismatch')
            self.assertEqual(info['source'], 'WL.LOG')
            self.assertEqual(info['card_resident_id'], '0xdeadbeef')
            self.assertEqual(info['last_load_status'], 5)


if __name__ == '__main__':
    unittest.main()
