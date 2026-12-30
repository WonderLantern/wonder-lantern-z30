# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Recreate the small-bird and context training sets.

Only train, mine and dev images are used. The full Flow worker is compiled
without hybrid heads to mine its own errors, avoiding a dependency on
weights that this training is supposed to produce. The native and synthetic
sets share no train/dev foregrounds or backgrounds. Requires the frozen
rank01, field01, p2_01 and Flow caches plus an MSVC developer shell.
"""

import itertools
import json
import time
from collections import Counter
import numpy as np
from PIL import Image, ImageFilter
import torch
import body_data as bd
import dense_data as dd
import kd_replay
import rank_data as rd
import v2_data as vd


def proposal_features(images):
    # rank_data uses the live frozen integer network on new inputs.
    key = 'hybrid_synthetic'
    if key in dd.EXTRA:
        raise RuntimeError('Synthetic dataset already active')
    dd.EXTRA[key] = None
    try:
        return rd.features(key, images)[0]
    finally:
        del dd.EXTRA[key]


def synthetic(cache, split, number, passes=1, negative=False):
    # Keep background and bird partitions matched for every split.
    birds = cache.groups[split, 'neg' if negative else 'fine']
    backgrounds = cache.groups[split, 'neg']
    rng = np.random.default_rng(4972 + number)
    for k in range(passes):
        for i in rng.permutation(len(birds)):
            row = birds[i]
            h, w = row['shape']
            if not negative:
                gt = np.array(row['gt'][0], float)
                size = np.sqrt((gt[2] - gt[0]) * (gt[3] - gt[1]))
                if gt[14] == 0 or size <= 0 or gt[6] <= 0:
                    continue
                scale = rng.uniform(16, 45) / size
                scale = min(scale, 1.0, 315 / w, 218 / h)
            else:
                gt = None
                scale = rng.uniform(34, 110) / max(h, w)
            width, height = max(10, round(w * scale)), max(10, round(h * scale))
            sx, sy = width / w, height / h
            if gt is not None and min((gt[2] - gt[0]) * sx, (gt[3] - gt[1]) * sy) < 10:
                continue
            x, y = rng.integers(0, 321 - width), rng.integers(0, 225 - height)
            canvas = Image.fromarray(cache.frame(backgrounds[rng.integers(len(backgrounds))])[0])
            im = Image.fromarray(cache.raw(row))
            crop = im.resize(
                (width, height),
                [Image.Resampling.BILINEAR, Image.Resampling.BICUBIC, Image.Resampling.LANCZOS][rng.integers(3)],
            )
            mask = Image.new('L', crop.size, 0)
            edge = int(rng.integers(1, 4))
            mask.paste(255, (edge, edge, width - edge, height - edge))
            canvas.paste(crop, (x, y), mask.filter(ImageFilter.GaussianBlur(rng.uniform(0.6, 3))))
            if gt is not None:
                gt[[0, 2, 4, 8, 11]] = gt[[0, 2, 4, 8, 11]] * sx + x
                gt[[1, 3, 5, 9, 12]] = gt[[1, 3, 5, 9, 12]] * sy + y
                gt[6] *= np.sqrt(sx * sy)
            yield np.asarray(canvas), ('neg', []) if negative else ('fine', [gt.tolist()])


def inputs(images, props):
    # Include a narrow margin for crop jitter. Luma addressing clamps at the crop edge.
    off = np.arange(56) - 28
    axis = np.arange(len(images))[:, None, None, None]
    x = (props[:, :, 0, None, None] + off[None, None, None, :]).clip(0, 319)
    y = (props[:, :, 1, None, None] + off[None, None, :, None]).clip(0, 223)
    return images[axis, y, x]


def labels(props, truth):
    y = np.zeros((*props.shape[:2], 8), 'f4')
    for i, (source, gt) in enumerate(truth):
        if source == 'neg':
            continue
        for j, (x, z, *_) in enumerate(props[i].tolist()):
            for g in gt:
                a, b, c, d = g[:4]
                if not (a - 8 <= x <= c + 8 and b - 8 <= z <= d + 8):
                    continue
                y[i, j, 0] = -1
                if g[14] and a <= x <= c and b <= z <= d and 10**2 <= (c - a) * (d - b) <= 64**2:
                    y[i, j] = [1, 0, 0, 0, g[6], (a + c) / 2 - x, (b + d) / 2 - z, 1 if source == 'fine' else 0]
                    for ex, ey, v in np.reshape(g[8:14], (2, 3)):
                        if v > 0 and max(abs(ex - x), abs(ey - z)) < 21:
                            y[i, j, 1:4] = [ex - x, ey - z, 1]
                            break
                    break
    return y


def save(out, name, batches):
    xx, yy, pp = map(np.concatenate, zip(*batches, strict=True))
    print('save', name, xx.shape, int((yy[:, :, 0] > 0).sum()), int((yy[:, :, 3] > 0).sum()), flush=True)
    np.savez(out / (name + '.npz'), x=xx, y=yy, p=pp)


def base(out, name):
    data = np.load(rd.OUT / (name + '.npz'))['props']
    im, truth = rd.read(name)
    parts = []
    for i in range(0, len(data), 512):
        p = data[i : i + 512]
        parts.append((inputs(im[i : i + 512], p), labels(p, truth[i : i + 512]), p))
    save(out, name, parts)


def create(out, cache, split, number, name, passes=1, negative=False):
    it = synthetic(cache, split, number, passes, negative)
    data = []
    t = time.monotonic()
    while True:
        batch = list(itertools.islice(it, 1024))
        if not batch:
            break
        im = np.stack([a for a, b in batch])
        gt = [b for a, b in batch]
        p = proposal_features(im)
        data.append((inputs(im, p), labels(p, gt), p))
        if len(data) % 5 == 1:
            print(name, 1024 * len(data), round(time.monotonic() - t, 1), flush=True)
    save(out, name, data)


def native(cache, split, model):
    for src in ['neg', 'fine', 'wild']:
        group = cache.groups[split, src]
        for i in range(0, len(group), 128):
            batch = [cache.frame(r) for r in group[i : i + 128]]
            raw = model.raw(np.stack([item[0] for item in batch]), cpu=True).astype('i4')
            for w, (im, gt) in zip(raw, batch, strict=True):
                cands = [(x - 512, y - 256, s, 1) for x, y, s in w[40:56].reshape(-1, 8)[: w[30], :3].tolist()]
                yield im, (src, gt), cands


def ranked(out, cache, split):
    if split == 'train':
        it = zip(dd.frames(split), dd.truth(split), strict=True)
    elif split == 'fine_aug':
        it = synthetic(cache, 'train', 3, 2, False)
    elif split == 'neg_aug':
        it = synthetic(cache, 'train', 4, 1, True)
    elif split == 'dev_aug':
        it = synthetic(cache, 'dev', 1, 2, False)
    else:
        it = zip(dd.frames(split), dd.truth(split), strict=True)
    pr = np.load(out / (split + '.npz'))['p']
    for (im, t), p in zip(it, pr, strict=True):
        v = [(16 * x, 16 * y, 384, 2) for x, y, heat, *_ in p[:2].tolist() if heat >= 95]
        yield im, t, v


def span(s):
    return min(5120, max(1024, s * 5 // 2))


def target(x, y, gts):
    label = 0
    for g in gts:
        a, b, c, d = g[:4]
        if a <= x / 16 <= c and b <= y / 16 <= d and g[14]:
            return 1
        if a - 5 <= x / 16 <= c + 5 and b - 5 <= y / 16 <= d + 5:
            label = -1
    return label


def scene_crops(out, cache, model, name):
    path = out / 'scene' / (name + '.npz')
    if path.exists():
        return
    t0 = time.monotonic()
    it = native(cache, name[7:], model) if name.startswith('native_') else ranked(out, cache, name)
    rng = np.random.default_rng(4127)
    crops = []
    meta = []
    for i, (im, (src, gt), cand) in enumerate(it):
        if name.startswith('native_'):
            for g in gt:
                a, b, c, d = g[:4]
                if not g[14] or min(c - a, d - b) < 8:
                    continue
                side = np.sqrt((c - a) * (d - b))
                for k in range(2):
                    sx, sy = (g[4], g[5]) if k and g[7] else ((a + c) / 2, (b + d) / 2)
                    size = max(18, g[6] if k and g[7] else 0.65 * side)
                    jitter = rng.normal(0, 0.12, 2) * size
                    cand.append(
                        (
                            round((sx + jitter[0]) * 16),
                            round((sy + jitter[1]) * 16),
                            round(size * 16 * rng.uniform(0.72, 1.4)),
                            3,
                        )
                    )
            if src == 'neg':
                x, y = rng.integers(10, [310, 214])
                cand.append((int(x) * 16, int(y) * 16, int(rng.integers(400, 2360)), 4))
        for x, y, s, key in cand:
            true = target(x, y, gt)
            if true < 0 or (true == 0 and key == 3):
                continue
            if key == 2 and true and ((gt[0][2] - gt[0][0]) * (gt[0][3] - gt[0][1])) > 95**2:
                continue
            if not true and src != 'neg' and len(gt) > 0:
                g = gt[0]
                if g[0] - s / 16 <= x / 16 <= g[2] + s / 16 and g[1] - s / 16 <= y / 16 <= g[3] + s / 16:
                    continue
            crops.append(bd.crop(im, x, y, span(s)))
            meta.append((true, key, i, x, y, s))
        if i % 10000 == 0:
            print(name, i, len(crops), round(time.monotonic() - t0, 1), flush=True)
    print('done', name, len(meta), Counter((a, b) for a, b, *_ in meta), round(time.monotonic() - t0, 1), flush=True)
    np.savez(path, x=np.stack(crops), t=np.array(meta, 'i4'))


def validation(out, cache, model, name):
    path = out / 'scene' / (name + '_actual.npz')
    if path.exists():
        return
    x = []
    t = []
    if name == 'dev':
        images, truth, raw = dd.frames('dev'), dd.truth('dev'), np.load(rd.OUT.parent / 'flow01/dev_raw.npy')
    else:
        examples = list(synthetic(cache, 'dev', 1, 2))
        images, truth = zip(*examples, strict=True)
        images = np.stack(images)
        raw = model.raw(images, cpu=True)
    for i in np.flatnonzero(raw[:, 30]):
        a, b, s = map(int, raw[i, 40:43])
        a -= 512
        b -= 256
        v = target(a, b, truth[i][1])
        if v < 0:
            continue
        x.append(bd.crop(images[i], a, b, span(s)))
        t.append((v, 1, i, a, b, s))
    np.savez(path, x=np.stack(x), t=np.array(t, 'i4'))


def prepare(out):
    torch.set_num_threads(3)
    root = vd.ROOT / 'all'
    cache = vd.Cache(root, json.loads((root / 'manifest.json').read_text()))
    (out / 'scene').mkdir(parents=True, exist_ok=True)
    for split in ['dev', 'train', 'mine']:
        if not (out / (split + '.npz')).exists():
            base(out, split)
    for args in [('dev', 1, 'dev_aug', 2), ('train', 3, 'fine_aug', 2), ('train', 4, 'neg_aug', 1, True)]:
        if not (out / (args[2] + '.npz')).exists():
            create(out, cache, *args)
    kd_replay.build(kd=True, guard=True, field=True, wide=True, flow=True)
    model = kd_replay.Replay(kd_replay.OUT / 'guard', field=True, wide=True, flow=True)
    for name in ['native_train', 'native_mine', 'train', 'fine_aug', 'neg_aug', 'dev', 'dev_aug']:
        scene_crops(out, cache, model, name)
    for name in ['dev', 'dev_aug']:
        validation(out, cache, model, name)
