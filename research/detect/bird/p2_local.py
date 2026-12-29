# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Image patches from the learned stride-4 grid; only training labels generate extra views."""

import json
import numpy as np
from p2_data import OUT
from body_data import crop


def decode(split, limit=40):
    a = np.load(OUT / (split + '_out.npy'))[:, :limit].astype(int)
    idx = np.load(OUT / (split + '.npz'))['idx'][:, :limit].astype(int)
    score = a[:, :, :4].max(2)
    best = score.argmax(1)
    i = np.arange(len(a))
    k = idx[i, best]
    h = a[i, best]
    q = h[:, :4].argmax(1)
    x = k % 40 * 8 + q % 2 * 4 + 2
    y = k // 40 * 8 + q // 2 * 4 + 2
    size = np.clip((h[:, 4] * 64 + 127) // 255, 14, 52)
    return np.stack([x, y, size, h[:, :4].max(1), best], 1)


def collect(split):
    props = decode(split)
    truth = json.loads((OUT / (split + '.json')).read_text())
    images = np.memmap(OUT / (split + '.gray'), dtype='u1', mode='r').reshape(-1, 224, 320)
    inputs = []
    labels = []
    rng = np.random.default_rng(871)
    for i, ((src, gt), (x, y, size, s, rank)) in enumerate(zip(truth, props, strict=True)):

        def add(cx, cy, span, box):
            inputs.append(crop(images[i], cx * 16, cy * 16, span * 16))
            label = [0, 0, 0, 0, 1]
            if box:
                l, t, r, b = box[:4]
                ratio = np.sqrt((r - l) * (b - t)) / span
                label = [1, 0, 0, 0, 2.5 if src == 'wild' else 1]
                if box[14] <= 0 or not 0.22 <= ratio <= 1.2:
                    label[-1] = 0
                for u, v, visible in np.reshape(box[8:14], (2, 3)):
                    if visible > 0 and max(abs(u - cx), abs(v - cy)) < 0.46 * span:
                        label[1:4] = [(u - cx) / span, (v - cy) / span, 1]
                        break
            labels.append(label)

        box = next((g for g in gt if g[0] <= x <= g[2] and g[1] <= y <= g[3]), None)
        add(x, y, size * 2, box)
        if split != 'train':
            continue
        for g in gt:
            l, t, r, b = g[:4]
            if g[14] <= 0 or max(r - l, b - t) > 70:
                continue
            for _ in range(2 if src == 'wild' else 1):
                span = int(np.clip(np.sqrt((r - l) * (b - t)) * rng.uniform(1.5, 2.6), 28, 96))
                cx = int((r + l) / 2 + rng.normal() * min(4, (r - l) * 0.14))
                cy = int((t + b) / 2 + rng.normal() * min(4, (b - t) * 0.14))
                add(cx, cy, span, g)
    x = np.stack(inputs)
    y = np.array(labels, 'f4')
    print(split, len(x), y.sum(0), flush=True)
    np.savez(OUT / (split + '_local.npz'), x=x, y=y, props=props)


if __name__ == '__main__':
    for split in ['dev', 'train', 'hw', 'cal', 'test']:
        collect(split)
