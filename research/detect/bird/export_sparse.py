# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Generate an integer-only header for the optional bird injection build."""

import json
import numpy as np


def header(folder, path):
    params = json.loads((folder / 'report.json').read_text())['params']
    limit, floor, cut, gate = params
    assert 0 < limit <= 56 and 106 <= floor < 126 and 56 <= gate <= 255
    model = np.load(folder / 'sparse.npz')
    eye = np.load(folder / 'eye.npz')
    lines = [
        f'#define SP_HALF {limit * 8}u',
        f'#define SP_FLOOR {floor}u',
        f'#define SP_CUT {int(cut)}',
        f'#define SP_GATE {gate}u',
        f'#define SP_BIAS {int(model["c"])}',
    ]
    for name, a, shape in [
        ('sp_w', model['w'], (32, 336)),
        ('sp_b', model['b'], (32,)),
        ('sp_v', model['v'], (32,)),
        ('xy_w', eye['w'], (2, 1280)),
        ('xy_b', eye['b'], (2,)),
    ]:
        assert a.shape == shape and a.dtype == ('int32' if name.endswith('_b') else 'int8')
        assert np.max(np.abs(a.astype('i8'))) < 100_000_000
        lines.append(f'static const int{a.itemsize * 8}_t {name}[] = {{')
        for group in a.reshape(-1, min(16, a.size)):
            lines.append(','.join(map(str, group)) + ',')
        lines.append('};')
    path.write_text('\n'.join(lines) + '\n', encoding='ascii')
