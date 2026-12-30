# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Analyze single-stage EXPEED 6 MIPU calibration captures (OFF + 7 probes).

Reads sampled patch JSONs produced by tools/lv_chart_sample.py (or directly samples
mean.png / .jpg images if passed a directory of captures) and prints exact hardware
identification results for each of the 4 MIPU stages:
  1. CAL_TONE     -> channel order (R/G/B), post-TONE linearity, exact transfer curve
  2. CAL_Y2C_LO/HI-> exact chroma scaling vs 0.5x / 1.5x, luma dependence, hue drift
  3. CAL_CMAT     -> matrix orientation (normal vs transpose), effective pre-tone gamma
  4. CAL_HSL_ROT  -> rotation sign (+B = CCW or CW?), exact angle vs 25.5 deg, chroma gain
  5. CAL_HSL_SEC  -> sector-0 origin angle theta_0 and CW/CCW direction in (Cb, Cr)
  6. CAL_HSL_EF   -> exact luminance coupling axis (Cb vs Cr), sign, and Q8 scale

Usage:
  python tools/analyze_isp_cal.py --dir build/isp-cal/captures --probes build/isp-cal/probes/probes.json
"""
import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'tools')]
from z30_extensions.host import photo_lut as hl  # noqa: E402
import eval_lut_preview as ev  # noqa: E402
import lv_chart_sample as cs  # noqa: E402


def rgb_to_ycc01(rgb):
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    y = 0.299 * r + 0.587 * g + 0.114 * b
    cb = -0.168736 * r - 0.331264 * g + 0.5 * b
    cr = 0.5 * r - 0.418688 * g - 0.081312 * b
    return y, cb, cr


def load_patches(cap_dir, name, chart_meta):
    sub = cap_dir / name
    pjson = sub / 'patches.json'
    if pjson.exists():
        data = json.loads(pjson.read_text())
        return np.array([p['rgb'] for p in data['patches']], dtype=np.float64) / 255.0, [p['name'] for p in data['patches']]
    for cand in ('mean.png', '000.jpg', 'frame.png', 'frame.jpg'):
        img_path = sub / cand
        if img_path.exists():
            pil = Image.open(img_path).convert('RGB')
            debug = pil.copy()
            patches, markers = cs.sample(np.asarray(pil, np.float64), chart_meta, debug=debug)
            debug.save(sub / 'debug.png')
            pjson.write_text(json.dumps(dict(image=str(img_path), markers=[[round(x, 1), round(y, 1)] for x, y in markers],
                                             patches=patches), indent=1))
            return np.array([p['rgb'] for p in patches], dtype=np.float64) / 255.0, [p['name'] for p in patches]
    return None, None


def de_stats(rgb_a, rgb_b):
    de = ev.delta_e2000(ev.srgb_to_lab(rgb_a), ev.srgb_to_lab(rgb_b))
    return f'mean {de.mean():.2f}  med {np.median(de):.2f}  p90 {np.percentile(de, 90):.2f}  max {de.max():.2f}'


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--dir', type=Path, default=ROOT / 'build' / 'isp-cal' / 'captures')
    p.add_argument('--probes', type=Path, default=ROOT / 'build' / 'isp-cal' / 'probes' / 'probes.json')
    p.add_argument('--chart', type=Path, default=cs.DEFAULT_CHART)
    a = p.parse_args()

    chart_meta = json.loads(a.chart.read_text())
    manifest = {item['name']: item for item in json.loads(a.probes.read_text())}

    rgb_off, names = load_patches(a.dir, 'OFF', chart_meta)
    if rgb_off is None:
        raise SystemExit(f'Missing OFF capture in {a.dir / "OFF"}')
    y_off, cb_off, cr_off = rgb_to_ycc01(rgb_off)
    c_off = np.hypot(cb_off, cr_off)
    ang_off = np.arctan2(cr_off, cb_off) % (2.0 * np.pi)
    chroma_mask = c_off > 0.06
    mid_mask = (rgb_off.min(axis=1) > 0.04) & (rgb_off.max(axis=1) < 0.96)
    print(f'Loaded OFF: {len(names)} patches ({chroma_mask.sum()} chromatic, {mid_mask.sum()} unclipped)\n')

    # 1. CAL_TONE
    rgb_on, _ = load_patches(a.dir, 'CAL_TONE', chart_meta)
    if rgb_on is not None:
        mp = manifest['CAL_TONE']['mp01']
        tones_f = np.array([mp['tone_r'], mp['tone_g'], mp['tone_b']], dtype=np.float64) / 4096.0
        pred = hl._mipu_forward(np.power(rgb_off, 2.2), tones_f, [0.0] * 6, [1.0] * 5, gamma=2.2)
        print('=== 1. CAL_TONE (R^0.75, G^1.0, B^1.40) ===')
        print(f'  model vs measured: {de_stats(pred, rgb_on)}')
        for ch, ch_name in enumerate(('R', 'G', 'B')):
            err = (rgb_on[:, ch] - pred[:, ch]) * 255.0
            print(f'  {ch_name} residual (meas - pred, /255): mean {err.mean():+.2f}, std {err.std():.2f}, max {np.max(np.abs(err)):.2f}')
        print()

    # 2. CAL_Y2C_LO & CAL_Y2C_HI
    for pname, target_scale in (('CAL_Y2C_LO', 0.50), ('CAL_Y2C_HI', 1.50)):
        rgb_on, _ = load_patches(a.dir, pname, chart_meta)
        if rgb_on is not None:
            y_on, cb_on, cr_on = rgb_to_ycc01(rgb_on)
            c_on = np.hypot(cb_on, cr_on)
            m = chroma_mask & (rgb_on.min(axis=1) > 0.02) & (rgb_on.max(axis=1) < 0.98)
            ratios = c_on[m] / c_off[m]
            ang_on = np.arctan2(cr_on[m], cb_on[m]) % (2.0 * np.pi)
            dang = np.degrees((ang_on - ang_off[m] + np.pi) % (2.0 * np.pi) - np.pi)
            print(f'=== 2. {pname} (expected chroma scale {target_scale:.2f}x) ===')
            print(f'  chroma ratio: median {np.median(ratios):.3f}, mean {ratios.mean():.3f}, p10..p90 [{np.percentile(ratios, 10):.3f}, {np.percentile(ratios, 90):.3f}]')
            print(f'  hue shift:    median {np.median(dang):+.2f} deg, std {dang.std():.2f} deg')
            print(f'  luma shift:   mean {(y_on[m] - y_off[m]).mean() * 255:+.2f} /255')
            for lo, hi, lbl in ((0.0, 0.35, 'dark'), (0.35, 0.65, 'mid '), (0.65, 1.0, 'high')):
                lm = m & (y_off >= lo) & (y_off < hi)
                if lm.sum() >= 3:
                    print(f'    {lbl} (n={lm.sum():2d}): median ratio {np.median(c_on[lm] / c_off[lm]):.3f}')
            print()

    # 3. CAL_CMAT
    rgb_on, _ = load_patches(a.dir, 'CAL_CMAT', chart_meta)
    if rgb_on is not None:
        print('=== 3. CAL_CMAT (cyclic +0.20: G->R, B->G, R->B) ===')
        id_t = np.tile(np.linspace(0.0, 1.0, 17), (3, 1))
        cmat_6 = [0.20, 0.0, 0.0, 0.20, 0.20, 0.0]
        cmat_6_T = [0.0, 0.20, 0.20, 0.0, 0.0, 0.20]
        for label, c6 in (('normal   ', cmat_6), ('transpose', cmat_6_T)):
            pred = hl._mipu_forward(np.power(rgb_off, 2.2), id_t, c6, [1.0] * 5, gamma=2.2)
            print(f'  {label} (gamma=2.2): {de_stats(pred, rgb_on)}')
        best_g, best_de = 2.2, 999.0
        for g in np.linspace(1.0, 3.4, 49):
            pred = hl._mipu_forward(np.power(rgb_off, g), id_t, cmat_6, [1.0] * 5, gamma=g)
            de = ev.delta_e2000(ev.srgb_to_lab(pred), ev.srgb_to_lab(rgb_on)).mean()
            if de < best_de:
                best_g, best_de = g, de
        print(f'  best effective gamma (normal): gamma={best_g:.2f} -> mean dE {best_de:.2f}')
        grey_idx = [i for i, n in enumerate(names) if n.startswith('grey_')]
        gdiff = np.max(np.abs(rgb_on[grey_idx] - rgb_off[grey_idx])) * 255.0
        print(f'  grey neutrality max |on - off|: {gdiff:.2f} /255\n')

    # 4. CAL_HSL_ROT
    rgb_on, _ = load_patches(a.dir, 'CAL_HSL_ROT', chart_meta)
    if rgb_on is not None:
        y_on, cb_on, cr_on = rgb_to_ycc01(rgb_on)
        c_on = np.hypot(cb_on, cr_on)
        m = chroma_mask & (rgb_on.min(axis=1) > 0.02) & (rgb_on.max(axis=1) < 0.98)
        ang_on = np.arctan2(cr_on[m], cb_on[m]) % (2.0 * np.pi)
        dang = np.degrees((ang_on - ang_off[m] + np.pi) % (2.0 * np.pi) - np.pi)
        ratios = c_on[m] / c_off[m]
        print('=== 4. CAL_HSL_ROT (A=231, B=+110 -> model expects -25.5 deg in atan2(Cr,Cb)) ===')
        print(f'  measured hue shift: median {np.median(dang):+.2f} deg, mean {dang.mean():+.2f} deg, std {dang.std():.2f} deg')
        print(f'  chroma ratio:       median {np.median(ratios):.3f}, mean {ratios.mean():.3f}')
        print(f'  luma shift:         mean {(y_on[m] - y_off[m]).mean() * 255:+.2f} /255\n')

    # 5. CAL_HSL_SEC
    rgb_on, _ = load_patches(a.dir, 'CAL_HSL_SEC', chart_meta)
    if rgb_on is not None:
        y_on, cb_on, cr_on = rgb_to_ycc01(rgb_on)
        c_on = np.hypot(cb_on, cr_on)
        m = chroma_mask & (rgb_on.min(axis=1) > 0.02) & (rgb_on.max(axis=1) < 0.98)
        ratios = c_on[m] / c_off[m]
        th_m = ang_off[m]
        best = None
        for direction in (+1, -1):
            for deg0 in np.linspace(0.0, 359.0, 360):
                th0 = math.radians(deg0)
                phi = direction * (th_m - th0)
                wave = 0.40 * np.cos(phi) + 0.15 * np.sin(2.0 * phi)
                # Fit ratios ~= c0 + amp * wave
                X = np.column_stack([np.ones_like(wave), wave])
                coef, _, _, _ = np.linalg.lstsq(X, ratios, rcond=None)
                if coef[1] <= 0:
                    continue
                err = float(np.sqrt(np.mean((ratios - X @ coef) ** 2)))
                if best is None or err < best[0]:
                    best = (err, direction, deg0, float(coef[0]), float(coef[1]))
        print('=== 5. CAL_HSL_SEC (32-sector origin & direction) ===')
        if best is not None:
            err, direction, deg0, c0, amp = best
            dir_str = 'CCW (+1, same as atan2(Cr,Cb))' if direction == 1 else 'CW (-1, reversed)'
            print(f'  best fit: sector-0 origin = {deg0:.1f} deg, direction = {dir_str}')
            print(f'  offset = {c0:.3f} (ideal 1.000), amplitude scale = {amp:.3f} (ideal 1.000), RMSE = {err:.4f}')
        print()

    # 6. CAL_HSL_EF
    rgb_on, _ = load_patches(a.dir, 'CAL_HSL_EF', chart_meta)
    if rgb_on is not None:
        y_on, cb_on, cr_on = rgb_to_ycc01(rgb_on)
        m = chroma_mask & mid_mask & (rgb_on.min(axis=1) > 0.02) & (rgb_on.max(axis=1) < 0.98)
        dy = y_on[m] - y_off[m]
        X = np.column_stack([cb_off[m], cr_off[m], np.ones(m.sum())])
        coef, _, _, _ = np.linalg.lstsq(X, dy, rcond=None)
        pred_dy = X @ coef
        rmse = float(np.sqrt(np.mean((dy - pred_dy) ** 2))) * 255.0
        print('=== 6. CAL_HSL_EF (E=+100, F=0 -> model expects dY = +0.391*Cb + 0*Cr) ===')
        print(f'  fitted dY = {coef[0]:+.4f}*Cb {coef[1]:+.4f}*Cr {coef[2]:+.4f}  (RMSE {rmse:.2f} /255)')
        print(f'  in Q8 units: E_eff = {coef[0] * 256:+.1f}, F_eff = {coef[1] * 256:+.1f}\n')


if __name__ == '__main__':
    main()
