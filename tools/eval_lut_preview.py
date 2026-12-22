# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""How close is the live-view LUT preview (the MP01 block) to the real LUT?

The camera previews a photo LUT with three hardware stages laid over the stock live-view
pipeline (photo_lut.py plut_mipu_overlay; host model: host/photo_lut.py _mipu_forward):
a 3x3 matrix in linear light, a 17-point curve per channel, and a luma-dependent chroma
gain (5 anchors). This fits each look with a compiler and reports the colour difference
(CIE ΔE2000) between the model's output and the LUT itself, over a 33^3 grid of inputs
weighted like the photo-statistics weight of the compiler, plus the plain median/95th %.

Looks: the built-in synthetic set (film curves with channel crosstalk, a warm fade, a
teal-orange grade, a cool desaturation, a strong contrast curve) and any .cube files given.

Usage: eval_lut_preview.py [--compiler current|fit|both] [cube ...]
"""
import argparse
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from z30_extensions.host import photo_lut as hl  # noqa: E402


# --- colour ------------------------------------------------------------------------

def srgb_to_lab(rgb):
    rgb = np.clip(rgb, 0.0, 1.0)
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4)
    m = np.array([[0.4124564, 0.3575761, 0.1804375],
                  [0.2126729, 0.7151522, 0.0721750],
                  [0.0193339, 0.1191920, 0.9503041]])
    xyz = lin @ m.T / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.stack((116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])), axis=-1)


def delta_e2000(lab1, lab2):
    L1, a1, b1 = lab1[..., 0], lab1[..., 1], lab1[..., 2]
    L2, a2, b2 = lab2[..., 0], lab2[..., 1], lab2[..., 2]
    C1, C2 = np.hypot(a1, b1), np.hypot(a2, b2)
    Cm = (C1 + C2) / 2
    G = 0.5 * (1 - np.sqrt(Cm ** 7 / (Cm ** 7 + 25 ** 7)))
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360
    dLp, dCp = L2 - L1, C2p - C1p
    dhp = h2p - h1p
    dhp = np.where(dhp > 180, dhp - 360, np.where(dhp < -180, dhp + 360, dhp))
    dhp = np.where(C1p * C2p == 0, 0, dhp)
    dHp = 2 * np.sqrt(C1p * C2p) * np.sin(np.radians(dhp / 2))
    Lpm, Cpm = (L1 + L2) / 2, (C1p + C2p) / 2
    hsum = h1p + h2p
    hpm = np.where(C1p * C2p == 0, hsum, np.where(np.abs(h1p - h2p) <= 180, hsum / 2,
                   np.where(hsum < 360, (hsum + 360) / 2, (hsum - 360) / 2)))
    T = (1 - 0.17 * np.cos(np.radians(hpm - 30)) + 0.24 * np.cos(np.radians(2 * hpm))
         + 0.32 * np.cos(np.radians(3 * hpm + 6)) - 0.20 * np.cos(np.radians(4 * hpm - 63)))
    Sl = 1 + 0.015 * (Lpm - 50) ** 2 / np.sqrt(20 + (Lpm - 50) ** 2)
    Sc, Sh = 1 + 0.045 * Cpm, 1 + 0.015 * Cpm * T
    Rt = (-2 * np.sqrt(Cpm ** 7 / (Cpm ** 7 + 25 ** 7))
          * np.sin(np.radians(60 * np.exp(-((hpm - 275) / 25) ** 2))))
    return np.sqrt((dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2 + Rt * (dCp / Sc) * (dHp / Sh))


# --- looks -------------------------------------------------------------------------

def _curve(x, lift=0.0, gain=1.0, contrast=0.0):
    s = x + contrast * np.sin(2 * np.pi * x) / (2 * np.pi) * -1    # S around 0.5
    return np.clip(lift + (gain - lift) * s, 0, 1)


def synthetic_looks():
    def film(rgb):
        r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
        m = np.array([[1.10, -0.06, -0.04], [-0.03, 1.06, -0.03], [-0.02, -0.08, 1.10]])
        x = np.clip(rgb @ m.T, 0, 1)
        return np.stack((_curve(x[..., 0], 0.03, 0.98, 0.35), _curve(x[..., 1], 0.02, 0.97, 0.30),
                         _curve(x[..., 2], 0.05, 0.93, 0.25)), axis=-1)

    def warm_fade(rgb):
        y = rgb @ np.array([0.299, 0.587, 0.114])
        x = y[..., None] + 0.75 * (rgb - y[..., None])
        return np.clip(np.stack((x[..., 0] * 1.04 + 0.04, x[..., 1] * 0.99 + 0.03, x[..., 2] * 0.90 + 0.06), -1) ** 1.05, 0, 1)

    def teal_orange(rgb):
        y = rgb @ np.array([0.299, 0.587, 0.114])
        warm = np.clip((rgb[..., 0] - rgb[..., 2]) * 2, 0, 1)[..., None]
        teal = np.array([0.0, 0.08, 0.14])
        orange = np.array([0.12, 0.04, -0.06])
        shadow = (1 - y)[..., None]
        out = rgb + shadow * (1 - warm) * teal * 0.8 + warm * orange * 0.8
        return np.clip(_curve(np.clip(out, 0, 1), 0.0, 1.0, 0.25), 0, 1)

    def cool_desat(rgb):
        y = rgb @ np.array([0.299, 0.587, 0.114])
        x = y[..., None] + 0.55 * (rgb - y[..., None])
        return np.clip(x * np.array([0.94, 1.0, 1.08]) + np.array([0.0, 0.01, 0.03]), 0, 1)

    def contrast(rgb):
        y = rgb @ np.array([0.299, 0.587, 0.114])
        x = y[..., None] + 1.25 * (rgb - y[..., None])
        return _curve(np.clip(x, 0, 1), 0.0, 1.0, 0.6)

    return dict(film=film, warm_fade=warm_fade, teal_orange=teal_orange, cool_desat=cool_desat, contrast=contrast)


def grid65_from_function(look):
    xs = np.linspace(0.0, 1.0, 65)
    B, G, R = np.meshgrid(xs, xs, xs, indexing='ij')
    out = look(np.stack((R, G, B), axis=-1))
    return np.floor(np.clip(out, 0.0, 1.0) * 65535.0 + 0.5).astype(np.uint16)


def grid65_from_cube(path):
    size, rows = hl.read_cube(path)
    return hl.resample_to_65_u16(size, rows)


# --- evaluation --------------------------------------------------------------------

def model_output(compiled, rgb_in):
    m = np.asarray(compiled['cmat'], dtype=np.float64).reshape(3, 3) / 1024.0
    cmat_6 = [m[0, 1], m[0, 2], m[1, 0], m[1, 2], m[2, 0], m[2, 1]]
    tones = np.asarray([compiled['tone_r'], compiled['tone_g'], compiled['tone_b']], dtype=np.float64) / 4096.0
    y2c = [v / 1024.0 for v in compiled['y2c']] if not compiled['flags'] & hl.MIPU_FLAG_BW else [0.0] * 5
    return hl._mipu_forward(np.power(rgb_in, 2.2), tones, cmat_6, y2c)


def evaluate(grid65, compiled, n=33):
    xs = np.linspace(0.0, 1.0, n)
    B, G, R = np.meshgrid(xs, xs, xs, indexing='ij')
    rgb_in = np.stack((R, G, B), axis=-1)
    cube = grid65.astype(np.float64) / 65535.0
    target = hl.trilinear_cube_numpy(cube, rgb_in)
    pred = model_output(compiled, rgb_in)
    de = delta_e2000(srgb_to_lab(target), srgb_to_lab(pred))
    w = hl.photo_weight(rgb_in)
    return dict(weighted=float(np.sum(w * de) / np.sum(w)), median=float(np.median(de)),
                p95=float(np.percentile(de, 95)), max=float(de.max()))


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('cubes', nargs='*', type=Path)
    p.add_argument('--compiler', choices=('current', 'fit', 'both'), default='both')
    a = p.parse_args()
    looks = {name: grid65_from_function(f) for name, f in synthetic_looks().items()}
    looks.update({path.stem: grid65_from_cube(path) for path in a.cubes})
    compilers = dict(current=hl.compile_grid65_to_mipu_legacy, fit=hl.compile_grid65_to_mipu)
    names = list(compilers) if a.compiler == 'both' else [a.compiler]
    print(f"{'look':14s}" + ''.join(f"{n + ' ΔE w/med/p95/max':>34s}" for n in names))
    for look, grid in looks.items():
        row = f'{look:14s}'
        for name in names:
            r = evaluate(grid, compilers[name](grid))
            row += f"{r['weighted']:>12.2f}{r['median']:>7.2f}{r['p95']:>7.2f}{r['max']:>8.2f}"
        print(row, flush=True)


if __name__ == '__main__':
    main()
