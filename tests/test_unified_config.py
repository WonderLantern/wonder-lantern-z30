# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unit and Unicorn emulation tests for the unified Z30/WL.CFG settings store."""
import struct
import sys
import unittest
from pathlib import Path

from z30_extensions.build import build
from z30_extensions.host.config import (
    CFG_CAMERA_PATH,
    CFG_FALLBACK_PATH,
    HEADER_BYTES,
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
        cls.image, cls.report = build(cls.stock, ['shutter-sound', 'photo-zebra', 'fn-zebra', 'nef-menu', 'imenu-page2'])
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
