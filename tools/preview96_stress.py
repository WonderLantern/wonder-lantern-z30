# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Issue 96, phase 2. Stress-test HS01 choices without changing camera code.

python tools/preview96_stress.py --jobs 4 --synthetic [--chart patches.json] [--photo image.jpg]
"""
import argparse
import json
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor

import research_preview96 as r
from research_preview96 import ev, hl, np
from lv_preview_check import rgb_to_ycc
import eval_lut_preview as looks


def points(rgb):
    return np.clip(np.rint(rgb_to_ycc(np.asarray(rgb, float))), 0, 255).astype(int)


def muted_points(seed, count):
    # Explicit low chroma coverage. Independent of chart and photo test data.
    rng = np.random.default_rng(seed)
    base = rng.uniform(15, 240, (count, 1))
    return points(np.clip(base + rng.normal(size=(count, 3)) * rng.uniform(0, 36, (count, 1)), 0, 255))


def variants(old, full):
    yield 'joint', full
    yield 'chroma', np.column_stack((full[:, :2], old[:, 2:]))
    yield 'luma', np.column_stack((old[:, :2], full[:, 2:]))
    yield 'half', np.rint((full + old) / 2)


def choose(checks, old, full, trained):
    # All bounds apply per strength. A candidate must beat the baseline on
    # average for *each* response model, including the weakest one.
    base = [(frame, [r.error(frame, old, k) for k in (1., .8, 1.2)]) for frame in checks]

    def score(candidate):
        gain = 0.
        for frame, ref in base:
            b = r.error(frame, candidate)
            a = ref[0]
            if b.mean() > a.mean() or np.percentile(b, 95) > np.percentile(a, 95):
                return -1.
            for mask in ev.regions(frame[0], frame[2]).values():
                if mask.sum() >= 24 and b[mask].mean() > a[mask].mean() + 0.04:
                    return -1.
            margins = [a.mean() - b.mean()]
            for k, baseline in zip((.8, 1.2), ref[1:]):
                margins.append(baseline.mean() - r.error(frame, candidate, k).mean())
            if min(margins) < 0:
                return -1.
            gain += min(margins)
        return gain

    def rank(options):
        best, tag, table = 0., 'original', old
        for label, candidate in options:
            value = score(candidate)
            if value > best:
                best, tag, table = value, label, candidate
        return tag, table

    choices = list(variants(old, full))
    tag, v2 = rank(choices)
    extra = [('table_' + key, s) for key, s in variants(old, trained)]
    return tag, v2, *rank([(tag, v2)] + extra)


def replay_probe(probes, captures):
    """Cross-check a historical HS01-only probe. No fitting to observations."""
    probe = next(p for p in json.loads(Path(probes).read_text(encoding='utf-8'))
                 if p['name'] == 'CAL_HS01_V2')
    def read(label):
        path = Path(captures) / label / 'patches.json'
        return {p['name']: p['rgb'] for p in json.loads(path.read_text(encoding='utf-8'))['patches']}

    off, on = read('OFF'), read(probe['name'])
    if off.keys() != on.keys():
        raise ValueError('Probe patches do not match')
    stock = np.asarray(list(off.values())) / 255.
    measured = np.asarray([on[key] for key in off]) / 255.
    pre = hl._invert_stock_to_pre_lin(stock, y_scale=1, a6_table=hl.Z30_STD_A6_V5_33)
    curve = np.tile(ev.U65, (3, 1))
    back = hl._b16_forward_rgb65_hsl(pre, curve, [0]*6, [1]*5, **ev.FWD)
    ok = np.abs(back - stock).max(axis=1) < 1/255
    frame = stock[ok], pre[ok], ev.srgb_to_lab(measured[ok]), curve, np.zeros(6), np.ones(5), 1.
    table = np.asarray(probe['hs01']['sectors'])
    return dict(n=int(ok.sum()), scales={str(k): ev.stats(r.error(frame, table, k))
                                        for k in (.8, 1., 1.2)})


def test_sets(chart, photo):
    sets = {'uniform': None}
    if chart:
        patches = json.loads(Path(chart).read_text(encoding='utf-8'))['patches']
        sets['chart'] = points([p['rgb'] for p in patches])
    if photo:
        from PIL import Image
        with Image.open(photo) as im:
            pix = np.asarray(im.convert('RGB')).reshape(-1, 3)
        sets['photo'] = points(pix[np.random.default_rng(697).choice(len(pix), 16384)])
    return sets


def study(t, payload, full, sets):
    name, grid, blocks, ys = t
    params = ev.unpack(*blocks)
    old = params[-1]

    def sample(n, seed, data=None):
        return list(r.frames(grid, params, ys, n, seed, payload, data))

    v1 = r.select(sample(8192, 296), old, full)
    train = sample(2048, 796) + sample(0, 0, muted_points(797, 1536))
    trained = r.refine(train, old)
    checks = sample(16384, 496) + sample(0, 0, muted_points(497, 4096))
    tag, v2, tag3, v3 = choose(checks, old, full, trained)
    tables = [old, v1, v2, v3]
    result = dict(name=name, v1=not np.array_equal(v1, old), v2=tag, v3=tag3, rows=[])
    if result['v1']:
        for seed, n in [(296, 8192), (396, 32768)]:
            result[str(seed)] = [[np.percentile(r.error(f, s), 95) for s in tables[:2]]
                                 for f in sample(n, seed)]
    for label, data in sets.items():
        for frame in sample(32768, 896, data):
            row = dict(source=label, strength=frame[-1], n=len(frame[0]))
            for scale in ([1., .8, 1.2] if label == 'uniform' else [1.]):
                base = r.error(frame, old, scale)
                errors = [base if np.array_equal(old, s) else r.error(frame, s, scale) for s in tables]
                row[str(scale)] = [x.mean() for x in errors]
                if scale == 1:
                    row['p95'] = [np.percentile(x, 95) for x in errors]
                    for key, mask in ev.regions(frame[0], frame[2]).items():
                        if mask.sum() >= 20:
                            row[key] = [x[mask].mean() for x in errors]
            result['rows'].append(row)
    return result


def evaluate(task):
    (name, text), sets = task
    if text is None:
        grid = looks.grid65_from_function(looks.synthetic_looks()[name])
    else:
        grid = hl.resample_to_65_u16(*hl.parse_cube_text(text))
    blocks = hl.compile_grid65_to_rgb65_isp(grid)
    params = ev.unpack(*blocks)
    if params[-1] is None or blocks[0]['flags'] & hl.MIPU_FLAG_BW:
        return dict(name=name, skipped=True)
    ys = hl.compile_strength_y2c(grid, *blocks)
    full = r.refine(list(r.frames(grid, params, ys, 2048, 96)), params[-1])
    return study((name, grid, blocks, ys), hl.generate_yf4_payload(grid), full, sets)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--chart')
    parser.add_argument('--photo')
    parser.add_argument('--synthetic', action='store_true')
    parser.add_argument('paths', nargs='*')
    args = parser.parse_args()
    sources = ev.sources(args.paths)
    if args.synthetic:
        sources.extend((key, None) for key in looks.synthetic_looks())
    datasets = test_sets(args.chart, args.photo)
    with ProcessPoolExecutor(args.jobs) as pool:
        print(json.dumps(list(pool.map(evaluate, [(s, datasets) for s in sources])), indent=2))
