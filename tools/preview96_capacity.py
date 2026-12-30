# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Offline ISP capacity experiment for #96. NumPy + SciPy, no camera access.

Compare shared and strength-specific fits. Evaluate the same four strengths and
capture-table targets as research_preview96. No firmware or LUT is exported.
"""
import argparse
import json
from concurrent.futures import ProcessPoolExecutor

import preview96_stress as stress
from preview96_stress import r, ev, hl, np, looks
from scipy import sparse
from scipy.sparse.linalg import spsolve

Y5 = np.array([.125, .25, .5, .75, .875])
ORDER = np.array(hl.HSL_HUE_TO_HW)
MODES = ('hs', 'hs_rgb', 'hs_rgb_y5', 'hs_rgb_y17', 'six_rgb_y17')


def prepare(grid, params, ys, payload, sets):
    datasets = dict(sets, muted=stress.muted_points(911, 1536), train=None, validate=None)
    data = {}
    for label, points in datasets.items():
        n, seed = {'train': (3072, 910), 'validate': (4096, 912)}.get(label, (16384, 913))
        data[label] = list(r.frames(grid, params, ys, n, seed, payload, points))
    return data


def initial(frame, sectors, mode):
    _, _, _, curve, _, gains, w = frame
    hs = np.floor(w * sectors + (1-w) * np.array([256., 0., 0., 0.]) + .5)[ORDER].T / 256
    if mode.startswith('six'):
        hs = np.vstack([hs, -hs[1], hs[0]])
    axis = np.linspace(0, 1, 17) if mode.endswith('17') else Y5
    return [*hs, *curve, np.interp(axis, Y5, gains)]


def pair(x, size, wrap=False):
    j = np.floor(x).astype(int)
    if not wrap:
        j = np.clip(j, 0, size-2)
    f = np.clip(x-j, 0, 1)
    return j % size, (j+1) % size, f


def interpolate(table, indices):
    a, b, f = indices
    return table[a] * (1-f) + table[b] * f


class Model:
    def __init__(self, frame):
        stock, pre, self.target, _, matrix, self.gains, self.w = frame
        a, b, c, d, e, f = matrix
        mat = np.array([[1-a-b, a, b], [c, 1-c-d, d], [e, f, 1-e-f]])
        x = np.clip(pre @ mat.T, 0, 1) ** (1/2.2)
        self.rgb = [pair(v*64, 65) for v in x.T]
        self.weights = hl._de2000_weights(self.target)
        self.weight = np.sqrt(hl.photo_weight(stock))

    def forward(self, p, ef=1., phase=0., gain_index='raw'):
        red, green, blue = [interpolate(v, ix) for v, ix in zip(p[-4:-1], self.rgb)]
        raw = .299*red + .587*green + .114*blue
        axis = np.linspace(0, 1, 33)
        y = np.interp(raw, axis, hl.Z30_STD_B16_33)
        gain = np.interp(raw, axis, hl.Z30_STD_A6_V5_33)
        cb = (-.168736*red - .331264*green + .5*blue)*gain
        cr = (.5*red - .418688*green - .081312*blue)*gain
        hue = pair(np.arctan2(cr, cb)*(16/np.pi) + phase, 32, True)
        a, b, e, f, *extra = [interpolate(v, hue) for v in p[:-4]]
        c, d = extra if extra else (-b, a)
        y = y + ef*hl.HSL_EF_GAIN_V5*(e*cb + f*cr)
        n = len(p[-1])
        ix = raw if gain_index == 'raw' else y
        pos = ix*16 if n == 17 else np.interp(ix, Y5, np.arange(5))
        gi = pair(pos, n)
        scale = interpolate(p[-1], gi)
        u, v = (a*cb+b*cr)*scale, (c*cb+d*cr)*scale
        out = np.stack((y+1.402*v, y-.344136*u-.714136*v, y+1.772*u), axis=1)
        return ev.srgb_to_lab(out), [hue]*(len(p)-4) + self.rgb + [gi]

    def error(self, p, **kw):
        return ev.delta_e2000(self.target, self.forward(p, **kw)[0])

    def residual(self, lab):
        l, a, b = (lab-self.target).T
        wl, wc, wh, x, y = self.weights
        return np.stack((l*wl, (a*x+b*y)*wc, (b*x-a*y)*wh), axis=1)


def project(p, base):
    # Bound deviations from the reference, then quantize the actual parameters.
    out = []
    for v, ref in zip(p, base):
        if len(v) == 65:
            v = np.maximum.accumulate(np.clip(v, np.maximum(0, ref-.04), np.minimum(1, ref+.04)))
            q = 4095
        elif len(v) == 32:
            v = np.clip(v, ref-.125, ref+.125)
            q = 256
        else:
            v = np.clip(v, np.maximum(0, ref-.15), np.minimum(2.5, ref+.15))
            q = 1024
        out.append(np.rint(v*q)/q)
    return out


def fit(model, base, mode, iterations=3):
    # Every sample touches only two neighbours per parameter family.
    # A uniform offset gives the local derivative; distribute it to those two nodes.
    active = len(base) - (4 if mode == 'hs' else 1 if mode == 'hs_rgb' else 0)
    p = base
    sizes = [len(v) for v in base[:active]]
    offsets = np.cumsum([0]+sizes)
    regularizers = []
    for n in sizes:
        eye = np.eye(n)
        diff = eye - np.roll(eye, 1, axis=0)
        if n != 32:
            diff = diff[1:]
        reg, smooth = {65:(80, 240), 32:(28, 46), 5:(25, 20), 17:(25, 48)}[n]
        regularizers.append(sparse.coo_matrix(np.vstack((eye*reg, diff*smooth))))
    penalty = sparse.block_diag(regularizers, format='csr')
    prior = penalty.T @ penalty
    def system(model, p, blend):
        lab, ix = model.forward(p)
        resid = model.residual(lab)
        weights = model.weight / np.sqrt(1 + np.linalg.norm(resid, axis=1))
        vals, cols = [], []
        for i in range(active):
            pert = p.copy()
            pert[i] = p[i]+1.e-4
            derivative = (1 if sizes[i] == 5 else blend) * (model.residual(model.forward(pert)[0])-resid)*1.e4
            left, right, frac = ix[i]
            for col, factor in ((left, 1-frac), (right, frac)):
                vals.append((derivative*(weights*factor)[:, None]).ravel())
                cols.append(np.repeat(col+offsets[i], 3))
        jac = sparse.csr_matrix((np.stack(vals, 1).ravel(), np.stack(cols, 1).ravel(),
                                 np.arange(resid.size+1)*len(cols)), shape=(resid.size, offsets[active]))
        return jac, (resid*weights[:, None]).ravel()

    shared = isinstance(model, list)
    if shared:
        if mode != 'hs_rgb_y5' or len(model) != 4:
            raise ValueError('Shared fit requires four strengths and the current Y5 layout')
        # Shared RG01/HS01, one independent Q10 row for each strength.
        prior = sparse.block_diag([prior] + [prior[-5:, -5:]] * 3, format='csr')
        base = base + [m.gains for m in model[1:]]
        p = base
        offsets = np.append(offsets, offsets[-1] + np.arange(1, 4)*5)
    for _ in range(iterations):
        if shared:
            jacobians, residuals = [], []
            for idx, m in enumerate(model):
                j, res = system(m, blended(p, idx), m.w)
                jacobians.append(sparse.hstack((j[:, :-5], sparse.csr_matrix((len(res), idx*5)),
                                                j[:, -5:], sparse.csr_matrix((len(res), (3-idx)*5)))))
                residuals.append(res)
            jac = sparse.vstack(jacobians, format='csr')
            residual = np.concatenate(residuals)
        else:
            jac, residual = system(model, p, 1.)
        shift = np.concatenate([v-b for v, b in zip(p, base)][:len(offsets)-1])
        step = spsolve(jac.T @ jac + prior, -jac.T @ residual - prior @ shift)
        p = project([v+step[a:b] for v, a, b in zip(p, offsets, offsets[1:])], base) + base[len(offsets)-1:]
    return p


def blended(p, idx):
    w = ev.STRENGTHS[idx]
    hs = [np.floor(256*(w*v + (1-w)*(i == 0)) + .5)/256 for i, v in enumerate(p[:4])]
    return hs + [w*v+(1-w)*ev.U65 for v in p[4:7]] + [p[7+idx]]


def select_mode(row, candidates):
    """Choose on validation colours only, leaving other distributions unseen."""
    eligible = [i for i in candidates if all(v[i] <= v[0] for key, v in row.items()
                                              if key.startswith('validate'))]
    return min([0, *eligible], key=lambda i: row['validate'][i])


def study(name, sectors, data, replay=None):
    rows = []
    trains = []
    for i, w in enumerate(ev.STRENGTHS):
        frame = data['train'][i]
        other = data['muted'][i]
        train = Model(tuple(np.vstack((frame[k], other[k])) if k < 3 else x for k, x in enumerate(frame)))
        trains.append(train)
    shared = fit(trains, initial(data["train"][0], sectors, "hs"), "hs_rgb_y5")
    for i, w in enumerate(ev.STRENGTHS):
        frame, train = data["train"][i], trains[i]
        models = {key: Model(frames[i]) for key, frames in data.items() if key not in ('train', 'muted')}
        baseline = initial(frame, sectors, 'hs')
        np.testing.assert_allclose(models['validate'].error(baseline), r.error(data['validate'][i], sectors), atol=1e-8)
        tables = [baseline] + [fit(train, initial(frame, sectors, mode), mode) for mode in MODES]
        tables.append(blended(shared, i))
        row = dict(w=w)
        if replay is not None:
            from preview96_overlay import check
            row['overlay'] = check(*replay, i, tables[3])
        for label, m in models.items():
            errors = [m.error(p) for p in tables]
            row[label] = [x.mean() for x in errors]
            row[label+'_95'] = [np.percentile(x, 95) for x in errors]
            if label in ('validate', 'uniform'):
                for key, kw in [('lo', dict(ef=.8)), ('hi', dict(ef=1.2)),
                                ('left', dict(phase=-.25)), ('right', dict(phase=.25)),
                                ('post', dict(gain_index='post'))]:
                    row[label+'_'+key] = [m.error(p, **kw).mean() for p in tables]
        row['guarded5'] = select_mode(row, [3])
        row['guarded17'] = select_mode(row, [3, 4])
        rows.append(row)
    return dict(name=name, modes=['baseline', *MODES, 'shared'], rows=rows)


def evaluate(task):
    (name, text), sets, replay = task
    grid = (looks.grid65_from_function(looks.synthetic_looks()[name]) if text is None else
            hl.resample_to_65_u16(*hl.parse_cube_text(text)))
    blocks = hl.compile_grid65_to_rgb65_isp(grid)
    params = ev.unpack(*blocks)
    if params[-1] is None or blocks[0]['flags'] & hl.MIPU_FLAG_BW:
        return dict(name=name, skipped=True)
    ys = hl.compile_strength_y2c(grid, *blocks)
    data = prepare(grid, params, ys, hl.generate_yf4_payload(grid), sets)
    return study(name, params[-1], data, (blocks, ys) if replay else None)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--chart')
    parser.add_argument('--photo')
    parser.add_argument('--overlay', action='store_true', help='Replay all Y5 candidates in Unicorn')
    parser.add_argument('--synthetic', action='store_true')
    parser.add_argument('paths', nargs='*')
    args = parser.parse_args()
    sets = stress.test_sets(args.chart, args.photo)
    sources = ev.sources(args.paths)
    if args.synthetic:
        sources.extend((name, None) for name in looks.synthetic_looks())
    with ProcessPoolExecutor(args.jobs) as pool:
        print(json.dumps(list(pool.map(evaluate, [(s, sets, args.overlay) for s in sources])), indent=2))
