# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fixed-point 32 px full-body views around frozen detector proposals."""

import json
import numpy as np
import sparse_data as sparse
import v2_data as d

OUT = sparse.OUT.parent / 'body01'


def crop(im, x, y, side, size=32):
    step = (int(side) << 12) // size
    offset = np.arange(size) * step + step // 2 - 32768

    def axis(c, n):
        p = (2 * int(c) - int(side)) * 2048 + offset
        return (p >> 16).clip(0, n - 1), ((p >> 16) + 1).clip(0, n - 1), (p >> 8) & 255

    i, j, f = axis(x, im.shape[1])
    a, b, g = axis(y, im.shape[0])

    def row(u):
        return im[u[:, None], i] * (256 - f) + im[u[:, None], j] * f

    return ((row(a) * (256 - g[:, None]) + row(b) * g[:, None] + 32768) >> 16).astype(np.uint8)


def collect(cache, split):
    a = np.load(sparse.OUT / (split + '.npz'))['a']
    truth = json.loads((sparse.OUT / (split + '.json')).read_text())
    images = np.zeros((len(a), 32, 32), np.uint8)
    labels = np.full(len(a), -1, np.int8)
    for i, (src, im, gt) in enumerate(sparse.examples(cache, split)):
        assert truth[i][0] == src and truth[i][1] == gt.tolist()
        lo, hi = np.searchsorted(a[:, 0], [i, i + 1])
        for j in range(lo, hi):
            x, y, w, h = map(int, a[j, 2:6])
            if w * h > 512**2:
                continue
            images[j] = crop(im, x, y, max(256, 3 * max(w, h)))
            labels[j] = 0
            for l, t, r, b, *info in gt:
                if l - 4 <= x / 16 <= r + 4 and t - 4 <= y / 16 <= b + 4:
                    labels[j] = -1
                    ratio = w * h / 64 / max(1, (r - l) * (b - t))
                    if info[-1] > 0 and l <= x / 16 <= r and t <= y / 16 <= b and 0.14 <= ratio <= 5:
                        labels[j] = 1
                        break
    print(split, np.bincount(labels.astype(int) + 1), flush=True)
    np.savez(OUT / (split + '.npz'), x=images, y=labels)


def extras(cache):
    rng = np.random.default_rng(2231)
    crops = []
    for src in ['fine', 'wild']:
        for row in cache.groups['train', src]:
            im = cache.raw(row)
            for g in row['gt']:
                l, t, r, b = g[:4]
                if g[14] <= 0 or min(r - l, b - t) < 12:
                    continue
                cx, cy = (r + l) / 2, (b + t) / 2
                for _ in range(1 if src == 'fine' else 3):
                    side = max(r - l, b - t) * rng.uniform(1.25, 2.0)
                    x, y = [cx, cy] + rng.normal(0, 0.10, 2) * [r - l, b - t]
                    # Low-pass prefilter before subsampling to the small-object view.
                    from PIL import Image

                    a = Image.fromarray(im).crop(
                        (round(x - side / 2), round(y - side / 2), round(x + side / 2), round(y + side / 2))
                    )
                    if x - side / 2 < 0 or y - side / 2 < 0 or x + side / 2 > im.shape[1] or y + side / 2 > im.shape[0]:
                        continue
                    crops.append(np.asarray(a.resize((32, 32), Image.Resampling.BILINEAR)))
    print('extra', len(crops), flush=True)
    np.save(OUT / 'extra.npy', np.stack(crops))


if __name__ == '__main__':
    OUT.mkdir(parents=True, exist_ok=True)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    for split in ['dev', 'train', 'extra', 'cal', 'hw', 'test']:
        if split == 'extra':
            if not (OUT / 'extra.npy').exists():
                extras(cache)
        elif not (OUT / (split + '.npz')).exists():
            collect(cache, split)
