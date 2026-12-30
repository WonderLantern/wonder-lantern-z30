# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Firmware-style Q4 replay, hard-example mining and offline development metrics."""

import math
import numpy as np
import torch
import net_bird as nb
from v2_data import W, H, SOURCES

EXP = [round(math.exp(i * 4 / 255 - 1.5) * 256) for i in range(256)]
GRID = [
    (s * 16, (x * 2 + 1) * s * 8, (y * 2 + 1) * s * 8) for s in nb.STRIDES for y in range(H // s) for x in range(W // s)
]


def decode(v, floor=96, indices=None):
    kept = []
    for i in np.argsort(255 - v[:, 0], kind='stable')[:64]:
        score, dx, dy, w, h, hx, hy, hs, _, _, _, vis = v[i].tolist()
        if score < floor:
            break
        c, x, y = GRID[i]
        cx, cy = x + int((dx * 4 - 510) * c / 255), y + int((dy * 4 - 510) * c / 255)
        a, b = max(64, c * EXP[w] >> 9), max(64, c * EXP[h] >> 9)
        for _, u, z, p, q, *_ in kept:
            area = max(0, min(cx + a, u + p) - max(cx - a, u - p)) * max(0, min(cy + b, z + q) - max(cy - b, z - q))
            if 20 * area >= 9 * (4 * (a * b + p * q) - area):
                break
        else:
            if indices is not None:
                indices.append(int(i))
            side = max(128, max(96, c * EXP[hs] >> 8) * 6554 >> 12)
            kept.append(
                (score, cx, cy, a, b, x + int((hx * 8 - 1020) * c / 255), y + int((hy * 8 - 1020) * c / 255), side, vis)
            )
            if len(kept) == 6:
                break
    return kept


def crop(frame, x, y, side):
    step = (int(side) << 12) // 48
    k = np.arange(48) * step + step // 2 - 32768

    def axis(c, n):
        p = (2 * int(c) - int(side)) * 2048 + k
        return (p >> 16).clip(0, n - 1), ((p >> 16) + 1).clip(0, n - 1), (p >> 8) & 255

    i, j, f = axis(x, frame.shape[1])
    a, b, g = axis(y, frame.shape[0])

    def row(idx):
        return frame[idx[:, None], i] * (256 - f) + frame[idx[:, None], j] * f

    return ((row(a) * (256 - g[:, None]) + row(b) * g[:, None] + 32768) >> 16).astype(np.uint8)


def target(t, x, y, side):
    center = np.array([x, y]) / 16
    span = side / 16
    offset = (t[4:6] - center) / span
    log = math.log(max(0.01, t[6]) * 1.6 / span)
    if t[7] != 1 or max(abs(offset)) > 0.49 or abs(log) > 0.8:
        return None
    eyes = t[8:14].reshape(2, 3).copy()
    eyes[:, :2] = (eyes[:, :2] - center) / span
    eyes[np.abs(eyes[:, :2]).max(1) > 0.5, 2] = 0
    return np.r_[eyes.flatten(), offset, log, 1, 1].astype(np.float32)


def inside(gt, x, y):
    return (gt[:, 0] <= x) & (gt[:, 1] <= y) & (gt[:, 2] >= x) & (gt[:, 3] >= y) & (gt[:, 14] > 0)


@torch.no_grad()
def replay(model, cache, split, limit=None, exact=False):
    rows = [r for src in SOURCES for r in cache.groups[split, src][:limit]]
    device = next(model.parameters()).device
    for i in range(0, len(rows), 64):
        batch = rows[i : i + 64]
        pairs = [cache.frame(r) for r in batch]
        frames = np.stack([im for im, _ in pairs])
        if exact:
            heads = nb.int_forward_bird(model, frames)
        else:
            out = model(nb.to_input_bird(torch.tensor(frames, device=device).float()))
            lo = out[0].new_tensor(nb.LO_BIRD)[None, :, None, None]
            hi = out[0].new_tensor(nb.HI_BIRD)[None, :, None, None]
            heads = [((o - lo) * 255 / (hi - lo)).round().clamp(0, 255).byte() for o in out]
        vs = torch.cat([v.flatten(2) for v in heads], 2).transpose(1, 2).cpu().numpy()
        for r, (im, g), v in zip(batch, pairs, vs):
            yield r, im, g, decode(v)


def evaluate_s1(model, cache, limit):
    pos, neg, head = [], [], []
    for r, im, g, d in replay(model, cache, 'dev', limit):
        if r['src'] == 'neg':
            neg.append(d[0][0] if d else -1)
        elif (g[:, 14] > 0).any():
            good = [c for c in d[:2] if inside(g, c[1] / 16, c[2] / 16).any()]
            pos.append(max([c[0] for c in good], default=-1))
            if g[0, 7] == 1:
                head.append(any(target(g[0], *c[5:8]) is not None for c in good))
    cut = max(96, sorted(neg, reverse=True)[len(neg) // 10] + 1)
    recall = float(np.mean(np.array(pos) >= cut)) if pos else 0.0
    heads = float(np.mean(head)) if head else 0.0
    return dict(score=0.7 * recall + 0.3 * heads, recall10=recall, head_roi=heads)


def collect(model, cache, split, limit=None):
    pools = {'positive': [], 'hard': []}
    meta = []
    for r, im, g, d in replay(model, cache, split, limit, True):
        for rank, c in enumerate(d[:2]):
            x, y, s = c[5:8]
            if r['src'] == 'neg':
                kind, t = 'hard', np.zeros(11, np.float32)
            elif r['src'] == 'fine' and inside(g, c[1] / 16, c[2] / 16).any():
                kind, t = 'positive', target(g[0], x, y, s)
                if t is None:
                    continue
            else:
                continue
            pools[kind].append((crop(im, x, y, s), t))
            meta.append((r['id'], kind, rank, c))
    print(split, 'candidate counts', {k: len(v) for k, v in pools.items()}, flush=True)
    return pools, meta


@torch.no_grad()
def calibrate(s1, s2, cache, dual, limit=None):
    # Static new-box calibration only. No temporal thresholds inferred from stills.
    data, crops, gt, src = [], [], [], []
    for r, im, g, d in replay(s1, cache, 'cal', limit, True):
        src.append(r['src'])
        gt.append(g)
        for c in d[:2]:
            data.append((len(gt) - 1, c))
            crops.append(crop(im, *c[5:8]))
    if not data:
        return {'status': 'no candidates'}
    preds = nb.int_forward_bird_eye(s2, np.stack(crops))
    rows = []
    for (i, c), p in zip(data, preds):
        x, y, s = np.array(c[5:8]) / 16
        center = np.array(c[1:3]) / 16 if c[8] < 110 else [x + s * p[3], y + s * p[4]]
        ok = inside(gt[i], *center).any()
        eye_ok = False
        if ok and src[i] == 'fine' and p[2] >= 0:
            e = gt[i][0, 8:14].reshape(2, 3)
            eye_ok = bool(
                (
                    (e[:, 2] > 0)
                    & (np.linalg.norm(e[:, :2] - [x + s * p[0], y + s * p[1]], axis=1) <= 0.1 * gt[i][0, 6])
                ).any()
            )
        gate = round((p[6] + 8) * 255 / 16)
        if dual and p[7] < 0:
            continue
        rows.append((i, c[0], gate, ok, eye_ok))
    nneg = src.count('neg')
    npos = sum(int((g[:, 14] > 0).any()) for g in gt)
    neye = sum(int(len(g) > 0 and g[0, 14] > 0 and max(g[0, 10], g[0, 13]) > 0) for g in gt)
    best = (-1,)
    for a in range(96, 201, 4):
        for b in range(80, 241, 4):
            keep = [(i, ok, eye) for i, u, v, ok, eye in rows if u >= a and v >= b]
            fp = len({i for i, _, _ in keep if src[i] == 'neg'})
            if fp > 0.03 * nneg:
                continue
            hits = len({i for i, ok, _ in keep if ok})
            eyes = len({i for i, _, eye in keep if eye})
            key = (hits / max(1, npos) + eyes / max(1, neye), -fp, hits, eyes, a, b)
            if key > best:
                best = key
    if best[0] <= 0:
        return {'status': 'no usable operating point'}
    _, minus, hits, eyes, a, b = best
    return dict(status='development only', s1=a, s2=b, fp=[-minus, nneg], hits=[hits, npos], eyes=[eyes, neye])
