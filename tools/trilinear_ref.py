# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Generate the cross-language trilinear reference fixture for frontend/tests/fixtures.

A fixed-seed 17^3 float grid and 1000 RGB input points (6 deterministic corners plus
994 seeded random points, so the boundary clamp is always exercised) are run through a
numpy trilinear interpolation that mirrors the old page's pvApply (page.html:1354):
coordinates scaled to [0, n-1], per-axis floor / fractional weights with the upper node
clamped to n-2, red-fastest flat grid indexing. Outputs are clamped to [0, 255] and
rounded ties-to-even (Uint8ClampedArray assignment semantics).

  python tools/trilinear_ref.py

Writes frontend/tests/fixtures/trilinear-ref.json: {n, grid, inputs, outputs} — the grid
rounded to 4 decimals first, so the stored outputs are computed from exactly the values
the JS side reads; the test compares with a ±1 tolerance for summation-order noise.
"""

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'frontend' / 'tests' / 'fixtures' / 'trilinear-ref.json'
N = 17
COUNT = 1000


def interpolate(lut, n, rgb):
    """(m, 3) trilinear lookups of RGB (0..255 ints) in the red-fastest flat LUT."""
    k = (n - 1) / 255.0
    c = np.asarray(rgb, np.float64) * k
    r0 = np.minimum(c[:, 0].astype(np.int64), n - 2)  # astype truncates like JS `| 0` on non-negatives
    g0 = np.minimum(c[:, 1].astype(np.int64), n - 2)
    b0 = np.minimum(c[:, 2].astype(np.int64), n - 2)
    fr = c[:, 0] - r0
    fg = c[:, 1] - g0
    fb = c[:, 2] - b0
    row = r0 + g0 * n + b0 * n * n
    out = np.zeros((len(c), 3))
    for dr in (0, 1):
        for dg in (0, 1):
            for db in (0, 1):
                w = (fr if dr else 1 - fr) * (fg if dg else 1 - fg) * (fb if db else 1 - fb)
                out += w[:, None] * lut[row + dr + dg * n + db * n * n]
    return np.rint(np.clip(out, 0.0, 255.0)).astype(np.int64)  # ties-to-even, as Uint8ClampedArray


def main():
    rng = np.random.default_rng(20261222)
    lut = rng.uniform(0.0, 255.0, (N * N * N, 3)).round(4)  # row = r + g*n + b*n*n (red fastest)
    corners = [(0, 0, 0), (255, 255, 255), (255, 0, 0), (0, 255, 0), (0, 0, 255), (128, 128, 128)]
    inputs = np.vstack((np.array(corners), rng.integers(0, 256, (COUNT - len(corners), 3))))
    outputs = interpolate(lut, N, inputs)
    doc = dict(n=N, grid=lut.tolist(), inputs=inputs.tolist(), outputs=outputs.tolist())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(doc))
    print(f'{OUT}  {OUT.stat().st_size} B  ({COUNT} inputs)')


if __name__ == '__main__':
    main()
