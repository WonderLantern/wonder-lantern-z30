# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Replay a preselected per-strength preview through the existing Thumb overlay.

The harness supplies an already selected private parameter block, without
implementing storage or publication. The strength override is local to the VM.
"""
import struct
import sys
from pathlib import Path

from preview96_capacity import hl, np, ORDER
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests'))
import test_photo_lut_direct_isp as vm
from z30_extensions.features.photo import photo_lut as pl


def payload(blocks, ys, idx=0, candidate=None):
    mp, hs, rg = blocks
    mp = dict(mp, flags=mp['flags'] & ~hl.MIPU_FLAG_DIRECT_ISP)
    if candidate is not None:
        q = 4-idx
        mat = (np.array(mp['cmat'])*q + np.eye(3, dtype=int).ravel()*1024*idx + 2)//4
        mp.update(cmat=mat.tolist(), y2c=np.rint(candidate[-1]*1024).astype(int).tolist())
        sectors = np.rint(np.array(candidate[:4]).T*256).astype(int)
        hs = dict(hs, sectors=sectors[np.argsort(ORDER)].tolist())
        rg = dict(rg)
        for ch, curve in zip(('rgb_r', 'rgb_g', 'rgb_b'), candidate[4:7]):
            rg[ch] = np.rint(curve*4095).astype(int).tolist()
    return (hl.pack_mipu_block(mp) + hl.pack_hs01_block(hs) +
            hl.pack_rg01_block(rg) + hl.pack_ys01_block(ys))


def run(blob, idx, still=False):
    suite = vm.DirectIspMipuTest()
    uc, writes = suite._setup_mipu_vm()
    uc.mem_write(vm.MIPU_BUF, blob)
    uc.mem_write(vm.STATE, struct.pack('<I', 1))
    uc.mem_write(vm.STATE + pl.ST_STRENGTH, struct.pack('<I', idx))
    uc.mem_write(vm.STOCK_SNAP + pl.SNAP_GEN, struct.pack('<I', 1))
    count = 0
    calls = 0
    writers = {pl.MIPU_WRITE_CMAT, pl.MIPU_WRITE_HSL, pl.MIPU_WRITE_RGB65,
               pl.MIPU_WRITE_TONE, pl.MIPU_WRITE_Y2C}

    def record(u, addr, size, data):
        nonlocal count, calls
        count += 1
        calls += addr in writers

    uc.hook_add(vm.UC_HOOK_CODE, record)
    lr = pl.MIPU_STILL_RETURN_SITES[1] if still else pl.MIPU_LV_RETURN_SITES[3]
    suite._run_mipu(uc, lr)
    return count, calls, writes


def check(blocks, ys, idx, candidate):
    original = payload(blocks, ys)
    blob = payload(blocks, ys, idx, candidate)
    before, calls, prior = run(original, idx)
    after, new_calls, writes = run(blob, 0)
    assert new_calls == calls == 26
    assert writes['cmat'] == prior['cmat']
    assert writes['tone'] == prior['tone']
    for ch, curve in enumerate(candidate[4:7]):
        for bank in range(2):
            np.testing.assert_array_equal(writes['rgb65'][bank, ch][:65], np.rint(curve*4095))
    a, b, e, f = candidate[:4]
    for k, v in enumerate((a, b, -b, a, e, f)):
        for bank in range(2):
            np.testing.assert_array_equal(np.array(writes['hsl'][k*2+bank])[ORDER], np.rint(v*256))
    got = np.array(writes['y2c'][0, 1])[[32, 64, 128, 192, 224]]
    np.testing.assert_array_equal(got, (np.rint(candidate[-1]*1024)*6000+512)//1024)
    assert run(blob, idx, still=True)[1] == 0
    return dict(before=before, after=after, calls=calls)
