# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Real background crops and false-rejection mining for the 32-pixel native verifier."""

import json
import numpy as np
import torch
from PIL import Image
import v2_data as data
from kd_replay import Replay, OUT as KD, build

OUT = KD.parent / 'field01'


def extract(im, g, rng, repeat):
    l, t, r, b = g[:4]
    size = np.sqrt((r - l) * (b - t))
    for i in range(repeat):
        # Keep original neighbours, including sky and vegetation. No pasted birds.
        scale = min(1.0, rng.uniform(11, 39) / size)
        if not i:
            scale = min(320 / im.width, 228 / im.height, 1.0)
        if not 8 <= size * scale <= 46:
            continue
        cx = (r + l) / 2 + np.clip(rng.normal() * 0.16, -0.36, 0.36) * (r - l)
        cy = (t + b) / 2 + np.clip(rng.normal() * 0.16, -0.36, 0.36) * (b - t)
        side = round(32 / scale)
        x, y = round(cx - side / 2), round(cy - side / 2)
        if x < 0 or y < 0 or x + side > im.width or y + side > im.height:
            continue
        eyes = [((u - x) / side - 0.5, (v - y) / side - 0.5) for u, v, a in np.reshape(g[8:14], (2, 3)) if a > 0]
        ex, ey = min(eyes, key=lambda q: q[0] ** 2 + q[1] ** 2, default=(1, 1))
        vis = max(abs(ex), abs(ey)) < 0.455
        a = im.resize((32, 32), Image.Resampling.BILINEAR, (x, y, x + side, y + side))
        yield np.asarray(a), [1, ex if vis else 0, ey if vis else 0, int(vis), size * scale]


def save(name, items):
    x, y, idx = zip(*items, strict=True)
    y = np.array(y, 'f4')
    print(
        name, len(x), 'photos', len(set(idx)), 'positive', int(y[:, 0].sum()), 'visible', int(y[:, 3].sum()), flush=True
    )
    np.savez(OUT / (name + '.npz'), x=np.stack(x), y=y, ids=np.array(idx, dtype='i4'))


def mine(rows, cache, rng, model):
    mined = []
    frames = []
    labels = []

    def run():
        pred = model.raw(np.stack(frames))
        for im, (idx, src, gt), row in zip(frames, labels, pred, strict=True):
            if not row[73]:
                continue
            j, s, z, v, slot, best, local, action = map(int, row[72:80])
            x = j // 4 % 40 * 8 + j % 2 * 4 + 2
            y = j // 160 * 8 + j // 2 % 2 * 4 + 2
            hit = None
            for g in gt:
                l, t, r, b = g[:4]
                if g[14] and l <= x <= r and t <= y <= b and 9**2 <= (r - l) * (b - t) <= 48**2:
                    hit = g
                    break
            # Do not label unannotated regions in bird photos as background.
            if hit is None and src != 'neg':
                continue
            eye = (0, 0, 0)
            if hit is not None:
                for u, w, a in np.reshape(hit[8:14], (2, 3)):
                    if a > 0 and max(abs(u - x), abs(w - y)) < 15:
                        eye = ((u - x) / 32, (w - y) / 32, 1)
                        break
            patch = im[np.clip(np.arange(y - 16, y + 16), 0, 223)[:, None], np.clip(np.arange(x - 16, x + 16), 0, 319)]
            mined.append(
                (
                    patch,
                    [int(hit is not None), *eye, int(row[30] == 0), s, z, v, local % 256, local // 256, action],
                    idx,
                )
            )
        frames.clear()
        labels.clear()

    for idx, r in enumerate(rows):
        if r['split'] not in ('train', 'mine'):
            continue
        src = r['src']
        if src == 'fine':
            g = r['gt'][0]
            h, w = r['shape']
            if (g[2] - g[0]) * (g[3] - g[1]) * min(320 / w, 228 / h) ** 2 > 78**2:
                continue
        for k in range(dict(fine=5, wild=6, neg=1)[src]):
            im, gt = cache.frame(r, rng if k else None)
            frames.append(im)
            labels.append((idx, src, gt))
            if len(frames) == 128:
                run()
    if frames:
        run()
    save('mined', mined)
    a = np.array([t[1] for t in mined])
    print('old rejected positives', int((a[:, 0] * a[:, 4]).sum()), flush=True)


def main():
    torch.set_num_threads(3)
    OUT.mkdir(exist_ok=True)
    rng = np.random.default_rng(29021)
    root = data.ROOT / 'all'
    rows = data.build(root)
    cache = data.Cache(root, rows)
    assert not {r['sig'] for r in rows if r['split'] in ('train', 'mine')} & {
        r['sig'] for r in rows if r['split'] not in ('train', 'mine')
    }
    for src in ['fine', 'wild']:
        items = []
        for idx, r in enumerate(rows):
            if r['src'] != src or r['split'] not in ('train', 'mine'):
                continue
            im = Image.fromarray(cache.raw(r))
            for g in r['gt']:
                if g[14] and min(g[2] - g[0], g[3] - g[1]) >= 6:
                    items.extend((x, y, idx) for x, y in extract(im, g, rng, 7 if src == 'fine' else 9))
        save(src, items)
    build()
    mine(rows, cache, rng, Replay())
    ids = np.unique(np.concatenate([np.load(OUT / (k + '.npz'))['ids'] for k in ['fine', 'wild', 'mined']]))
    (OUT / 'sources.json').write_text(json.dumps({int(i): [rows[i][k] for k in ('id', 'split', 'src')] for i in ids}))


if __name__ == '__main__':
    main()
