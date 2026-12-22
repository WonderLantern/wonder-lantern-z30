# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Tests for Nikon NP3 parsing/evaluation and 512 B lightweight ISP-only (.YF4) direct mode."""
from pathlib import Path
import struct
import tempfile
import unittest

from z30_extensions import card, gui
from z30_extensions.assembly import assemble
from z30_extensions.features.photo import photo_lut as pl
from z30_extensions.host import np3, np3_basis, photo_lut as host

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


def _tlv(tag, payload):
    return struct.pack('>II', tag, len(payload)) + payload


def _make_np3(*, version='0310', name='FilmTest', base_id=32, curve=None,
              fc_contrast=20, fc_saturation=-15, blender_red=(15, 25, -10),
              grading_sh=(210, 40, -10), monochrome=False, note=''):
    parts = [np3.NP3_MAGIC]
    parts.append(_tlv(np3.TAG_VERSION, version.encode('ascii')))
    parts.append(_tlv(np3.TAG_NAME, name.encode('ascii')[:20].ljust(20, b'\x00')))
    parts.append(_tlv(np3.TAG_BASE, struct.pack('>H', 1613 if monochrome else base_id)))
    parts.append(_tlv(0x00000600, bytes([128 + 8, 0x04])))   # sharpening = +8
    parts.append(_tlv(0x00000700, bytes([128 - 4, 0x04])))   # clarity = -4
    parts.append(_tlv(0x00001600, bytes([128 + 2, 0x04])))   # mid_range_sharpening = +2
    if version == '0310':
        parts.append(_tlv(0x00001900, bytes([128 + fc_contrast, 0x01])))
        parts.append(_tlv(0x00001E00, bytes([128 + fc_saturation, 0x01])))
        bl = bytearray([128] * 24 + [1, 1, 1, 0])
        bl[0], bl[1], bl[2] = 128 + blender_red[0], 128 + blender_red[1], 128 + blender_red[2]
        parts.append(_tlv(0x00001F00, bytes(bl)))
        gr = bytearray([0, 0, 128, 128] * 3 + [0x80, 0x80, 0x80, 0x80, 128 + 60, 0, 128 - 20, 0])
        h, ch, br = grading_sh
        gr[0] = (h >> 8) & 0x0F
        gr[1] = h & 0xFF
        gr[2] = 128 + ch
        gr[3] = 128 + br
        parts.append(_tlv(0x00002000, bytes(gr)))
    if curve is not None:
        assert len(curve) == 257
        hdr = b'I0' + bytes(62)
        body = struct.pack('>257H', *curve)
        parts.append(_tlv(np3.TAG_CURVE, hdr + body))
    if note:
        parts.append(_tlv(np3.TAG_NOTE, note.encode('utf-8') + b'\x00'))
    parts.append(b'\x00\x00\x00\x00')
    return b''.join(parts)


class Np3HostTest(unittest.TestCase):
    def test_parse_0310_with_non_zero_black_and_non_monotonic_curve(self):
        # Lifted black point (2000) and a tiny -4 dip at index 100
        curve = [min(32767, 2000 + int(i * 30000 / 256)) for i in range(257)]
        curve[100] = curve[99] - 4
        raw = _make_np3(version='0310', name='LiftedFilm', curve=curve, note='Test note')
        rec = np3.parse_np3_bytes(raw)
        self.assertEqual(rec['version'], '0310')
        self.assertEqual(rec['name'], 'LiftedFilm')
        self.assertEqual(rec['base_name'], 'Flexible (Standard)')
        self.assertEqual(rec['params']['sharpening'], 8)
        self.assertEqual(rec['params']['clarity'], -4)
        self.assertEqual(rec['params']['mid_range_sharpening'], 2)
        self.assertEqual(rec['params']['fc_contrast'], 20)
        self.assertEqual(rec['params']['fc_saturation'], -15)
        self.assertAlmostEqual(rec['tone_curve'][0], 2000 / 32767.0, places=5)
        self.assertLess(rec['tone_curve'][100], rec['tone_curve'][99])
        self.assertEqual(rec['author_note'], 'Test note')

    def test_build_512b_isp_yf4_and_card_inspect(self):
        curve = [min(32767, 1600 + int(i * 29500 / 256)) for i in range(257)]
        raw = _make_np3(name='WarmNP3', curve=curve)
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            np3_path = td / 'warm.NP3'
            np3_path.write_bytes(raw)
            out = td / 'Z30' / 'LUT' / 'LUT01.YF4'
            res = host.build_yf4_from_np3(np3_path, out)
            self.assertEqual(res['bytes'], host.RGB65_FILE_BYTES)
            self.assertTrue(res['isp_only'])
            self.assertTrue(res['mipu']['flags'] & host.MIPU_FLAG_DIRECT_ISP)
            self.assertTrue(res['mipu']['flags'] & host.MIPU_FLAG_RGB65)
            self.assertEqual(out.stat().st_size, 1024)

            slots = card.inspect_lut_slots(td)
            self.assertTrue(slots[0]['exists'])
            self.assertTrue(slots[0]['valid'])
            self.assertTrue(slots[0]['isp_only'])
            self.assertEqual(slots[0]['title'], 'WarmNP3')

            # GUI API inspect_cube + convert_lut for .NP3
            api = gui.Api()
            insp = api.inspect_cube(str(np3_path))
            self.assertTrue(insp['ok'])
            self.assertEqual(insp['kind'], 'np3')
            self.assertEqual(insp['base_name'], 'Flexible (Standard)')
            conv = api.convert_lut(str(np3_path), str(td), 2)
            self.assertTrue(conv['ok'])
            self.assertTrue(conv['isp_only'])
            self.assertEqual(conv['bytes'], 1024)
            self.assertEqual(res['compiler'], 'flexible_basis')

    def test_flexible_basis_identity_is_exact(self):
        raw = _make_np3(
            name='ZeroFC', fc_contrast=0, fc_saturation=0,
            blender_red=(0, 0, 0), grading_sh=(0, 0, 0),
        )
        rec = np3.parse_np3_bytes(raw)
        self.assertTrue(np3_basis.can_compile_flexible_basis(rec))
        mp, hs, rg = np3_basis.compile_np3_flexible_to_isp(rec)
        self.assertEqual(mp['cmat'], [1024, 0, 0, 0, 1024, 0, 0, 0, 1024])
        self.assertEqual(mp['y2c'], [1024, 1024, 1024, 1024, 1024])
        self.assertEqual(hs['sectors'], [(256, 0, 0, 0)] * 32)
        expected_rg = [4095 if i == 64 else i * 64 for i in range(65)]
        self.assertEqual(rg['rgb_r'], expected_rg)
        self.assertEqual(rg['rgb_g'], expected_rg)
        self.assertEqual(rg['rgb_b'], expected_rg)

    def test_flexible_basis_bw_and_luma_only_modes(self):
        # Master B&W (fc_saturation = -100) sets MIPU_FLAG_BW and zeroes Y2C
        raw_bw = _make_np3(name='MasterBW', fc_contrast=10, fc_saturation=-100, blender_red=(0, 0, 0), grading_sh=(0, 0, 0))
        mp, hs, rg = np3_basis.compile_np3_flexible_to_isp(np3.parse_np3_bytes(raw_bw))
        self.assertTrue(mp['flags'] & host.MIPU_FLAG_BW)
        self.assertEqual(mp['y2c'], [0, 0, 0, 0, 0])

        # 8-band luma-only B&W (all 8 Color Blender saturations = -100, Red brightness = +60)
        rec = np3.parse_np3_bytes(_make_np3(name='MixerBW', fc_contrast=0, fc_saturation=0, blender_red=(0, -100, 60), grading_sh=(0, 0, 0)))
        for row in rec['color_blender']:
            row['chroma'] = -100
        mp2, hs2, _ = np3_basis.compile_np3_flexible_to_isp(rec)
        self.assertFalse(mp2['flags'] & host.MIPU_FLAG_BW)
        self.assertTrue(all(a == 0 and b == 0 for a, b, _, _ in hs2['sectors']))
        self.assertTrue(any(e != 0 or f != 0 for _, _, e, f in hs2['sectors']))

    def test_flexible_basis_lifted_curve_and_0300_fallback(self):
        curve = [min(32767, 2824 + int(i * (32767 - 2824) / 256)) for i in range(257)]
        raw = _make_np3(name='LiftedToe', curve=curve, fc_contrast=0, fc_saturation=0, blender_red=(0, 0, 0), grading_sh=(0, 0, 0))
        _, _, rg = np3_basis.compile_np3_flexible_to_isp(np3.parse_np3_bytes(raw))
        expected_blk = (2824 * 4095 + 16383) // 32767
        self.assertEqual(rg['rgb_r'][0], expected_blk)
        self.assertEqual(rg['rgb_g'][0], expected_blk)
        self.assertEqual(rg['rgb_b'][0], expected_blk)
        for ch in ('rgb_r', 'rgb_g', 'rgb_b'):
            self.assertEqual(rg[ch], sorted(rg[ch]))

        # Legacy 0300 recipe falls back to grid65_lm
        raw_0300 = _make_np3(version='0300', name='Legacy0300', base_id=195)
        rec_0300 = np3.parse_np3_bytes(raw_0300)
        self.assertFalse(np3_basis.can_compile_flexible_basis(rec_0300))
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / 'leg.NP3'
            p.write_bytes(raw_0300)
            res = host.build_yf4_from_np3(p, Path(td) / 'LUT01.YF4')
            self.assertEqual(res['compiler'], 'grid65_lm')
            self.assertEqual(res['bytes'], host.RGB65_FILE_BYTES)


@unittest.skipUnless(Uc, 'needs unicorn')
class DirectIspFirmwareUnicornTest(unittest.TestCase):
    def _build_mipu_vm(self, direct=True, strength=0, slot=1, dual_slave=False):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x10000000, 0x01000000)
        uc.mem_map(0x20000000, 0x40000)

        HOOK = 0x20000000
        MIPU = 0x20004000
        SNAP = 0x20005000
        STATE = 0x20008000
        GET_FN = 0x20009000
        HANDLE = 0x2000A000
        PARAM = 0x2000A100
        STOCK_DATA = 0x2000B000
        STOP = 0x2000F000
        STACK = 0x2003F000

        code = assemble(pl._mipu_hook_asm(GET_FN, 0, MIPU, SNAP), HOOK, pl.MIPU_HOOK_BYTES)
        uc.mem_write(HOOK, code)
        uc.mem_write(STATE + pl.ST_SLOT, struct.pack('<I', slot))
        uc.mem_write(STATE + pl.ST_STRENGTH, struct.pack('<I', strength))

        # Populate a realistic MP01 + HS01 block in MIPU_BUF
        flags = host.MIPU_FLAG_VALID | (host.MIPU_FLAG_DIRECT_ISP if direct else 0)
        mp01 = host.pack_mipu_block(dict(
            flags=flags,
            cmat=[1100, -38, -38, -20, 1064, -20, -30, -30, 1084],
            tone_r=[int(k * 4096 / 16) for k in range(17)],
            tone_g=[int(k * 4096 / 16) for k in range(17)],
            tone_b=[int(k * 4096 / 16) for k in range(17)],
            y2c=[1100, 1150, 1200, 1150, 1100],
        ))
        hs01 = host.pack_hs01_block(dict(
            flags=host.HSL_FLAG_VALID,
            sectors=[(280, 16, 4, -4)] * host.HSL_SECTORS,
        ))
        uc.mem_write(MIPU, mp01 + hs01)

        # Populate stock still-capture param_struct (CMAT, TONE, Y2C, HSL)
        cmat_addr = STOCK_DATA
        uc.mem_write(cmat_addr, struct.pack('<10h', 1024, 0, 0, 0, 1024, 0, 0, 0, 1024, 0))
        tone_tbl = STOCK_DATA + 0x100
        tone_data = STOCK_DATA + 0x200
        uc.mem_write(tone_data, struct.pack('<206H', *[min(4095, i * 20) for i in range(205)], 0))
        uc.mem_write(tone_tbl, struct.pack('<6I', tone_data, 0, 0, 0, 0, 0))
        y2c_tbl = STOCK_DATA + 0x600
        y2c_data = STOCK_DATA + 0x700
        uc.mem_write(y2c_data, struct.pack('<258H', *([1024] * 257), 0))
        uc.mem_write(y2c_tbl, struct.pack('<4I', 0, 0, y2c_data, 0))
        hsl_tbl = STOCK_DATA + 0xB00
        hsl_ptrs = []
        for s in range(12):
            addr = STOCK_DATA + 0xC00 + s * 64
            val = 256 if s in (0, 1, 6, 7) else 0
            uc.mem_write(addr, struct.pack('<32h', *([val] * 32)))
            hsl_ptrs.append(addr)
        uc.mem_write(hsl_tbl, struct.pack('<12I', *hsl_ptrs))

        uc.mem_write(HANDLE, struct.pack('<2I', 0, 1 if dual_slave else 0))
        uc.mem_write(PARAM + 0x54, struct.pack('<I', cmat_addr))
        uc.mem_write(PARAM + 0x5C, struct.pack('<I', tone_tbl))
        uc.mem_write(PARAM + 0x68, struct.pack('<I', hsl_tbl))
        uc.mem_write(PARAM + 0x78, struct.pack('<I', y2c_tbl))
        uc.mem_write(PARAM + 0xCC, struct.pack('<I', 1 if dual_slave else 0))

        writes = dict(cmat=[], tone=0, y2c=0, hsl=0)

        def ret(val=0):
            uc.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def on_code(u, addr, size, _):
            if addr == STOP:
                u.emu_stop()
            elif addr == GET_FN:
                ret(STATE)
            elif addr == pl.MIPU_APPLY_RESUME:
                # Stock MIPU_APPLY returns 0; pop the 6 regs pushed by mipu_call_stock
                sp = u.reg_read(UC_ARM_REG_SP)
                regs = struct.unpack('<6I', u.mem_read(sp, 24))
                u.reg_write(UC_ARM_REG_SP, sp + 24)
                u.reg_write(UC_ARM_REG_R0, 0)
                u.reg_write(UC_ARM_REG_PC, regs[5])
            elif addr == pl.MIPU_WRITE_CMAT:
                p = u.reg_read(UC_ARM_REG_R1)
                writes['cmat'].append(struct.unpack('<10h', u.mem_read(p, 20)))
                ret(0)
            elif addr == pl.MIPU_WRITE_TONE:
                writes['tone'] += 1
                ret(0)
            elif addr == pl.MIPU_WRITE_Y2C:
                writes['y2c'] += 1
                ret(0)
            elif addr == pl.MIPU_WRITE_HSL:
                writes['hsl'] += 1
                ret(0)

        uc.hook_add(UC_HOOK_CODE, on_code)
        return uc, HOOK, HANDLE, PARAM, SNAP, STOP, STACK, writes

    def test_still_capture_direct_mode_applies_full_strength_and_keeps_lv_snap_clean(self):
        for site in pl.MIPU_STILL_RETURN_SITES:
            uc, HOOK, HANDLE, PARAM, SNAP, STOP, STACK, writes = self._build_mipu_vm(direct=True, strength=0)
            snap_before = bytes(uc.mem_read(SNAP, pl.SNAP_INSTANCES * pl.STOCK_SNAP_BYTES))
            uc.reg_write(UC_ARM_REG_CPSR, 0x13)
            uc.reg_write(UC_ARM_REG_SP, STACK)
            uc.reg_write(UC_ARM_REG_R0, HANDLE)
            uc.reg_write(UC_ARM_REG_R1, PARAM)
            uc.reg_write(UC_ARM_REG_LR, site)
            # Stop right after mipu_still_hit returns to `site`
            uc.hook_add(UC_HOOK_CODE, lambda u, a, s, d: u.emu_stop(), begin=site & ~1, end=site & ~1)
            uc.emu_start(HOOK | 1, STOP)
            self.assertEqual(len(writes['cmat']), 1, f'site {hex(site)} missed CMAT')
            self.assertEqual(writes['cmat'][0][0], 1100)  # 100% strength, NOT 50% preview dim!
            self.assertEqual(writes['tone'], 1)
            self.assertEqual(writes['y2c'], 1)
            self.assertEqual(writes['hsl'], 12)
            # LiveView stock_snap must remain completely untouched
            self.assertEqual(bytes(uc.mem_read(SNAP, pl.SNAP_INSTANCES * pl.STOCK_SNAP_BYTES)), snap_before)

    def test_still_capture_classic_yf4_mode_is_untouched(self):
        site = pl.MIPU_STILL_RETURN_SITES[0]
        uc, HOOK, HANDLE, PARAM, SNAP, STOP, STACK, writes = self._build_mipu_vm(direct=False, strength=0)
        uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, HANDLE)
        uc.reg_write(UC_ARM_REG_R1, PARAM)
        uc.reg_write(UC_ARM_REG_LR, site)
        uc.hook_add(UC_HOOK_CODE, lambda u, a, s, d: u.emu_stop(), begin=site & ~1, end=site & ~1)
        uc.emu_start(HOOK | 1, STOP)
        self.assertEqual(writes['cmat'], [])
        self.assertEqual(writes['tone'], 0)
        self.assertEqual(writes['y2c'], 0)
        self.assertEqual(writes['hsl'], 0)

    def test_still_capture_dual_mipu_slave_is_skipped(self):
        site = pl.MIPU_STILL_RETURN_SITES[2]
        uc, HOOK, HANDLE, PARAM, SNAP, STOP, STACK, writes = self._build_mipu_vm(direct=True, dual_slave=True)
        uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, HANDLE)
        uc.reg_write(UC_ARM_REG_R1, PARAM)
        uc.reg_write(UC_ARM_REG_LR, site)
        uc.hook_add(UC_HOOK_CODE, lambda u, a, s, d: u.emu_stop(), begin=site & ~1, end=site & ~1)
        uc.emu_start(HOOK | 1, STOP)
        self.assertEqual(writes['cmat'], [])

    def test_jpeg_cpu_hook_skips_and_releases_pool_when_direct_flag_set(self):
        uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
        uc.mem_map(0x10000000, 0x01000000)
        uc.mem_map(0x20000000, 0x40000)
        CORE = 0x20000000
        MIPU = 0x20006000
        CACHE = 0x20007000
        HDR = 0x20009000
        STATE = 0x2000A000
        GET_FN = 0x2000B000
        STOP = 0x2000F000
        STACK = 0x2003F000

        core = pl.build_core(
            CORE, GET_FN, 0, 0x20010000, 0x20014000, 0x20014100, MIPU,
            CACHE, HDR, 0x20014200, 0x20014220, 0x20015000, 0x20017000,
            GET_FN, GET_FN, is_card=True, stock_snap=0x20018000,
        )
        uc.mem_write(CORE, core)
        uc.mem_write(STATE + pl.ST_SLOT, struct.pack('<I', 1))
        uc.mem_write(STATE + pl.ST_WRAPPER, struct.pack('<I', 0x20020000))  # stale 64 MiB lease
        uc.mem_write(MIPU, struct.pack('<2I', host.MIPU_MAGIC, host.MIPU_FLAG_VALID | host.MIPU_FLAG_DIRECT_ISP))

        events = []

        def ret(val=0):
            uc.reg_write(UC_ARM_REG_R0, val & 0xFFFFFFFF)
            uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

        def on_code(u, addr, size, _):
            if addr == STOP:
                u.emu_stop()
            elif addr == GET_FN:
                ret(STATE)
            elif addr == pl.POOL_FREE:
                events.append(('pool_free', u.reg_read(UC_ARM_REG_R0)))
                ret(1)
            elif addr == pl.FS_OPEN:
                events.append(('fs_open',))
                ret(0xFFFFFFFF)

        uc.hook_add(UC_HOOK_CODE, on_code)
        uc.reg_write(UC_ARM_REG_CPSR, 0x13)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_R0, 0x20021000)
        uc.reg_write(UC_ARM_REG_R1, 0x20022000)
        uc.reg_write(UC_ARM_REG_R2, pl.SITE_MAIN)
        uc.reg_write(UC_ARM_REG_LR, STOP | 1)
        uc.emu_start((CORE + pl.ENTRY_HOOK) | 1, STOP)
        self.assertEqual(events, [('pool_free', 0x20020000)])
        self.assertEqual(struct.unpack('<I', uc.mem_read(STATE + pl.ST_WRAPPER, 4))[0], 0)


if __name__ == '__main__':
    unittest.main()
