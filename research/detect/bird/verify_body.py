# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Verify every accepted bird and eye against the firmware replay."""

import json
import math
import numpy as np
from eval_body import run, OUT
import inject_eyes
import inject_bird as inj
import sparse_timing
import torch


def verify(split, name):
    skip = 'body_skip' in name
    one = 'body_one' in name or skip
    report, r, k, extra, body = run(split, fast=one or 'body_fast' in name, one=one, skip=skip)
    ids = (
        range(r.n) if split == 'hw' else [t['index'] for t in json.loads((inject_eyes.ROOT / 'truth.json').read_text())]
    )
    raw = np.load(inj.OUT_NPZ.with_name(name + '.npz'))['raw'][:, -1].copy().view('<u4')
    count = 0
    for i, w in zip(ids, raw, strict=True):
        indices = np.r_[np.flatnonzero(k & (r.i == i)), np.flatnonzero(extra & (r.i == i))]
        assert w[1] == 0x92C0 and not w[2] and len(indices) == w[30], (i, len(indices), w[30])
        for j, row in enumerate(indices):
            a = w[40 + j * 8 : 48 + j * 8].view('<i4')
            xy = (r.xy[row] + [32, 16]) * 16
            ex = (r.ex[row] + [32, 16]) * 16 if k[row] else np.zeros(2)
            g = r.g[row] if k[row] else body[row]
            t = r.a[row]
            size = math.isqrt(int(4 * t[4] * t[5]))
            if k[row] and t[9] >= 110:
                scale = round(1024 * math.exp(1.6 * t[15] / 255 - 0.8))
                size = ((t[8] * scale) >> 10) * 10 // 16
            want = np.r_[xy, np.clip(size, 256, 2880), ex, r.s[row], g, int(k[row] and r.v[row] >= 128)]
            np.testing.assert_array_equal(a, want, err_msg=f'{name} {i} row {row}')
            count += 1
    print(name, len(raw), count)
    return count


if __name__ == '__main__':
    torch.set_num_threads(3)
    results = {'bird_outputs': verify('hw', 'bird_body_hw250'), 'eye_outputs': verify('test', 'eyes_body')}
    results.update(fast_bird=verify('hw', 'bird_body_fast_hw250'), fast_eye=verify('test', 'eyes_body_fast'))
    results.update(one_bird=verify('hw', 'bird_body_one_hw250'), one_eye=verify('test', 'eyes_body_one'))
    results.update(skip_bird=verify('hw', 'bird_body_skip_hw250'), skip_eye=verify('test', 'eyes_body_skip'))
    groups = {
        'prior_base': ['bird_sparse_control', 'bird_sparse_control_repeat'],
        'body': ['bird_body_hw250'],
        'base': ['bird_body_control'],
        'fast': ['bird_body_fast_hw250', 'bird_body_fast_repeat'],
    }
    groups['one'] = ['bird_body_one_hw250', 'bird_body_one_repeat']
    groups['skip'] = ['bird_body_skip_hw250', 'bird_body_skip_repeat']
    if inj.OUT_NPZ.with_name('bird_body_repeat.npz').exists():
        groups['body'].append('bird_body_repeat')
    results['bird'] = sparse_timing.check(inj.SET_DIR, groups)
    results['eye'] = sparse_timing.check(
        inject_eyes.ROOT,
        dict(
            base=['eyes_body_control'],
            prior_base=['eyes_targeted'],
            body=['eyes_body'],
            fast=['eyes_body_fast'],
            one=['eyes_body_one', 'eyes_body_one_repeat'],
            skip=['eyes_body_skip', 'eyes_body_skip_repeat'],
        ),
    )
    for group in ['bird', 'eye']:
        for name, val in results[group].items():
            print(group, name, val['pooled'])
    (OUT / 'timing.json').write_text(json.dumps(results, indent=2))
