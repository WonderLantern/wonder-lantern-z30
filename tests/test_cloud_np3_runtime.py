# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline Unicorn ARM Thumb-2 runtime tests for Cloud Color (np3_mipu_buf) and merged MIPU hook."""
import struct
import unittest

from z30_extensions.assembly import assemble
from z30_extensions.features.photo import cloud_np3, photo_lut as pl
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

MIPU_HOOK = 0x20018000
NP3_CORE = 0x2001A000
GET_FN = 0x20017F00
MIPU_BUF = 0x20004000
NP3_MIPU_BUF = 0x20005000
NP3_HDR_BUF = 0x20006000
STATE = 0x20007000
OFF_STR = 0x20008000
EMPTY_STR = 0x20008020
NP3_CACHE = 0x20010000
STOCK_SNAP = 0x20020000
PARAM = 0x20040000
HANDLE = 0x20050000
STOP = 0x20060000
STACK = 0x2007F000


def _mk_curve65(delta):
    out, prev = [], 0
    for i in range(65):
        base = min(4095, i * 64)
        v = max(prev, min(4095, base + delta if 0 < i < 64 else base))
        out.append(v)
        prev = v
    return out


def _make_payload(direct_isp=False, rgb65=False, cmat_diag=1124, y2c_mid=1536,
                  tone_mid_lift=0, rg_delta=(400, 200, -200)):
    flags = hl.MIPU_FLAG_VALID | (hl.MIPU_FLAG_DIRECT_ISP if direct_isp else 0) | (hl.MIPU_FLAG_RGB65 if rgb65 else 0)
    off = (1024 - cmat_diag) // 2
    tone = [min(4095, i * 256 + (tone_mid_lift if 0 < i < 16 else 0)) for i in range(17)]
    mp01 = hl.pack_mipu_block(dict(
        flags=flags,
        cmat=[cmat_diag, off, off, 0, 1024, 0, 0, 0, 1024],
        tone_r=tone,
        tone_g=tone,
        tone_b=tone,
        y2c=[1024, 1024, y2c_mid, 1024, 1024],
    ))
    hs01 = hl.pack_hs01_block(dict(flags=hl.HSL_FLAG_VALID, sectors=[(320, 32, 16, -8)] * 32))
    if not rgb65:
        return mp01 + hs01 + b'\0' * hl.RGB65_BLOCK_BYTES
    rg01 = hl.pack_rg01_block(dict(
        flags=hl.RGB65_FLAG_VALID,
        rgb_r=_mk_curve65(rg_delta[0]),
        rgb_g=_mk_curve65(rg_delta[1]),
        rgb_b=_mk_curve65(rg_delta[2]),
    ))
    return mp01 + hs01 + rg01


def _make_yf4_bytes(title, payload, size=hl.RGB65_FILE_BYTES):
    buf = bytearray(size)
    struct.pack_into('<4I', buf, 0, hl.YF4_MAGIC, 1, hl.YF4_HEADER_BYTES, 0)
    buf[48:80] = title.encode('ascii')[:31].ljust(32, b'\0')
    buf[hl.MIPU_BLOCK_OFFSET:hl.MIPU_BLOCK_OFFSET + hl.MIPU_TOTAL_BYTES] = payload[:hl.MIPU_TOTAL_BYTES]
    if size >= hl.YF4_HEADER_BYTES + hl.RGB65_BLOCK_BYTES:
        buf[hl.YF4_HEADER_BYTES:hl.YF4_HEADER_BYTES + hl.RGB65_BLOCK_BYTES] = payload[hl.MIPU_TOTAL_BYTES:]
    return bytes(buf)


@unittest.skipUnless(Uc, 'needs unicorn')
class CloudNp3RuntimeTest(unittest.TestCase):
    def _setup_mipu_vm(self):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x100C0000, 0x00070000)
        uc.mem_map(0x20000000, 0x00080000)
        uc.mem_write(
            MIPU_HOOK,
            assemble(
                pl._mipu_hook_asm(GET_FN, 0, MIPU_BUF, STOCK_SNAP, np3_mipu_buf=NP3_MIPU_BUF),
                MIPU_HOOK,
                pl.MIPU_HOOK_BYTES,
            ),
        )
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

        cmat_addr = PARAM + 0x100
        y2c_ptrs = PARAM + 0x200
        y2c_b0 = PARAM + 0x300
        hsl_ptrs = PARAM + 0x600
        hsl_data = PARAM + 0x700
        tone_ptrs = PARAM + 0xB00
        tone_data = PARAM + 0xC00
        rgb65_ptrs = PARAM + 0x1600
        rgb65_data = PARAM + 0x1700

        uc.mem_write(cmat_addr, struct.pack('<10h', 1024, 0, 0, 0, 1024, 0, 0, 0, 1024, 0))
        uc.mem_write(PARAM + 0x54, struct.pack('<I', cmat_addr))

        tone_ramp = [int(round(i * 4095 / 204)) for i in range(205)] + [0]
        t_addrs = []
        for s in range(6):
            a = tone_data + s * 412
            uc.mem_write(a, struct.pack('<206H', *tone_ramp))
            t_addrs.append(a)
        uc.mem_write(tone_ptrs, struct.pack('<6I', *t_addrs))
        uc.mem_write(PARAM + 0x5C, struct.pack('<I', tone_ptrs))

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

    @staticmethod
    def _clear_writes(writes):
        writes['cmat'].clear()
        writes['tone'].clear()
        writes['rgb65'].clear()
        writes['y2c'].clear()
        writes['hsl'].clear()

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

    def test_switch_cloud_recipe_inside_first_bank(self):
        uc, writes = self._setup_mipu_vm()
        uc.mem_write(STATE + pl.ST_SLOT, bytes(4))
        uc.mem_write(NP3_MIPU_BUF, _make_payload(True, True, rg_delta=(600, 300, -300)))
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 1))

        def switch(u, addr, size, _):
            if len(writes['rgb65']) == 1:
                u.mem_write(STOCK_SNAP + pl.SNAP_SEQ, struct.pack('<I', 1))
                u.mem_write(NP3_MIPU_BUF, _make_payload(True, True, rg_delta=(100, 50, -50)))
                u.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 2))
                u.mem_write(STOCK_SNAP + pl.SNAP_SEQ, struct.pack('<I', 2))

        handle = uc.hook_add(UC_HOOK_CODE, switch, begin=pl.MIPU_WRITE_RGB65, end=pl.MIPU_WRITE_RGB65)
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3])
        uc.hook_del(handle)
        self.assertEqual([writes['rgb65'][(i, 0)][32] for i in (0, 1)], [2648, 2648])
        self.assertEqual(uc.mem_read(STOCK_SNAP + pl.SNAP_APPLIED, 4), struct.pack('<I', 1))
        self.assertEqual(uc.mem_read(STOCK_SNAP + pl.SNAP_GEN, 4), struct.pack('<I', 2))
        self._clear_writes(writes)
        uc.mem_write(PARAM + 0x64, bytes(4))
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3])
        self.assertEqual([writes['rgb65'][(i, 0)][32] for i in (0, 1)], [2148, 2148])
        self.assertEqual(uc.mem_read(STOCK_SNAP + pl.SNAP_APPLIED, 4), struct.pack('<I', 2))

    def test_first_still_during_publish_and_without_rgb_tables(self):
        uc, writes = self._setup_mipu_vm()
        uc.mem_write(STATE + pl.ST_SLOT, bytes(4))
        uc.mem_write(NP3_MIPU_BUF, _make_payload(True, True))
        uc.mem_write(STOCK_SNAP + pl.SNAP_SEQ, struct.pack('<I', 1))
        self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[1])
        self.assertFalse(any(writes.values()))
        uc.mem_write(STOCK_SNAP + pl.SNAP_SEQ, struct.pack('<I', 2))
        uc.mem_write(PARAM + 0x64, bytes(4))
        self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[1])
        self.assertEqual(len(writes['tone']), 6)
        self.assertFalse(writes['rgb65'])

    def test_cloud_color_vs_photo_lut_switching_and_restore(self):
        uc, writes = self._setup_mipu_vm()
        lut_payload = _make_payload(direct_isp=False, rgb65=True, cmat_diag=1124, y2c_mid=1536, rg_delta=(400, 200, -200))
        np3_payload = _make_payload(direct_isp=True, rgb65=True, cmat_diag=1224, y2c_mid=2048, rg_delta=(600, 300, -300))

        # 1. A stale Cloud Color buffer while a 64 MiB Photo LUT (ST_SLOT=1) is chosen (they are
        #    exclusive): Live View selects MIPU_BUF, and Still Capture never stacks NP3_MIPU_BUF.
        uc.mem_write(MIPU_BUF, lut_payload)
        uc.mem_write(NP3_MIPU_BUF, np3_payload)
        uc.mem_write(STATE + pl.ST_SLOT, struct.pack('<I', 1))
        uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', 0))
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 1))

        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(writes['cmat'], [(1124, -50, -50, 0, 1024, 0, 0, 0, 1024, 0)])
        self.assertEqual(writes['rgb65'][(0, 0)][32], 2048 + 400)
        self.assertEqual(writes['y2c'][(0, 1)][128], 9000)

        # Sentinel pattern in LV stock_snap: Still Capture must NOT mutate it, and applies nothing.
        self._clear_writes(writes)
        snap_before = bytes(uc.mem_read(STOCK_SNAP, 2 * pl.STOCK_SNAP_BYTES))
        self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[1], inst=0, dual_flag=1)
        self.assertEqual(bytes(uc.mem_read(STOCK_SNAP, len(snap_before))), snap_before)
        self.assertEqual(writes['cmat'], [])
        self.assertEqual(writes['rgb65'], {})

        # Same with a LUT slot whose preview is not loaded (invalid MIPU_BUF): Live View
        # does not fall through to Cloud Color either.
        self._clear_writes(writes)
        uc.mem_write(MIPU_BUF, b'\0' * 8)
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 5))
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertNotIn((1224, -100, -100, 0, 1024, 0, 0, 0, 1024, 0), writes['cmat'])

        # 2. Photo LUT OFF (ST_SLOT=0), Cloud Color active: both LV (r3=2) and Still (r3=3) apply NP3_MIPU_BUF.
        self._clear_writes(writes)
        uc.mem_write(STATE + pl.ST_SLOT, struct.pack('<I', 0))
        uc.mem_write(MIPU_BUF, b'\0' * 8)
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 2))

        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(writes['cmat'], [(1224, -100, -100, 0, 1024, 0, 0, 0, 1024, 0)])
        self.assertEqual(writes['rgb65'][(0, 0)][32], 2048 + 600)
        self.assertEqual(writes['y2c'][(0, 1)][128], 12000)
        self.assertEqual(struct.unpack('<I', bytes(uc.mem_read(STOCK_SNAP + pl.SNAP_APPLIED, 4)))[0], 2)

        self._clear_writes(writes)
        snap_before = bytes(uc.mem_read(STOCK_SNAP, 2 * pl.STOCK_SNAP_BYTES))
        self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(bytes(uc.mem_read(STOCK_SNAP, len(snap_before))), snap_before)
        self.assertEqual(writes['cmat'], [(1224, -100, -100, 0, 1024, 0, 0, 0, 1024, 0)])
        self.assertEqual(writes['rgb65'][(0, 0)][32], 2048 + 600)

        # 3. Cloud Color cleared while Photo LUT OFF: LV restores stock tables via plut_restore_stock.
        self._clear_writes(writes)
        uc.mem_write(NP3_MIPU_BUF, b'\0' * 8)
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 3))
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(writes['cmat'], [(1024, 0, 0, 0, 1024, 0, 0, 0, 1024, 0)])
        self.assertEqual(len(writes['tone']), 6)
        self.assertEqual(writes['y2c'][(0, 1)][128], 6000)
        self.assertEqual(writes['rgb65'][(0, 0)][32], 2048)
        self.assertEqual(writes['hsl'][0][0], 256)
        self.assertEqual(struct.unpack('<I', bytes(uc.mem_read(STOCK_SNAP + pl.SNAP_APPLIED, 4)))[0], 3)

    def test_64m_rgb65_full_strength_preview_and_untouched_still(self):
        uc, writes = self._setup_mipu_vm()
        uc.mem_write(MIPU_BUF, _make_payload(direct_isp=False, rgb65=True, cmat_diag=1124, y2c_mid=1536, rg_delta=(400, 200, -200)))
        uc.mem_write(NP3_MIPU_BUF, b'\0' * 8)
        uc.mem_write(STATE + pl.ST_SLOT, struct.pack('<I', 1))
        uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', 0))
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 1))

        # LV applies 65-pt RG01 + full-strength CMAT, 1.00x Y2C, and HS01 (restoring stock TONE_LUT on gen change).
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(writes['cmat'], [(1124, -50, -50, 0, 1024, 0, 0, 0, 1024, 0)])
        self.assertEqual(len(writes['rgb65']), 6)
        self.assertEqual(writes['rgb65'][(0, 0)][32], 2048 + 400)
        self.assertEqual(writes['rgb65'][(0, 1)][32], 2048 + 200)
        self.assertEqual(writes['rgb65'][(0, 2)][32], 2048 - 200)
        self.assertEqual(writes['y2c'][(0, 1)][128], 9000)
        self.assertEqual(writes['hsl'][0][0], 320)
        self.assertEqual(writes['tone'][0][2][102], 2048)

        # Still Capture passes straight through untouched (0 MIPU writes across all return sites).
        self._clear_writes(writes)
        for site in pl.MIPU_STILL_RETURN_SITES:
            self._run_mipu(uc, site, inst=0, dual_flag=0)
        self.assertEqual(writes['cmat'], [])
        self.assertEqual(writes['tone'], [])
        self.assertEqual(writes['rgb65'], {})
        self.assertEqual(writes['y2c'], {})
        self.assertEqual(writes['hsl'], {})

    def test_legacy_512b_header_blend_preview_and_untouched_still(self):
        uc, writes = self._setup_mipu_vm()
        uc.mem_write(
            MIPU_BUF,
            _make_payload(direct_isp=False, rgb65=False, cmat_diag=1124, y2c_mid=1536, tone_mid_lift=400),
        )
        uc.mem_write(NP3_MIPU_BUF, b'\0' * 8)
        uc.mem_write(STATE + pl.ST_SLOT, struct.pack('<I', 1))
        uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', 0))
        uc.mem_write(STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 1))

        # LV applies blended CMAT (PREVIEW_MIX_QUARTERS=2 -> w=2/4), 17-pt MP01 tone, trimmed Y2C (870/1024), skips RG01.
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(writes['cmat'], [(1074, -25, -25, 0, 1024, 0, 0, 0, 1024, 0)])
        self.assertEqual(len(writes['tone']), 6)
        self.assertGreater(writes['tone'][0][2][102], 2048)
        # trimmed = (1536*870 + 512)>>10 = 1305; blended = (1305*2 + 2048 + 2)>>2 = 1165; 1165*6000>>10 = 6826.
        self.assertEqual(writes['y2c'][(0, 1)][128], 6826)
        # On gen change, rgb65_no restores stock linear lv65 (never writes custom RG01); steady-state skips RGB65.
        lv65 = tuple(min(4095, i * 64) for i in range(65)) + (0,)
        self.assertEqual(writes['rgb65'][(0, 0)], lv65)
        self._clear_writes(writes)
        self._run_mipu(uc, pl.MIPU_LV_RETURN_SITES[3], inst=0, dual_flag=0)
        self.assertEqual(writes['rgb65'], {})

        # Still Capture passes straight through untouched.
        self._clear_writes(writes)
        for site in pl.MIPU_STILL_RETURN_SITES:
            self._run_mipu(uc, site, inst=0, dual_flag=0)
        self.assertEqual(writes['cmat'], [])
        self.assertEqual(writes['tone'], [])
        self.assertEqual(writes['rgb65'], {})
        self.assertEqual(writes['y2c'], {})
        self.assertEqual(writes['hsl'], {})

    def test_cloud_np3_scan_slots_and_apply_preview(self):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x10000000, 0x01000000)
        uc.mem_map(0x20000000, 0x00080000)
        uc.mem_map(0xC1800000, 0x00100000)
        uc.mem_map(0xC2300000, 0x00100000)
        uc.mem_write(
            NP3_CORE,
            assemble(
                cloud_np3._np3_core_asm(NP3_CACHE, NP3_HDR_BUF, NP3_MIPU_BUF, OFF_STR, EMPTY_STR, STOCK_SNAP),
                NP3_CORE,
                cloud_np3.NP3_CORE_BYTES,
            ),
        )
        uc.mem_write(OFF_STR, b'OFF\0')
        uc.mem_write(EMPTY_STR, b'(Empty)\0')
        uc.mem_write(pl.VG_UI_PHASE, b'\x01')
        uc.mem_write(pl.VG_VIEW_KIND, b'\x00')

        valid_rgb65_payload = _make_payload(direct_isp=True, rgb65=True, cmat_diag=1224, y2c_mid=1536)
        trunc_512_payload = _make_payload(direct_isp=True, rgb65=True)
        legacy_512_payload = _make_payload(direct_isp=True, rgb65=False)
        corrupt_1024 = bytearray(_make_yf4_bytes('CorruptRG', valid_rgb65_payload, size=1024))
        corrupt_1024[512:516] = b'\0\0\0\0'

        files = {
            'A:\\Z30\\NP3\\B01.YF4': _make_yf4_bytes('CanonRGB65', valid_rgb65_payload, size=1024),
            'A:\\Z30\\NP3\\B02.YF4': _make_yf4_bytes('Trunc512', trunc_512_payload, size=512),
            'A:\\Z30\\NP3\\B03.YF4': bytes(corrupt_1024),
            'A:\\Z30\\NP3\\B4.YF4': _make_yf4_bytes('LegacyB4', legacy_512_payload, size=512),
        }
        for slot, offset in ((5, hl.MIPU_BLOCK_OFFSET + 4), (6, hl.YF4_HEADER_BYTES + 4)):
            bad = bytearray(_make_yf4_bytes('BadFlags', valid_rgb65_payload))
            bad[offset] &= ~1
            files[f'A:\\Z30\\NP3\\B{slot:02d}.YF4'] = bytes(bad)
        fds = {}
        next_fd = [10]
        prop_val = [3]  # Start at Vivid=3 so np3_apply_preview must force Standard=1

        def sequence():
            return struct.unpack('<I', uc.mem_read(STOCK_SNAP + pl.SNAP_SEQ, 4))[0]

        def ret(val):
            uc.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def hook(u, addr, size, _):
            if addr in (pl.PROP_SET, pl.PROP_GET, pl.FS_OPEN, pl.FS_READ, pl.RTOS_SLEEP):
                self.assertEqual(sequence() & 1, 0)
            if addr == STOP:
                u.emu_stop()
            elif addr in (pl.CACHE_CLEAN_INVALIDATE, pl.CACHE_CLEAN, pl.RTOS_SLEEP):
                ret(0)
            elif addr == pl.PROP_GET:
                ret(prop_val[0])
            elif addr == pl.PROP_SET:
                if u.reg_read(UC_ARM_REG_R0) == pl.PICTURE_CONTROL_KEY:
                    prop_val[0] = u.reg_read(UC_ARM_REG_R1)
                ret(0)
            elif addr == pl.FS_OPEN:
                p = u.reg_read(UC_ARM_REG_R0)
                name = bytes(u.mem_read(p, 32)).split(b'\0', 1)[0].decode('ascii', 'ignore')
                if name in files:
                    fd = next_fd[0]
                    next_fd[0] += 1
                    fds[fd] = [files[name], 0]
                    ret(fd)
                else:
                    ret(0xFFFFFFFF)
            elif addr == pl.FS_READ:
                fd, buf, n, got_ptr = (
                    u.reg_read(UC_ARM_REG_R0),
                    u.reg_read(UC_ARM_REG_R1),
                    u.reg_read(UC_ARM_REG_R2),
                    u.reg_read(UC_ARM_REG_R3),
                )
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

        # 1. np3_scan_slots(force=1): accepts B01.YF4 and legacy B4.YF4, rejects Trunc512 and CorruptRG.
        uc.reg_write(UC_ARM_REG_CPSR, 0x30)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, 1)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.emu_start((NP3_CORE + 0) | 1, STOP, count=200000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 2)
        self.assertEqual(fds, {})

        # 2. Rejected slot 2 cannot be applied.
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, STATE)
        uc.reg_write(UC_ARM_REG_R1, 2)
        uc.reg_write(UC_ARM_REG_R2, 1)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.emu_start((NP3_CORE + 4) | 1, STOP, count=50000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 0)

        # 3. Valid slot 1 loads MP01+HS01+RG01 into NP3_MIPU_BUF (YS01 stays empty) and forces Standard=1.
        self.assertEqual(sequence(), 0)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, STATE)
        uc.reg_write(UC_ARM_REG_R1, 1)
        uc.reg_write(UC_ARM_REG_R2, 1)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.emu_start((NP3_CORE + 4) | 1, STOP, count=50000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 1)
        self.assertEqual(bytes(uc.mem_read(NP3_MIPU_BUF, hl.MIPU_EXT_TOTAL_BYTES)),
                         valid_rgb65_payload.ljust(hl.MIPU_EXT_TOTAL_BYTES, b'\0'))
        self.assertEqual(prop_val[0], 1)

        # 4. Slot 0 (OFF) clears NP3_MIPU_BUF magic.
        self.assertEqual(sequence(), 2)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, STATE)
        uc.reg_write(UC_ARM_REG_R1, 0)
        uc.reg_write(UC_ARM_REG_R2, 1)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.emu_start((NP3_CORE + 4) | 1, STOP, count=50000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 1)
        self.assertEqual(prop_val[0], 3)  # original Vivid restored
        self.assertEqual(sequence(), 4)
        self.assertEqual(struct.unpack('<I', bytes(uc.mem_read(NP3_MIPU_BUF, 4)))[0], 0)


if __name__ == '__main__':
    unittest.main()
