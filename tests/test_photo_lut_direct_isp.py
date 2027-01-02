# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unicorn ARMv7 tests for Direct-ISP and Fast LUT still capture."""
import struct
import unittest

from z30_extensions.assembly import assemble
from z30_extensions.features.photo import photo_lut as pl
from z30_extensions.features.video import tone_mode as tm
from z30_extensions.host import photo_lut as hl

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_HOOK_CODE
    from unicorn.arm_const import (
        UC_ARM_REG_CPSR,
        UC_ARM_REG_LR,
        UC_ARM_REG_PC,
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_R3,
        UC_ARM_REG_SP,
    )
except ImportError:  # pragma: no cover
    Uc = None

CORE = 0x20000000
MIPU_HOOK = 0x20018000
GET_FN = 0x20017F00
FAST_GET = 0x20017F40
FAST_STATE = 0x20007F00
TONE_GET = 0x20017F60
TONE_STATE = 0x20007F20
NP3_BUF = 0x20005000
ENSURE = 0x20017E00
HDR_BUF = 0x20003000
MIPU_BUF = 0x20004000
STATE = 0x20007000
OFF_STR = 0x20008000
EMPTY_STR = 0x20008020
FONT = 0x20009000
HUD_STATE = 0x2000B000
BITMAP = 0x2000E000
PALETTE = 0x20012000
BANKS = 0x20012100
STOCK_SNAP = 0x20020000
CACHE = 0x20024000
PARAM = 0x20040000
HANDLE = 0x20050000
STOP = 0x20060000
STACK = 0x2007F000


def _make_mipu_payload(direct_isp=True, rgb65=False):
    flags = hl.MIPU_FLAG_VALID | (hl.MIPU_FLAG_DIRECT_ISP if direct_isp else 0) | (hl.MIPU_FLAG_RGB65 if rgb65 else 0)
    mp01 = hl.pack_mipu_block(dict(
        flags=flags,
        cmat=[1124, -50, -50, 0, 1024, 0, 0, 0, 1024],
        tone_r=[min(4095, i * 256) for i in range(17)],
        tone_g=[min(4095, i * 256) for i in range(17)],
        tone_b=[min(4095, i * 256) for i in range(17)],
        y2c=[1024, 1024, 1536, 1024, 1024],
    ))
    hs01 = hl.pack_hs01_block(dict(flags=hl.HSL_FLAG_VALID, sectors=[(320, 32, 16, -8)] * 32))
    if not rgb65:
        return mp01 + hs01 + b'\0' * hl.RGB65_EXT_BYTES
    # Distinct per-channel 65-pt curves in 0..4095 (R lifted +400, G lifted +200, B lowered -200)
    def _mk(delta):
        out, prev = [], 0
        for i in range(65):
            base = min(4095, i * 64)
            v = max(prev, min(4095, base + delta if 0 < i < 64 else base))
            out.append(v)
            prev = v
        return out
    rg01 = hl.pack_rg01_block(dict(flags=hl.RGB65_FLAG_VALID, rgb_r=_mk(400), rgb_g=_mk(200), rgb_b=_mk(-200)))
    return mp01 + hs01 + rg01 + b'\0' * hl.YS01_BLOCK_BYTES


@unittest.skipUnless(Uc, 'needs unicorn')
class DirectIspMipuTest(unittest.TestCase):
    def _setup_mipu_vm(self, *, with_tone=False, with_cloud=False):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x100C0000, 0x00070000)
        uc.mem_map(0x20000000, 0x00080000)
        uc.mem_map(tm.SHOOT_MOVIE & ~4095, 4096)
        uc.mem_map(tm.MOVIE_MODE_RAM & ~4095, 4096)
        source = pl._mipu_hook_asm(GET_FN, 0, MIPU_BUF, STOCK_SNAP, fast_get=FAST_GET,
                                   tonemode_get=TONE_GET if with_tone else 0,
                                   np3_mipu_buf=NP3_BUF if with_cloud else 0)
        uc.mem_write(MIPU_HOOK, assemble(source, MIPU_HOOK, pl.MIPU_HOOK_BYTES))
        uc.mem_write(TONE_GET, assemble(f'ldr r0,={TONE_STATE};bx lr;', TONE_GET, 16))
        uc.mem_write(FAST_GET, assemble(f'movw r0,#{FAST_STATE & 0xffff};movt r0,#{FAST_STATE >> 16};movs r2,#0;bx lr;', FAST_GET, 16))
        uc.mem_write(pl.MIPU_APPLY_RESUME, assemble('movs r0,#0;pop.w {r4-r8,pc};', pl.MIPU_APPLY_RESUME, 16))
        uc.mem_write(GET_FN, assemble(f'movw r0,#{STATE & 0xffff};movt r0,#{STATE >> 16};bx lr;', GET_FN, 16))
        for stub in (pl.MIPU_WRITE_CMAT, pl.MIPU_WRITE_TONE, pl.MIPU_WRITE_RGB65, pl.MIPU_WRITE_Y2C, pl.MIPU_WRITE_HSL):
            uc.mem_write(stub, assemble('movs r0,#0;bx lr;', stub, 8))

        writes = {'cmat': [], 'tone': [], 'rgb65': {}, 'y2c': {}, 'hsl': {}}

        def on_code(u, addr, size, _):
            if addr == pl.MIPU_WRITE_CMAT:
                ptr = u.reg_read(UC_ARM_REG_R1)
                writes['cmat'].append(struct.unpack('<10h', bytes(u.mem_read(ptr, 20))))
            elif addr == pl.MIPU_WRITE_TONE:
                bank, ch, ptr = u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2), u.reg_read(UC_ARM_REG_R3)
                writes['tone'].append((bank, ch, struct.unpack('<205H', bytes(u.mem_read(ptr, 410)))))
            elif addr == pl.MIPU_WRITE_RGB65:
                bank, ch, ptr = u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2), u.reg_read(UC_ARM_REG_R3)
                writes['rgb65'][(bank, ch)] = struct.unpack('<66H', bytes(u.mem_read(ptr, 132)))
            elif addr == pl.MIPU_WRITE_Y2C:
                bank, kind, ptr = u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2), u.reg_read(UC_ARM_REG_R3)
                writes['y2c'][(bank, kind)] = struct.unpack('<257H', bytes(u.mem_read(ptr, 514)))
            elif addr == pl.MIPU_WRITE_HSL:
                slot_idx, ptr = u.reg_read(UC_ARM_REG_R1), u.reg_read(UC_ARM_REG_R2)
                writes['hsl'][slot_idx] = struct.unpack('<32h', bytes(u.mem_read(ptr, 64)))

        uc.hook_add(UC_HOOK_CODE, on_code, begin=0x1011D800, end=0x1011DE00)

        # Populate a full stock param_struct (CMAT + TONE + RGB65 + Y2C + 12 HSL)
        cmat_addr = PARAM + 0x100
        y2c_ptrs = PARAM + 0x200
        y2c_b0 = PARAM + 0x300
        hsl_ptrs = PARAM + 0x600
        hsl_data = PARAM + 0x700
        tone_ptrs = PARAM + 0xB00
        tone_data = PARAM + 0xC00
        rgb65_ptrs = PARAM + 0x1600
        rgb65_data = PARAM + 0x1700

        stock_cmat = (1024, 0, 0, 0, 1024, 0, 0, 0, 1024, 0)
        uc.mem_write(cmat_addr, struct.pack('<10h', *stock_cmat))
        uc.mem_write(PARAM + 0x54, struct.pack('<I', cmat_addr))

        tone_ramp = [int(round(i * 4095 / 204)) for i in range(205)] + [0]
        t_addrs = []
        for s in range(6):
            a = tone_data + s * 412
            uc.mem_write(a, struct.pack('<206H', *tone_ramp))
            t_addrs.append(a)
        uc.mem_write(tone_ptrs, struct.pack('<6I', *t_addrs))
        uc.mem_write(PARAM + 0x5C, struct.pack('<I', tone_ptrs))

        # Default param+0x64: LV alternating65 (0, 64, ..., 4095, 0) for all 6 slots
        lv65 = [min(4095, i * 64) for i in range(65)] + [0]
        r_addrs = []
        for s in range(6):
            a = rgb65_data + s * 132
            uc.mem_write(a, struct.pack('<66H', *lv65))
            r_addrs.append(a)
        uc.mem_write(rgb65_ptrs, struct.pack('<6I', *r_addrs))
        uc.mem_write(PARAM + 0x64, struct.pack('<I', rgb65_ptrs))

        uc.mem_write(y2c_b0, struct.pack('<258H', *([6000] * 257 + [0])))
        uc.mem_write(y2c_ptrs, struct.pack('<4I', 0, 0, y2c_b0, 0))
        uc.mem_write(PARAM + 0x78, struct.pack('<I', y2c_ptrs))

        stock_hsl = (256, 0, 0, 256, 0, 0)
        h_addrs = []
        for s in range(12):
            a = hsl_data + s * 64
            uc.mem_write(a, struct.pack('<32h', *([stock_hsl[s // 2]] * 32)))
            h_addrs.append(a)
        uc.mem_write(hsl_ptrs, struct.pack('<12I', *h_addrs))
        uc.mem_write(PARAM + 0x68, struct.pack('<I', hsl_ptrs))
        return uc, writes

    def _run_mipu(self, uc, lr, inst=0, dual_flag=0):
        uc.mem_write(HANDLE + 4, struct.pack('<I', inst))
        uc.mem_write(PARAM + 0xCC, struct.pack('<I', dual_flag))
        uc.reg_write(UC_ARM_REG_CPSR, 0x30)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, HANDLE)
        uc.reg_write(UC_ARM_REG_R1, PARAM)
        uc.reg_write(UC_ARM_REG_LR, lr)
        uc.emu_start(MIPU_HOOK | 1, lr & ~1)
        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), STACK)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 0)

    def test_still_capture_passes_through_untouched_for_normal_64m_lut(self):
        uc, writes = self._setup_mipu_vm()
        uc.mem_write(MIPU_BUF, _make_mipu_payload(direct_isp=False))
        uc.mem_write(STATE, struct.pack('<I', 1))
        for site in pl.MIPU_STILL_RETURN_SITES:
            self._run_mipu(uc, site, inst=0, dual_flag=0)
        self.assertEqual(writes['cmat'], [])
        self.assertEqual(writes['tone'], [])
        self.assertEqual(writes['y2c'], {})
        self.assertEqual(writes['hsl'], {})

    def test_fast_lut_matches_live_view_writes_for_legacy_and_rgb65(self):
        from copy import deepcopy
        for rgb65 in (False, True):
            uc, writes = self._setup_mipu_vm()
            uc.mem_write(STATE, struct.pack('<I', 1))
            uc.mem_write(MIPU_BUF, _make_mipu_payload(direct_isp=False, rgb65=rgb65))
            for strength, site in enumerate(pl.MIPU_STILL_RETURN_SITES):
                with self.subTest(rgb65=rgb65, strength=strength):
                    uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', strength))
                    uc.mem_write(FAST_STATE, bytes(4))
                    for group in writes.values():
                        group.clear()
                    self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3])
                    self.assertTrue(writes['cmat'] and writes['y2c'] and writes['hsl'])
                    self.assertEqual(len(writes['rgb65' if rgb65 else 'tone']), 6)
                    expected = deepcopy(writes)
                    for group in writes.values():
                        group.clear()
                    self._run_mipu(uc, site)
                    self.assertFalse(any(writes.values()))
                    before = bytes(uc.mem_read(STOCK_SNAP, 2 * pl.STOCK_SNAP_BYTES))
                    uc.mem_write(FAST_STATE, struct.pack('<I', 1))
                    self._run_mipu(uc, site, inst=int(strength in (0, 2)))
                    self.assertEqual(writes, expected)
                    self.assertEqual(bytes(uc.mem_read(STOCK_SNAP, len(before))), before)

    def test_sdr_movie_filters_regular_lut_and_restores_on_partial_frames(self):
        for inst in (0, 1):
            uc, writes = self._setup_mipu_vm(with_tone=bool(inst))
            uc.mem_write(STATE, struct.pack('<I', 5))
            uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', 2))
            uc.mem_write(MIPU_BUF, _make_mipu_payload(False, True))
            uc.mem_write(tm.MOVIE_MODE_RAM, struct.pack('<I', 2))  # stale in photo mode
            snap = STOCK_SNAP + inst * pl.STOCK_SNAP_BYTES
            for k in range(pl.SNAP_INSTANCES):
                uc.mem_write(STOCK_SNAP + k * pl.STOCK_SNAP_BYTES + pl.SNAP_GEN, struct.pack('<I', 7))

            def frame(movie, fast, expected):
                for group in writes.values():
                    group.clear()
                uc.mem_write(tm.SHOOT_MOVIE, bytes([movie]))
                uc.mem_write(FAST_STATE, struct.pack('<I', fast))
                self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3 + inst], inst=inst)
                if expected is None:
                    self.assertFalse(any(writes.values()))
                else:
                    self.assertEqual(writes['rgb65'][0, 0][32], 2048 + expected)
                    self.assertEqual(writes['cmat'][0][0], 1024 + expected // 4)
                self.assertEqual(struct.unpack('<2I', uc.mem_read(snap + pl.SNAP_APPLIED, 8)), (7, 7))

            frame(False, False, 200)
            for off in (0x54, 0x5c, 0x64, 0x68, 0x78):
                uc.mem_write(PARAM + off, bytes(4))
            frame(True, False, 0)      # ordinary LUT: restore stock exactly once
            frame(True, False, None)
            frame(True, True, 200)     # opt in without a slot change
            frame(True, False, 0)
            frame(False, False, 200)   # return to the previously selected look
            self.assertEqual(uc.mem_read(STATE, 4), struct.pack('<I', 5))
            self.assertEqual(uc.mem_read(STATE + pl.ST_STRENGTH, 4), struct.pack('<I', 2))

    def test_video_tone_guard_precedes_all_luts_and_all_live_sites(self):
        for source in ('regular', 'fast', 'direct', 'cloud'):
            uc, writes = self._setup_mipu_vm(with_tone=True, with_cloud=True)
            uc.mem_write(STATE, struct.pack('<I', int(source != 'cloud')))
            uc.mem_write(FAST_STATE, struct.pack('<I', int(source == 'fast')))
            uc.mem_write(NP3_BUF if source == 'cloud' else MIPU_BUF,
                         _make_mipu_payload(source in ('direct', 'cloud'), True))
            uc.mem_write(tm.SHOOT_MOVIE, b'\x01')
            for mode, choice, last in ((2, 0, 0), (2, 1, 0), (2, 2, 0), (1, 2, 0), (2, 0, 2), (2, 0, 0)):
                uc.mem_write(tm.MOVIE_MODE_RAM, struct.pack('<I', mode))
                uc.mem_write(TONE_STATE, struct.pack('<I', choice))
                uc.mem_write(TONE_STATE + tm.LAST_SEL, struct.pack('<I', last))
                for site in pl.MIPU_LV_RETURN_SITES:
                    with self.subTest(source=source, mode=mode, choice=choice, last=last, site=site):
                        for group in writes.values():
                            group.clear()
                        before = bytes(uc.mem_read(STOCK_SNAP, pl.SNAP_AREA_BYTES))
                        self._run_mipu(uc, site)
                        if choice or last:
                            self.assertFalse(any(writes.values()))
                            self.assertEqual(uc.mem_read(STOCK_SNAP, len(before)), before)
                        elif source == 'regular':
                            self.assertFalse(any(writes.values()))
                        else:
                            self.assertEqual(writes['rgb65'][0, 0][32], 2448)

    def test_fast_lut_requires_active_slot_and_valid_preview(self):
        for slot, flags in ((0, hl.MIPU_FLAG_VALID), (1, hl.MIPU_FLAG_RGB65)):
            uc, writes = self._setup_mipu_vm()
            uc.mem_write(STATE, struct.pack('<I', slot))
            uc.mem_write(FAST_STATE, struct.pack('<I', 1))
            uc.mem_write(MIPU_BUF, _make_mipu_payload(False, True))
            uc.mem_write(MIPU_BUF + 4, struct.pack('<I', flags))
            self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[3])
            self.assertFalse(any(writes.values()))

    def test_still_capture_direct_isp_applies_full_strength_without_touching_lv_snap(self):
        uc, writes = self._setup_mipu_vm()
        uc.mem_write(MIPU_BUF, _make_mipu_payload(direct_isp=True))
        uc.mem_write(STATE, struct.pack('<I', 1))
        uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', 0))  # 100%
        # Sentinel pattern in LV stock_snap: still capture must NOT modify any byte of it!
        snap_before = bytes([0x5A] * (2 * pl.STOCK_SNAP_BYTES))
        uc.mem_write(STOCK_SNAP, snap_before)

        # Dual-pipe still MIPU0 (0x100C9B72+5) with [param+0xCC]=1 -> full overlay!
        self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[1], inst=0, dual_flag=1)
        self.assertEqual(bytes(uc.mem_read(STOCK_SNAP, len(snap_before))), snap_before)
        # Full 100% CMAT (no 50% preview mix!)
        self.assertEqual(writes['cmat'], [(1124, -50, -50, 0, 1024, 0, 0, 0, 1024, 0)])
        self.assertEqual(len(writes['tone']), 6)
        # Full 1.00x Y2C (no 0.85x preview trim!): 1536/1024 * 6000 = 9000!
        self.assertEqual(writes['y2c'][(0, 1)][0], 6000)
        self.assertEqual(writes['y2c'][(0, 1)][128], 9000)
        # Full 100% HS01: (320, 32, -32, 320, 16, -8)
        self.assertEqual(writes['hsl'][0][0], 320)
        self.assertEqual(writes['hsl'][2][0], 32)
        self.assertEqual(writes['hsl'][8][0], 16)
        self.assertEqual(writes['hsl'][10][0], -8)

        # Dual-pipe still MIPU1 (0x100C9B88+5) with inst=1 & dual_flag=1 -> cleanly skipped!
        writes['cmat'].clear(); writes['tone'].clear(); writes['y2c'].clear(); writes['hsl'].clear()
        self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[2], inst=1, dual_flag=1)
        self.assertEqual(writes['cmat'], [])
        self.assertEqual(writes['hsl'], {})

        # Live View with Direct-ISP also uses full 100% + 1.00x chroma so LV == Still 1:1!
        uc.mem_write(STOCK_SNAP, bytes(2 * pl.STOCK_SNAP_BYTES))
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 1))
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(writes['cmat'], [(1124, -50, -50, 0, 1024, 0, 0, 0, 1024, 0)])
        self.assertEqual(writes['y2c'][(0, 1)][128], 9000)
        self.assertEqual(writes['hsl'][0][0], 320)

    def test_photo_lut_hook_skips_cpu_lut_and_releases_old_pool_for_direct_isp(self):
        self._check_jpeg_hook(direct=True, fast=False)

    def test_fast_lut_skips_cpu_and_releases_pool_only_with_valid_preview(self):
        self._check_jpeg_hook(direct=False, fast=True)
        self._check_jpeg_hook(direct=False, fast=False)
        self._check_jpeg_hook(direct=False, fast=True, valid=False)

    def _check_jpeg_hook(self, direct, fast, valid=True):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x10000000, 0x01000000)
        uc.mem_map(0x20000000, 0x00080000)
        core = pl.build_core(
            CORE, GET_FN, 0, BITMAP, PALETTE, BANKS, MIPU_BUF,
            CACHE, HDR_BUF, OFF_STR, EMPTY_STR, FONT, HUD_STATE,
            ENSURE, GET_FN, is_card=True, stock_snap=STOCK_SNAP, fast_get=FAST_GET,
        )
        uc.mem_write(CORE, core)
        uc.mem_write(MIPU_BUF, _make_mipu_payload(direct_isp=direct, rgb65=True))
        if not valid:
            uc.mem_write(MIPU_BUF + 4, bytes(4))
        uc.mem_write(FAST_STATE, struct.pack('<I', int(fast)))
        uc.mem_map(pl.MS_CLOCK & ~4095, 4096)
        uc.mem_write(PARAM + pl.INFO_FIELD, struct.pack('<I', HANDLE))
        uc.mem_write(HANDLE + pl.KIND_OFFSET, bytes([pl.KIND_JPEG]))
        # Active slot = 1, holding a stale 64 MiB pool lease (wrapper=0x12345678, pool_idx=3)
        uc.mem_write(STATE + pl.ST_SLOT, struct.pack('<I', 1))
        uc.mem_write(STATE + pl.ST_WRAPPER, struct.pack('<I', 0x12345678))
        uc.mem_write(STATE + pl.ST_TABLE, struct.pack('<I', 0x90000000))
        uc.mem_write(STATE + pl.ST_POOL_IDX, struct.pack('<I', 3))

        events = []

        def ret(val):
            uc.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def hook(u, addr, size, _):
            if addr == STOP:
                u.emu_stop()
            elif addr == GET_FN:
                ret(STATE)
            elif addr == FAST_GET:
                ret(FAST_STATE)
            elif addr == pl.POOL_FREE:
                events.append(('pool_free', u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)))
                ret(0)
            elif addr in (pl.POOL_ALLOC, pl.FS_OPEN):
                events.append(('unexpected', hex(addr)))
                ret(0xFFFFFFFF)

        uc.hook_add(UC_HOOK_CODE, hook)
        uc.reg_write(UC_ARM_REG_CPSR, 0x30)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, PARAM + 0x800)  # null descriptor stops the CPU path after ST_CALLS
        uc.reg_write(UC_ARM_REG_R1, PARAM)
        uc.reg_write(UC_ARM_REG_R2, pl.SITE_MAIN)   # site
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.emu_start((CORE + pl.ENTRY_HOOK) | 1, STOP, count=50000)

        self.assertEqual(uc.reg_read(UC_ARM_REG_SP), STACK)
        if not direct and not (fast and valid):
            self.assertEqual(events, [])
            self.assertEqual(struct.unpack('<I', bytes(uc.mem_read(STATE + pl.ST_CALLS, 4)))[0], 1)
            return
        # Released stale 64 MiB pool lease, never called POOL_ALLOC or FS_OPEN!
        self.assertEqual(events, [('pool_free', 0x12345678, 3)])
        self.assertEqual(struct.unpack('<I', bytes(uc.mem_read(STATE + pl.ST_WRAPPER, 4)))[0], 0)
        self.assertEqual(struct.unpack('<I', bytes(uc.mem_read(STATE + pl.ST_CALLS, 4)))[0], 0)

    def test_rgb65_live_view_alternating65_and_restore_to_off(self):
        uc, writes = self._setup_mipu_vm()
        uc.mem_write(MIPU_BUF, _make_mipu_payload(direct_isp=True, rgb65=True))
        uc.mem_write(STATE, struct.pack('<I', 1))
        uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', 0))  # 100%
        uc.mem_write(STOCK_SNAP, bytes(2 * pl.STOCK_SNAP_BYTES))
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 1))

        # LV call on gen change: restores stock TONE_LUT (never composes MP01 tone!),
        # writes all 6 RGB65 slots (65 entries + 0 pad), and snapshots param+0x64.
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(len(writes['tone']), 6)
        self.assertEqual(writes['tone'][0][2][0], 0)
        self.assertEqual(writes['tone'][0][2][102], 2048)
        self.assertEqual(writes['tone'][0][2][204], 4095)
        self.assertEqual(len(writes['rgb65']), 6)
        r_tbl = writes['rgb65'][(0, 0)]
        g_tbl = writes['rgb65'][(0, 1)]
        b_tbl = writes['rgb65'][(0, 2)]
        self.assertEqual(r_tbl[0], 0)
        self.assertEqual(r_tbl[32], 2048 + 400)
        self.assertEqual(r_tbl[64], 4095)
        self.assertEqual(r_tbl[65], 0)
        self.assertEqual(g_tbl[32], 2048 + 200)
        self.assertEqual(b_tbl[32], 2048 - 200)
        # Steady-state LV frame (SNAP_APPLIED == SNAP_GEN): TONE_LUT is NOT touched at all!
        writes['tone'].clear()
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(writes['tone'], [])
        # Verify SNAP_FLAGS bit 4 (rgb65_ok) is set!
        snap_flags = struct.unpack('<I', bytes(uc.mem_read(STOCK_SNAP + pl.SNAP_FLAGS, 4)))[0]
        self.assertTrue(snap_flags & 0x10)

        # Switch LUT to OFF (slot=0, bump SNAP_GEN): must restore stock linear 0, 64, ..., 4095 on param+0x64!
        writes['rgb65'].clear()
        uc.mem_write(STATE, struct.pack('<I', 0))
        uc.mem_write(MIPU_BUF, struct.pack('<I', 0))
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 2))
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(len(writes['rgb65']), 6)
        self.assertEqual(writes['rgb65'][(0, 0)][32], 2048)
        self.assertEqual(writes['rgb65'][(0, 0)][64], 4095)

    def test_rgb65_invalid_rg01_falls_back_to_mp01_tone(self):
        """Regression (#82): when MP01 sets MIPU_FLAG_RGB65 but RG01 is missing/bad-magic/invalid,
        ov_tone must NOT skip the 17-pt MP01 tone curve (otherwise neither curve is written)."""
        for case, corrupt in (
            ('zero_rg01', lambda b: b[:pl.MIPU_TOTAL_BYTES] + b'\0' * hl.RGB65_BLOCK_BYTES),
            ('bad_magic', lambda b: b[:pl.MIPU_TOTAL_BYTES] + b'XXXX' + b[pl.MIPU_TOTAL_BYTES + 4:]),
            ('not_valid', lambda b: b[:pl.MIPU_TOTAL_BYTES + 4] + b'\0\0\0\0' + b[pl.MIPU_TOTAL_BYTES + 8:]),
        ):
            with self.subTest(case=case):
                uc, writes = self._setup_mipu_vm()
                payload = corrupt(_make_mipu_payload(direct_isp=True, rgb65=True))
                uc.mem_write(MIPU_BUF, payload)
                uc.mem_write(STATE, struct.pack('<I', 1))
                uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', 0))
                uc.mem_write(STOCK_SNAP, bytes(2 * pl.STOCK_SNAP_BYTES))
                uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 1))
                # Still capture path (is_still=1): must write all 6 MP01 tone slots, 0 RGB65 slots.
                self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[1], inst=0, dual_flag=1)
                self.assertEqual(len(writes['tone']), 6)
                self.assertEqual(len(writes['rgb65']), 0)

    def test_rgb65_still_capture_split129_monotonic_and_strength_blend(self):
        uc, writes = self._setup_mipu_vm()
        uc.mem_write(MIPU_BUF, _make_mipu_payload(direct_isp=True, rgb65=True))
        uc.mem_write(STATE, struct.pack('<I', 1))
        uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', 0))  # 100%

        # Populate stock param+0x64 with Still Capture split129 tables:
        #   bank 0 (slots 0,2,4): first66 = 0, 32, ..., 2080
        #   bank 1 (slots 1,3,5): final63 = 2112, 2144, ..., 4095, 0, 0, 0
        first66 = [i * 32 for i in range(66)]
        final63 = [min(4095, (66 + i) * 32) for i in range(63)] + [0, 0, 0]
        rgb65_data = PARAM + 0x1700
        for s in range(6):
            tbl = first66 if (s & 1) == 0 else final63
            uc.mem_write(rgb65_data + s * 132, struct.pack('<66H', *tbl))

        # Poison LV tables but leave the shared publication sequence even (no active writer).
        snap_before = bytes([0xA4] * (2 * pl.STOCK_SNAP_BYTES))
        uc.mem_write(STOCK_SNAP, snap_before)

        self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[1], inst=0, dual_flag=1)
        self.assertEqual(bytes(uc.mem_read(STOCK_SNAP, len(snap_before))), snap_before)
        self.assertEqual(writes['tone'], [])
        self.assertEqual(len(writes['rgb65']), 6)
        b0 = writes['rgb65'][(0, 0)]  # R bank 0 (first66)
        b1 = writes['rgb65'][(1, 0)]  # R bank 1 (final63)
        # Check midpoint interpolation at index 1 (v=32 -> halfway between 0 and 64+400=464 -> 232!)
        self.assertEqual(b0[0], 0)
        self.assertEqual(b0[1], 232)
        self.assertEqual(b0[64], 2048 + 400)
        self.assertEqual(b0[65], 2080 + 400)
        # Seamless boundary across bank 0 -> bank 1: 2080+400=2480 <= 2112+400=2512
        self.assertEqual(b1[0], 2112 + 400)
        self.assertEqual(b1[62], 4095)
        self.assertEqual(b1[63:66], (0, 0, 0))

        # Test 50% strength (ST_STRENGTH = 2): R delta +400 -> +200!
        writes['rgb65'].clear()
        uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', 2))
        self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[1], inst=0, dual_flag=1)
        self.assertEqual(writes['rgb65'][(0, 0)][64], 2048 + 200)
        self.assertEqual(writes['rgb65'][(1, 0)][0], 2112 + 200)

    def test_scan_slots_reads_rg01_block_and_apply_preview_populates_mipu_buf(self):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x10000000, 0x01000000)
        uc.mem_map(0x20000000, 0x00080000)
        uc.mem_map(0xC1800000, 0x00100000)
        core = pl.build_core(
            CORE, GET_FN, 0, BITMAP, PALETTE, BANKS, MIPU_BUF,
            CACHE, HDR_BUF, OFF_STR, EMPTY_STR, FONT, HUD_STATE,
            ENSURE, GET_FN, is_card=True, stock_snap=STOCK_SNAP,
        )
        uc.mem_write(CORE, core)
        uc.mem_write(OFF_STR, b'OFF\0')
        uc.mem_write(EMPTY_STR, b'(Empty)\0')

        # Build a valid 1024-byte RGB65 .YF4 file in memory for slot 1 (LUT01.YF4)
        ys01 = hl.pack_ys01_block(dict(flags=hl.YS01_FLAG_VALID, y2c=[[900 + 10 * i + k for k in range(5)] for i in range(3)]))
        payload = _make_mipu_payload(direct_isp=True, rgb65=True)[:hl.MIPU_TOTAL_BYTES + hl.RGB65_BLOCK_BYTES] + ys01
        yf4 = bytearray(hl.RGB65_FILE_BYTES)
        struct.pack_into('<4I', yf4, 0, hl.YF4_MAGIC, 1, hl.YF4_HEADER_BYTES, 0)
        yf4[48:80] = b'Hidamari_65'.ljust(32, b'\0')
        yf4[hl.MIPU_BLOCK_OFFSET:hl.MIPU_BLOCK_OFFSET + hl.MIPU_TOTAL_BYTES] = payload[:hl.MIPU_TOTAL_BYTES]
        yf4[hl.YF4_HEADER_BYTES:hl.YF4_HEADER_BYTES + hl.RGB65_EXT_BYTES] = payload[hl.MIPU_TOTAL_BYTES:]
        files = {'A:\\Z30\\LUT\\LUT01.YF4': bytes(yf4)}
        fds = {}
        next_fd = [10]

        def ret(val):
            uc.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def hook(u, addr, size, _):
            if addr == STOP:
                u.emu_stop()
            elif addr == pl.CACHE_CLEAN_INVALIDATE or addr == pl.CACHE_CLEAN:
                ret(0)
            elif addr == pl.FS_OPEN:
                p = u.reg_read(UC_ARM_REG_R0)
                name = bytes(u.mem_read(p, 32)).split(b'\0', 1)[0].decode('ascii', 'ignore')
                if name in files:
                    fd = next_fd[0]; next_fd[0] += 1
                    fds[fd] = [files[name], 0]
                    ret(fd)
                else:
                    ret(0xFFFFFFFF)
            elif addr == pl.FS_READ:
                fd, buf, n, got_ptr = (u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1),
                                       u.reg_read(UC_ARM_REG_R2), u.reg_read(UC_ARM_REG_R3))
                data, pos = fds[fd]
                chunk = data[pos:pos + n]
                fds[fd][1] = pos + len(chunk)
                u.mem_write(buf, chunk)
                u.mem_write(got_ptr, struct.pack('<I', len(chunk)))
                ret(0)
            elif addr == pl.FS_CLOSE:
                fds.pop(u.reg_read(UC_ARM_REG_R0), None)
                ret(0)

        uc.hook_add(UC_HOOK_CODE, hook)
        # 1. Call plut_scan_slots(force=1)
        uc.reg_write(UC_ARM_REG_CPSR, 0x30)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, 1)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.emu_start((CORE + pl.ENTRY_SCAN) | 1, STOP, count=200000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 1)
        self.assertEqual(fds, {})

        # 2. Call plut_apply_preview(state=STATE, slot=1, flags=1)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, STATE)
        uc.reg_write(UC_ARM_REG_R1, 1)
        uc.reg_write(UC_ARM_REG_R2, 1)  # UI caller (no sleeps)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.emu_start((CORE + pl.ENTRY_PREVIEW) | 1, STOP, count=50000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 1)

        # Verify all 848 bytes (MP01 + HS01 + RG01 + YS01) landed verbatim in MIPU_BUF!
        got_mipu = bytes(uc.mem_read(MIPU_BUF, hl.MIPU_EXT_TOTAL_BYTES))
        self.assertEqual(got_mipu, payload)

    def test_64m_yf4_uses_rgb65_live_view_header(self):
        import tempfile
        from pathlib import Path
        from z30_extensions import card
        cube = '\n'.join([
            'TITLE "WarmTest"',
            'LUT_3D_SIZE 2',
            '0.0 0.0 0.0', '1.0 0.0 0.0', '0.0 1.0 0.0', '1.0 1.0 0.0',
            '0.0 0.0 1.0', '1.0 0.0 1.0', '0.0 1.0 1.0', '1.0 1.0 1.0',
        ]) + '\n'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / card.LUT_DIR / 'LUT01.YF4'
            res = hl.build_yf4_from_cube_text(cube, out, title='WarmTest')
            self.assertEqual(res['bytes'], hl.YF4_RGB65_FILE_BYTES)
            self.assertEqual(out.stat().st_size, hl.YF4_RGB65_FILE_BYTES)
            self.assertTrue(res['mipu']['flags'] & hl.MIPU_FLAG_RGB65)
            self.assertFalse(res['mipu']['flags'] & hl.MIPU_FLAG_DIRECT_ISP)
            hdr = out.read_bytes()[:hl.RGB65_FILE_BYTES]
            magic, ver, hdr_bytes, pay_bytes = struct.unpack_from('<4I', hdr, 0)
            self.assertEqual((magic, ver, hdr_bytes, pay_bytes),
                             (hl.YF4_MAGIC, 1, hl.RGB65_FILE_BYTES, hl.YF4_PAYLOAD_BYTES))
            self.assertEqual(struct.unpack_from('<I', hdr, hl.MIPU_BLOCK_OFFSET)[0], hl.MIPU_MAGIC)
            self.assertEqual(struct.unpack_from('<I', hdr, hl.YF4_HEADER_BYTES)[0], hl.RGB65_MAGIC)
            # The camera loads DLTP tables only (#82): a 64 MiB file is not valid on the card until converted.
            slots = card.inspect_lut_slots(root)
            self.assertTrue(slots[0]['exists'])
            self.assertFalse(slots[0]['valid'])
            self.assertFalse(slots[0]['isp_only'])
            info = hl.build_dltp_from_yf4(out, out.with_name('LUT02.YF4'))
            self.assertEqual(info['bytes'], hl.DLTP_RGB65_FILE_BYTES)
            dltp = out.with_name('LUT02.YF4').read_bytes()
            self.assertEqual(dltp[hl.MIPU_BLOCK_OFFSET:hl.RGB65_FILE_BYTES], hdr[hl.MIPU_BLOCK_OFFSET:])
            slots = card.inspect_lut_slots(root)
            self.assertTrue(slots[1]['exists'] and slots[1]['valid'])
            self.assertFalse(slots[1]['isp_only'])

    def test_64m_yf4_rgb65_live_view_uses_rg01_and_skips_still_mipu(self):
        """64 MiB .YF4 with MIPU_FLAG_RGB65 (MIPU_FLAG_DIRECT_ISP=0) uses 65-pt RG01 in Live View
        while leaving Still Capture untouched so the 64 MiB CPU 3D LUT handles still photos."""
        uc, writes = self._setup_mipu_vm()
        uc.mem_write(MIPU_BUF, _make_mipu_payload(direct_isp=False, rgb65=True))
        uc.mem_write(STATE, struct.pack('<I', 1))
        uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', 0))
        uc.mem_write(STOCK_SNAP, bytes(2 * pl.STOCK_SNAP_BYTES))
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 1))
        # Live View: must write 65-pt RGB65 slots (not MP01 17-pt tone).
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(len(writes['rgb65']), 6)
        self.assertEqual(writes['rgb65'][(0, 0)][32], 2048 + 400)
        # Still Capture: MIPU_FLAG_DIRECT_ISP is 0, so MIPU hook must NOT overlay Still Capture.
        writes['rgb65'].clear()
        writes['tone'].clear()
        writes['cmat'].clear()
        self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[1], inst=0, dual_flag=1)
        self.assertEqual(writes['rgb65'], {})
        self.assertEqual(writes['tone'], [])
        self.assertEqual(writes['cmat'], [])

    def test_bw_rgb65_fits_hs01_luminance_terms(self):
        """Monochrome LUTs with color-filter luminance response enable HS01 E/F terms while
        preserving pure B&W (y2c=0) and neutral gray axis."""
        from z30_extensions.host import builtin_luts as bl
        cube = bl.read_preset_cube_text('leica-mono')
        size, rows = hl.parse_cube_text(cube)
        g65 = hl.resample_to_65_u16(size, rows)
        mp, hs, rg = hl.compile_grid65_to_rgb65_isp(g65)
        self.assertTrue(mp['flags'] & hl.MIPU_FLAG_BW)
        self.assertEqual(mp['y2c'], [0, 0, 0, 0, 0])
        self.assertEqual(hs['flags'], hl.HSL_FLAG_VALID)
        self.assertTrue(any(e != 0 or f != 0 for _, _, e, f in hs['sectors']))


if __name__ == '__main__':
    unittest.main()
