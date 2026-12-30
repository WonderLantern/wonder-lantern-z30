# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Bundle two local QNNs, the background verifier and the sparse ranking MLP."""

import struct
import json
import numpy as np


def header(folder, path):
    assert json.loads((folder / 'eye_params.json').read_text()) == [10, 96, 3]
    mlp = np.load(folder.parent / 'sparse01/sparse.npz')
    guard = np.load(folder / 'guard.npz')
    lines = [
        '#ifdef BIRD_ONE',
        '#define SP_FLOOR 117u',
        '#else',
        '#define SP_FLOOR 111u',
        '#endif',
        f'#define SP_BIAS {int(mlp["c"])}',
        f'#define GUARD_BIAS {int(guard["b"])}',
    ]
    for name, a, shape in [
        ('sp_w', mlp['w'], (32, 336)),
        ('sp_b', mlp['b'], (32,)),
        ('sp_v', mlp['v'], (32,)),
        ('guard_w', guard['w'], (320,)),
    ]:
        assert a.shape == shape
        lines.append(f'static const int{8 * a.itemsize}_t {name}[] = {{')
        lines.extend(','.join(map(str, group)) + ',' for group in a.reshape(-1, 16))
        lines.append('};')
    for name, side, output in [('body', 32, 16), ('pupil', 16, 64)]:
        blob = (folder / (name + '.qnn')).read_bytes()
        h = struct.unpack_from('<16I', blob)
        assert h[0] == 0x314E4E51 and h[1] == len(blob) and h[3] <= 25280 and h[11] == output
        assert h[4] + side * side <= h[3] and h[9] + output <= h[3]
        lines.append(f'static const uint8_t {name}_data[] __attribute__((aligned(8))) = {{')
        for i in range(0, len(blob), 32):
            lines.append(','.join(map(str, blob[i : i + 32])) + ',')
        lines.append('};')
    path.write_text('\n'.join(lines) + '\n', encoding='ascii')
