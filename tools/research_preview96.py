# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Issue 96: offline, four-strength HS01 search for 64 MiB Photo LUT only.

Run python tools/research_preview96.py [--jobs 4] [file.cube ...].
Print JSON. No firmware, NP3, capture table or preset files are written.
"""
import argparse
import json
from concurrent.futures import ProcessPoolExecutor

import eval_rgb65_preview as ev
from eval_rgb65_preview import hl, np, srgb_to_lab, delta_e2000
from lv_preview_check import ycc_to_rgb

HW = np.asarray(hl.HSL_HUE_TO_HW)


def frames(grid, params, ys, n, seed, payload=None, points=None):
    if payload is None:
        stock, pre = ev.samples(n, seed)
        full = hl.trilinear_cube_numpy(grid.astype(float) / 65535, stock)
        targets = [stock + w * (full - stock) for w in ev.STRENGTHS]
    else:
        # Uniform patches: no spatial chroma averaging or JPEG encoding.
        if points is None:
            ycc = np.random.default_rng(seed).integers(0, 256, (n * 8, 3))
            rgb = ycc_to_rgb(ycc) / 255
            ycc = ycc[((rgb >= 0) & (rgb <= 1)).all(axis=1)][:n]
        else:
            ycc = np.asarray(points, dtype=np.int64)
        stock = ycc_to_rgb(ycc) / 255
        pre = hl._invert_stock_to_pre_lin(stock, y_scale=1, a6_table=hl.Z30_STD_A6_V5_33)
        back = hl._b16_forward_rgb65_hsl(pre, np.tile(ev.U65, (3, 1)), [0]*6, [1]*5, **ev.FWD)
        ok = np.abs(back - stock).max(axis=1) < 1 / 255
        stock, pre, ycc = stock[ok], pre[ok], ycc[ok]
        lut = np.frombuffer(payload, np.uint8).reshape(-1, 4)[ycc @ [1, 256, 65536], :3]
        mid = (ycc + lut + 1) // 2
        targets = [ycc_to_rgb(x.astype(int)) / 255 for x in
                   (lut, (lut + mid + 1) // 2, mid, (ycc + mid + 1) // 2)]
    matrix, curve, gains, _ = params
    for i, w in enumerate(ev.STRENGTHS):
        c = np.maximum.accumulate(w * curve + (1 - w) * ev.U65, axis=1)
        gain = gains if not i else np.array(ys['y2c'][i - 1]) / 1024
        target = srgb_to_lab(targets[i])
        yield stock, pre, target, c, w * matrix, gain, w


def error(frame, sectors, ef_scale=1.0):
    _, pre, target, c, matrix, gain, w = frame
    # Thumb hsl_ab_ok / hsl_ef1: add 2 then arithmetic right shift by 2.
    s = np.floor(w * sectors + (1 - w) * np.array([256, 0, 0, 0]) + 0.5)
    model = dict(ev.FWD, ef_gain=ev.FWD['ef_gain'] * ef_scale)
    out = hl._b16_forward_rgb65_hsl(pre, c, matrix, gain, s, **model)
    return delta_e2000(target, srgb_to_lab(out))


def refine(train, original):
    # Hue is determined before HS01. Each colour sees exactly two adjacent
    # angular sectors, so all even (or all odd) nodes can be varied together.
    groups = []
    for stock, pre, _, c, matrix, _, _ in train:
        _, cb, cr = hl._b16_stage12_ycc(pre, c, matrix, y_scale=1, a6_table=hl.Z30_STD_A6_V5_33)
        left = np.floor((np.arctan2(cr, cb) % (2 * np.pi)) * (32 / (2 * np.pi))).astype(int) % 32
        groups.append((left, np.sqrt(hl.photo_weight(stock))))

    def loss(table, parity):
        total = np.zeros(32)
        for frame, (left, weights) in zip(train, groups):
            sector = HW[(left + (left % 2 != parity)) % 32]
            total += np.bincount(sector, weights * error(frame, table), minlength=32)
        return total

    table = original.copy()
    for step in (8, 4, 2, 1):
        for parity in (0, 1):
            active = HW[parity::2]
            best = loss(table, parity)
            for k, (lo, hi) in enumerate(((64, 512), (-256, 256), (-474, 474), (-474, 474))):
                start = table[active, k].copy()
                for sign in (-1, 1):
                    trial = table.copy()
                    trial[active, k] = np.clip(start + sign * step, lo, hi)
                    cost = loss(trial, parity)
                    take = cost < best
                    table[take, k] = trial[take, k]
                    best = np.minimum(best, cost)
    return table


def select(check, old, candidate):
    """Reject the whole preset if one strength fails independent checks."""
    for frame in check:
        a, b = error(frame, old), error(frame, candidate)
        if b.mean() > a.mean() or np.percentile(b, 95) > np.percentile(a, 95) + 0.05:
            return old
        for mask in ev.regions(frame[0], frame[2]).values():
            if mask.sum() >= 20 and b[mask].mean() > a[mask].mean() + 0.05:
                return old
    return candidate


def compare(name, grid, blocks, ys):
    params = ev.unpack(*blocks)
    old = params[-1]
    if old is None or blocks[0]['flags'] & hl.MIPU_FLAG_BW:
        return dict(name=name, skipped=True)
    train = list(frames(grid, params, ys, 2048, 96))
    candidate = refine(train, old)
    payload = hl.generate_yf4_payload(grid)
    new = select(frames(grid, params, ys, 8192, 296, payload), old, candidate)
    # Round-trip the candidate through the existing header field.
    packed = hl.pack_hs01_block(dict(blocks[1], sectors=new.astype(int).tolist()))
    assert np.array_equal(np.frombuffer(packed, '<i2', offset=8).reshape(32, 4), new)
    return measure(name, grid, params, ys, payload, old, new)


def measure(name, grid, params, ys, payload, old, new):
    rows = []
    for frame in frames(grid, params, ys, 32768, 396, payload):
        stock, _, target, *_, w = frame
        a, b = error(frame, old), error(frame, new)
        masks = ev.regions(stock, target)
        row = dict(w=w, mean=[a.mean(), b.mean()], p95=[np.percentile(x, 95) for x in (a, b)])
        if not np.array_equal(old, new):
            for scale in (0.8, 1.2):
                row[f'ef_multiplier_{scale}'] = [error(frame, s, scale).mean() for s in (old, new)]
        for key, mask in masks.items():
            if mask.sum() >= 20:
                row[key] = [a[mask].mean(), b[mask].mean()]
        rows.append(row)
    return dict(name=name, changed=not np.array_equal(old, new), samples=len(stock), rows=rows)


def evaluate(source):
    name, text = source
    grid = hl.resample_to_65_u16(*hl.parse_cube_text(text))
    blocks = hl.compile_grid65_to_rgb65_isp(grid)
    return compare(name, grid, blocks, hl.compile_strength_y2c(grid, *blocks))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='*')
    parser.add_argument('--jobs', type=int, default=2)
    args = parser.parse_args()
    with ProcessPoolExecutor(args.jobs) as pool:
        print(json.dumps(list(pool.map(evaluate, ev.sources(args.paths))), indent=2))
