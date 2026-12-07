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
        UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_SP,
    )
    import keystone  # noqa: F401
except ImportError:
    Uc = None

from z30_extensions import card
from z30_extensions.features.card import core_api, debug_ptp, loader as cl
import build_mod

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
        mod_count2, flags2 = struct.unpack('<2I', cam2.read_mem(api_ptr2 + 0x24, 8))
        self.assertEqual(mod_count2, 0)
        self.assertTrue(flags2 & core_api.FLAG_CRASH_SKIP)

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


if __name__ == '__main__':
    unittest.main()
