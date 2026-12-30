# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""How close is the live-view preview of a 64 MiB Photo LUT to the photo it takes?

The photo: the stock JPEG colour with the LUT applied, blended with the stock colour by the
strength (photo_lut.py kernels). Taken here as the .cube itself (trilinear), so the table's own
8-bit rounding (about 0.2-0.3 dE00, tools/check_dltp_presets.py) is not counted.

The preview: the RGB65 + HS01 + Y2C + CMAT parameters compile_grid65_to_rgb65_isp packs into
the header, quantised as the camera reads them, through the host's v5 model of the EXPEED 6
live-view pipeline (_b16_forward_rgb65_hsl). Strength blends the parameters the way
plut_mipu_overlay does: CMAT and RGB65 curve toward the stock values, HS01 A toward 256 and
B, E, F toward 0, each by w = (4 - strength) / 4; Y2C at 75 / 50 / 25 % is the YS01 row
compile_strength_y2c fitted for it.

Colours: stock-pipeline outputs the compiler never fitted on (seeded uniform RGB plus a grey
ramp), kept only where the model's stock inversion reproduces them. Reports CIE dE2000 of
preview vs photo per strength, overall and by region, and the photo vs the stock colour (how
much the look changes the image) for scale.

These are model numbers: the v5 model itself is not the camera, and a live-view grab against
the camera's JPEG (tools/lv_preview_check.py) is the real check.

Usage: eval_rgb65_preview.py [--jobs N] [--json out.json] [cube ...]   (default: built-in LUTs)
"""
import argparse
import json
import os
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

for _k in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ.setdefault(_k, '1')   # one BLAS thread per worker process

import numpy as np  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]
from z30_extensions.host import photo_lut as hl  # noqa: E402
from eval_lut_preview import delta_e2000, srgb_to_lab  # noqa: E402

ARCHIVE = Path(hl.__file__).parents[1] / 'builtin_luts.zip'
STRENGTHS = (1.0, 0.75, 0.5, 0.25)
U65 = np.linspace(0.0, 1.0, hl.RGB65_POINTS)
FWD = dict(y_scale=1.0, a6_table=hl.Z30_STD_A6_V5_33, ef_gain=hl.HSL_EF_GAIN_V5, y2c_by_yraw=True)


def samples(n=8192, seed=93):
    rng = np.random.default_rng(seed)
    grey = np.repeat(np.linspace(0.0, 1.0, 65)[:, None], 3, axis=1)
    stock = np.vstack([rng.random((n, 3)), grey])
    pre = hl._invert_stock_to_pre_lin(stock, y_scale=1.0, a6_table=hl.Z30_STD_A6_V5_33)
    back = hl._b16_forward_rgb65_hsl(pre, np.tile(U65, (3, 1)), [0.0] * 6, [1.0] * 5, None, **FWD)
    ok = np.abs(back - stock).max(axis=1) < 1.0 / 255
    return stock[ok], pre[ok]


def unpack(mp, hs, rg):
    q = np.asarray(mp['cmat'], dtype=np.float64) / 1024.0
    cmat6 = np.array([q[1], q[2], q[3], q[5], q[6], q[7]])
    curve = np.stack([np.asarray(rg[k], dtype=np.float64) / 4095.0 for k in ('rgb_r', 'rgb_g', 'rgb_b')])
    y2c = np.asarray(mp['y2c'], dtype=np.float64) / 1024.0
    sectors = np.asarray(hs['sectors'], dtype=np.float64) if hs.get('flags') else None
    return cmat6, curve, y2c, sectors


def preview(pre, params, w, ys01=None):
    """The live view at strength w; ys01 (YS01 dict) replaces the blended Y2C below 100 %."""
    cmat6, curve, y2c, sectors = params
    c = w * curve + (1 - w) * U65
    for ch in range(3):
        c[ch] = np.maximum.accumulate(c[ch])
    s = None
    if sectors is not None:
        s = sectors.copy()
        s[:, 0] = w * s[:, 0] + (1 - w) * 256.0
        s[:, 1:] *= w
    y = w * y2c + (1 - w)
    if ys01 and w in hl.YS01_STRENGTHS:
        y = np.asarray(ys01['y2c'][hl.YS01_STRENGTHS.index(w)], dtype=np.float64) / 1024.0
    return hl._b16_forward_rgb65_hsl(pre, c, list(w * cmat6), list(y), s, **FWD)


def regions(stock, lab_photo):
    chroma = np.hypot(lab_photo[:, 1], lab_photo[:, 2])
    hue = np.degrees(np.arctan2(lab_photo[:, 2], lab_photo[:, 1])) % 360
    spread = stock.max(axis=1) - stock.min(axis=1)
    L = lab_photo[:, 0]
    return {
        'neutral': spread < 0.04,
        'shadow L<25': L < 25,
        'highlight L>85': L > 85,
        'skin': (hue > 20) & (hue < 75) & (chroma > 10) & (chroma < 45) & (L > 35) & (L < 85),
        'saturated C>50': chroma > 50,
    }


def stats(de):
    return dict(mean=float(de.mean()), p95=float(np.percentile(de, 95)), max=float(de.max()))


def evaluate(source):
    name, text = source
    size, rows = hl.parse_cube_text(text)
    grid = hl.resample_to_65_u16(size, rows)
    cube = grid.astype(np.float64) / 65535.0
    mp, hs, rg = hl.compile_grid65_to_rgb65_isp(grid)
    ys01 = hl.compile_strength_y2c(grid, mp, hs, rg)
    params = unpack(mp, hs, rg)
    stock, pre = samples()
    full = hl.trilinear_cube_numpy(cube, stock)
    out = dict(name=name, bw=bool(mp['flags'] & hl.MIPU_FLAG_BW), n=len(stock), strengths={})
    for w in STRENGTHS:
        photo = stock + w * (full - stock)
        lab_photo = srgb_to_lab(photo)
        de = delta_e2000(lab_photo, srgb_to_lab(preview(pre, params, w, ys01)))
        look = delta_e2000(lab_photo, srgb_to_lab(stock))
        row = dict(all=stats(de), look=float(look.mean()),
                   de_over_5=float(np.mean(de > 5.0)))
        for label, mask in regions(stock, lab_photo).items():
            if mask.sum() >= 20:
                row[label] = stats(de[mask])
        out['strengths'][str(w)] = row
    return out


def sources(paths):
    if paths:
        return [(Path(p).name, Path(p).read_text(encoding='utf-8-sig')) for p in paths]
    with zipfile.ZipFile(ARCHIVE) as z:
        return [(n, z.read(n).decode('utf-8-sig')) for n in sorted(z.namelist()) if n.lower().endswith('.cube')]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('cubes', nargs='*')
    ap.add_argument('--jobs', type=int, default=None)
    ap.add_argument('--json')
    args = ap.parse_args()
    with ProcessPoolExecutor(args.jobs) as pool:
        results = list(pool.map(evaluate, sources(args.cubes)))
    print(f'{"LUT":28s} ' + ' '.join(f'{int(w * 100):>3d}% mean/p95' for w in STRENGTHS) + '   look@100')
    for r in results:
        cells = ' '.join(f'{r["strengths"][str(w)]["all"]["mean"]:5.2f}/{r["strengths"][str(w)]["all"]["p95"]:5.2f}'
                         for w in STRENGTHS)
        print(f'{r["name"][:28]:28s} {cells}   {r["strengths"]["1.0"]["look"]:5.2f}' + ('  (B&W)' if r['bw'] else ''))
    print()
    for w in STRENGTHS:
        rows = [r['strengths'][str(w)] for r in results]
        line = f'{int(w * 100):>3d}%  all {np.mean([x["all"]["mean"] for x in rows]):.2f} (p95 {np.mean([x["all"]["p95"] for x in rows]):.2f}, ' \
               f'dE>5 {100 * np.mean([x["de_over_5"] for x in rows]):.1f}%)'
        for label in ('neutral', 'shadow L<25', 'highlight L>85', 'skin', 'saturated C>50'):
            vals = [x[label]['mean'] for x in rows if label in x]
            if vals:
                line += f'  {label} {np.mean(vals):.2f}'
        print(line)
    if args.json:
        Path(args.json).write_text(json.dumps(results, indent=1))


if __name__ == '__main__':
    main()
