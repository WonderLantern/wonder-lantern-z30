# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Cross-check the full sparse model against camera records and eye ground truth."""

import json
import numpy as np
import torch
import inject_bird as inj
import inject_eyes
import v2_data as d
import v2_candidates as c
import usb_v2_check as usb
import sparse_eye
from eval_sparse import Sparse, OUT


def check(split, cache, params, fast=False, verify=True):
    r = Sparse(split, 4 if fast else 6)
    keep, extra = r.run(*params)
    ids = np.flatnonzero(keep & (r.v >= 128) & (r.v < (180 if fast else 256)))
    if split == 'hw':
        frames = np.load(inj.SET_DIR / 'pictures.npy')[:, 16:240, 32:352]
        crops = [c.crop(frames[r.i[j]], *r.a[j, 6:9]) for j in ids]
    else:
        rows = [row for src in d.SOURCES for row in cache.groups[split, src]]
        crops = [c.crop(cache.frame(rows[r.i[j]])[0], *r.a[j, 6:9]) for j in ids]
    x, base = sparse_eye.features(usb.model('be24'), crops)
    np.testing.assert_array_equal(base, r.a[ids, 10:12])
    model = np.load(OUT / 'eye.npz')
    delta = ((x.numpy().astype('i4') @ model['w'].T + model['b'] + 8192) >> 14).clip(-16, 16)
    z = base.numpy() + delta
    r.ex[ids] = (r.a[ids, 6:8] + np.trunc(r.a[ids, 8:9] * (z * 12 - 1530) / 2550)) / 16
    r.eye = r.good(r.ex)
    report = r.metrics(keep, extra)
    if verify and split in ('hw', 'test'):
        if split == 'hw':
            names = range(r.n)
            result = 'bird_sparse_hw250.npz'
        else:
            names = [t['index'] for t in json.loads((inject_eyes.ROOT / 'truth.json').read_text())]
            result = 'eyes_sparse.npz'
        if fast:
            result = result.replace('sparse', 'sparse_fast')
        raw = np.load(inj.OUT_NPZ.with_name(result))['raw'][:, -1].copy().view('<u4')
        count = 0
        for i, w in zip(names, raw, strict=True):
            assert w[2] == 0 and w[1] == 0x92C0
            found = np.flatnonzero(keep & (r.i == i))
            assert len(found) == w[30], (i, found, w[30])
            for j, row in enumerate(found):
                det = w[40 + j * 8 : 48 + j * 8].view('<i4')
                xy = (r.xy[row] + [32, 16]) * 16
                eye = (r.ex[row] + [32, 16]) * 16
                expected = np.r_[xy, eye, r.s[row], r.g[row], int(r.v[row] >= 128)]
                np.testing.assert_array_equal(det[[0, 1, 3, 4, 5, 6, 7]], expected, err_msg=f'{result} {i}')
                count += 1
        report['verified_frames'] = len(raw)
        report['verified_outputs'] = count
    return report


if __name__ == '__main__':
    import sys

    fast = '--fast' in sys.argv
    torch.set_num_threads(3)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    params = json.loads((OUT / 'report.json').read_text())['params']
    results = {}
    for split in ['hw', 'dev', 'cal', 'test']:
        results[split] = check(split, cache, params, fast, '--offline' not in sys.argv)
        print(split, results[split], flush=True)
    (OUT / ('fast_combined.json' if fast else 'combined.json')).write_text(json.dumps(results, indent=2))
