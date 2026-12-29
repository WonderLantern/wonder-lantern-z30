# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Paired stress test on held-out images scaled to 20-39 px. Never used for training."""

import json
import sys
import numpy as np
from PIL import Image, ImageFilter
import inject_bird as inj
import inject_eyes
import v2_data as d

ROOT = inj.HERE / 'data/inject_tiny_eyes'


def make(root=ROOT, seed=412710, exclude=None):
    cache = d.Cache(d.ROOT / 'all', d.build(d.ROOT / 'all'))
    rng = np.random.default_rng(seed)
    excluded = {t['index'] for t in json.loads((inject_eyes.ROOT / 'truth.json').read_text())}
    used = set()
    previous_roots = [] if exclude is None else (exclude if isinstance(exclude, tuple) else (exclude,))
    for folder in previous_roots:
        previous = json.loads((folder / 'truth.json').read_text())
        excluded.update(t['index'] for t in previous)
        used.update(t['background'] for t in previous)
    rows = cache.groups['test', 'fine']
    bg = cache.groups['test', 'neg']
    negatives = [n for n in rng.permutation(len(bg)) if n not in used]
    truth = []
    frames = []
    for i in rng.permutation(len(rows)):
        if i in excluded:
            continue
        row = rows[i]
        t = np.array(row['gt'][0], float)
        if not t[14] or max(t[10], t[13]) <= 0 or t[6] <= 0:
            continue
        im = Image.fromarray(cache.raw(row))
        factor = rng.uniform(20, 39) / np.sqrt((t[2] - t[0]) * (t[3] - t[1]))
        w, h = round(im.width * factor), round(im.height * factor)
        if not (20 <= w <= 260 and 20 <= h <= 200 and factor < 1):
            continue
        x = int(rng.integers(0, d.W - w + 1))
        y = int(rng.integers(0, d.H - h + 1))
        sx = w / im.width
        sy = h / im.height
        t[[0, 2, 8, 11]] = t[[0, 2, 8, 11]] * sx + x + 32
        t[[1, 3, 9, 12]] = t[[1, 3, 9, 12]] * sy + y + 16
        if min(t[2] - t[0], t[3] - t[1]) < 12 or not 20 <= np.sqrt((t[2] - t[0]) * (t[3] - t[1])) < 40:
            continue
        b = int(negatives[len(truth)])
        canvas = Image.fromarray(cache.frame(bg[b])[0])
        mask = Image.new('L', (w, h), 0)
        mask.paste(255, (2, 2, w - 2, h - 2))
        canvas.paste(im.resize((w, h), Image.Resampling.BILINEAR), (x, y), mask.filter(ImageFilter.GaussianBlur(2)))
        frame = np.full((256, 384), 110, 'u1')
        frame[16:240, 32:352] = np.asarray(canvas)
        frames.append(frame)
        truth.append(
            dict(
                index=int(i),
                background=b,
                is_bird=True,
                boxes=[t[:4].tolist()],
                eyes=t[8:14].reshape(2, 3).tolist(),
                scale=float(t[6] * np.sqrt(sx * sy)),
            )
        )
        if len(frames) == 250:
            break
    assert len(frames) == 250
    root.mkdir(parents=True, exist_ok=True)
    (root / 'truth.json').write_text(json.dumps(truth))
    np.save(root / 'pictures.npy', np.stack(frames))


if __name__ == '__main__':
    if sys.argv[1] == 'make':
        make()
    elif sys.argv[1] == 'run':
        assert inj.MODE in ('p2', 'body_one', 'dense', 'rank', 'kd', 'guard', 'real', 'wide', 'flow')
        path = inj.OUT_NPZ.with_name('tiny_' + inj.MODE + '.npz')
        inj.run_usb(set_dir=ROOT, out_npz=path)
        inject_eyes.score(path, ROOT)
