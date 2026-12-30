# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Real-context eye supervision at native scale without compositing seams."""

import numpy as np
from PIL import Image
import v2_data as d
from rank_data import OUT


def collect():
    cache = d.Cache(d.ROOT / 'all', d.build(d.ROOT / 'all'))
    rng = np.random.default_rng(13781)
    patches = []
    labels = []
    for row in cache.groups['train', 'fine']:
        t = row['gt'][0]
        if not t[14] or max(t[10], t[13]) <= 0:
            continue
        im = Image.fromarray(cache.raw(row))
        l, u, r, b = t[:4]
        for _ in range(3):
            factor = min(1, rng.uniform(16, 42) / max(1, np.sqrt((r - l) * (b - u))))
            cx = (l + r) / 2 + rng.normal() * min((r - l) * 0.16, 4 / factor)
            cy = (b + u) / 2 + rng.normal() * min((b - u) * 0.16, 4 / factor)
            x = round(cx - 16 / factor)
            y = round(cy - 16 / factor)
            side = round(32 / factor)
            if min(x, y) < 0 or x + side > im.width or y + side > im.height:
                continue
            eyes = [
                ((ex - x) / side - 0.5, (ey - y) / side - 0.5) for ex, ey, v in np.reshape(t[8:14], (2, 3)) if v > 0
            ]
            dx, dy = min(eyes, key=lambda q: q[0] ** 2 + q[1] ** 2)
            if max(abs(dx), abs(dy)) > 0.46:
                continue
            patch = im.resize((32, 32), Image.Resampling.BILINEAR, (x, y, x + side, y + side))
            patches.append(np.array(patch))
            labels.append([1, dx, dy, 1, 1])
    print('real crops', len(labels), flush=True)
    np.savez(OUT / 'views.npz', x=np.stack(patches), y=np.array(labels, 'f4'))


if __name__ == '__main__':
    collect()
