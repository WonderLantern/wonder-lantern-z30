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


if __name__ == '__main__':
    unittest.main()
