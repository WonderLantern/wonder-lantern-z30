# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Phase 5 host side: mod sets (mod_set), the reverse-restore check, USB mod sync and write_kit."""
import binascii
import contextlib
import io
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

from z30_extensions import card, mod_set, restore_check
from z30_extensions.features.card import core_api, debug_ptp as px
import build_mod
import z30_ptp_xfer

SOURCE = ROOT / 'Z_30_0120.bin'
CODE = 0x10100000                        # some EG code address (any word in the DRAM copy)
CORE = dict(api_version=core_api.API_VERSION, flags=core_api.FLAG_MENU | 1, max_mods=core_api.MAX_MODS)

try:
    build_mod.find_toolchain()
    HAS_GCC = True
except FileNotFoundError:
    HAS_GCC = False


def edit(address, expected=b'\0\0\0\0', replacement=b'\1\1\1\1', name=''):
    return card.CardEdit(address, expected, replacement, [], name)


def mod_blob(mod_id, edits=(), min_core_api=1, required_caps=0, priority=50, undo=True, resident_id=0):
    tail = bytearray(build_mod.UNDO_MAGIC + bytes(8) + bytes(16))
    if undo:
        tail, _ = build_mod.attach_undo(bytes(tail), list(edits))
    meta = card.ModMeta(mod_id, min_core_api=min_core_api, required_caps=required_caps, priority=priority)
    return card.pack(card.CardPatch(resident_id, bytes(tail), [], list(edits), meta=meta))


def linked_blob(mod_id, sites=(), imports=(), min_core_api=5, required_caps=core_api.FLAG_SERVICES):
    """A .PAT whose tail carries a wl_link_desc_t with named sites [(name, kind, length, target)]
    and imports [(name, addend)], laid out like tools/build_mod.py output (no compiler needed)."""
    base = card.LINK_BASE
    names, strings = {}, bytearray()
    for name in [n for n, *_ in sites] + [n for n, _ in imports]:
        if name not in names:
            names[name] = len(strings)
            strings += name.encode() + b'\0'
    sites_at = 24 + 24                                 # after the link and undo descriptors
    imports_at = sites_at + card.SITE_STRUCT.size * len(sites)
    strings_at = imports_at + card.IMPORT_STRUCT.size * len(imports)
    tail = bytearray(card.LINK_MAGIC + struct.pack('<4I', base + sites_at, base + imports_at,
                                                   base + imports_at, base + strings_at))
    tail += build_mod.UNDO_MAGIC + bytes(16)
    kinds = {v: k for k, v in card.SITE_KINDS.items()}
    for name, kind, length, target in sites:
        tail += card.SITE_STRUCT.pack(base + strings_at + names[name], base + target, kinds[kind], length,
                                      0, 0, 0, 0, bytes(32))
    for name, addend in imports:
        tail += card.IMPORT_STRUCT.pack(0, base + strings_at + names[name], addend)
    tail += strings + bytes(-len(strings) % 4)
    meta = card.ModMeta(mod_id, min_core_api=min_core_api, required_caps=required_caps)
    return card.pack(card.CardPatch(0, bytes(tail), [], [], meta=meta))


class ModSetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='wl_mod_set_')
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def pat(self, file_name, *args, **kwargs):
        path = self.dir / file_name
        path.write_bytes(mod_blob(*args, **kwargs))
        return path

    def test_load_names_and_refusals(self):
        self.assertEqual(mod_set.short_name('menu_example'), 'MENU_EXA.PAT')
        self.assertEqual(mod_set.short_name('wifi-5ghz.c'), 'WIFI_5GH.PAT')
        m = mod_set.load(str(self.pat('a mod.pat', 'wl.t.a')))
        self.assertEqual((m.name, m.meta.mod_id), ('A_MOD.PAT', 'wl.t.a'))
        self.assertEqual(mod_set.load(str(self.pat('x.pat', 'wl.t.x')), name='heavy').name, 'HEAVY.PAT')
        with self.assertRaisesRegex(ValueError, '1..8'):
            mod_set.load(str(self.dir / 'x.pat'), name='TOOLONGNAME.PAT')
        with self.assertRaisesRegex(ValueError, 'universal'):
            mod_set.load(str(self.pat('one.pat', 'wl.t.one', resident_id=0x1234)))
        no_meta = self.dir / 'nometa.pat'
        no_meta.write_bytes(card.pack(card.CardPatch(0, bytes(16), [])))
        with self.assertRaisesRegex(ValueError, 'no META'):
            mod_set.load(str(no_meta))
        with self.assertRaisesRegex(ValueError, 'Unknown mod'):
            mod_set.load('no_such_mod')
        self.assertIn('menu_example', mod_set.catalog())

    def test_check_refuses_what_the_camera_would(self):
        a = mod_set.load(str(self.pat('a.pat', 'wl.t.a', [edit(CODE)])))   # .PAT keeps no edit names
        b = mod_set.load(str(self.pat('b.pat', 'wl.t.b', [edit(CODE + 2)])))
        c = mod_set.load(str(self.pat('c.pat', 'wl.t.c', [edit(CODE + 8)])))
        mod_set.check([a, c], CORE)
        with self.assertRaisesRegex(ValueError, 'B.PAT edits 0x10100002, which A.PAT already changes'):
            mod_set.check([a, b], CORE)
        with self.assertRaisesRegex(ValueError, r'C.PAT edits 0x10100008, which WL.PATCH \(core\) already changes'):
            mod_set.check([c], CORE, [edit(CODE + 8, name='core')])
        with self.assertRaisesRegex(ValueError, 'Core API'):
            mod_set.check([a], None)
        newer = mod_set.load(str(self.pat('new.pat', 'wl.t.new', min_core_api=core_api.API_VERSION + 1)))
        caps = mod_set.load(str(self.pat('caps.pat', 'wl.t.caps', required_caps=1 << 30)))
        with self.assertRaisesRegex(ValueError, 'NEW.PAT needs Core API.*CAPS.PAT needs capabilities 0x40000000'):
            mod_set.check([newer, caps], CORE)
        with self.assertRaisesRegex(ValueError, 'share a file name'):
            mod_set.check([a, mod_set.load(str(self.dir / 'c.pat'), name='A')], CORE)
        with self.assertRaisesRegex(ValueError, 'listed twice'):
            mod_set.check([a, mod_set.load(str(self.dir / 'a.pat'), name='A2')], CORE)
        with self.assertRaisesRegex(ValueError, 'At most 1'):
            mod_set.check([a, c], dict(CORE, max_mods=1))

    def test_mods_list_orders_by_priority(self):
        late = mod_set.load(str(self.pat('late.pat', 'wl.t.late', priority=90)))
        early = mod_set.load(str(self.pat('early.pat', 'wl.t.early', priority=10)))
        mid = mod_set.load(str(self.pat('mid.pat', 'wl.t.mid')))
        text = mod_set.mods_list([late, mid, early]).decode('ascii')
        self.assertTrue(text.endswith('EARLY.PAT\r\nMID.PAT\r\nLATE.PAT\r\n'))
        self.assertTrue(all(line.startswith('#') for line in text.splitlines()[:2]))
        files = mod_set.files([late])
        self.assertEqual(set(files), {Path('Z30/MODS/LATE.PAT'), Path('Z30/MODS/MODS.LST')})


class NamedSiteTests(unittest.TestCase):
    """Core API v5: mods name stock addresses; the build resolves them like the camera does."""
    STOCK = {'prop.read_flag': ['0x100f303c', 8], 'video.mux_configure': ['0x102ef402', 10],
             'wifi.country_table_ref': ['0x101f51ec', 4], 'libc.memcpy_arm': ['0x10199cf0', 0]}

    def mod(self, name, *args, **kwargs):
        blob = linked_blob(*args, **kwargs)
        return mod_set.ModFile(name, blob, card.parse(blob).meta, 'test')

    def test_a_mod_with_a_builtins_pixel_code_refuses_that_builtin(self):
        fx = self.mod('PHOTO_FX.PAT', 'wl.photo_fx', required_caps=0)
        mod_set.check([fx], dict(CORE, jpeg_builtins=[dict(feature='photo_lut')]))
        with self.assertRaisesRegex(ValueError, 'replaces built-in film_grain'):
            mod_set.check([fx], dict(CORE, jpeg_builtins=[dict(feature='film_grain'), dict(feature='photo_lut')]))

    def test_links_round_trip_through_the_pat(self):
        blob = linked_blob('wl.t.links', [('prop.read_flag', 'jump', 8, 0x41), ('wifi.country_table_ref', 'ptr32', 4, 0x80)],
                           [('libc.memcpy_arm', 0), ('prop.read_flag', 9)])
        sites, imports = card.mod_links(card.parse(blob))
        self.assertEqual([(x.name, x.kind, x.length, x.target) for x in sites],
                         [('prop.read_flag', 'jump', 8, 0x41), ('wifi.country_table_ref', 'ptr32', 4, 0x80)])
        self.assertEqual([(x.name, x.addend) for x in imports], [('libc.memcpy_arm', 0), ('prop.read_flag', 9)])
        self.assertEqual(card.mod_links(card.parse(mod_blob('wl.t.plain'))), ([], []))

    def test_link_problems(self):
        exports = {name: (int(a, 16), n) for name, (a, n) in self.STOCK.items()}
        problem = lambda *site, imports=(): card.link_problems(
            card.parse(linked_blob('wl.t.p', [site] if site else [], imports)), exports)
        self.assertEqual(problem('prop.read_flag', 'jump', 8, 0x41), [])
        self.assertEqual(problem('video.mux_configure', 'jump', 10, 0x41), [])      # not word aligned: 10
        self.assertEqual(problem('video.mux_configure', 'jump', 8, 0x41),
                         ["'video.mux_configure': a jump at 0x102ef402 needs 10 (+2n) bytes, not 8"])
        self.assertEqual(problem('prop.read_flag', 'jump', 12, 0x41),
                         ["replaces 12 bytes of 'prop.read_flag', which exports 8"])
        self.assertEqual(problem('libc.memcpy_arm', 'jump', 8, 0x41),
                         ["replaces 8 bytes of 'libc.memcpy_arm', which exports 0"])        # not a hook site
        self.assertEqual(problem('wifi.country_table_ref', 'ptr32', 4, 0x80), [])
        self.assertEqual(problem(imports=[('no.such', 0)]), ["needs 'no.such', which this body does not export"])

    def test_site_edits_use_the_profile_and_tail_base(self):
        from z30_extensions.platform import profile as camera_profile
        z30 = camera_profile.get()
        patch = card.parse(linked_blob('wl.t.e', [('prop.read_flag', 'jump', 8, 0x41),
                                                  ('wifi.country_table_ref', 'ptr32', 4, 0x80)]))
        jump, ptr = card.site_edits(patch, z30, 0x31230000)
        self.assertEqual((jump.address, jump.expected, jump.name), (0x100F303C, bytes.fromhex('38b50c4600212160'),
                                                                    'prop.read_flag'))
        self.assertEqual(jump.replacement, bytes.fromhex('dff800f0') + struct.pack('<I', 0x31230041))
        self.assertEqual((ptr.address, ptr.replacement), (0x101F51EC, struct.pack('<I', 0x31230080)))
        with self.assertRaisesRegex(ValueError, 'does not export'):
            card.site_edits(card.parse(linked_blob('wl.t.x', imports=[('no.such', 0)])), z30)

    def test_mod_set_check_resolves_sites_against_the_core(self):
        core = dict(CORE, flags=CORE['flags'] | core_api.FLAG_SERVICES, stock=self.STOCK)
        m900 = self.mod('M900.PAT', 'wl.t.m900', [('prop.read_flag', 'jump', 8, 0x41)], [('prop.read_flag', 9)])
        mod_set.check([m900], core)
        with self.assertRaisesRegex(ValueError, "M900.PAT hooks 'prop.read_flag', which this body does not export"):
            mod_set.check([m900], dict(core, stock={}))                 # a Core that exports nothing
        other = self.mod('OTHER.PAT', 'wl.t.other', [('prop.read_flag', 'jump', 8, 0x61)])
        with self.assertRaisesRegex(ValueError, r'OTHER.PAT \(prop.read_flag\) edits 0x100f303c, which M900.PAT'):
            mod_set.check([m900, other], core)
        with self.assertRaisesRegex(ValueError, r'M900.PAT \(prop.read_flag\) edits 0x100f303c, which WL.PATCH'):
            mod_set.check([m900], core, [edit(0x100F303C, bytes(8), bytes(8), 'm900 builtin')])

    def test_core_stock_table(self):
        from z30_extensions.platform import profile as camera_profile
        z30 = camera_profile.get()
        table = core_api.stock_table(z30)
        count = struct.unpack_from('<I', table)[0]
        self.assertEqual((count, len(table)), (len(z30.exports), 4 + count * core_api.STOCK_ENTRY.size))
        rows = {h: (a, n, st[:n]) for h, a, n, st in core_api.STOCK_ENTRY.iter_unpack(table[4:])}
        self.assertEqual(rows[core_api.fnv1a_32('prop.read_flag')], (0x100F303C, 8, bytes.fromhex('38b50c4600212160')))
        self.assertEqual(rows[core_api.fnv1a_32('mtp.handle_to_file')], (0x10336527, 0, b''))
        self.assertEqual(core_api.stock_report(z30)['video.mux_configure'], ['0x102ef402', 10])


class RestoreCheckTests(unittest.TestCase):
    def test_check_layer_rules(self):
        stock = bytes(range(64))
        ok = bytearray(stock)
        ok[8:12] = b'ABCD'
        ranges = [restore_check.Range(0x1008, stock[8:12], 'p')]
        result = restore_check.check_layer('t', stock, bytes(ok), ranges, start=0x1000)
        self.assertTrue(result.ok)
        self.assertEqual((result.ranges, result.changed), (1, 4))
        stray = bytearray(ok)
        stray[40] ^= 1
        result = restore_check.check_layer('t', stock, bytes(stray), ranges, start=0x1000)
        self.assertEqual(result.problems[0], 'undeclared write at 0x1028: 0x28 -> 0x29')
        wrong = [restore_check.Range(0x1008, b'XXXX', 'p')]
        self.assertIn('p edit at 0x1008 expects bytes the layer below does not hold',
                      restore_check.check_layer('t', stock, bytes(ok), wrong, start=0x1000).problems)
        overlap = ranges + [restore_check.Range(0x100A, stock[10:12], 'q')]
        self.assertIn('q edit at 0x100a overlaps another declared edit',
                      restore_check.check_layer('t', stock, bytes(ok), overlap, start=0x1000).problems)
        outside = [restore_check.Range(0x2000, b'\0', 'r')]
        self.assertIn('r edit at 0x2000 is outside the checked window',
                      restore_check.check_layer('t', stock, stock, outside, start=0x1000).problems)

    def test_mod_undo_records_must_restore_its_edits(self):
        edits = [edit(CODE, b'\1\2\3\4', b'\5\6\7\x08'), edit(CODE + 16, b'\xAA\xBB', b'\xCC\xDD')]
        good = card.parse(mod_blob('wl.t.u', edits))
        self.assertEqual(restore_check.mod_undo_problems('U.PAT', good), [])
        none = card.parse(mod_blob('wl.t.u', edits, undo=False))
        self.assertEqual(restore_check.mod_undo_problems('U.PAT', none), ['U.PAT: its undo records do not restore its edits'])
        tail = bytearray(good.tail)
        tail[-1] ^= 0xFF                         # stock bytes of the second edit's undo record
        good.tail = bytes(tail)
        self.assertEqual(restore_check.mod_undo_problems('U.PAT', good), ['U.PAT: its undo records do not restore its edits'])
        no_desc = card.CardPatch(0, bytes(16), [], edits)
        self.assertEqual(restore_check.mod_undo_problems('N.PAT', no_desc),
                         ['N.PAT: no undo descriptor although it has edits'])

    def test_kit_mods_reads_mods_lst(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods = Path(tmp) / 'Z30' / 'MODS'
            mods.mkdir(parents=True)
            (mods / 'A.PAT').write_bytes(b'a')
            (mods / 'B.PAT').write_bytes(b'b')
            (mods / 'MODS.LST').write_bytes(b'# c\r\na.pat\r\n#B.PAT\r\n')
            self.assertEqual(restore_check.kit_mods(tmp), [('A.PAT', b'a')])
            self.assertEqual(restore_check.kit_mods(tmp, every=True), [('A.PAT', b'a'), ('B.PAT', b'b')])
            (mods / 'MODS.LST').write_bytes(b'C.PAT\n')
            with self.assertRaisesRegex(ValueError, 'C.PAT'):
                restore_check.kit_mods(tmp)


class FakeCamera:
    """A PTP client answering the BEGIN/CHUNK/COMMIT upload and ModFileOp INSTALL/CHECK."""

    def __init__(self, files=None, check=True):
        self.name, self.files, self.check, self.upload, self.ops = 'fake', dict(files or {}), check, None, []

    @staticmethod
    def _name(words):
        return struct.pack('<3I', *words).rstrip(b'\0').decode()

    def no_data(self, op, params=()):
        self.ops.append((op, params[0] if params else None))
        if op == px.OP_BEGIN:
            self.upload = (params[1], params[2], bytearray())
        elif op == px.OP_COMMIT:
            size, crc, data = self.upload
            if len(data) != size or binascii.crc32(data) != crc:
                return px.GENERAL_ERROR
            self.files['TEST.PAT'] = bytes(data)
        elif op == core_api.OP_MOD_FILE and params[0] == core_api.MOD_OP_INSTALL:
            self.files[self._name(params[1:4])] = self.files.pop('TEST.PAT')
        elif op == core_api.OP_MOD_FILE and params[0] == core_api.MOD_OP_CHECK:
            if not self.check:
                return px.INVALID_PARAMETER
            data = self.files.get(self._name(params[1:4]))
            return px.OK if data is not None and binascii.crc32(data) == params[4] else px.GENERAL_ERROR
        return px.OK

    def write_data(self, op, params, data):
        self.upload[2][params[0]:params[0] + len(data)] = data
        return px.OK


class SyncModsTests(unittest.TestCase):
    def test_sync_pushes_only_what_differs_and_the_list_last(self):
        with tempfile.TemporaryDirectory() as tmp:
            mods = Path(tmp) / 'Z30' / 'MODS'
            mods.mkdir(parents=True)
            for name, data in (('B.PAT', b'b' * 700), ('A.PAT', b'a2'), ('C.PAT', b'c'), ('MODS.LST', b'A.PAT\r\n')):
                (mods / name).write_bytes(data)
            cam = FakeCamera({'A.PAT': b'a1', 'C.PAT': b'c', 'MODS.LST': b'#A.PAT\r\n'})
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(z30_ptp_xfer.sync_mods(cam, Path(tmp), 256, dry_run=True),
                                 dict(pushed=['A.PAT', 'B.PAT', 'MODS.LST'], same=['C.PAT'], skipped=[]))
                self.assertEqual(cam.files['A.PAT'], b'a1')
                self.assertEqual(z30_ptp_xfer.sync_mods(cam, Path(tmp), 256, keep_list=True),
                                 dict(pushed=['A.PAT', 'B.PAT'], same=['C.PAT'], skipped=['MODS.LST']))
                self.assertEqual((cam.files['A.PAT'], cam.files['B.PAT']), (b'a2', b'b' * 700))
                self.assertEqual(cam.files['MODS.LST'], b'#A.PAT\r\n')
                cam.ops.clear()
                result = z30_ptp_xfer.sync_mods(cam, Path(tmp), 256)
            self.assertEqual(result, dict(pushed=['MODS.LST'], same=['A.PAT', 'B.PAT', 'C.PAT'], skipped=[]))
            self.assertEqual(cam.files['MODS.LST'], b'A.PAT\r\n')
            installs = [p for op, p in cam.ops if op == px.OP_BEGIN]
            self.assertEqual(len(installs), 1)
            with self.assertRaises(z30_ptp_xfer.OldCore):
                z30_ptp_xfer.sync_mods(FakeCamera(check=False), Path(tmp), 256)


class CameraProfileTests(unittest.TestCase):
    def test_z30_profile_matches_the_build_and_others_are_not_ported(self):
        from z30_extensions.features.card import loader
        from z30_extensions.platform import profile
        z30 = profile.get()
        self.assertEqual((z30.base, z30.code, z30.alias, z30.ram),
                         (card.BASE, (loader.CODE_LO, loader.CODE_HI), card.DRAM_ALIAS, (card.RAM_LO, card.RAM_HI)))
        self.assertEqual((z30.card_dir, z30.resident_name), (str(card.PATCH_PATH.parent), card.RESIDENT_NAME))
        # the modules that still keep their own copies agree with the profile the build reads
        from z30_extensions.features.card import debug_ptp, ready_banner
        from z30_extensions.features.modules import imu_hook
        from z30_extensions.features.photo import date_stamp
        imu, gateway = z30.anchor('imu_tick'), z30.anchor('jpeg_encode')
        self.assertEqual((imu.address, imu.stock, z30.natives['accel_read'], z30.data['imu_success'],
                          z30.data['imu_failure']),
                         (imu_hook.SITE, imu_hook.STOCK, imu_hook.ACCEL_READ, imu_hook.SUCCESS, imu_hook.FAILURE))
        self.assertEqual((gateway.address, gateway.stock, z30.data['jpeg_encode_calls']),
                         (date_stamp.ENCODE_GATEWAY, date_stamp.GATE[1], date_stamp.CALL_SITES))
        self.assertEqual((z30.natives['vg_rect'], z30.natives['vg_image'], z30.natives['vg_geti'],
                          z30.natives['vg_seti'], z30.data['ms_clock'], z30.data['draw_target'],
                          z30.data['osd_target'], z30.data['view_kind'], z30.data['ui_service_phase'],
                          z30.data['overlay_busy'], z30.data['vg_blend'], z30.data['vg_blend_src']),
                         (ready_banner.RECT, ready_banner.IMAGE, ready_banner.VG_GETI, ready_banner.VG_SETI,
                          ready_banner.MS_CLOCK, ready_banner.TARGET, ready_banner.OSD_TARGET,
                          ready_banner.VIEW_KIND, ready_banner.UI_SERVICE_PHASE, ready_banner.OVERLAY_BUSY,
                          ready_banner.VG_BLEND, ready_banner.VG_BLEND_SRC))
        self.assertEqual((z30.natives['ptp_respond'], z30.natives['file_delete'], z30.natives['file_rename']),
                         (debug_ptp.RESPOND, debug_ptp.FILE_DELETE, debug_ptp.FILE_RENAME))
        self.assertEqual(z30.runtime(z30.scatter[0] - z30.base + 8), z30.scatter[1] + 8)
        self.assertEqual(z30.runtime(0x100), z30.base + 0x100)
        self.assertEqual(z30.missing(), [])
        import dataclasses
        bare = dataclasses.replace(z30, natives={}, data={}, anchors=())
        self.assertEqual(len(bare.missing()), sum(len(names) for names in profile.REQUIRED.values()))
        self.assertIn('natives.open', bare.missing())
        self.assertEqual(bare.verify(b'')[0], 'missing natives.memset')
        for key in ('zfc', 'z50'):
            with self.assertRaisesRegex(ValueError, 'not ported'):
                profile.get(key)
        with self.assertRaisesRegex(ValueError, 'Unknown camera profile'):
            profile.get('d850')
        with self.assertRaisesRegex(ValueError, 'only Nikon Z30 C 1.20'):
            profile.detect(b'not firmware')

    @unittest.skipUnless(SOURCE.exists(), 'needs Z_30_0120.bin')
    def test_z30_profile_verifies_against_stock(self):
        from z30_extensions.platform import profile
        container = SOURCE.read_bytes()
        z30 = profile.detect(container)
        self.assertEqual(z30.key, 'z30-c1.20')
        stock = _stock()
        self.assertEqual(z30.verify(stock), [])
        self.assertEqual(z30.verify(stock[:-1]), ['not the stock Nikon Z30 C 1.20 EG module'])
        import dataclasses
        imu = z30.anchor('imu_tick')
        moved = dataclasses.replace(z30, anchors=(profile.Anchor('imu_tick', imu.address + 2, imu.stock),) + z30.anchors[1:])
        self.assertEqual(moved.verify(stock), [f'imu_tick at {imu.address + 2:#x} does not hold its stock bytes'])


@unittest.skipUnless(SOURCE.exists() and HAS_GCC, 'needs Z_30_0120.bin and arm-none-eabi-gcc')
class WriteKitTests(unittest.TestCase):
    def test_write_kit_with_mods(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(ValueError, r'M900.PAT \(prop.read_flag\) edits 0x100f303c, which WL.PATCH \(Read extended'):
                card.write_kit(SOURCE, 'm900', tmp, mods=['m900'])
            self.assertEqual(list(Path(tmp).iterdir()), [])     # refused before anything is written
            kit = card.write_kit(SOURCE, 'focal-length', tmp, mods=['m900', 'menu_example'], ready_banner=False)
            self.assertTrue(kit['core_api'])
            self.assertEqual([m['file'] for m in kit['mods']], ['M900.PAT', 'MENU_EXA.PAT'])
            self.assertEqual([line.split(':')[0] for line in kit['restore']], ['resident', 'card code', 'card RAM'])
            self.assertTrue(all(line.endswith('OK') for line in kit['restore']))
            lst = (Path(tmp) / 'Z30' / 'MODS' / 'MODS.LST').read_bytes()
            self.assertTrue(lst.endswith(b'M900.PAT\r\nMENU_EXA.PAT\r\n'))
            results = restore_check.check_folder(tmp, _stock())
            self.assertTrue(all(r.ok for r in results), [r.problems for r in results])

            # O6: the kit records its Core, and build_mod --check checks a mod against it.
            import json
            recorded = json.loads((Path(tmp) / card.REPORT_NAME).read_text(encoding='utf-8'))['card_patch']['core_api']
            self.assertEqual(recorded['api_version'], core_api.API_VERSION)
            self.assertFalse(recorded['flags'] & core_api.FLAG_OVERLAY)          # ready_banner=False
            self.assertTrue(recorded['flags'] & core_api.FLAG_MENU)
            heavy = mod_set.load('heavy_example')
            lines, problems = build_mod.check(card.parse(heavy.blob), heavy.blob, heavy.name, tmp)
            self.assertEqual(problems, [])
            self.assertIn('checked with  WL.PATCH', lines[-1])
            m900 = mod_set.load('m900')     # the same mod again under another file name
            self.assertEqual(build_mod.check(card.parse(m900.blob), m900.blob, 'M900B.PAT', tmp)[1],
                             ['The same mod is listed twice: wl.m900'])
            with tempfile.TemporaryDirectory() as src:
                c = Path(src) / 'needs_ovl.c'
                c.write_text('#include "wl_sdk.h"\nWL_MOD_META(.mod_id = "wl.t.ovl", '
                             '.required_caps = WL_CORE_FLAG_OVERLAY);\n'
                             'int wl_mod_init(const wl_core_api_t *api) { (void)api; return 1; }\n', encoding='utf-8')
                patch, blob, name = build_mod.load_any([c])
            lines, problems = build_mod.check(patch, blob, name, tmp)
            self.assertIn('  needs a build with the ready banner (on unless the build turns it off)', lines)
            self.assertEqual(len(problems), 1)
            self.assertIn('NEEDS_OV.PAT needs capabilities 0x4 this build lacks', problems[0])


def _stock():
    from z30_extensions.container import extract_eg
    return extract_eg(SOURCE.read_bytes())


if __name__ == '__main__':
    unittest.main()
