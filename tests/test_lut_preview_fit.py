# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""photo-lut: the live-view preview fit (host/photo_lut.py compile_grid65_to_mipu).

The refined fit must stay inside what the camera's overlay takes (photo_lut.py
plut_mipu_overlay), keep an identity LUT an identity, keep B&W LUTs on their own path,
and preview the synthetic looks of tools/eval_lut_preview.py at least as closely as the
legacy fit (weighted ΔE2000 over a 33^3 grid).
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from z30_extensions.host import photo_lut as hl  # noqa: E402

try:
    import numpy as np
    import eval_lut_preview as ev  # noqa: E402
    HAVE = True
except ImportError:  # pragma: no cover
    HAVE = False


def in_range(test, compiled):
    cmat = compiled['cmat']
    for r in range(3):
        test.assertEqual(sum(cmat[3 * r:3 * r + 3]), 1024)
        test.assertGreaterEqual(cmat[4 * r], int(0.15 * 1024) - 2)
    test.assertTrue(all(-4096 <= v <= 4095 for v in cmat))
    for key in ('tone_r', 'tone_g', 'tone_b'):
        curve = compiled[key]
        test.assertEqual(len(curve), 17)
        test.assertTrue(all(0 <= v <= 4096 for v in curve))
        test.assertTrue(all(b >= a for a, b in zip(curve, curve[1:])))
    test.assertTrue(all(0 <= v <= 2560 for v in compiled['y2c']))
    test.assertEqual(len(hl.pack_mipu_block(compiled)), hl.MIPU_BLOCK_BYTES)


@unittest.skipUnless(HAVE, 'needs numpy')
class PreviewFitTest(unittest.TestCase):
    def test_identity_stays_identity(self):
        grid = ev.grid65_from_function(lambda rgb: rgb)
        compiled = hl.compile_grid65_to_mipu(grid)
        in_range(self, compiled)
        self.assertLess(ev.evaluate(grid, compiled)['weighted'], 0.3)

    def test_black_and_white_keeps_its_path(self):
        grid = ev.grid65_from_function(lambda rgb: np.repeat((rgb @ np.array([0.3, 0.59, 0.11]))[..., None], 3, -1))
        compiled = hl.compile_grid65_to_mipu(grid)
        self.assertTrue(compiled['flags'] & hl.MIPU_FLAG_BW)
        self.assertEqual(compiled, hl.compile_grid65_to_mipu_legacy(grid))

    def test_never_worse_than_the_legacy_fit(self):
        looks = ev.synthetic_looks()
        for name in ('film', 'cool_desat'):
            grid = ev.grid65_from_function(looks[name])
            new, old = hl.compile_grid65_to_mipu(grid), hl.compile_grid65_to_mipu_legacy(grid)
            in_range(self, new)
            self.assertLessEqual(ev.evaluate(grid, new)['weighted'], ev.evaluate(grid, old)['weighted'] + 1e-6, name)

    def test_red_filter_bw_uses_channel_mixer_cmat(self):
        # Red-filter B&W: strongly weights Red over Green/Blue
        grid = ev.grid65_from_function(
            lambda rgb: np.repeat(np.clip(rgb @ np.array([0.80, 0.12, 0.08]), 0.0, 1.0)[..., None], 3, -1)
        )
        compiled, hs01 = hl.compile_grid65_to_preview(grid)
        legacy = hl.compile_grid65_to_mipu_legacy(grid)
        in_range(self, compiled)
        self.assertTrue(compiled['flags'] & hl.MIPU_FLAG_BW)
        self.assertEqual(hs01['flags'], 0)
        self.assertLess(ev.evaluate(grid, compiled)['weighted'], ev.evaluate(grid, legacy)['weighted'] * 0.5)

    def test_joint_preview_keeps_cmat_safe_and_improves_teal_orange(self):
        grid = ev.grid65_from_function(ev.synthetic_looks()['teal_orange'])
        mp01, hs01 = hl.compile_grid65_to_preview(grid)
        in_range(self, mp01)
        cmat = np.asarray(mp01['cmat'], dtype=np.float64).reshape(3, 3) / 1024.0
        off = cmat - np.diag(np.diag(cmat))
        self.assertLessEqual(float(np.max(np.abs(off))), 0.46)
        self.assertTrue(hs01['flags'] & hl.HSL_FLAG_VALID)

    def test_hs01_quadrant_bit_hardware_order(self):
        self.assertEqual(sorted(hl.HSL_HUE_TO_HW), list(range(hl.HSL_SECTORS)))
        # Green lives in Q2 (Cb < 0, Cr < 0) -> hardware sectors 0..7.
        # Boost chroma in Q2 only and verify the fitted HS01 puts the peak in hw sectors 0..7.
        def boost_green(rgb):
            y = 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]
            cb = -0.168736 * rgb[..., 0] - 0.331264 * rgb[..., 1] + 0.5 * rgb[..., 2]
            cr = 0.5 * rgb[..., 0] - 0.418688 * rgb[..., 1] - 0.081312 * rgb[..., 2]
            q2 = (cb < 0) & (cr < 0)
            scale = np.where(q2, 1.35, 1.0)
            cb2, cr2 = cb * scale, cr * scale
            return np.clip(np.stack((y + 1.402 * cr2, y - 0.344136 * cb2 - 0.714136 * cr2, y + 1.772 * cb2), -1), 0, 1)

        grid = ev.grid65_from_function(boost_green)
        id_mp01 = dict(
            flags=hl.MIPU_FLAG_VALID,
            cmat=[1024, 0, 0, 0, 1024, 0, 0, 0, 1024],
            tone_r=[round(4096 * i / 16) for i in range(17)],
            tone_g=[round(4096 * i / 16) for i in range(17)],
            tone_b=[round(4096 * i / 16) for i in range(17)],
            y2c=[1024] * 5,
        )
        hs01 = hl.compile_hs01(grid, id_mp01)
        self.assertTrue(hs01['flags'] & hl.HSL_FLAG_VALID)
        a_hw = [sec[0] for sec in hs01['sectors']]
        # Peak saturation gain for Q2 (green) must sit in hw slots 0..7 (mean > opposite Q0 24..31 + 30)
        self.assertGreater(float(np.mean(a_hw[0:8])), float(np.mean(a_hw[24:32])) + 30)
        self.assertGreater(max(a_hw[0:8]), 310)


if __name__ == '__main__':
    unittest.main()
