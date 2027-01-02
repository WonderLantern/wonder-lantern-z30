# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 everburstSun
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""IMU metadata for Gyroflow (Gyroflow data sub-switch of gyro-evr, shared gyro backend):
a Gyroflow protobuf track inside each clip."""
import hashlib
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIRMWARE = ROOT / 'Z_30_0120.bin'
try:
    import unicorn  # noqa: F401
except ImportError:  # pragma: no cover
    unicorn = None
try:
    import keystone  # noqa: F401
except ImportError:  # pragma: no cover
    keystone = None


class ImuEmbeddingPayloadTest(unittest.TestCase):
    def test_payload_integrity(self):
        from z30_extensions.features.gyro.payload import CODE, SHA256, SIZE, FRAME_HOOK
        from z30_extensions.features.gyro.builtin import BUILTIN_MAX
        self.assertEqual(len(CODE), SIZE)
        self.assertEqual(hashlib.sha256(CODE).hexdigest(), SHA256)
        self.assertTrue(0 < SIZE <= BUILTIN_MAX and SIZE % 4 == 0)
        # imu_frame_hook: a Thumb function inside the unified gyro-evr payload, not the entry
        self.assertTrue(0 < FRAME_HOOK < SIZE and FRAME_HOOK % 2 == 0)

    def test_presets_unified_under_gyro_evr(self):
        from z30_extensions.build import PRESETS, LEGACY_PRESETS, FULL_FEATURES, resolve_presets
        self.assertIn('gyro-evr', PRESETS)
        self.assertIn('gyro-evr', FULL_FEATURES)
        self.assertNotIn('imu-embedding', PRESETS)
        self.assertIn('imu-embedding', LEGACY_PRESETS)
        # legacy alias maps to gyro-evr without conflict
        self.assertEqual(resolve_presets(['imu-embedding'])[1], ['gyro-evr'])
        self.assertEqual(resolve_presets(['gyro-evr', 'imu-embedding'])[1], ['gyro-evr'])
        self.assertEqual(resolve_presets(['full', 'imu-embedding'])[1], resolve_presets('full')[1])

    def test_payload_matches_source(self):
        tool = runpy.run_path(str(ROOT / 'tools' / 'build_gyro_evr.py'), run_name='build_gyro_evr')
        if not (shutil.which('arm-none-eabi-gcc') and (shutil.which('sh') or Path(tool['find_sh']()).is_file())):
            self.skipTest('needs arm-none-eabi-gcc and sh')
        found = tool['compiler_version']()
        if found != tool['GCC_VERSION']:
            self.skipTest(f"needs arm-none-eabi-gcc {tool['GCC_VERSION']} (found {found})")
        result = subprocess.run([sys.executable, str(ROOT / 'tools' / 'build_gyro_evr.py'), '--check'],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


@unittest.skipUnless(FIRMWARE.exists(), 'needs Z_30_0120.bin')
class ImuEmbeddingFirmwareTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        from z30_extensions.build import build
        cls.stock = extract_eg(FIRMWARE.read_bytes())
        cls.image, cls.report = build(cls.stock, 'gyro-evr')
        cls.full_image, cls.full_report = build(cls.stock, 'full')

    def stock_window(self, image, address, size=8):
        from z30_extensions.platform.z30_120 import BASE
        return image[address - BASE:address - BASE + size], self.stock[address - BASE:address - BASE + size]

    def test_unified_hooks_present(self):
        from z30_extensions.features.modules import evr_hook, imu_hook
        from z30_extensions.features.gyro import imu_embedding
        report = self.report
        self.assertEqual(report['enabled_features'], ['gyro-evr'])
        for name in ('gyro_evr', 'gyro_evr_control', 'evr_hook', 'imu_hook', 'imu_embedding'):
            self.assertIn(name, report['features'])
        self.assertIsNotNone(report['features']['evr_builtin']['property_shim'])
        for site in (evr_hook.SITE, evr_hook.SITE2, imu_hook.SITE, imu_embedding.FRAME_SITE):
            new, old = self.stock_window(self.image, site)
            self.assertNotEqual(new, old)
        new, old = self.stock_window(self.image, imu_embedding.FRAME_SITE, len(imu_embedding.FRAME_STOCK))
        self.assertEqual(old, imu_embedding.FRAME_STOCK)

    def test_full_includes_unified_gyro_evr_and_gyroflow(self):
        report = self.full_report
        self.assertIn('gyro-evr', report['enabled_features'])
        for name in ('gyro_evr', 'gyro_evr_control', 'evr_hook', 'imu_embedding'):
            self.assertIn(name, report['features'])
        sites = [e['name'] for e in report['edits']]
        for name in ('imu-task-hook', 'frame-hook'):
            self.assertEqual(sites.count(name), 1)

    def test_track_report(self):
        from z30_extensions.features.gyro import builtin as evr_builtin, imu_embedding
        from z30_extensions.features.gyro.payload import FRAME_HOOK, SIZE
        for report in (self.report, self.full_report):
            feature = report['features']['imu_embedding']
            self.assertFalse(feature['always_on'])
            self.assertEqual(feature['menu'], 'Gyro e-VR -> Gyroflow data')
            self.assertFalse(feature['clip_detection']['hooked'])
            self.assertFalse(feature['camera_verified'])
            self.assertNotIn('sidecar', feature)
            self.assertIn('no sidecar', feature['output'])
            self.assertEqual(feature['track']['imu_orientation'].split()[0], 'XYZ')
            hook = feature['frame_hook']
            self.assertEqual(int(hook['site'], 16), imu_embedding.FRAME_SITE)
            self.assertEqual(int(hook['module_entry'], 16), FRAME_HOOK)
            self.assertEqual(int(hook['stock_call'], 16), imu_embedding.FRAME_ROUTINE | 1)
            self.assertEqual(int(hook['resume'], 16), imu_embedding.FRAME_RESUME | 1)
            self.assertEqual(feature['payload_bytes'], SIZE)
            self.assertEqual(report['features']['evr_builtin']['code_bytes'], SIZE)
            self.assertEqual(report['features']['evr_builtin']['layout']['slot'], hex(evr_builtin.layout(SIZE)['slot']))

    def test_frame_site_is_the_stock_per_frame_call(self):
        # 0x1015E6E4: mov r0, r4; bl 0x104762A8 (the thunk: b.w 0x102872F8); b 0x1015E6F6
        from z30_extensions.features.gyro import imu_embedding
        from z30_extensions.platform.z30_120 import BASE
        site = imu_embedding.FRAME_SITE - BASE
        self.assertEqual(self.stock[site:site + len(imu_embedding.FRAME_STOCK)], imu_embedding.FRAME_STOCK)
        thunk = imu_embedding.FRAME_ROUTINE - BASE
        self.assertEqual(self.stock[thunk:thunk + 4], bytes.fromhex('11f626b8'))

    def test_polled_stock_code_is_unchanged(self):
        from z30_extensions.features.gyro import imu_embedding
        for image in (self.image, self.full_image):
            for address, data in ((imu_embedding.CTX_FN, imu_embedding.CTX_FN_BYTES),
                                  (imu_embedding.OPEN_CALL, imu_embedding.OPEN_CALL_BYTES),
                                  (imu_embedding.OPEN_NEXT, imu_embedding.OPEN_NEXT_BYTES)):
                new, old = self.stock_window(image, address, len(data))
                self.assertEqual((new, old), (data, data))

    def test_refused_combinations(self):
        from z30_extensions.build import build
        with self.assertRaises(ValueError):
            build(self.stock, ['gyro-evr', 'shutter-sound'], module_host=True, imu_hook=True)
        with self.assertRaises(ValueError):
            build(self.stock, ['gyro-evr', 'shutter-sound'], module_host=True, evr_hook=True)

    @unittest.skipUnless(unicorn, 'needs Unicorn')
    def test_stock_movie_writer_state(self):
        script = runpy.run_path(str(ROOT / 'research' / 'imu_embedding' / 'imu_embedding_movfs.py'))
        script['main'](str(FIRMWARE))

    @unittest.skipUnless(unicorn, 'needs Unicorn')
    def test_camera_reader_rules(self):
        """the stock MOV reader (0x10301510) on a Z30-like clip: what made clips with the track inside the camera's moov unplayable
        in the camera (2026-11-25), and that the layout with the track behind the file is taken"""
        import struct
        emu = runpy.run_path(str(ROOT / 'research' / 'imu_embedding' / 'imu_embedding_emulate.py'))
        cam = runpy.run_path(str(ROOT / 'research' / 'imu_embedding' / 'imu_embedding_camreader.py'))
        pt = runpy.run_path(str(ROOT / 'research' / 'imu_embedding' / 'imu_embedding_playtest.py'))
        box, boxes = emu['box'], emu['boxes']
        stock = emu['z30_mov'](60, 30000 / 1001, 1920)
        top = boxes(stock, 0, len(stock))
        moov, free = top[1], top[2]
        body = stock[moov[1] + 8:moov[1] + moov[2]]
        kids = boxes(stock, moov[1] + 8, moov[1] + moov[2])
        udta = [k for k in kids if k[0] == b'udta'][-1]
        trak = pt['meta_trak'](9, 30000, 60, 1001, 640, len(stock) + 16, 2002)
        mdat = struct.pack('>I4sQ', 1, b'mdat', 16 + 60 * 640) + bytes(60 * 640)

        def with_moov(new_body):
            m = struct.pack('>I4s', 8 + len(new_body), b'moov') + new_body
            grow = len(m) - moov[2]
            return (stock[:moov[1]] + m + struct.pack('>I4s', free[2] - grow, b'free')
                    + stock[moov[1] + len(m) + 8:])
        u = udta[1] - moov[1] - 8
        cases = {
            'stock': (stock, 0),
            'trak at the end of moov': (with_moov(body + trak) + mdat, 6),
            'a free box after udta': (with_moov(body + box(b'free', bytes(100))), 6),
            'meta trak before udta': (with_moov(body[:u] + trak + body[u:]), 6),
            'a free box before udta': (with_moov(body[:u] + box(b'free', bytes(100)) + body[u:]), 0),
            'mdat and a second moov behind the file': (stock + mdat + box(b'moov', trak), 0),
        }
        for name, (data, want) in cases.items():
            with self.subTest(name):
                self.assertEqual(cam['accepts'](self.stock, data), want)

    @unittest.skipUnless(unicorn, 'needs Unicorn')
    def test_track_in_emulator(self):
        script = runpy.run_path(str(ROOT / 'research' / 'imu_embedding' / 'imu_embedding_emulate.py'))
        choice_fn = int(self.report['features']['gyro_evr_control']['choice'], 16)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'eg_gyro_evr_imu_test.bin'
            path.write_bytes(self.image)
            script['main'](str(path), choice_fn)

    @unittest.skipUnless(unicorn, 'needs Unicorn')
    def test_shared_backend_evr_and_gyroflow_simultaneous(self):
        """With e-VR Standard + Gyroflow ON (0x100), one FIFO drain feeds both:
        gyro switches 100 Hz -> 200 Hz while recording, embeds the track, and
        with Gyroflow OFF (0x000) a clip records no track."""
        emu = runpy.run_path(str(ROOT / 'research' / 'imu_embedding' / 'imu_embedding_emulate.py'))
        choice_fn = int(self.report['features']['gyro_evr_control']['choice'], 16)
        # 1) e-VR Standard + Gyroflow ON (0x100)
        rig = emu['Rig'](self.image, choice_fn=choice_fn, choice=0x100)
        rig.writer_init()
        c = rig.start('DSC_0099')
        rig.imu_period(ms=50)
        rig.run(1200)
        self.assertEqual(rig.imu.r[0x4F], 0x47, '200 Hz while recording with e-VR + Gyroflow')
        rig.stop(c)
        rig.settle(c)
        tr, _, _ = emu['check_clip'](rig, c)
        self.assertGreater(tr.nf, 20)
        self.assertEqual(rig.per(), 50)
        # 2) e-VR Standard + Gyroflow OFF (0x000): opening a clip must not create ~GY
        rig2 = emu['Rig'](self.image, choice_fn=choice_fn, choice=0x000)
        rig2.writer_init()
        c2 = rig2.start('DSC_0100')
        rig2.imu_period(ms=50)
        rig2.run(500)
        self.assertNotIn(emu['FOLDER'] + 'DSC_0100.~GY', rig2.card)
        rig2.stop(c2)
        rig2.settle(c2)
        self.assertEqual(rig2.card[rig2.mov(c2)], c2['orig'])


@unittest.skipUnless(keystone and FIRMWARE.exists(), 'needs keystone and Z_30_0120.bin')
class ImuEmbeddingCardTest(unittest.TestCase):
    """Unified gyro-evr + Gyroflow as an SD card patch (build(..., card=True)), alone and with full."""
    LOAD = 0x50000000
    PRESETS = (('gyro-evr',), ('full',))

    @classmethod
    def setUpClass(cls):
        from z30_extensions import card
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(FIRMWARE.read_bytes())
        cls.resident = card.build_resident(cls.stock)
        cls.patches = {preset: card.build_card(cls.stock, list(preset), cls.resident)[0] for preset in cls.PRESETS}

    def test_card_patch_loads_like_a_direct_link(self):
        from z30_extensions import card
        from z30_extensions.build import build
        from tests.test_card import Memory
        for preset, patch in self.patches.items():
            with self.subTest(preset=preset):
                blob = card.pack(patch)
                self.assertEqual(card.pack(card.parse(blob)), blob)
                for edit in patch.edits:
                    self.assertIsNotNone(card.target_address(edit.address, len(edit.expected)), hex(edit.address))
                memory = Memory(self.resident.image)
                memory.add(self.LOAD, len(patch.tail))
                card.load(card.parse(blob), memory, self.LOAD, self.resident.identity)
                plan, report = build(self.stock, list(preset), card=True, tail_base=self.LOAD,
                                     resident=self.resident.symbols, resident_id=self.resident.identity)
                self.assertEqual(memory.read(self.LOAD, len(plan.tail)), bytes(plan.tail))
                for edit in plan.edits:
                    address = card.runtime_address(edit.offset, len(edit.expected))
                    target = card.target_address(address, len(edit.expected))
                    self.assertEqual(memory.read(target, len(edit.replacement)), edit.replacement, edit.name)
                # Its hooks are in the patch under unified gyro-evr
                names = [edit.name for edit in plan.edits]
                self.assertIn('imu-task-hook', names)
                self.assertIn('frame-hook', names)
                self.assertIn('gyro-evr', report['enabled_features'])
                self.assertIn('imu_embedding', report['features'])

    @unittest.skipUnless(unicorn, 'needs Unicorn')
    def test_resident_loader_applies_it(self):
        """The resident loader (Thumb, run in Unicorn from its IMU-task trigger) loads the patch like the Python
        reference: CRC, relocation and every edit, including the IMU-task hook next to the loader's own trigger."""
        from z30_extensions import card
        from tests.test_card_loader import Camera, ReferenceMemory, cl
        loader = self.resident.report['features']['card_loader']
        functions = {k: int(v, 16) for k, v in loader['functions'].items()}
        # Without the ready banner: its load-time function changes memory the Python reference does not
        patch, _ = card.build_card(self.stock, 'gyro-evr', self.resident, ready_banner=False)
        blob = card.pack(patch)
        cam = Camera(self.resident.image, functions, {'A:\\Z30\\WL.PATCH': blob})
        for _ in range(cl.START):
            self.assertTrue(cam.tick())
        state = cam.cell()
        self.assertEqual(state & 0xFFFF, cl.DONE | (1 << 8), hex(state))
        base = state & 0xFFFF0000
        reference = ReferenceMemory(self.resident.image, base, len(patch.tail))
        card.load(patch, reference, base, self.resident.identity)
        self.assertEqual(cam.read_mem(base, len(patch.tail)), reference.read(base, len(patch.tail)))
        for edit in patch.edits:
            target = card.target_address(edit.address, len(edit.expected))
            self.assertEqual(cam.read_mem(target, len(edit.expected)), reference.read(target, len(edit.expected)),
                             hex(edit.address))
