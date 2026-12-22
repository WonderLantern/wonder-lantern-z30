# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""End-to-end tests for SECTION_META, unified C Mod SDK, and CORE_API v1 in Unicorn."""
import struct
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))

try:
    from unicorn import Uc, UC_HOOK_CODE  # noqa: F401
    from unicorn.arm_const import (
        UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_SP, UC_ARM_REG_R4, UC_ARM_REG_R5, UC_ARM_REG_R7,
    )
    import keystone  # noqa: F401
except ImportError:
    Uc = None

from z30_extensions import card
from z30_extensions.features.card import core_api, debug_ptp, loader as cl
from z30_extensions.platform import profile as camera_profile
import build_mod

_Z30_NATIVES = camera_profile.get().natives
WL_LOG = 'A:\\Z30\\WL.LOG'


def build_mod_fnv(name):
    h = 0x811C9DC5
    for ch in name.encode():
        h = ((h ^ ch) * 0x01000193) & 0xFFFFFFFF
    return h

SOURCE = ROOT / 'Z_30_0120.bin'

try:
    build_mod.find_toolchain()
    HAS_GCC = True
except FileNotFoundError:
    HAS_GCC = False


MOD_A_SRC = r'''
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.test.a",
    .version = WL_VER(1, 2),
    .min_core_api = 1,
    .priority = 20,
    .name = "Test Mod A",
    .author = "Unit Test"
);

#define OUT_TICK_A   ((volatile uint32_t *)0xC5100000u)
#define OUT_SYM_ADDR ((volatile uint32_t *)0xC5100008u)
#define OUT_SYM_SIZE ((volatile uint32_t *)0xC510000Cu)
#define OUT_OVL_CNT  ((volatile uint32_t *)0xC5100010u)
#define OUT_OVL_LOG  ((volatile uint32_t *)0xC5100014u)

static uint32_t g_tag = 0xAAu;

static void on_tick_a(void *ctx) {
    (void)ctx;
    *OUT_TICK_A = *OUT_TICK_A + 1u;
}

static void on_overlay_a(void *ctx) {
    uint32_t idx = *OUT_OVL_CNT;
    OUT_OVL_LOG[idx] = *(uint32_t *)ctx;
    *OUT_OVL_CNT = idx + 1u;
}

int wl_mod_init(const wl_core_api_t *api) {
    uint32_t sz = 0;
    *OUT_SYM_ADDR = wl_lookup_symbol(api, "cjk_font_table", &sz);
    *OUT_SYM_SIZE = sz;
    if (!wl_register_tick(api, 50u, on_tick_a, NULL)) {
        return 0;
    }
    if (!wl_register_overlay(api, 20u, on_overlay_a, &g_tag)) {
        return 0;
    }
    return 1;
}
'''

MOD_B_SRC = r'''
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.test.b",
    .version = WL_VER(2, 0),
    .min_core_api = 1,
    .priority = 10,
    .name = "Test Mod B",
    .author = "Unit Test"
);

#define OUT_TICK_B   ((volatile uint32_t *)0xC5100004u)
#define OUT_OVL_CNT  ((volatile uint32_t *)0xC5100010u)
#define OUT_OVL_LOG  ((volatile uint32_t *)0xC5100014u)

static uint32_t g_tag = 0xBBu;

static void on_tick_b(void *ctx) {
    (void)ctx;
    *OUT_TICK_B = *OUT_TICK_B + 1u;
}

static void on_overlay_b(void *ctx) {
    uint32_t idx = *OUT_OVL_CNT;
    OUT_OVL_LOG[idx] = *(uint32_t *)ctx;
    *OUT_OVL_CNT = idx + 1u;
}

int wl_mod_init(const wl_core_api_t *api) {
    if (!wl_register_tick(api, 100u, on_tick_b, NULL)) {
        return 0;
    }
    if (!wl_register_overlay(api, 10u, on_overlay_b, &g_tag)) {
        return 0;
    }
    return 1;
}
'''


class SectionMetaTests(unittest.TestCase):
    def test_meta_pack_parse_roundtrip_and_loader_compat(self):
        meta = card.ModMeta(
            mod_id='wl.demo',
            version=0x0103,
            min_core_api=1,
            priority=42,
            flags=0,
            name='Demo Plugin',
            author='CaCl2',
        )
        patch = card.CardPatch(resident_id=0, tail=b'\x00' * 16, relocs=[], init=[0], meta=meta)
        blob = card.pack(patch)

        # Full parser decodes SECTION_META into patch.meta.
        parsed = card.parse(blob)
        self.assertEqual(parsed.meta, meta)
        self.assertEqual(parsed.extra, [])

        # Loader v2.4 (knows only sections 1..4) skips SECTION_META without error.
        legacy = card.parse(blob, known=cl.SECTIONS)
        self.assertIsNone(legacy.meta)
        self.assertEqual(len(legacy.extra), 1)
        self.assertEqual(legacy.extra[0][0], card.META)
        self.assertEqual(legacy.extra[0][1], 0)


@unittest.skipUnless(Uc and HAS_GCC and SOURCE.exists(), 'needs unicorn, keystone, arm-none-eabi-gcc and Z_30_0120.bin')
class ModSdkEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from z30_extensions.container import extract_eg
        cls.stock = extract_eg(SOURCE.read_bytes())
        cls.resident = card.build_resident(cls.stock)
        loader = cls.resident.report['features']['card_loader']
        cls.functions = {k: int(v, 16) for k, v in loader['functions'].items()}

        with tempfile.TemporaryDirectory(prefix='wl_sdk_test_') as tmp:
            mod_a_c = Path(tmp) / 'mod_a.c'
            mod_b_c = Path(tmp) / 'mod_b.c'
            mod_a_c.write_text(MOD_A_SRC, encoding='utf-8')
            mod_b_c.write_text(MOD_B_SRC, encoding='utf-8')
            cls.mod_a_patch, cls.mod_a_blob, cls.mod_a_report = build_mod.compile_mod([mod_a_c])
            cls.mod_b_patch, cls.mod_b_blob, cls.mod_b_report = build_mod.compile_mod([mod_b_c])

    def test_compiled_mods_have_valid_meta_and_universal_id(self):
        self.assertEqual(self.mod_a_patch.resident_id, 0)
        self.assertEqual(self.mod_a_patch.meta.mod_id, 'wl.test.a')
        self.assertEqual(self.mod_a_patch.meta.version, 0x0102)
        self.assertEqual(self.mod_b_patch.meta.mod_id, 'wl.test.b')
        self.assertEqual(self.mod_b_patch.meta.priority, 10)
        self.assertEqual(card.parse(self.mod_a_blob).meta.name, 'Test Mod A')

    def test_core_api_loads_two_c_mods_and_dispatches_buses(self):
        from tests.test_card_loader import Camera, STACK

        core_patch, core_report = card.build_card(
            self.stock, 'focal-length', self.resident,
            ready_banner=False, universal=True, core_api=True,
        )
        core_blob = card.pack(core_patch)

        mod_list = (
            b'# Wonder Lantern mod load list\r\n'
            b'MODA.PAT\r\n'
            b'; fault isolation: missing mod must not block MODB.PAT\r\n'
            b'MISSING.PAT\r\n'
            b'MODB.PAT # inline comment\n'
        )
        files = {
            'A:\\Z30\\WL.PATCH': core_blob,
            'A:\\Z30\\MODS\\MODS.LST': mod_list,
            'A:\\Z30\\MODS\\MODA.PAT': self.mod_a_blob,
            'A:\\Z30\\MODS\\MODB.PAT': self.mod_b_blob,
        }
        cam = Camera(self.resident.image, self.functions, files)

        # Boot 10 ticks: resident Loader v2.4 loads WL.PATCH -> Core API loads MODA + MODB.
        for _ in range(cl.START):
            self.assertTrue(cam.tick())

        self.assertEqual((cam.cell() >> 8) & 0xF, 1)
        wl_base = cam.cell() & 0xFFFF0000
        self.assertNotEqual(wl_base, 0)

        # Verify Core API pointer was published in debug_state + 0x64.
        dbg_state = struct.unpack('<I', cam.read_mem(debug_ptp.DEBUG_STATE_CELL, 4))[0]
        self.assertNotEqual(dbg_state, 0)
        api_ptr = struct.unpack('<I', cam.read_mem(dbg_state + 0x64, 4))[0]
        api_words = struct.unpack('<12I', cam.read_mem(api_ptr, 48))
        self.assertEqual(api_words[0], core_api.API_MAGIC)
        self.assertEqual(api_words[1], core_api.API_VERSION)
        self.assertEqual(api_words[2], core_api.API_SIZE)
        self.assertEqual(api_words[9], 2)  # mod_count == 2 (MODA + MODB; MISSING skipped)

        # Verify Mod A looked up resident symbol "cjk_font_table" via wl_lookup_symbol().
        sym_addr, sym_size = struct.unpack('<2I', cam.read_mem(0xC5100008, 8))
        self.assertEqual(sym_addr, self.resident.symbols['cjk_font_table'])
        self.assertEqual(sym_size, 100)

        # Mirror the DRAM alias (0xCC400000) back to EG code view (0x10000000),
        # matching real Z30 hardware where both virtual ranges back the same physical DRAM.
        imu_patched = cam.read_mem(cl.IMU_SITE + card.DRAM_ALIAS, len(cl.IMU_STOCK))
        cam.uc.mem_write(cl.IMU_SITE, imu_patched)

        # Run 4 more IMU ticks: imu_hook drives tick_dispatch.
        # Mod A (50 ms = every 1 tick) -> 4 hits; Mod B (100 ms = every 2 ticks) -> 2 hits.
        for _ in range(4):
            self.assertTrue(cam.tick())
        tick_a, tick_b = struct.unpack('<2I', cam.read_mem(0xC5100000, 8))
        self.assertEqual(tick_a, 4)
        self.assertEqual(tick_b, 2)

        # O5: on its first tick after the loader is done, Core appends its report to WL.LOG.
        log = cam.files[WL_LOG]
        lines = log.split(b'\r\n')
        self.assertTrue(lines[0].startswith(b'WL.PATCH S=01 B='))
        self.assertEqual(lines[1], b'CORE A=%02X N=02 L=03 X=02' % core_api.API_VERSION)
        self.assertTrue(lines[2].startswith(b'MOD MODA.PAT S=01 B='))
        self.assertTrue(lines[3].startswith(b'MOD MISSING.PAT S=02 B=00000000'))
        self.assertTrue(lines[4].startswith(b'MOD MODB.PAT S=01 B='))
        self.assertEqual(lines[5:], [b''])
        report = card.parse_wl_log(log.decode('ascii'))
        self.assertEqual(report['loader']['status'], 'loaded')
        self.assertEqual((report['core']['loaded'], report['core']['listed'], report['core']['flags']), (2, 3, ['sealed']))
        self.assertEqual([(m['file'], m['status']) for m in report['mods']],
                         [('MODA.PAT', 'loaded'), ('MISSING.PAT', 'no file'), ('MODB.PAT', 'loaded')])
        self.assertNotEqual(report['mods'][0]['base'], 0)
        for _ in range(2):                  # written once only
            self.assertTrue(cam.tick())
        self.assertEqual(cam.files[WL_LOG], log)

        # Invoke overlay_dispatch directly and verify priority ordering:
        # Mod B (priority 10 -> 0xBB) must run BEFORE Mod A (priority 20 -> 0xAA).
        ovl_dispatch_off = (int(core_report['features']['core_api']['functions']['overlay_dispatch'], 16) & ~1) - card.CHECK_BASES[-1]
        sentinel = 0x10020000
        cam.uc.reg_write(UC_ARM_REG_SP, STACK)
        cam.uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        cam.uc.emu_start((wl_base + ovl_dispatch_off) | 1, sentinel, count=100_000)

        ovl_cnt, first_tag, second_tag = struct.unpack('<3I', cam.read_mem(0xC5100010, 12))
        self.assertEqual(ovl_cnt, 2)
        self.assertEqual((first_tag, second_tag), (0xBB, 0xAA))

    def _attach_fs_ops(self, cam):
        """Mock stock FILE_DELETE (0x10338460), FILE_RENAME (0x103384F6) and PTP RESPOND (0x1045AEB4)."""
        responses = []

        def _cstr(addr):
            return bytes(cam.uc.mem_read(addr, 64)).split(b'\0', 1)[0].decode('ascii', 'replace')

        def _delete():
            path = _cstr(cam.r(UC_ARM_REG_R0))
            return cl.SUCCESS if cam.files.pop(path, None) is not None else 0x0437FFFF

        def _rename():
            src = _cstr(cam.r(UC_ARM_REG_R0))
            dst = _cstr(cam.r(UC_ARM_REG_R1))
            if src not in cam.files:
                return 0x0437FFFF
            cam.files[dst] = cam.files.pop(src)
            return cl.SUCCESS

        def _respond():
            responses.append(cam.r(UC_ARM_REG_R1) & 0xFFFF)
            return 0

        for addr, fn in (
            (debug_ptp.FILE_DELETE, _delete),
            (debug_ptp.FILE_RENAME, _rename),
            (debug_ptp.RESPOND, _respond),
        ):
            cam.services[addr] = fn
            cam.uc.hook_add(UC_HOOK_CODE, cam._service, begin=addr, end=addr)
        return responses

    def test_crash_loop_guard_and_required_caps_rejection(self):
        from tests.test_card_loader import Camera

        # Compile a mod requiring WL_CORE_FLAG_OVERLAY (absent when ready_banner=False).
        cap_src = r'''
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.need.ovl", .required_caps = WL_CORE_FLAG_OVERLAY, .name = "Needs Overlay");
        int wl_mod_init(const wl_core_api_t *api) {
            (void)api;
            *(volatile uint32_t *)0xC5100040u = 0xDEADBEEFu;
            return 1;
        }
        '''
        with tempfile.TemporaryDirectory(prefix='wl_cap_') as tmp:
            p = Path(tmp) / 'need_ovl.c'
            p.write_text(cap_src, encoding='utf-8')
            _, need_ovl_blob, _ = build_mod.compile_mod([p])

        core_patch, _ = card.build_card(
            self.stock, 'focal-length', self.resident,
            ready_banner=False, universal=True, core_api=True,
        )
        core_blob = card.pack(core_patch)

        # Case 1: Normal boot creates .BOOTING, rejects NEEDOVL.PAT (missing OVERLAY),
        # loads MODA.PAT, and clears .BOOTING after BOOT_CLEAR_TICKS stable ticks.
        files = {
            'A:\\Z30\\WL.PATCH': core_blob,
            'A:\\Z30\\MODS\\MODS.LST': b'NEEDOVL.PAT\nMODA.PAT\n',
            'A:\\Z30\\MODS\\NEEDOVL.PAT': need_ovl_blob,
            'A:\\Z30\\MODS\\MODA.PAT': self.mod_a_blob,
        }
        cam = Camera(self.resident.image, self.functions, files)
        self._attach_fs_ops(cam)
        for _ in range(cl.START):
            self.assertTrue(cam.tick())

        self.assertIn('A:\\Z30\\MODS\\.BOOTING', cam.files)
        self.assertEqual(struct.unpack('<I', cam.read_mem(0xC5100040, 4))[0], 0)  # rejected before wl_mod_init
        dbg_state = struct.unpack('<I', cam.read_mem(debug_ptp.DEBUG_STATE_CELL, 4))[0]
        api_ptr = struct.unpack('<I', cam.read_mem(dbg_state + 0x64, 4))[0]
        self.assertEqual(struct.unpack('<I', cam.read_mem(api_ptr + 0x24, 4))[0], 1)  # only MODA loaded

        # Mirror IMU hook and run BOOT_CLEAR_TICKS ticks -> .BOOTING deleted automatically.
        cam.uc.mem_write(cl.IMU_SITE, cam.read_mem(cl.IMU_SITE + card.DRAM_ALIAS, len(cl.IMU_STOCK)))
        for _ in range(core_api.BOOT_CLEAR_TICKS):
            self.assertTrue(cam.tick())
        self.assertNotIn('A:\\Z30\\MODS\\.BOOTING', cam.files)

        # Case 2: Residual .BOOTING trips Crash-Loop Guard and skips all mods.
        files2 = {
            'A:\\Z30\\WL.PATCH': core_blob,
            'A:\\Z30\\MODS\\.BOOTING': b'',
            'A:\\Z30\\MODS\\MODS.LST': b'MODA.PAT\n',
            'A:\\Z30\\MODS\\MODA.PAT': self.mod_a_blob,
        }
        cam2 = Camera(self.resident.image, self.functions, files2)
        self._attach_fs_ops(cam2)
        for _ in range(cl.START):
            self.assertTrue(cam2.tick())
        dbg_state2 = struct.unpack('<I', cam2.read_mem(debug_ptp.DEBUG_STATE_CELL, 4))[0]
        api_ptr2 = struct.unpack('<I', cam2.read_mem(dbg_state2 + 0x64, 4))[0]
        mod_count2, flags2, status2 = struct.unpack('<3I', cam2.read_mem(api_ptr2 + 0x24, 12))
        self.assertEqual(mod_count2, 0)
        self.assertTrue(status2 & core_api.STATUS_CRASH_SKIP)
        self.assertTrue(status2 & core_api.STATUS_SEALED)
        self.assertFalse(flags2 & (1 << 4))  # core_flags carries capabilities only (bit 4 retired)
        # ... and WL.LOG says so once the tick bus runs.
        cam2.uc.mem_write(cl.IMU_SITE, cam2.read_mem(cl.IMU_SITE + card.DRAM_ALIAS, len(cl.IMU_STOCK)))
        self.assertTrue(cam2.tick())
        report2 = card.parse_wl_log(cam2.files[WL_LOG].decode('ascii'))
        self.assertEqual((report2['core']['loaded'], report2['core']['listed'], report2['core']['status']), (0, 0, 3))
        self.assertIn('crash-loop guard', report2['core']['flags'][0])

    def test_o5_guard_test_mod_rolls_back_and_is_logged(self):
        from tests.test_card_loader import Camera
        from z30_extensions import mod_set

        guard = mod_set.load('guard_test')
        self.assertEqual(guard.name, 'GUARD_TE.PAT')
        core_patch, core_report = card.build_card(self.stock, 'focal-length', self.resident,
                                                  ready_banner=False, universal=True, core_api=True)
        rep = core_report['features']['core_api']
        files = {
            'A:\\Z30\\WL.PATCH': card.pack(core_patch),
            'A:\\Z30\\MODS\\MODS.LST': b'GUARD_TE.PAT\r\nMODA.PAT\r\n',
            'A:\\Z30\\MODS\\GUARD_TE.PAT': guard.blob,      # no GUARD.CFG: rollback mode
            'A:\\Z30\\MODS\\MODA.PAT': self.mod_a_blob,
        }
        cam = Camera(self.resident.image, self.functions, files)
        self._attach_fs_ops(cam)
        for _ in range(cl.START):
            self.assertTrue(cam.tick())
        cam.uc.mem_write(cl.IMU_SITE, cam.read_mem(cl.IMU_SITE + card.DRAM_ALIAS, len(cl.IMU_STOCK)))
        for _ in range(4):
            self.assertTrue(cam.tick())
        # The guard mod's tick (50 ms, priority 1) was dropped; MODA's still runs every tick.
        self.assertEqual(struct.unpack('<I', cam.read_mem(0xC5100000, 4))[0], 4)
        report = card.parse_wl_log(cam.files[WL_LOG].decode('ascii'))
        self.assertEqual((report['core']['loaded'], report['core']['listed']), (1, 2))
        self.assertEqual([(m['file'], m['status_code']) for m in report['mods']], [('GUARD_TE.PAT', 14), ('MODA.PAT', 1)])
        # Only MODA is left on the live tick and JPEG buses (the guard mod registered on both).
        wl_base = cam.cell() & 0xFFFF0000
        at = lambda key: wl_base + int(rep[key], 16) - card.CHECK_BASES[-1]
        self.assertEqual(struct.unpack('<I', cam.read_mem(at('tick_state'), 4))[0], 1)
        jpeg_live = struct.unpack('<I', cam.read_mem(at('jpeg_state'), 4))[0]
        self.assertEqual(jpeg_live, len(rep['jpeg_builtins']))

    def test_phase2_five_atomic_mods_and_ptp_mod_file_op(self):
        from tests.test_card_loader import Camera, STACK

        mod_specs = [
            ('M900.PAT', ROOT / 'mods' / 'm900' / 'm900.c', 0x100F303C),
            ('MTPFAST.PAT', ROOT / 'mods' / 'mtp_fast' / 'mtp_fast.c', 0x1059E1B8),
            ('WIFI5GHZ.PAT', ROOT / 'mods' / 'wifi_5ghz' / 'wifi_5ghz.c', 0x101F51EC),
            ('VIDEOROT.PAT', ROOT / 'mods' / 'video_rot' / 'video_rot.c', 0x102EF402),
            ('FOCALLEN.PAT', ROOT / 'mods' / 'focal_length' / 'focal_length.c', 0x1032AC58),
        ]
        # Build minimal WL.PATCH without any of the 5 features (use 'm900' excluded -> 'liveview-dual' or 'mtp-fast'?
        # Use 'photo-zebra' would bring menu; 'shutter-sound' brings menu; simplest exclusive base is 'm900' excluded:
        # 'bitrate-slowmo-uncap' doesn't touch any of the 5 sites!).
        core_patch, _ = card.build_card(
            self.stock, 'bitrate-slowmo-uncap', self.resident,
            ready_banner=False, universal=True, core_api=True,
        )
        files = {'A:\\Z30\\WL.PATCH': card.pack(core_patch)}
        lst_lines = []
        for fname, src_path, _ in mod_specs:
            _, blob, _ = build_mod.compile_mod([src_path])
            files[f'A:\\Z30\\MODS\\{fname}'] = blob
            lst_lines.append(fname.encode('ascii'))
        files['A:\\Z30\\MODS\\MODS.LST'] = b'\n'.join(lst_lines) + b'\n'

        cam = Camera(self.resident.image, self.functions, files)
        responses = self._attach_fs_ops(cam)
        for _ in range(cl.START):
            self.assertTrue(cam.tick())

        dbg_state = struct.unpack('<I', cam.read_mem(debug_ptp.DEBUG_STATE_CELL, 4))[0]
        api_ptr = struct.unpack('<I', cam.read_mem(dbg_state + 0x64, 4))[0]
        self.assertEqual(struct.unpack('<I', cam.read_mem(api_ptr + 0x24, 4))[0], 5)

        # Verify all 5 mods atomically patched their target stock code sites in DRAM alias.
        for _, _, site in mod_specs:
            stock_bytes = self.stock[site - card.BASE:site - card.BASE + 4]
            patched_bytes = cam.read_mem(site + card.DRAM_ALIAS, 4)
            self.assertNotEqual(patched_bytes, stock_bytes, f'Site {site:#x} was not patched')

        # Verify WIFI5GHZ.PAT redirected 0x101F51EC to a valid US/-1 table in RAM!
        wifi_tbl_ptr = struct.unpack('<I', cam.read_mem(0x101F51EC + card.DRAM_ALIAS, 4))[0]
        slot1_country, slot1_rev, slot1_idx = struct.unpack('<4siI', cam.read_mem(wifi_tbl_ptr + 12, 12))
        self.assertEqual((slot1_country, slot1_rev, slot1_idx), (b'US\0\0', -1, 1))

        # Verify PTP 0x9FFA ModFileOp via resident debug_ptp +0x60 ptp_ext_handler!
        ptp_ext = struct.unpack('<I', cam.read_mem(dbg_state + 0x60, 4))[0]
        sentinel = 0x10020000
        cam.uc.reg_write(UC_ARM_REG_SP, STACK)
        cam.uc.reg_write(UC_ARM_REG_R0, core_api.OP_MOD_FILE)
        cam.uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        cam.uc.emu_start(ptp_ext, sentinel, count=100_000)
        rec_ptr = cam.r(UC_ARM_REG_R0)
        self.assertNotEqual(rec_ptr, 0)
        op_code, _, _, _, handler_fn, _, _ = struct.unpack('<7I', cam.read_mem(rec_ptr, 28))
        self.assertEqual(op_code, core_api.OP_MOD_FILE)

        # Call handler_fn with INSTALL: A:\Z30\TEST.PAT -> A:\Z30\MODS\NEWMOD.PAT
        cmd_buf = 0xC5100200
        cam.files['A:\\Z30\\TEST.PAT'] = b'TEST_MOD_PAYLOAD'
        w0, w1, w2 = struct.unpack('<3I', b'NEWMOD.PAT\0\0')
        cam.uc.mem_write(cmd_buf, struct.pack('<7I', 28, 0, 0, core_api.MOD_OP_INSTALL, w0, w1, w2))
        cam.uc.reg_write(UC_ARM_REG_SP, STACK)
        cam.uc.reg_write(UC_ARM_REG_R0, 0)
        cam.uc.reg_write(UC_ARM_REG_R1, cmd_buf)
        cam.uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        cam.uc.emu_start(handler_fn, sentinel, count=100_000)
        self.assertEqual(responses[-1], debug_ptp.OK)
        self.assertEqual(cam.files.get('A:\\Z30\\MODS\\NEWMOD.PAT'), b'TEST_MOD_PAYLOAD')
        self.assertNotIn('A:\\Z30\\TEST.PAT', cam.files)

        # Call handler_fn with DELETE: A:\Z30\MODS\NEWMOD.PAT
        cam.uc.mem_write(cmd_buf, struct.pack('<7I', 28, 0, 0, core_api.MOD_OP_DELETE, w0, w1, w2))
        cam.uc.reg_write(UC_ARM_REG_SP, STACK)
        cam.uc.reg_write(UC_ARM_REG_R0, 0)
        cam.uc.reg_write(UC_ARM_REG_R1, cmd_buf)
        cam.uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        cam.uc.emu_start(handler_fn, sentinel, count=100_000)
        self.assertEqual(responses[-1], debug_ptp.OK)
        self.assertNotIn('A:\\Z30\\MODS\\NEWMOD.PAT', cam.files)

        # Call handler_fn with invalid path separator -> INVALID_PARAMETER
        b0, b1, b2 = struct.unpack('<3I', b'..\\BAD.PAT\0\0')
        cam.uc.mem_write(cmd_buf, struct.pack('<7I', 28, 0, 0, core_api.MOD_OP_DELETE, b0, b1, b2))
        cam.uc.reg_write(UC_ARM_REG_SP, STACK)
        cam.uc.reg_write(UC_ARM_REG_R0, 0)
        cam.uc.reg_write(UC_ARM_REG_R1, cmd_buf)
        cam.uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        cam.uc.emu_start(handler_fn, sentinel, count=100_000)
        self.assertEqual(responses[-1], debug_ptp.INVALID_PARAMETER)

    # ---- v1.1 hardening -------------------------------------------------------------

    @staticmethod
    def _api_ptr(cam):
        dbg_state = struct.unpack('<I', cam.read_mem(debug_ptp.DEBUG_STATE_CELL, 4))[0]
        return struct.unpack('<I', cam.read_mem(dbg_state + 0x64, 4))[0]

    @staticmethod
    def _compile_src(src, name):
        with tempfile.TemporaryDirectory(prefix='wl_v11_') as tmp:
            p = Path(tmp) / f'{name}.c'
            p.write_text(src, encoding='utf-8')
            return build_mod.compile_mod([p])

    def test_v11_undo_owner_rollback_registry_and_seal(self):
        from tests.test_card_loader import Camera, STACK

        m900_site = 0x100F303C
        edit_common = r"""
        #include "wl_sdk.h"
        __attribute__((naked, used)) static void hook(void) {
            __asm__ volatile(".byte 0x38, 0xb5, 0x0c, 0x46, 0x00, 0x21, 0x21, 0x60\n\t"
                             "ldr r3, =0x100F3045\n\tbx r3\n\t");
        }
        WL_MOD_EDIT_JUMP(h, 0x100F303Cu, 8u, hook, 0x38, 0xb5, 0x0c, 0x46, 0x00, 0x21, 0x21, 0x60);
        """
        # Rejected in wl_entry (OVERLAY missing in this build) AFTER the Loader applied its edit.
        caps_src = edit_common + r"""
        WL_MOD_META(.mod_id = "wl.t.caps", .required_caps = WL_CORE_FLAG_OVERLAY);
        int wl_mod_init(const wl_core_api_t *api) { (void)api; *(volatile uint32_t *)0xC5100040u = 1u; return 1; }
        """
        # Registers on every bus, then fails: edit reverted, registrations rolled back.
        fail_src = edit_common + r"""
        WL_MOD_META(.mod_id = "wl.t.fail");
        static void on_tick(void *ctx) { (void)ctx; *(volatile uint32_t *)0xC5100050u += 1u; }
        static void on_ovl(void *ctx) { (void)ctx; *(volatile uint32_t *)0xC5100054u += 1u; }
        static void *on_ptp(uint32_t op, void *ctx) { (void)op; (void)ctx; return 0; }
        int wl_mod_init(const wl_core_api_t *api) {
            int ok = wl_register_tick(api, 50u, on_tick, NULL);
            ok &= wl_register_overlay(api, 5u, on_ovl, NULL);
            ok &= wl_ptp_register(api, 0x9FE0u, on_ptp, NULL);
            *(volatile uint32_t *)0xC5100058u = (uint32_t)ok;
            return 0;
        }
        """
        # Requires a Core API version newer than this Core: rejected without touching anything.
        v2_src = r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.v2", .min_core_api = 9);
        int wl_mod_init(const wl_core_api_t *api) { (void)api; *(volatile uint32_t *)0xC5100044u = 1u; return 1; }
        """
        caps_patch, caps_blob, caps_report = self._compile_src(caps_src, 'caps')
        _, fail_blob, _ = self._compile_src(fail_src, 'fail')
        _, v2_blob, _ = self._compile_src(v2_src, 'v2')
        _, m900_blob, m900_report = build_mod.compile_mod([ROOT / 'mods' / 'm900' / 'm900.c'])
        self.assertEqual(caps_report['undo_records'], 1)
        self.assertEqual(m900_report['undo_records'], 0)                # a named site: the entry stub undoes it
        self.assertEqual(m900_report['sites'], [dict(name='prop.read_flag', kind='jump', length=8)])

        core_patch, core_report = card.build_card(
            self.stock, 'bitrate-slowmo-uncap', self.resident,
            ready_banner=False, universal=True, core_api=True,
        )
        rep = core_report['features']['core_api']
        files = {
            'A:\\Z30\\WL.PATCH': card.pack(core_patch),
            'A:\\Z30\\MODS\\MODS.LST': b'CAPS.PAT\nFAIL.PAT\nNEEDV2.PAT\nMISSING.PAT\nMODA.PAT\nM900.PAT\n',
            'A:\\Z30\\MODS\\CAPS.PAT': caps_blob,
            'A:\\Z30\\MODS\\FAIL.PAT': fail_blob,
            'A:\\Z30\\MODS\\NEEDV2.PAT': v2_blob,
            'A:\\Z30\\MODS\\MODA.PAT': self.mod_a_blob,
            'A:\\Z30\\MODS\\M900.PAT': m900_blob,
        }
        cam = Camera(self.resident.image, self.functions, files)
        self._attach_fs_ops(cam)
        for _ in range(cl.START):
            self.assertTrue(cam.tick())

        api_ptr = self._api_ptr(cam)
        mod_count, _, status = struct.unpack('<3I', cam.read_mem(api_ptr + 0x24, 12))
        self.assertEqual(mod_count, 2)                     # MODA + M900
        self.assertTrue(status & core_api.STATUS_SEALED)
        self.assertFalse(status & core_api.STATUS_CRASH_SKIP)

        # wl_mod_init never ran for the rejected mods; FAIL's registrations had all succeeded.
        self.assertEqual(struct.unpack('<I', cam.read_mem(0xC5100040, 4))[0], 0)
        self.assertEqual(struct.unpack('<I', cam.read_mem(0xC5100044, 4))[0], 0)
        self.assertEqual(struct.unpack('<I', cam.read_mem(0xC5100058, 4))[0], 1)

        # CAPS and FAIL reverted their edit, so M900 (same site, same expected bytes) applied cleanly.
        patched = cam.read_mem(m900_site + card.DRAM_ALIAS, 8)
        self.assertNotEqual(patched, self.stock[m900_site - card.BASE:m900_site - card.BASE + 8])
        m900_hook = struct.unpack('<I', patched[4:8])[0] & ~1
        # The jump goes to M900's tail (registry diag[0] = tail base of slot 6).
        wl_base = cam.cell() & 0xFFFF0000
        at = lambda key: wl_base + int(rep[key], 16) - card.CHECK_BASES[-1]
        registry = at('registry')
        count = struct.unpack('<I', cam.read_mem(registry, 4))[0]
        self.assertEqual(count, 6)
        recs = []
        for i in range(count):
            raw = cam.read_mem(registry + 4 + i * core_api.MOD_REC_BYTES, core_api.MOD_REC_BYTES)
            name = raw[:28].split(b'\0', 1)[0].decode()
            result, d0, d1, d2, d3 = struct.unpack_from('<5I', raw, core_api.MOD_REC_RESULT)
            recs.append((name, result, d0))
        self.assertEqual([r[0] for r in recs], ['CAPS.PAT', 'FAIL.PAT', 'NEEDV2.PAT', 'MISSING.PAT', 'MODA.PAT', 'M900.PAT'])
        self.assertEqual([r[1] for r in recs], [14, 14, 14, 2, 1, 1])
        self.assertEqual(m900_hook & 0xFFFF0000, recs[5][2] & 0xFFFF0000)

        # Live buses contain only surviving owners: MODA's tick/overlay and Core's own 0x9FFA.
        self.assertEqual(struct.unpack('<I', cam.read_mem(at('tick_state'), 4))[0], 1)
        self.assertEqual(struct.unpack('<I', cam.read_mem(at('overlay_state'), 4))[0], 1)
        self.assertEqual(struct.unpack('<I', cam.read_mem(at('ptp_state'), 4))[0], 1)
        self.assertEqual(struct.unpack('<I', cam.read_mem(at('ptp_state') + 4, 4))[0], core_api.OP_MOD_FILE)

        cam.uc.mem_write(cl.IMU_SITE, cam.read_mem(cl.IMU_SITE + card.DRAM_ALIAS, len(cl.IMU_STOCK)))
        for _ in range(3):
            self.assertTrue(cam.tick())
        self.assertEqual(struct.unpack('<I', cam.read_mem(0xC5100000, 4))[0], 3)   # MODA ticks
        self.assertEqual(struct.unpack('<I', cam.read_mem(0xC5100050, 4))[0], 0)   # FAIL never ticks

        # Registration after seal is refused.
        register_tick = struct.unpack('<I', cam.read_mem(api_ptr + 0x18, 4))[0]
        sentinel = 0x10020000
        cam.uc.reg_write(UC_ARM_REG_SP, STACK)
        cam.uc.reg_write(UC_ARM_REG_R0, 50)
        cam.uc.reg_write(UC_ARM_REG_R1, sentinel | 1)
        cam.uc.reg_write(UC_ARM_REG_R2, 0)
        cam.uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        cam.uc.emu_start(register_tick, sentinel, count=10_000)
        self.assertEqual(cam.r(UC_ARM_REG_R0), 0)

    def test_v11_crash_guard_waits_for_overlay_passes(self):
        from tests.test_card_loader import Camera, STACK

        core_patch, core_report = card.build_card(
            self.stock, 'bitrate-slowmo-uncap', self.resident,
            ready_banner=True, universal=True, core_api=True,
        )
        rep = core_report['features']['core_api']
        self.assertTrue(rep['flags'] & core_api.FLAG_OVERLAY)
        files = {
            'A:\\Z30\\WL.PATCH': card.pack(core_patch),
            'A:\\Z30\\MODS\\MODS.LST': b'MODA.PAT\n',
            'A:\\Z30\\MODS\\MODA.PAT': self.mod_a_blob,
        }
        cam = Camera(self.resident.image, self.functions, files)
        self._attach_fs_ops(cam)
        for _ in range(cl.START):
            self.assertTrue(cam.tick())
        self.assertIn('A:\\Z30\\MODS\\.BOOTING', cam.files)
        cam.uc.mem_write(cl.IMU_SITE, cam.read_mem(cl.IMU_SITE + card.DRAM_ALIAS, len(cl.IMU_STOCK)))

        # Minimum ticks alone are not enough while live view has not drawn yet.
        for _ in range(core_api.BOOT_CLEAR_TICKS + 5):
            self.assertTrue(cam.tick())
        self.assertIn('A:\\Z30\\MODS\\.BOOTING', cam.files)

        wl_base = cam.cell() & 0xFFFF0000
        ovl = wl_base + (int(rep['functions']['overlay_dispatch'], 16) & ~1) - card.CHECK_BASES[-1]
        sentinel = 0x10020000
        for _ in range(core_api.BOOT_CLEAR_OVERLAY_ROUNDS):
            cam.uc.reg_write(UC_ARM_REG_SP, STACK)
            cam.uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
            cam.uc.emu_start(ovl | 1, sentinel, count=100_000)
        self.assertTrue(cam.tick())
        self.assertNotIn('A:\\Z30\\MODS\\.BOOTING', cam.files)

        # Without any overlay pass the marker still clears after BOOT_CLEAR_MAX_TICKS.
        cam2 = Camera(self.resident.image, self.functions, dict(files))
        self._attach_fs_ops(cam2)
        for _ in range(cl.START):
            self.assertTrue(cam2.tick())
        cam2.uc.mem_write(cl.IMU_SITE, cam2.read_mem(cl.IMU_SITE + card.DRAM_ALIAS, len(cl.IMU_STOCK)))
        for _ in range(core_api.BOOT_CLEAR_MAX_TICKS - 1):
            self.assertTrue(cam2.tick())
        self.assertIn('A:\\Z30\\MODS\\.BOOTING', cam2.files)
        self.assertTrue(cam2.tick())
        self.assertNotIn('A:\\Z30\\MODS\\.BOOTING', cam2.files)

    # ---- Phase 3: Core API v2 -------------------------------------------------------

    @staticmethod
    def _stub(cam, address, fn):
        hooked = address in cam.services          # the Camera already answers it: replace, never hook twice
        cam.services[address] = fn
        if not hooked:
            cam.uc.hook_add(UC_HOOK_CODE, cam._service, begin=address, end=address)

    @staticmethod
    def _call(cam, address, *args, count=2_000_000):
        from tests.test_card_loader import STACK
        sentinel = 0x10020000
        regs = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
        for reg, value in zip(regs, args):
            cam.uc.reg_write(reg, value)
        sp = STACK - 16    # AAPCS: arguments past r3 on the stack
        cam.uc.mem_write(sp, struct.pack(f'<{len(args[4:])}I', *args[4:]) if args[4:] else b'')
        cam.uc.reg_write(UC_ARM_REG_SP, sp)
        cam.uc.reg_write(UC_ARM_REG_LR, sentinel | 1)
        cam.uc.emu_start(address | 1, sentinel, count=count)
        return cam.r(UC_ARM_REG_R0)

    def _boot_v2(self, preset, files, ready_banner=False):
        from tests.test_card_loader import Camera
        core_patch, core_report = card.build_card(
            self.stock, preset, self.resident, ready_banner=ready_banner, universal=True, core_api=True)
        rep = core_report['features']['core_api']
        self.boot_report = core_report
        files = dict(files, **{'A:\\Z30\\WL.PATCH': card.pack(core_patch)})
        cam = Camera(self.resident.image, self.functions, files)
        self.responses = self._attach_fs_ops(cam)
        cache_calls = []
        for addr in (core_api.CACHE_CLEAN, core_api.CACHE_CLEAN_INVALIDATE):
            self._stub(cam, addr, lambda addr=addr: cache_calls.append(
                (addr, cam.r(UC_ARM_REG_R0), cam.r(UC_ARM_REG_R1))) or 0)
        for _ in range(cl.START):
            self.assertTrue(cam.tick())
        wl_base = cam.cell() & 0xFFFF0000
        self.assertNotEqual(wl_base, 0)
        at = lambda value: wl_base + (int(value, 16) & ~1) - card.CHECK_BASES[-1]
        return cam, rep, at, cache_calls

    def test_v2_jpeg_bus_orders_mods_around_builtins_and_owns_the_gate(self):
        from z30_extensions.features.photo import date_stamp
        mod_src = r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.jpeg%(TAG)s", .min_core_api = 2, .required_caps = WL_CORE_FLAG_JPEG_PRE);
        #define LOG ((volatile uint32_t *)0xC5100100u)
        static void on_jpeg(const wl_jpeg_frame_t *f, void *ctx) {
            uint32_t i = LOG[0];
            LOG[1 + i * 4] = (uint32_t)ctx;
            LOG[2 + i * 4] = f->format | (f->site << 8) | (f->width << 16);
            LOG[3 + i * 4] = f->y[0] | ((uint32_t)f->c[0] << 8) | (f->height << 16);
            LOG[4 + i * 4] = f->y_stride | (f->c_stride << 16);
            f->y[0] = (uint8_t)(f->y[0] + %(ADD)s);
            LOG[0] = i + 1u;
        }
        int wl_mod_init(const wl_core_api_t *api) {
            return wl_register_jpeg_pre(api, %(PRIO)su, on_jpeg, (void *)%(CTX)su);
        }
        """
        blobs = {}
        for tag, prio, ctx, add in (('A', 60, 0xA, 1), ('B', 5, 0xB, 0x10)):
            _, blobs[tag], _ = self._compile_src(mod_src % dict(TAG=tag, PRIO=prio, CTX=ctx, ADD=add), f'jpeg{tag}')
        files = {
            'A:\\Z30\\MODS\\MODS.LST': b'JPEGA.PAT\nJPEGB.PAT\n',
            'A:\\Z30\\MODS\\JPEGA.PAT': blobs['A'],
            'A:\\Z30\\MODS\\JPEGB.PAT': blobs['B'],
        }
        cam, rep, at, cache_calls = self._boot_v2('film-grain', files)
        api_ptr = self._api_ptr(cam)
        words = struct.unpack('<18I', cam.read_mem(api_ptr, 72))
        self.assertEqual(words[1:3], (core_api.API_VERSION, core_api.API_SIZE))
        self.assertEqual(words[9], 2)
        self.assertTrue(words[10] & core_api.FLAG_JPEG_PRE)

        # Built-in film grain is a static client at priority 40 between the two mods (5 and 60).
        self.assertEqual([b['feature'] for b in rep['jpeg_builtins']], ['film_grain'])
        live = at(rep['jpeg_state'])
        count = struct.unpack('<I', cam.read_mem(live, 4))[0]
        entries = [struct.unpack_from('<4I', cam.read_mem(live + 4 + 16 * i, 16)) for i in range(count)]
        self.assertEqual([(e[0], e[3]) for e in entries], [(5, 1), (40, 0), (60, 1)])

        # Core owns the stock gateway: its entry jumps to Core's jpeg_gate.
        gate = cam.read_mem(date_stamp.ENCODE_GATEWAY + card.DRAM_ALIAS, 10)   # 2 mod 4: ldr.w pc,[pc,#4]; nop
        self.assertEqual(struct.unpack('<I', gate[6:10])[0], at(rep['functions']['jpeg_gate']) | 1)

        # Frame: NV12 64x8, planes in RAM; args -> descriptor pointer.
        desc, args, ybuf, cbuf = 0xC5200000, 0xC5200100, 0xC5210000, 0xC5220000
        d = bytearray(0x20)
        d[0] = 2
        struct.pack_into('<HH', d, 2, 64, 64)
        struct.pack_into('<HH', d, 0xA, 64, 8)
        struct.pack_into('<II', d, 0x14, ybuf, cbuf)
        cam.uc.mem_write(desc, bytes(d))
        cam.uc.mem_write(args, struct.pack('<I', desc))
        cam.uc.mem_write(ybuf, bytes([0x40]) * 64 * 8)
        cam.uc.mem_write(cbuf, bytes([0x80]) * 64 * 4)
        builtin_calls = []
        grain_hook = at(rep['jpeg_builtins'][0]['hook'])
        self._stub(cam, grain_hook, lambda: builtin_calls.append(
            (cam.r(UC_ARM_REG_R0), cam.r(UC_ARM_REG_R1), cam.r(UC_ARM_REG_R2),
             struct.unpack('<I', cam.read_mem(0xC5100100, 4))[0])) or 0)

        # Boot: Core primed each mod's body block (one clean+invalidate per .PAT), and the
        # loader (v2.5) maintained each body it read before and after the read (WL.PATCH + 2 mods).
        boot_cache = [cc for cc in cache_calls if cc[0] == core_api.CACHE_CLEAN_INVALIDATE]
        self.assertEqual(len(boot_cache), 2 + 2 * 3)
        cache_calls.clear()

        capture, site = 0xC5300000, date_stamp.CALL_SITES[0] + 5
        self._call(cam, at(rep['runtime']['functions']['core_jpeg_dispatch']), args, capture, site)

        log = struct.unpack('<9I', cam.read_mem(0xC5100100, 36))
        self.assertEqual(log[0], 2)
        # B (prio 5) first: sees the stock pixel; A (prio 60) last: sees B's +0x10.
        self.assertEqual(log[1], 0xB)
        self.assertEqual(log[2], 2 | (0 << 8) | (64 << 16))
        self.assertEqual(log[3], 0x40 | (0x80 << 8) | (8 << 16))
        self.assertEqual(log[4], 64 | (64 << 16))
        self.assertEqual(log[5], 0xA)
        self.assertEqual(log[7] & 0xFF, 0x50)
        self.assertEqual(cam.read_mem(ybuf, 1)[0], 0x51)
        # The raw built-in ran between them with the gate's (args, capture, site), after B only.
        self.assertEqual(builtin_calls, [(args, capture, site, 1)])
        # Cache: per row clean+invalidate before and clean after each mod (8 luma + 4 chroma rows).
        self.assertEqual(len(cache_calls), 2 * 2 * 12)
        self.assertEqual(cache_calls[0], (core_api.CACHE_CLEAN_INVALIDATE, ybuf, 64))
        self.assertEqual(cache_calls[12], (core_api.CACHE_CLEAN, ybuf, 64))

    def test_v2_leases_services_and_rollback(self):
        lease_src = r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.lease", .min_core_api = 2,
                    .required_caps = WL_CORE_FLAG_LEASE | WL_CORE_FLAG_SERVICES);
        #define OUT ((volatile uint32_t *)0xC5100200u)
        static uint8_t g_buf[64];
        static void lost(wl_lease_t *l, void *ctx) { OUT[6] = OUT[6] + (uint32_t)ctx; (void)l; }
        int wl_mod_init(const wl_core_api_t *api) {
            const wl_camera_ops_t *cam = wl_get_service(api, WL_SERVICE_CAMERA, 1u);
            const wl_file_ops_t *file = wl_get_service(api, WL_SERVICE_FILE, 1u);
            if (!cam || !file || wl_get_service(api, WL_SERVICE_DRAW, 1u) || wl_get_service(api, WL_SERVICE_CAMERA, 9u)) return 0;
            OUT[0] = cam->ms();
            uint32_t got = 0;
            OUT[1] = (uint32_t)file->read("A:\\Z30\\MODS\\W.BIN", g_buf, sizeof(g_buf), &got);
            OUT[2] = got | ((uint32_t)g_buf[0] << 16) | ((uint32_t)g_buf[got - 1] << 24);
            wl_lease_t *l = wl_lease_create(api, 1000u, lost, (void *)7u);
            if (!l) return 0;
            OUT[3] = (uint32_t)l;
            OUT[4] = (uint32_t)api->lease_acquire(l);
            OUT[5] = l->generation | (l->bytes << 8);
            OUT[7] = (uint32_t)api->lease_acquire(l);   /* busy: second acquire fails */
            api->lease_release(l);
            return 1;
        }
        """
        fail_src = r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.leasefail", .min_core_api = 2);
        static void on_jpeg(const wl_jpeg_frame_t *f, void *ctx) { (void)f; (void)ctx; }
        int wl_mod_init(const wl_core_api_t *api) {
            wl_lease_t *l = wl_lease_create(api, 4096u, 0, 0);
            *(volatile uint32_t *)0xC5100240u = (uint32_t)l;
            *(volatile uint32_t *)0xC5100244u = (uint32_t)api->lease_acquire(l);
            api->lease_release(l);
            wl_register_jpeg_pre(api, 1u, on_jpeg, 0);
            return 0;
        }
        """
        _, lease_blob, _ = self._compile_src(lease_src, 'lease')
        _, fail_blob, _ = self._compile_src(fail_src, 'leasefail')
        weights = bytes(range(1, 41))
        files = {
            'A:\\Z30\\MODS\\MODS.LST': b'LEASE.PAT\nFAIL.PAT\n',
            'A:\\Z30\\MODS\\LEASE.PAT': lease_blob,
            'A:\\Z30\\MODS\\FAIL.PAT': fail_blob,
            'A:\\Z30\\MODS\\W.BIN': weights,
        }
        # Pre-boot stubs for the stock image-pool manager: pool 3 active, others inactive.
        from tests.test_card_loader import Camera
        pool = dict(allocs=[], frees=[], next=0x8A700000)

        def install_pool(cam):
            wrapper_area = 0xC5400000

            def inactive():
                return 0 if cam.r(UC_ARM_REG_R0) == 3 else 1

            def alloc():
                owner, idx, size = cam.r(UC_ARM_REG_R0), cam.r(UC_ARM_REG_R1), cam.r(UC_ARM_REG_R2)
                w = wrapper_area + 32 * len(pool['allocs'])
                base = pool['next']
                pool['next'] += 0x100000
                cam.uc.mem_write(w, struct.pack('<4I', 0, w + 8, base, size))
                pool['allocs'].append((owner, idx, size, w, base))
                return w

            def free():
                pool['frees'].append((cam.r(UC_ARM_REG_R0), cam.r(UC_ARM_REG_R1)))
                return 0

            for addr, fn in ((_Z30_NATIVES['image_pool_inactive'], inactive), (_Z30_NATIVES['image_pool_avail'], lambda: 1),
                             (_Z30_NATIVES['image_pool_alloc'], alloc), (_Z30_NATIVES['image_pool_free'], free)):
                self._stub(cam, addr, fn)

        orig_init = Camera.__init__

        def patched_init(cam_self, *a, **k):
            orig_init(cam_self, *a, **k)
            install_pool(cam_self)
            cam_self.uc.mem_write(0xC18EB098, struct.pack('<I', 123456))
        Camera.__init__ = patched_init
        try:
            cam, rep, at, _ = self._boot_v2('bitrate-slowmo-uncap', files)
        finally:
            Camera.__init__ = orig_init

        out = struct.unpack('<8I', cam.read_mem(0xC5100200, 32))
        self.assertEqual(out[0], 123456)                                  # wl.camera ms()
        self.assertEqual(out[1], 1)                                       # wl.file read ok
        self.assertEqual(out[2], 40 | (1 << 16) | (40 << 24))             # 40 bytes, first 1, last 40
        lease = out[3]
        self.assertEqual(out[4], 0x8A700000)                              # acquired base (pool 3)
        self.assertEqual(out[5], 1 | (1024 << 8))                         # generation 1, 64-byte rounded
        self.assertEqual(out[7], 0)                                       # busy lock
        self.assertEqual(pool['allocs'][0][:3], (0, 3, 1024))

        # FAIL.PAT: its lease and its JPEG registration were rolled back (memory returned, record gone).
        fail_lease, fail_base = struct.unpack('<2I', cam.read_mem(0xC5100240, 8))
        self.assertEqual(fail_base, 0x8A800000)
        self.assertIn((pool['allocs'][1][3], 3), pool['frees'])
        self.assertEqual(struct.unpack('<I', cam.read_mem(at(rep['jpeg_state']), 4))[0], 0)
        fns = rep['runtime']['functions']
        self.assertEqual(self._call(cam, at(fns['core_lease_acquire']), fail_lease), 0)

        # Stock pool teardown of pool 3 reclaims the idle lease and tells its owner.
        frees = len(pool['frees'])
        self._call(cam, at(fns['core_pool_event']), 3)
        self.assertEqual(len(pool['frees']), frees + 1)
        base, _, generation = struct.unpack('<3I', cam.read_mem(lease, 12))
        self.assertEqual((base, generation), (0, 1))
        self.assertEqual(struct.unpack('<I', cam.read_mem(0xC5100218, 4))[0], 7)   # on_release(ctx=7)
        # The next acquire allocates again: new generation, new memory.
        self.assertEqual(self._call(cam, at(fns['core_lease_acquire']), lease), 0x8A900000)
        self.assertEqual(struct.unpack('<I', cam.read_mem(lease + 8, 4))[0], 2)
        # A teardown while the lease is locked leaves it alone; lease_free after release returns it.
        self._call(cam, at(fns['core_pool_event']), 3)
        self.assertEqual(struct.unpack('<I', cam.read_mem(lease, 4))[0], 0x8A900000)
        self._call(cam, at(fns['core_lease_release']), lease)
        self.assertEqual(self._call(cam, at(fns['core_lease_free']), lease), 1)
        self.assertEqual(struct.unpack('<I', cam.read_mem(lease, 4))[0], 0)

        # Registration after seal: leases too.
        self.assertEqual(self._call(cam, at(fns['core_lease_create']), 64, 0, 0), 0)

    def test_v2_heavy_example_and_draw_service(self):
        _, heavy_blob, heavy_report = build_mod.compile_mod([ROOT / 'mods' / 'heavy_example' / 'heavy_example.c'])
        self.assertEqual(heavy_report['min_core_api'], 2)
        files = {
            'A:\\Z30\\MODS\\MODS.LST': b'HEAVY.PAT\n',
            'A:\\Z30\\MODS\\HEAVY.PAT': heavy_blob,
        }
        cam, rep, at, _ = self._boot_v2('bitrate-slowmo-uncap', files, ready_banner=True)
        self.assertIn('wl.draw', rep['runtime']['services'])
        api_ptr = self._api_ptr(cam)
        self.assertEqual(struct.unpack('<I', cam.read_mem(api_ptr + 0x24, 4))[0], 1)
        # Tick + JPEG + overlay registrations of the example are live.
        self.assertEqual(struct.unpack('<I', cam.read_mem(at(rep['jpeg_state']), 4))[0], 1)
        self.assertEqual(struct.unpack('<I', cam.read_mem(at(rep['overlay_state']), 4))[0], 1)

        # wl.draw fill_rect maps y-down to the stock y-up RECT record.
        rects = []
        from z30_extensions.features.card import ready_banner
        self._stub(cam, ready_banner.RECT, lambda: rects.append(
            struct.unpack('<7i', cam.read_mem(cam.r(UC_ARM_REG_R0), 28))) or 0)
        draw = self._call(cam, at(rep['runtime']['functions']['core_get_service']),
                          build_mod_fnv('wl.draw'), 1)
        self.assertNotEqual(draw, 0)
        fill_rect = struct.unpack('<I', cam.read_mem(draw + 8, 4))[0]
        self._call(cam, fill_rect, 10, 20, 30, 40, 0xFF00FF00)
        self.assertEqual(rects[-1], (10, 480 - 20 - 40, 30, 40, -0xFF0100, 0, 0))

    # ---- Phase 4: Core API v3, declarative menus and the Mods page --------------------

    def test_v3_mods_page_toggles_mods_lst_and_drives_mod_menus(self):
        _, menu_blob, menu_report = build_mod.compile_mod([ROOT / 'mods' / 'menu_example' / 'menu_example.c'])
        self.assertEqual((menu_report['min_core_api'], menu_report['required_caps']), (6, core_api.FLAG_MENU))
        texts = {en: (hans, hant) for en, hans, hant in menu_report['texts']}
        self.assertEqual(len(texts), 11)
        self.assertEqual(texts['Style'], ('风格', '風格'))
        self.assertEqual(texts['Soft'], ('柔和', '柔和'))           # "" reuses Simplified
        _, old_blob, _ = self._compile_src(r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.old", .min_core_api = 9, .name = "Old API");
        int wl_mod_init(const wl_core_api_t *api) { (void)api; return 1; }
        """, 'oldapi')
        _, bad_blob, _ = self._compile_src(r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.badmenu", .min_core_api = 3, .name = "Bad menu");
        #define OUT ((volatile uint32_t *)0xC5100100u)
        static uint32_t get(uint16_t id, void *ctx) { (void)id; (void)ctx; return 0; }
        static int set(uint16_t id, uint32_t v, void *ctx) { (void)id; (void)v; (void)ctx; return 1; }
        static const char *const opts[] = {"A", 0};
        static const wl_menu_item_t nested[] = {{WL_MENU_PAGE, 0, 1, "Sub", 0}};
        static const wl_menu_item_t badchoice[] = {{WL_MENU_CHOICE, 2, 1, "C", opts}};
        static const wl_menu_item_t good[] = {{WL_MENU_ACTION, 0, 1, "Go", 0}};
        static const wl_menu_page_t p_nested = {sizeof(wl_menu_page_t), 0, 1, nested, get, set, 0};
        static const wl_menu_page_t p_badchoice = {sizeof(wl_menu_page_t), 0, 1, badchoice, get, set, 0};
        static const wl_menu_page_t p_good = {sizeof(wl_menu_page_t), "Custom title", 1, good, get, set, 0};
        int wl_mod_init(const wl_core_api_t *api) {
            OUT[0] = (uint32_t)wl_register_menu(api, &p_nested);
            OUT[1] = (uint32_t)wl_register_menu(api, &p_badchoice);
            OUT[2] = (uint32_t)wl_register_menu(api, &p_good);
            OUT[3] = (uint32_t)wl_register_menu(api, &p_good);     /* one page per mod */
            return 1;
        }
        """, 'badmenu')
        mods_lst = (b'# Wonder Lantern mods\r\n'
                    b'MENU.PAT\r\n'
                    b'  #  FOCAL.PAT   ; parked\r\n'
                    b'MISSING.PAT\r\n'
                    b'# just a comment\r\n'
                    b'OLDAPI.PAT\r\n'
                    b'BADMENU.PAT\r\n')
        files = {
            'A:\\Z30\\MODS\\MODS.LST': mods_lst,
            'A:\\Z30\\MODS\\MENU.PAT': menu_blob,
            'A:\\Z30\\MODS\\OLDAPI.PAT': old_blob,
            'A:\\Z30\\MODS\\BADMENU.PAT': bad_blob,
        }
        cam, rep, at, _ = self._boot_v2('m900', files)
        api_ptr = self._api_ptr(cam)
        words = struct.unpack('<19I', cam.read_mem(api_ptr, 76))
        self.assertEqual(words[1:3], (core_api.API_VERSION, core_api.API_SIZE))
        self.assertTrue(words[10] & core_api.FLAG_MENU)
        self.assertEqual(words[9], 2)                       # MENU + BADMENU
        self.assertEqual(words[18], int(rep['runtime']['functions']['core_menu_register'], 16)
                         - card.CHECK_BASES[-1] + (cam.cell() & 0xFFFF0000))
        self.assertEqual(struct.unpack('<4I', cam.read_mem(0xC5100100, 16)), (0, 0, 1, 0))
        fns = rep['runtime']['functions']
        cstr = lambda a: bytes(cam.read_mem(a, 40)).split(b'\0')[0].decode()
        text = lambda which: cstr(self._call(cam, at(fns['core_mods_text']), which))
        language = [0]                                  # the menu language setting (0x1400): other
        self._stub(cam, 0x10465984, lambda: language[0] if cam.r(UC_ARM_REG_R0) == 0x1400 else 0)

        self.assertEqual(self._call(cam, at(fns['core_mods_open'])), 5)
        self.assertEqual([text(i) for i in range(6)],
                         ['[On] Menu example', '[Off] FOCAL.PAT', '[Missing] MISSING.PAT',
                          '[Old Core] Old API', '[On] Bad menu', ''])
        self.assertEqual(text(8), '2 on')
        detail = lambda: [(text(17 + i), text(24 + i)) for i in range(5)]
        scroll = lambda page, row, down: self._call(cam, at(fns['core_mods_scroll']), page, row, down)
        self.assertEqual(text(16), '')                  # no title text: the page titles are fixed

        # The example's page: Core's own row for the mod, then its SWITCH / CHOICE / ACTION.
        list_action, detail_action = at(fns['core_mods_list_action']), at(fns['core_mods_detail_action'])
        self.assertEqual(self._call(cam, list_action, 0), 2)
        # v4 Core: the mod's row and five items scroll through five rows.
        self.assertEqual(detail(), [('Menu example 1.2', 'On'), ('Highlight', 'Off'), ('Style', 'Normal'),
                                    ('Size', 'Small'), ('Blink', 'Off')])
        self.assertEqual(self._call(cam, detail_action, 1), 1)
        self.assertEqual(detail()[1], ('Highlight', 'On'))
        # v6 CHOICE: OK starts adjusting; up / down (and the dial, the same keys) step the
        # value with the focus kept on the row; OK again ends.
        self.assertEqual(self._call(cam, detail_action, 2), 1)
        self.assertEqual(detail()[2], ('Style', '< Normal >'))
        self.assertEqual(scroll(1, 2, 1), 2)
        self.assertEqual(detail()[2], ('Style', '< Hard >'))
        self.assertEqual(scroll(1, 2, 1), 2)
        self.assertEqual(detail()[2], ('Style', '< Soft >'))                 # wraps
        self.assertEqual(scroll(1, 2, 0), 2)
        self.assertEqual(scroll(1, 2, 0), 2)
        self.assertEqual(detail()[2], ('Style', '< Normal >'))
        self.assertEqual(scroll(1, 2, 1), 2)
        self.assertEqual(self._call(cam, detail_action, 2), 1)
        self.assertEqual(detail()[2], ('Style', 'Hard'))
        self.assertEqual(self._call(cam, detail_action, 3), 1)
        self.assertEqual(scroll(1, 3, 1), 3)
        self.assertEqual(self._call(cam, detail_action, 3), 1)
        self.assertEqual(detail()[3], ('Size', 'Medium'))
        self.assertEqual(self._call(cam, detail_action, 4), 1)
        self.assertEqual(detail()[4], ('Blink', 'On'))
        # Chinese menus: WL_TEXT's Simplified / Traditional text (read when the page opens),
        # Core's own words too; the mod's name stays its META name.
        language[0] = 26
        self.assertEqual(self._call(cam, list_action, 0), 2)
        self.assertEqual(detail(), [('Menu example 1.2', 'On'), ('高亮', '开启'), ('风格', '强烈'),
                                    ('大小', '中'), ('闪烁', '开启')])
        language[0] = 27
        self.assertEqual(self._call(cam, list_action, 0), 2)
        self.assertEqual(detail()[1:4], [('高亮', '開啟'), ('風格', '強烈'), ('大小', '中')])
        self.assertEqual(self._call(cam, detail_action, 2), 1)
        self.assertEqual(detail()[2], ('風格', '< 強烈 >'))
        self.assertEqual(self._call(cam, detail_action, 2), 1)
        language[0] = 0
        self.assertEqual(self._call(cam, list_action, 0), 2)
        no = 0xFFFFFFFF
        self.assertEqual(scroll(1, 3, 1), no)                   # not the last row: stock navigation
        self.assertEqual(scroll(1, 2, 0), no)                   # not the first row
        self.assertEqual(scroll(1, 4, 1), 0)                    # down on the last row: next screen
        self.assertEqual(detail(), [('Reset', ''), ('', ''), ('', ''), ('', ''), ('', '')])
        self.assertEqual(scroll(1, 0, 1), 0)                    # last filled row: wraps to the first screen
        self.assertEqual(detail()[0], ('Menu example 1.2', 'On'))
        self.assertEqual(scroll(1, 0, 0), 0)                    # up on row 0: the last screen, its last row
        self.assertEqual(self._call(cam, detail_action, 1), 0)  # empty row
        self.assertEqual(self._call(cam, detail_action, 0), 1)  # Reset
        self.assertEqual(scroll(1, 0, 0), 4)
        self.assertEqual(detail()[1:5], [('Highlight', 'Off'), ('Style', 'Normal'), ('Size', 'Small'),
                                         ('Blink', 'Off')])

        # Off: the line is commented out, the mod keeps running until power off.
        self.assertEqual(self._call(cam, detail_action, 0), 1)
        self.assertEqual(cam.files['A:\\Z30\\MODS\\MODS.LST'], mods_lst.replace(b'\nMENU.PAT', b'\n#MENU.PAT'))
        self.assertEqual(detail()[0], ('Menu example 1.2', 'Off*'))
        self.assertEqual(text(0), '[Off*] Menu example')
        self.assertEqual(self._call(cam, detail_action, 0), 1)
        self.assertEqual(cam.files['A:\\Z30\\MODS\\MODS.LST'], mods_lst)

        # A parked entry comes back without its comment prefix; it loads at the next boot.
        self.assertEqual(self._call(cam, list_action, 1), 2)
        self.assertEqual(detail(), [('FOCAL.PAT', 'Off'), ('No settings', ''), ('', ''), ('', ''), ('', '')])
        self.assertEqual(scroll(1, 1, 1), no)                   # fits: never scrolls
        self.assertEqual(self._call(cam, detail_action, 0), 1)
        self.assertEqual(cam.files['A:\\Z30\\MODS\\MODS.LST'],
                         mods_lst.replace(b'  #  FOCAL.PAT', b'FOCAL.PAT'))
        self.assertEqual(text(1), '[On*] FOCAL.PAT')
        language[0] = 26
        self.assertEqual(self._call(cam, list_action, 1), 2)
        self.assertEqual(detail()[1], ('无设置', ''))
        language[0] = 0

        # The bad mod kept only its valid page; its title is not drawn.
        self.assertEqual(self._call(cam, list_action, 4), 2)
        self.assertEqual(detail()[1], ('Go', ''))
        self.assertEqual(self._call(cam, list_action, 5), 0)
        self.assertEqual(scroll(0, 4, 1), no)                   # five entries fit the six list rows

        # A failed write: popup code 3, and the page shows what the card holds.
        cam.services[cl.FD_WRITE] = lambda: 0x0437FFFF
        self.assertEqual(self._call(cam, list_action, 2), 2)
        self.assertEqual(self._call(cam, detail_action, 0), 3)
        self.assertEqual(text(0), 'No mods in MODS.LST')

        # Registration is closed after boot.
        self.assertEqual(self._call(cam, at(fns['core_menu_register']), api_ptr), 0)

    def test_v3_mods_page_menu_glue_and_paging(self):
        names = [f'M{i}.PAT'.encode() for i in range(7)]
        cam, rep, at, _ = self._boot_v2('m900', {'A:\\Z30\\MODS\\MODS.LST': b'\n'.join(names) + b'\n'})
        page = self.boot_report['features']['mods_page']
        menu = self.boot_report['features']['menu_framework']
        self.assertIn(page['list_index'], [c['page_index'] for c in menu['menu_categories']])
        fns = rep['runtime']['functions']
        texts = []
        self._stub(cam, 0x10465984, lambda: 0)          # language: English
        self._stub(cam, 0x10454EFE, lambda: texts.append((
            bytes(cam.read_mem(cam.r(UC_ARM_REG_R0), 40)).split(b'\0')[0].decode(), cam.r(UC_ARM_REG_R1))) or 0)
        self.assertEqual(self._call(cam, at(fns['core_mods_open'])), 7)
        self._call(cam, at(page['functions']['mods_labels']))
        slots = page['text_slots']
        self.assertEqual(texts, [('Mods', slots['root']), ('0 on', slots['current'])] +
                         [(f'[Missing] M{i}.PAT', slots['list_rows'][i]) for i in range(6)])
        # Down on the last row (menu glue): Core scrolls, the page is refreshed, row 0 focused.
        ctx = 0xC5300000
        calls = []
        self._stub(cam, 0x1045F732, lambda: calls.append(('refresh', cam.r(UC_ARM_REG_R1))) or 0)
        self._stub(cam, 0x1045D54C, lambda: calls.append(('focus', cam.r(UC_ARM_REG_R1))) or 0)
        self._stub(cam, 0x1045FA70, lambda: calls.append(('stock down', 0)) or 0)   # Thumb 0x1045FA71
        self._stub(cam, 0x1045FA64, lambda: calls.append(('stock up', 0)) or 0)
        row = lambda r: cam.uc.mem_write(ctx + 22, struct.pack('<HH', r, 0))
        row(4)
        texts.clear()
        self._call(cam, at(page['functions']['mods_down']), ctx)
        self.assertEqual(calls, [('stock down', 0)])            # not the last row
        calls.clear()
        row(5)
        self._call(cam, at(page['functions']['mods_down']), ctx)
        self.assertEqual(calls, [('refresh', page['list_index']), ('focus', page['list_controls'][0])])
        self.assertEqual([t for t, _ in texts[3:6]], ['[Missing] M6.PAT', '', ''])
        calls.clear()
        row(0)
        self._call(cam, at(page['functions']['mods_up']), ctx)  # back to the first screen, last row
        self.assertEqual(calls, [('refresh', page['list_index']), ('focus', page['list_controls'][5])])
        self.assertEqual(self._call(cam, at(fns['core_mods_scroll']), 0, 5, 1), 0)
        self.assertEqual(self._call(cam, at(fns['core_mods_list_action']), 0), 2)
        texts.clear()
        self._call(cam, at(page['functions']['modsd_page_labels']))
        self.assertEqual(texts[0], ('Mods', slots['detail_title']))     # fixed title
        self.assertEqual(texts[1:3], [('M6.PAT', slots['detail_labels'][0]), ('Missing', slots['detail_values'][0])])
        self.assertEqual(len(texts), 11)

    def test_v4_mod_page_with_more_than_four_items_scrolls(self):
        _, long_blob, _ = self._compile_src(r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.long", .min_core_api = 4, .required_caps = WL_CORE_FLAG_MENU, .name = "Long");
        #define OUT ((volatile uint32_t *)0xC5100100u)
        static uint32_t v[8];
        static uint32_t get(uint16_t id, void *ctx) { (void)ctx; return v[id]; }
        static int set(uint16_t id, uint32_t x, void *ctx) { (void)ctx; v[id] = x; return 1; }
        static const char *const ab[] = {"A", "B"};
        static const wl_menu_item_t items[] = {
            {WL_MENU_SWITCH, 0, 1, "S1", 0}, {WL_MENU_SWITCH, 0, 2, "S2", 0}, {WL_MENU_CHOICE, 2, 3, "C3", ab},
            {WL_MENU_SWITCH, 0, 4, "S4", 0}, {WL_MENU_ACTION, 0, 5, "A5", 0}, {WL_MENU_SWITCH, 0, 6, "S6", 0},
            {WL_MENU_SWITCH, 0, 7, "S7", 0},
        };
        static wl_menu_item_t many[WL_MENU_MAX_ITEMS + 1];
        static const wl_menu_page_t too_many = {sizeof(wl_menu_page_t), 0, WL_MENU_MAX_ITEMS + 1, many, get, set, 0};
        static const wl_menu_page_t page = {sizeof(wl_menu_page_t), 0, 7, items, get, set, 0};
        int wl_mod_init(const wl_core_api_t *api) {
            for (uint32_t i = 0; i <= WL_MENU_MAX_ITEMS; ++i) {
                many[i].kind = WL_MENU_ACTION; many[i].id = (uint16_t)i; many[i].label = "x";
            }
            OUT[0] = (uint32_t)wl_register_menu(api, &too_many);
            OUT[1] = (uint32_t)wl_register_menu(api, &page);
            return 1;
        }
        """, 'longmenu')
        files = {'A:\\Z30\\MODS\\MODS.LST': b'LONGMENU.PAT\n', 'A:\\Z30\\MODS\\LONGMENU.PAT': long_blob}
        cam, rep, at, _ = self._boot_v2('m900', files)
        self.assertEqual(struct.unpack('<2I', cam.read_mem(0xC5100100, 8)), (0, 1))
        fns = rep['runtime']['functions']
        cstr = lambda a: bytes(cam.read_mem(a, 40)).split(b'\0')[0].decode()
        text = lambda which: cstr(self._call(cam, at(fns['core_mods_text']), which))
        rows = lambda: [(text(17 + i), text(24 + i)) for i in range(5)]
        action = lambda row: self._call(cam, at(fns['core_mods_detail_action']), row)
        self.assertEqual(self._call(cam, at(fns['core_mods_open'])), 1)
        self.assertEqual(self._call(cam, at(fns['core_mods_list_action']), 0), 2)
        scroll = lambda row, down: self._call(cam, at(fns['core_mods_scroll']), 1, row, down)
        self.assertEqual(rows(), [('Long 1.0', 'On'), ('S1', 'Off'), ('S2', 'Off'), ('C3', 'A'), ('S4', 'Off')])
        self.assertEqual(action(3), 1)                       # adjust C3 (v6): A -> B, then done
        self.assertEqual(rows()[3], ('C3', '< A >'))
        self.assertEqual(scroll(3, 1), 3)
        self.assertEqual(action(3), 1)
        self.assertEqual(rows()[3], ('C3', 'B'))
        self.assertEqual(scroll(4, 1), 0)                    # down on the last row: the next five
        self.assertEqual(rows(), [('A5', ''), ('S6', 'Off'), ('S7', 'Off'), ('', ''), ('', '')])
        self.assertEqual(action(1), 1)
        self.assertEqual(rows()[1], ('S6', 'On'))
        self.assertEqual(scroll(1, 1), 0xFFFFFFFF)           # S6 is not the last filled row
        self.assertEqual(action(3), 0)                       # empty row
        self.assertEqual(scroll(2, 1), 0)                    # S7 is: wraps to the first screen
        self.assertEqual(rows()[1:4], [('S1', 'Off'), ('S2', 'Off'), ('C3', 'B')])
        self.assertEqual(scroll(0, 0), 2)                    # up on row 0: last screen, on S7
        self.assertEqual(rows()[2], ('S7', 'Off'))
        # The mod's own row keeps the screen; opening the entry again starts at the first.
        self.assertEqual(scroll(0, 0), 4)
        self.assertEqual(action(0), 1)
        self.assertEqual(rows()[0], ('Long 1.0', 'Off*'))
        self.assertEqual(scroll(4, 1), 0)
        self.assertEqual(self._call(cam, at(fns['core_mods_list_action']), 0), 2)
        self.assertEqual(rows()[0], ('Long 1.0', 'Off*'))

    # ---- Phase 5: USB sync CHECK op and the reverse-restore check ------------------

    def _mod_file_handler(self, cam):
        dbg_state = struct.unpack('<I', cam.read_mem(debug_ptp.DEBUG_STATE_CELL, 4))[0]
        ptp_ext = struct.unpack('<I', cam.read_mem(dbg_state + 0x60, 4))[0]
        record = self._call(cam, ptp_ext & ~1, core_api.OP_MOD_FILE)
        self.assertNotEqual(record, 0)
        return struct.unpack('<5I', cam.read_mem(record, 20))[4]

    def test_v5_mod_file_check_compares_crc32(self):
        import binascii
        payload = bytes(range(256)) * 9 + b'tail'          # > 2 KiB: crosses the 1 KiB read chunks
        cam, _, _, _ = self._boot_v2('m900', {'A:\\Z30\\MODS\\SAME.PAT': payload})
        handler = self._mod_file_handler(cam) & ~1
        cmd = 0xC5100200

        def check(name, crc, length=32):
            words = struct.unpack('<3I', name.encode().ljust(12, b'\0'))
            cam.uc.mem_write(cmd, struct.pack('<8I', length, 0, 0, core_api.MOD_OP_CHECK, *words, crc))
            self._call(cam, handler, 0, cmd)
            return self.responses[-1]

        crc = binascii.crc32(payload)
        self.assertEqual(check('SAME.PAT', crc), debug_ptp.OK)
        self.assertEqual(check('SAME.PAT', crc ^ 1), debug_ptp.GENERAL_ERROR)
        self.assertEqual(check('NONE.PAT', crc), debug_ptp.GENERAL_ERROR)
        self.assertEqual(check('SAME.PAT', crc, length=28), debug_ptp.INVALID_PARAMETER)   # no 5th parameter
        self.assertEqual(check('..\\SAME.PAT', crc), debug_ptp.INVALID_PARAMETER)
        cam.files['A:\\Z30\\MODS\\EMPTY.PAT'] = b''
        self.assertEqual(check('EMPTY.PAT', 0), debug_ptp.OK)

    def test_v5_real_loader_writes_only_declared_edits(self):
        from z30_extensions import restore_check
        _, m900, _ = build_mod.compile_mod([ROOT / 'mods' / 'm900' / 'm900.c'])
        _, menu, _ = build_mod.compile_mod([ROOT / 'mods' / 'menu_example' / 'menu_example.c'])
        files = {'A:\\Z30\\MODS\\MODS.LST': b'M900.PAT\r\nMENU.PAT\r\n',
                 'A:\\Z30\\MODS\\M900.PAT': m900, 'A:\\Z30\\MODS\\MENU.PAT': menu}
        cam, rep, _, _ = self._boot_v2('focal-length', files)
        self.assertEqual(struct.unpack('<I', cam.read_mem(self._api_ptr(cam) + 0x24, 4))[0], 2)
        patch = card.parse(cam.files['A:\\Z30\\WL.PATCH'])
        named = [('WL.PATCH', patch), ('M900.PAT', card.parse(m900)), ('MENU.PAT', card.parse(menu))]
        memory = restore_check.Memory(self.resident.image)
        memory.code[:] = cam.read_mem(memory.code_lo, len(memory.code))
        code, _ = restore_check.check_card(self.resident.image, named, self.resident.identity, memory=memory)
        self.assertEqual(code.problems, [])
        sites = sum(len(card.mod_links(p)[0]) for _, p in named)
        self.assertEqual(sites, 1)                                            # M900's prop.read_flag
        self.assertEqual(code.ranges, sites + sum(1 for _, p in named for e in p.edits if e.address < card.DRAM_END))
        self.assertGreater(code.changed, 0)
        # The reference loader changes the same code bytes as the camera (values differ only
        # where a relocated pointer names another tail base).
        reference = restore_check.apply_card(self.resident.image, named, self.resident.identity)
        stock_code = restore_check.Memory(self.resident.image).code
        changed = lambda code: {i for i, (a, b) in enumerate(zip(stock_code, code)) if a != b}
        self.assertEqual(changed(reference.code), changed(memory.code))

        # A stray code write is caught, and so is an edit expecting bytes that are not there.
        memory.code[0x1234] ^= 0xFF
        code, _ = restore_check.check_card(self.resident.image, named, self.resident.identity, memory=memory)
        self.assertEqual(code.problems[:1], [f'undeclared write at {memory.code_lo + 0x1234:#x}: '
                                         f'{self.resident.image[0x1234]:#04x} -> {memory.code[0x1234]:#04x}'])
        self.assertEqual(len(code.problems), 2)                # ... and restoring no longer gives stock

    # ---- Core API v5: named stock addresses ("wl.stock") -------------------------------

    def _tail_bases(self, cam, rep):
        """file name -> tail base of every loaded mod (registry diag[0])."""
        wl_base = cam.cell() & 0xFFFF0000
        registry = wl_base + int(rep['registry'], 16) - card.CHECK_BASES[-1]
        bases = {}
        for i in range(struct.unpack('<I', cam.read_mem(registry, 4))[0]):
            raw = cam.read_mem(registry + 4 + i * core_api.MOD_REC_BYTES, core_api.MOD_REC_BYTES)
            result, base = struct.unpack_from('<2I', raw, core_api.MOD_REC_RESULT)
            bases[raw[:28].split(b'\0', 1)[0].decode()] = (result, base)
        return bases

    def test_v5_five_mods_resolve_the_z30_addresses_they_had_hard_coded(self):
        from z30_extensions.platform import profile as camera_profile
        z30 = camera_profile.get()
        # The addresses the five mods had in their source before Core API v5 (mem.ram_hi was
        # 0xC3000000 in focal_length; the profile's main RAM ends at 0xC7A00000).
        old = {
            'M900.PAT': {'prop.read_flag': 0x100F3045},
            'MTP_FAST.PAT': {'mtp.prop_list_object': 0x1059E1C1, 'mtp.record_release': 0x10461B21,
                             'mtp.record_acquire': 0x10461E41, 'mtp.handle_to_file': 0x10336527,
                             'mtp.count_only': 0xC29BED5C},
            'VIDEO_RO.PAT': {'video.matrix_copy': 0x102EE829, 'video.stock_matrix': 0x102EDE28,
                             'video.mux_configure_error': 0x102EF449, 'video.mux_configure': 0x102EF40D,
                             'libc.memcpy_arm': 0x10199CF0, 'video.orientation': 0x1021B5F7},
            'FOCAL_LE.PAT': {'lv.focal_gate_call': 0x1032AC61, 'lv.widget_gate': 0x10326239,
                             'mem.ram_hi': 0xC7A00000, 'mem.ram_lo': 0xC1800000, 'lv.widget_table': 0x1073F91C},
            'WIFI_5GH.PAT': {},
        }
        sources = {'M900.PAT': 'm900', 'MTP_FAST.PAT': 'mtp_fast', 'VIDEO_RO.PAT': 'video_rot',
                   'FOCAL_LE.PAT': 'focal_length', 'WIFI_5GH.PAT': 'wifi_5ghz'}
        blobs = {name: build_mod.compile_mod([ROOT / 'mods' / mod / f'{mod}.c'])[1] for name, mod in sources.items()}
        files = {f'A:\\Z30\\MODS\\{name}': blob for name, blob in blobs.items()}
        files['A:\\Z30\\MODS\\MODS.LST'] = '\n'.join(blobs).encode() + b'\n'
        cam, rep, _, _ = self._boot_v2('bitrate-slowmo-uncap', files)
        self.assertIn('wl.stock', rep['runtime']['services'])
        self.assertEqual(rep['stock']['prop.read_flag'], ['0x100f303c', 8])
        bases = self._tail_bases(cam, rep)
        for name, blob in blobs.items():
            result, base = bases[name]
            self.assertEqual(result, 1, name)
            patch = card.parse(blob)
            sites, imports = card.mod_links(patch)
            got = {imp.name: struct.unpack('<I', cam.read_mem(base + imp.offset, 4))[0] for imp in imports}
            self.assertEqual(got, old[name], name)
            # Each site holds exactly what the build-side resolution predicts for this tail base.
            for edit in card.site_edits(patch, z30, base):
                self.assertEqual(cam.read_mem(edit.address + card.DRAM_ALIAS, len(edit.replacement)),
                                 edit.replacement, f'{name} {edit.name}')
                self.assertNotEqual(edit.replacement, edit.expected)
        wifi_tbl = struct.unpack('<I', cam.read_mem(0x101F51EC + card.DRAM_ALIAS, 4))[0]
        self.assertEqual(struct.unpack('<4siI', cam.read_mem(wifi_tbl + 12, 12)), (b'US\0\0', -1, 1))

    def test_v5_unexported_names_taken_sites_and_failed_init_leave_stock_bytes(self):
        site = 0x100F303C
        stock = self.stock[site - card.BASE:site - card.BASE + 8]
        hook = r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.%(ID)s", .min_core_api = 5, .required_caps = WL_CORE_FLAG_SERVICES);
        WL_IMPORT(resume, "%(IMPORT)s", 9);
        __attribute__((naked, used)) static void hook(void) {
            __asm__ volatile(".byte 0x38, 0xb5, 0x0c, 0x46, 0x00, 0x21, 0x21, 0x60\n\t"
                             "ldr r3, =resume\n\tldr r3, [r3]\n\tbx r3\n\t");
        }
        WL_MOD_SITE_JUMP(h, "prop.read_flag", 8u, hook);
        int wl_mod_init(const wl_core_api_t *api) { (void)api; return %(INIT)s; }
        """
        blobs = {}
        for name, imp, init in (('UNKNOWN', 'no.such.name', 1), ('FAILS', 'prop.read_flag', 0),
                                ('FIRST', 'prop.read_flag', 1), ('SECOND', 'prop.read_flag', 1)):
            _, blobs[name], report = self._compile_src(hook % dict(ID=name.lower(), IMPORT=imp, INIT=init), name.lower())
            self.assertEqual(report['sites'], [dict(name='prop.read_flag', kind='jump', length=8)])
        with self.assertRaisesRegex(ValueError, 'min_core_api = 5'):
            self._compile_src(hook.replace('.min_core_api = 5', '.min_core_api = 4')
                              % dict(ID='old', IMPORT='prop.read_flag', INIT=1), 'oldsite')
        files = {f'A:\\Z30\\MODS\\{name}.PAT': blob for name, blob in blobs.items()}
        files['A:\\Z30\\MODS\\MODS.LST'] = b'UNKNOWN.PAT\nFAILS.PAT\nFIRST.PAT\nSECOND.PAT\n'
        cam, rep, _, _ = self._boot_v2('bitrate-slowmo-uncap', files)
        bases = self._tail_bases(cam, rep)
        # UNKNOWN: a name this body does not export. FAILS: wl_mod_init() == 0 after its site
        # went live. SECOND: the site no longer holds its stock bytes (FIRST hooked it).
        self.assertEqual({name: result for name, (result, _) in bases.items()},
                         {'UNKNOWN.PAT': 14, 'FAILS.PAT': 14, 'FIRST.PAT': 1, 'SECOND.PAT': 14})
        first = card.site_edits(card.parse(blobs['FIRST']), __import__(
            'z30_extensions.platform.profile', fromlist=['get']).get(), bases['FIRST.PAT'][1])[0]
        self.assertEqual(cam.read_mem(site + card.DRAM_ALIAS, 8), first.replacement)
        self.assertNotEqual(first.replacement, stock)

        # Only FAILS reached its site: the stock bytes were back before FIRST checked them.
        files['A:\\Z30\\MODS\\MODS.LST'] = b'FAILS.PAT\n'
        cam, rep, _, _ = self._boot_v2('bitrate-slowmo-uncap', files)
        self.assertEqual(self._tail_bases(cam, rep)['FAILS.PAT'][0], 14)
        self.assertEqual(cam.read_mem(site + card.DRAM_ALIAS, 8), stock)

    # ---- photo_fx: skin softening + soft focus + film grain as one mod --------------------

    def test_photo_fx_builds_the_grain_tables_and_joins_the_jpeg_bus(self):
        from z30_extensions import mod_set
        from z30_extensions.host import film_grain as grain_host
        sources = mod_set.catalog_sources(mod_set.catalog()['photo_fx'])
        self.assertEqual([p.name for p in sources],
                         ['photo_fx.c', 'fx_film_grain.c', 'fx_skin_soften.c', 'fx_soft_focus.c'])
        _, blob, report = build_mod.compile_mod(sources)
        self.assertEqual((report['min_core_api'], report['required_caps']),
                         (7, core_api.FLAG_MENU | core_api.FLAG_JPEG_PRE))
        self.assertEqual(report['hooks'], [dict(site='0x101b86b4', length=8)])
        texts = {en: (hans, hant) for en, hans, hant in report['texts']}
        self.assertEqual(texts['Film grain'], ('胶片颗粒', '膠片顆粒'))
        self.assertEqual(texts['Soft focus'], ('柔焦', '柔焦'))
        # .bss (the 152 KiB grain tables) is in the file: the loader reads the file and nothing more.
        self.assertGreater(len(blob), grain_host.DATA_BYTES)
        files = {'A:\\Z30\\MODS\\MODS.LST': b'PHOTO_FX.PAT\n', 'A:\\Z30\\MODS\\PHOTO_FX.PAT': blob}
        cam, rep, at, _ = self._boot_v2('m900', files)
        self.assertEqual(rep['jpeg_builtins'], [])
        result, base = self._tail_bases(cam, rep)['PHOTO_FX.PAT']
        self.assertEqual(result, 1)
        # wl_mod_init computed host.film_grain.data_blob() byte for byte.
        tail = bytes(cam.read_mem(base, len(blob)))
        data = grain_host.data_blob()
        at_data = tail.find(data[:4096])
        self.assertGreaterEqual(at_data, 0)
        self.assertEqual(tail[at_data:at_data + len(data)], data)
        # Two clients: skin softening + soft focus before the photo LUT (30), grain after it.
        live = at(rep['jpeg_state'])
        count = struct.unpack('<I', cam.read_mem(live, 4))[0]
        entries = [struct.unpack_from('<4I', cam.read_mem(live + 4 + 16 * i, 16)) for i in range(count)]
        self.assertEqual([(e[0], e[3]) for e in entries], [(20, 1), (40, 1)])
        # Write to NEF: the mod installed the shared hook at the crd closer itself (no built-in
        # there in this build); with grain off the chain adds nothing and the closer still runs.
        from z30_extensions.features.photo import film_grain
        from tests.test_card_loader import STACK
        site = film_grain.CRD_SITE
        patched = bytes(cam.read_mem(site + card.DRAM_ALIAS, 8))
        self.assertNotEqual(patched, film_grain.CRD_EXPECTED)
        cam.uc.mem_write(site, patched)
        calls = []
        self._stub(cam, film_grain.CRD_APPEND, lambda: calls.append((cam.r(UC_ARM_REG_R0), cam.r(UC_ARM_REG_R1))) or 0)
        self._stub(cam, film_grain.CRD_ELEMENT, lambda: calls.append('element') or 0)
        writer = 0xC5200000
        cam.uc.mem_write(writer, struct.pack('<3I', 0xC5201000, 4000, 0))
        cam.uc.reg_write(UC_ARM_REG_R7, writer)
        cam.uc.reg_write(UC_ARM_REG_SP, STACK - 64)
        cam.uc.emu_start(site | 1, film_grain.CRD_RESUME, count=200_000)
        self.assertEqual(calls, [(writer, film_grain.CRD_CLOSE)])
        self.assertEqual((cam.r(UC_ARM_REG_R7), cam.r(UC_ARM_REG_SP)), (writer, STACK - 64))

    # ---- Core API v7: shared hooks ------------------------------------------------------

    def test_v7_shared_hook_chains_mods_and_builtins_around_the_replayed_stock_code(self):
        from z30_extensions.features.photo import film_grain
        site = film_grain.CRD_SITE
        _, blob, report = self._compile_src(r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.hook", .min_core_api = 7, .name = "Hook test");
        #define LOG ((volatile uint32_t *)0xC5100100u)
        WL_HOOK(crd_close, 0x101B86B4u, 8, 0xd3, 0xa1, 0x38, 0x46, 0x00, 0xf0, 0x08, 0xf8);
        WL_HOOK(bad_bytes, 0x101B86B4u, 8, 0xd3, 0xa1, 0x38, 0x46, 0x00, 0xf0, 0x08, 0xf9);
        static void put(uint32_t v) { uint32_t i = LOG[0]; LOG[1 + i] = v; LOG[0] = i + 1u; }
        static void before(uint32_t *regs, void *ctx) { (void)ctx; put(0xB0000000u | regs[7]); regs[5] = 0x5555u; }
        static void after(uint32_t *regs, void *ctx) { (void)ctx; put(0xA0000000u | regs[0]); put(regs[5]); }
        int wl_mod_init(const wl_core_api_t *api) {
            LOG[8] = (uint32_t)wl_hook_add(api, &bad_bytes, before, 0, 1);   /* not the slot's stock bytes */
            return wl_hook_add(api, &crd_close, before, 0, 30) &&
                   wl_hook_add(api, &crd_close, after, 0, WL_HOOK_AFTER | 60);
        }
        """, 'hooktest')
        self.assertEqual(report['hooks'], [dict(site=hex(site), length=8)] * 2)
        files = {'A:\\Z30\\MODS\\MODS.LST': b'HOOKTEST.PAT\n', 'A:\\Z30\\MODS\\HOOKTEST.PAT': blob}
        cam, rep, at, _ = self._boot_v2('film-grain', files)
        self.assertEqual(rep['hooks'], [dict(site=hex(site), slot=0)])
        self.assertEqual(self._tail_bases(cam, rep)['HOOKTEST.PAT'][0], 1)
        self.assertEqual(struct.unpack('<I', cam.read_mem(api_ptr := self._api_ptr(cam), 12)[8:12])[0], core_api.API_SIZE)
        self.assertNotEqual(struct.unpack('<I', cam.read_mem(api_ptr + 76, 4))[0], 0)
        # The site holds a jump to Core's slot (written to the code's RAM alias; Unicorn maps both).
        patched = cam.read_mem(site + card.DRAM_ALIAS, 8)
        self.assertNotEqual(patched, bytes.fromhex(film_grain.CRD_EXPECTED.hex()))
        cam.uc.mem_write(site, bytes(patched))

        log = []
        grain_hook = at(self.boot_report['features']['film_grain']['nef_crd']['hook'])
        self._stub(cam, grain_hook, lambda: log.append(('grain', cam.r(UC_ARM_REG_R7))) or 0)
        self._stub(cam, film_grain.CRD_APPEND, lambda: log.append(('append', cam.r(UC_ARM_REG_R0), cam.r(UC_ARM_REG_R1))) or 0x1234)
        writer, ctx = 0xC5200000, 0xC5210000
        cam.uc.mem_write(ctx, bytes(0x900))
        from tests.test_card_loader import STACK
        cam.uc.reg_write(UC_ARM_REG_R7, writer)
        cam.uc.reg_write(UC_ARM_REG_R4, ctx)
        cam.uc.reg_write(UC_ARM_REG_R5, 7)
        cam.uc.reg_write(UC_ARM_REG_SP, STACK - 64)
        cam.uc.emu_start(site | 1, film_grain.CRD_RESUME, count=200_000)
        # Mod (30) and built-in grain (40) before the stock closer, the mod's after-client (60) after it.
        self.assertEqual(log, [('grain', writer), ('append', writer, film_grain.CRD_CLOSE)])
        out = struct.unpack('<5I', cam.read_mem(0xC5100100, 20))
        self.assertEqual(out[:4], (3, 0xB0000000 | writer, 0xA0000000 | 0x1234, 0x5555))
        self.assertEqual(struct.unpack('<I', cam.read_mem(0xC5100100 + 32, 4))[0], 0)   # bad_bytes refused
        self.assertEqual((cam.r(UC_ARM_REG_R0), cam.r(UC_ARM_REG_R5), cam.r(UC_ARM_REG_R7)), (0x1234, 0x5555, writer))
        self.assertEqual(cam.r(UC_ARM_REG_SP), STACK - 64)

    def test_v7_detection_writer_is_shared_by_skin_latch_3d_tracking_and_mods(self):
        from z30_extensions.features.tracking3d import tracking
        site = tracking.SITE
        _, blob, _ = self._compile_src(r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.face", .min_core_api = 7, .name = "Face test");
        #define LOG ((volatile uint32_t *)0xC5100100u)
        WL_HOOK(detect, 0x101944B0u, 8, 0x70, 0xb5, 0x0d, 0x46, 0x14, 0x46, 0xf0, 0x22);
        static void put(uint32_t v) { uint32_t i = LOG[0]; LOG[1 + i] = v; LOG[0] = i + 1u; }
        static void early(uint32_t *regs, void *ctx) { (void)ctx; put(0xE0000000u | regs[1]); }
        static void late(uint32_t *regs, void *ctx) { (void)ctx; put(0xF0000000u | regs[2]); }
        int wl_mod_init(const wl_core_api_t *api) {
            return wl_hook_add(api, &detect, early, 0, 5) && wl_hook_add(api, &detect, late, 0, 25);
        }
        """, 'facetest')
        files = {'A:\\Z30\\MODS\\MODS.LST': b'FACETEST.PAT\n', 'A:\\Z30\\MODS\\FACETEST.PAT': blob}
        cam, rep, at, _ = self._boot_v2(['3d-tracking', 'skin-soften'], files)
        self.assertEqual(rep['hooks'], [dict(site=hex(site), slot=0)])
        features = self.boot_report['features']
        self.assertIn('Core shared hook', features['tracking3d']['hook'])
        self.assertIn('Core shared hook', features['skin_soften']['detect_cave'])
        patched = cam.read_mem(site + card.DRAM_ALIAS, 8)
        self.assertNotEqual(bytes(patched), tracking.STOCK)
        cam.uc.mem_write(site, bytes(patched))

        def put(value):
            n = struct.unpack('<I', cam.read_mem(0xC5100100, 4))[0]
            cam.uc.mem_write(0xC5100104 + 4 * n, struct.pack('<I', value))
            cam.uc.mem_write(0xC5100100, struct.pack('<I', n + 1))
            return 0
        self._stub(cam, at(features['skin_soften']['latch']), lambda: put(0x1A7C0000))
        self._stub(cam, at(features['tracking3d']['cave']), lambda: put(0x3D000000 | cam.r(UC_ARM_REG_R1) & 0xFFFF))
        from tests.test_card_loader import STACK
        cam.uc.reg_write(UC_ARM_REG_R1, 0xC5300000)
        cam.uc.reg_write(UC_ARM_REG_R2, 0xC5300010)
        cam.uc.reg_write(UC_ARM_REG_SP, STACK - 64)
        cam.uc.emu_start(site | 1, tracking.RETURN, count=200_000)
        # Mod (5), skin latch (10), 3D tracking (20), mod (25), then the stock prologue.
        out = struct.unpack('<5I', cam.read_mem(0xC5100100, 20))
        self.assertEqual(out, (4, 0xE0000000 | 0xC5300000, 0x1A7C0000, 0x3D000000, 0xF0000000 | 0xC5300010))
        self.assertEqual((cam.r(UC_ARM_REG_R5), cam.r(UC_ARM_REG_R4), cam.r(UC_ARM_REG_R2)),
                         (0xC5300000, 0xC5300010, 0xF0))
        self.assertEqual(cam.r(UC_ARM_REG_SP), STACK - 64 - 16)    # push {r4-r6,lr} replayed

    # ---- Core API v8: services published by mods ---------------------------------------

    def test_v8_mod_services_are_found_by_later_mods_and_dropped_with_a_failed_mod(self):
        provider = r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.svcA", .min_core_api = 8, .required_caps = WL_CORE_FLAG_SERVICES);
        #define LOG ((volatile uint32_t *)0xC5100100u)
        typedef struct { uint32_t version; uint32_t (*twice)(uint32_t); } fx_ops_t;
        static uint32_t twice(uint32_t x) { return 2u * x; }
        static const fx_ops_t g_ops = { 2u, twice };
        static const uint32_t g_other[1] = { 1u };
        int wl_mod_init(const wl_core_api_t *api) {
            LOG[1] = (uint32_t)wl_service_add(api, "wl.camera", g_other);   /* Core's name */
            LOG[2] = (uint32_t)wl_service_add(api, "t.fx", &g_ops);
            LOG[3] = (uint32_t)wl_service_add(api, "t.fx", g_other);       /* taken */
            LOG[4] = (uint32_t)wl_service_add(api, "t.null", 0);
            return LOG[2] == 1u;
        }
        """
        failing = r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.svcF", .min_core_api = 8, .required_caps = WL_CORE_FLAG_SERVICES);
        static const uint32_t g_dead[1] = { 1u };
        int wl_mod_init(const wl_core_api_t *api) {
            *(volatile uint32_t *)0xC5100114u = (uint32_t)wl_service_add(api, "t.dead", g_dead);
            return 0;                                         /* rejected: its service goes too */
        }
        """
        consumer = r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.svcB", .min_core_api = 8, .required_caps = WL_CORE_FLAG_SERVICES);
        #define LOG ((volatile uint32_t *)0xC5100100u)
        typedef struct { uint32_t version; uint32_t (*twice)(uint32_t); } fx_ops_t;
        int wl_mod_init(const wl_core_api_t *api) {
            const fx_ops_t *fx = (const fx_ops_t *)wl_get_service(api, "t.fx", 2u);
            LOG[6] = fx ? fx->twice(21u) : 0xBADu;
            LOG[7] = wl_get_service(api, "t.fx", 3u) == 0;           /* too old */
            LOG[8] = wl_get_service(api, "t.dead", 0u) == 0;         /* rolled back */
            LOG[9] = wl_get_service(api, WL_SERVICE_CAMERA, 1u) != 0; /* Core's still there */
            LOG[0] = 1u;
            return 1;
        }
        """
        blobs = {name: self._compile_src(src, name)[1]
                 for name, src in (('svca', provider), ('svcf', failing), ('svcb', consumer))}
        files = {'A:\\Z30\\MODS\\MODS.LST': b'SVCA.PAT\nSVCF.PAT\nSVCB.PAT\n'}
        files.update({f'A:\\Z30\\MODS\\{name.upper()}.PAT': blob for name, blob in blobs.items()})
        cam, rep, at, _ = self._boot_v2('m900', files)
        self.assertEqual(struct.unpack('<I', cam.read_mem(self._api_ptr(cam) + 80, 4))[0],
                         at(rep['runtime']['functions']['core_service_add']) | 1)
        log = struct.unpack('<10I', cam.read_mem(0xC5100100, 40))
        self.assertEqual(log[1:5], (0, 1, 0, 0))
        self.assertEqual(log[5], 1)                           # the failing mod's own add worked
        self.assertEqual(log[6:10], (42, 1, 1, 1))
        self.assertEqual(log[0], 1)

    # ---- mod sources in built-in feature assembly (.py) -----------------------------------

    def test_py_source_reuses_builtin_assembly_with_relocated_mod_symbols(self):
        c_src = r"""
        #include "wl_sdk.h"
        WL_MOD_META(.mod_id = "wl.t.asm", .min_core_api = 2, .name = "Asm test");
        #define LOG ((volatile uint32_t *)0xC5100100u)
        uint32_t g_word = 5u;
        uint32_t c_twice(uint32_t x) { return 2u * x; }
        uint32_t trk3d_choice(void) { LOG[2] = 0xC401CEu; return 1u; }
        void *trk3d_get(void) { LOG[3] = 0x6E7u; return 0; }   /* no state: the cave stops here */
        extern uint32_t asm_probe(uint32_t x);
        extern void trk3d_cave(void);
        int wl_mod_init(const wl_core_api_t *api) {
            (void)api;
            LOG[1] = asm_probe(20u);
            trk3d_cave();
            LOG[0] = 1u;
            return 1;
        }
        """
        py_src = r"""
from z30_extensions.assembly import constant, invoke
from z30_extensions.features.tracking3d.tracking import cave_source

def mod_asm():
    return {
        # the built-in 3D tracking cave, its menu-framework calls now the mod's C functions
        'trk3d_cave': cave_source('trk3d_choice', 'trk3d_get', shared=True),
        'asm_probe': (f"push {{r4,lr}};{invoke('c_twice')}{constant('r1', 'g_word')}ldr r1,[r1];"
                      "adds r0,r0,r1;pop {r4,pc};"),
    }
"""
        with tempfile.TemporaryDirectory(prefix='wl_asm_') as tmp:
            c_path, py_path = Path(tmp) / 'asmtest.c', Path(tmp) / 'asmtest_asm.py'
            c_path.write_text(c_src, encoding='utf-8')
            py_path.write_text(py_src, encoding='utf-8')
            patch, blob, report = build_mod.compile_mod([c_path, py_path])
        self.assertGreater(report['relocs'], 0)
        files = {'A:\\Z30\\MODS\\MODS.LST': b'ASMTEST.PAT\n', 'A:\\Z30\\MODS\\ASMTEST.PAT': blob}
        cam, rep, at, _ = self._boot_v2('m900', files)
        self.assertEqual(self._tail_bases(cam, rep)['ASMTEST.PAT'][0], 1)
        log = struct.unpack('<4I', cam.read_mem(0xC5100100, 16))
        self.assertEqual(log, (1, 2 * 20 + 5, 0xC401CE, 0x6E7))

    def test_py_source_needs_mod_asm(self):
        with tempfile.TemporaryDirectory(prefix='wl_asm_') as tmp:
            py_path = Path(tmp) / 'nothing.py'
            py_path.write_text('X = 1\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                build_mod.asm_functions(py_path)


if __name__ == '__main__':
    unittest.main()
