# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Reproducible visible-eye subset. Always use the same inputs for both camera builds."""

import json
import sys
import numpy as np
import inject_bird as inj
import v2_data as d

ROOT = inj.HERE / 'data/inject_eyes'


def make():
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    pool = cache.groups['test', 'fine']
    truth, pics = [], []
    for i in np.random.default_rng(20261228).permutation(len(pool)):
        row = pool[i]
        im, gt = cache.frame(row)
        t = gt[0]
        if t[14] <= 0 or max(t[10], t[13]) <= 0 or t[6] <= 0:
            continue
        p = np.full((256, 384), 110, dtype=np.uint8)
        p[16:240, 32:352] = im
        pics.append(p)
        box = (t[:4] + [32, 16, 32, 16]).tolist()
        eyes = (t[8:14].reshape(2, 3) + [32, 16, 0]).tolist()
        truth.append(dict(is_bird=True, boxes=[box], eyes=eyes, scale=float(t[6]), index=int(i)))
        if len(pics) == 250:
            break
    assert len(pics) == 250
    ROOT.mkdir(exist_ok=True)
    np.save(ROOT / 'pictures.npy', np.stack(pics))
    (ROOT / 'truth.json').write_text(json.dumps(truth))


def score(path, root=ROOT):
    truth = json.loads((root / 'truth.json').read_text())
    raw = np.load(path)['raw']
    assert len(truth) == len(raw)
    hit = []
    for t, frame in zip(truth, raw):
        r = inj.parse_result(frame[-1].tobytes())
        assert not r['bad'] and r['cmd'] == 0x92C0
        l, u, x, y = t['boxes'][0]
        dist = [
            np.hypot(p['ex'] - ex, p['ey'] - ey) / t['scale']
            for p in r['dets']
            if p['eye_ok'] and l <= p['cx'] <= x and u <= p['cy'] <= y
            for ex, ey, vis in t['eyes']
            if vis > 0
        ]
        hit.append(min(dist, default=100))
    a = np.array(hit)
    print(path.name, 'within 5/10/15% of head width', [(a <= v).sum().item() for v in (0.05, 0.1, 0.15)])
    return a


if __name__ == '__main__':
    if sys.argv[1] == 'make':
        make()
    elif sys.argv[1] == 'run':
        assert inj.MODE in (
            'targeted',
            'sparse',
            'sparse_fast',
            'body',
            'body_fast',
            'body_one',
            'body_skip',
            'p2',
            'dense',
            'rank',
            'kd',
            'guard',
            'real',
            'wide',
            'flow',
        )
        path = inj.OUT_NPZ.with_name('eyes_' + inj.MODE + '.npz')
        inj.run_usb(set_dir=ROOT, out_npz=path)
        score(path)
    elif sys.argv[1] == 'compare':
        a, b = [
            score(inj.OUT_NPZ.with_name('eyes_' + n + '.npz'))
            for n in ('targeted', sys.argv[2] if len(sys.argv) > 2 else 'sparse')
        ]
        print('gained / lost', ((a > 0.1) & (b <= 0.1)).sum(), ((b > 0.1) & (a <= 0.1)).sum())
