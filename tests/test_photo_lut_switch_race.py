# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""#93: a LUT switch while the live view composes must not mix two LUTs or confirm the new one.

The UI task rewrites mipu_buf and bumps SNAP_GEN while the live-view task may be inside
plut_mipu_overlay. Before the fix the overlay read mipu_buf in place (curves of both LUTs in
one call) and marked the generation current at the end applied (the next frame, which passes
only the CMAT, never wrote the new curves).
"""
import struct
import sys
import unittest
from pathlib import Path

from z30_extensions.features.photo import photo_lut as pl
from z30_extensions.host import photo_lut as hl

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_photo_lut_direct_isp as base  # noqa: E402

MIPU_BUF, STATE, STOCK_SNAP, Uc = base.MIPU_BUF, base.STATE, base.STOCK_SNAP, base.Uc

try:
    from unicorn import UC_HOOK_CODE
except ImportError:  # pragma: no cover
    UC_HOOK_CODE = None


def _payload(delta):
    """Direct-ISP RGB65 parameters whose red curve point 32 is 2048 + delta."""
    flags = hl.MIPU_FLAG_VALID | hl.MIPU_FLAG_DIRECT_ISP | hl.MIPU_FLAG_RGB65
    ramp = [min(4095, i * 256) for i in range(17)]
    mp01 = hl.pack_mipu_block(dict(flags=flags, cmat=[1024, 0, 0, 0, 1024, 0, 0, 0, 1024],
                                   tone_r=ramp, tone_g=ramp, tone_b=ramp, y2c=[1024] * 5))
    hs01 = hl.pack_hs01_block(dict(flags=hl.HSL_FLAG_VALID, sectors=[(256, 0, 0, 0)] * 32))

    def curve(d):
        return [min(4095, i * 64 + (d if 0 < i < 64 else 0)) for i in range(65)]
    rg01 = hl.pack_rg01_block(dict(flags=hl.RGB65_FLAG_VALID, rgb_r=curve(delta), rgb_g=curve(0), rgb_b=curve(0)))
    return mp01 + hs01 + rg01


A, B = _payload(400), _payload(100)
A_R32, B_R32 = 2048 + 400, 2048 + 100
SEQ = STOCK_SNAP + pl.SNAP_SEQ


def _u32(uc, addr):
    return struct.unpack('<I', bytes(uc.mem_read(addr, 4)))[0]


def _put(uc, addr, value):
    uc.mem_write(addr, struct.pack('<I', value & 0xFFFFFFFF))


@unittest.skipUnless(Uc, 'needs unicorn')
class SwitchRaceTest(unittest.TestCase):
    lv = pl.MIPU_LV_RETURN_SITES[3]
    _setup_mipu_vm = base.DirectIspMipuTest._setup_mipu_vm
    _run_mipu = base.DirectIspMipuTest._run_mipu

    def _vm(self):
        uc, writes = self._setup_mipu_vm()
        uc.mem_write(STOCK_SNAP, bytes(pl.SNAP_AREA_BYTES))
        uc.mem_write(MIPU_BUF, A)
        _put(uc, STATE, 1)
        _put(uc, STATE + pl.ST_STRENGTH, 0)
        self._bump(uc)
        return uc, writes

    @staticmethod
    def _bump(uc):
        for k in range(pl.SNAP_INSTANCES):
            addr = STOCK_SNAP + k * pl.STOCK_SNAP_BYTES + pl.SNAP_GEN
            _put(uc, addr, _u32(uc, addr) + 1)

    def _publish(self, uc, payload, finish=True):
        """plut_apply_preview's order: SEQ odd, rewrite mipu_buf, bump SNAP_GEN, SEQ even."""
        _put(uc, SEQ, _u32(uc, SEQ) + 1)
        uc.mem_write(MIPU_BUF, payload)
        self._bump(uc)
        if finish:
            _put(uc, SEQ, _u32(uc, SEQ) + 1)

    def _gen(self, uc, inst=0):
        block = STOCK_SNAP + inst * pl.STOCK_SNAP_BYTES
        return _u32(uc, block + pl.SNAP_APPLIED), _u32(uc, block + pl.SNAP_GEN)

    def _cmat_only(self, uc):
        """A steady live-view frame: the stock passes only the CMAT."""
        for off in (0x5C, 0x64, 0x68, 0x78):
            _put(uc, 0x20040000 + off, 0)

    def _red32(self, writes):
        return {k: v[32] for k, v in writes['rgb65'].items() if k[1] == 0}

    def _switch_inside_first_rgb_write(self, uc, *payloads):
        fired = []

        def on_write(u, addr, size, _):
            if not fired:
                fired.append(1)
                for p in payloads:
                    self._publish(u, p)
        uc.hook_add(UC_HOOK_CODE, on_write, begin=pl.MIPU_WRITE_RGB65, end=pl.MIPU_WRITE_RGB65)
        return fired

    def test_switch_during_compose_keeps_one_lut_and_rebinds_next_frame(self):
        uc, writes = self._vm()
        fired = self._switch_inside_first_rgb_write(uc, B)
        self._run_mipu(uc, self.lv)
        self.assertTrue(fired)
        # All curves of this call come from A (before: the first from A, the rest from B).
        self.assertEqual(set(self._red32(writes).values()), {A_R32})
        applied, gen = self._gen(uc)
        self.assertEqual((applied, gen), (1, 2))       # the call composed generation 1 only

        writes['rgb65'].clear()
        self._cmat_only(uc)
        self._run_mipu(uc, self.lv)
        self.assertEqual(len(writes['rgb65']), 6)      # next CMAT-only frame rewrites every curve
        self.assertEqual(set(self._red32(writes).values()), {B_R32})
        self.assertEqual(self._gen(uc), (2, 2))

    def test_switch_away_and_back_during_compose_is_still_rewritten(self):
        uc, writes = self._vm()
        self._switch_inside_first_rgb_write(uc, B, A)
        self._run_mipu(uc, self.lv)
        self.assertEqual(set(self._red32(writes).values()), {A_R32})
        self.assertEqual(self._gen(uc), (1, 3))
        writes['rgb65'].clear()
        self._cmat_only(uc)
        self._run_mipu(uc, self.lv)
        self.assertEqual(set(self._red32(writes).values()), {A_R32})
        self.assertEqual(self._gen(uc), (3, 3))

    def test_frame_during_unfinished_write_uses_previous_complete_set(self):
        uc, writes = self._vm()
        self._run_mipu(uc, self.lv)
        self.assertEqual(self._gen(uc), (1, 1))
        # The writer is between its first SEQ bump and the last: half of B in mipu_buf.
        self._publish(uc, B[:300] + A[300:], finish=False)
        _put(uc, STATE + pl.ST_STRENGTH, 2)
        writes['rgb65'].clear()
        self._cmat_only(uc)
        self._run_mipu(uc, self.lv)
        self.assertEqual(set(self._red32(writes).values()), {A_R32})
        self.assertEqual(self._gen(uc), (1, 2))        # nothing confirmed
        # The writer finishes: the next frame takes B whole.
        _put(uc, STATE + pl.ST_STRENGTH, 0)
        uc.mem_write(MIPU_BUF, B)
        _put(uc, SEQ, _u32(uc, SEQ) + 1)
        writes['rgb65'].clear()
        self._run_mipu(uc, self.lv)
        self.assertEqual(set(self._red32(writes).values()), {B_R32})
        self.assertEqual(self._gen(uc), (2, 2))

    def test_switch_to_off_during_restore_is_not_confirmed(self):
        uc, writes = self._vm()
        armed, fired = [], []

        def on_write(u, addr, size, _):
            if armed and not fired:
                fired.append(1)
                _put(u, STATE, 1)
                self._publish(u, A)
        # Added before the first run: Unicorn does not hook blocks it has already translated.
        uc.hook_add(UC_HOOK_CODE, on_write, begin=pl.MIPU_WRITE_RGB65, end=pl.MIPU_WRITE_RGB65)
        self._run_mipu(uc, self.lv)
        # OFF: slot 0, mipu_buf invalid; while the stock curves are restored, A is chosen again.
        _put(uc, STATE, 0)
        self._publish(uc, bytes(4) + A[4:])
        armed.append(1)
        writes['rgb65'].clear()
        self._run_mipu(uc, self.lv)
        self.assertTrue(fired)
        self.assertEqual(self._gen(uc), (2, 3))        # the restore confirms OFF only
        writes['rgb65'].clear()
        self._cmat_only(uc)
        self._run_mipu(uc, self.lv)
        self.assertEqual(set(self._red32(writes).values()), {A_R32})
        self.assertEqual(self._gen(uc), (3, 3))

    def test_each_instance_keeps_its_own_copy(self):
        uc, writes = self._vm()
        self._run_mipu(uc, self.lv, inst=0)
        self._run_mipu(uc, self.lv, inst=1)
        self._publish(uc, B)
        writes['rgb65'].clear()
        self._run_mipu(uc, self.lv, inst=0)
        self.assertEqual(set(self._red32(writes).values()), {B_R32})
        self.assertEqual(self._gen(uc, 0), (2, 2))
        self.assertEqual(self._gen(uc, 1), (1, 2))     # instance 1 has not composed B yet
        writes['rgb65'].clear()
        self._cmat_only(uc)
        self._run_mipu(uc, self.lv, inst=1)
        self.assertEqual(set(self._red32(writes).values()), {B_R32})
        self.assertEqual(self._gen(uc, 1), (2, 2))

    def test_still_capture_uses_one_complete_set(self):
        uc, writes = self._vm()
        self._switch_inside_first_rgb_write(uc, B)
        self._run_mipu(uc, pl.MIPU_STILL_RETURN_SITES[1], inst=0, dual_flag=1)
        self.assertEqual(set(self._red32(writes).values()), {A_R32})
        # A still never confirms or touches the live view's blocks.
        self.assertEqual(self._gen(uc), (0, 2))


if __name__ == '__main__':
    unittest.main()
