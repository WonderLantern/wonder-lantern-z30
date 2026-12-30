# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Native 32x32 patches from independent dense peaks. Hard negatives include secondary peaks."""

import numpy as np
from dense_data import OUT, frames, truth
from dense_replay import decode
import train_p2_local as local


def collect(split):
    props = decode(split, 8)
    images = np.pad(frames(split), ((0, 0), (16, 16), (16, 16)), mode='edge')
    gt = truth(split)
    alt = decode(split, 4)
    inputs = []
    labels = []
    rng = np.random.default_rng(11152)

    def add(x, y):
        inputs.append(images[i, y : y + 32, x : x + 32])
        label = [0, 0, 0, 0, 1]
        for box in boxes:
            l, t, r, b = box[:4]
            if not (l <= x <= r and t <= y <= b):
                continue
            area = (r - l) * (b - t)
            if not box[14] or area > 52**2 or area < 9**2:
                label[-1] = 0
                continue
            label = [1, 0, 0, 0, 2 if src == 'wild' else 1]
            for u, v, visible in np.reshape(box[8:14], (2, 3)):
                if visible > 0 and max(abs(u - x), abs(v - y)) < 15:
                    label[1:4] = [(u - x) / 32, (v - y) / 32, 1]
                    break
            break
        labels.append(label)

    for i, (src, boxes) in enumerate(gt):
        x, y = props[i, :2]
        add(x, y)
        if split != 'train':
            continue
        if tuple(alt[i, :2]) != (x, y):
            add(*alt[i, :2])
        for l, t, r, b, *z in boxes:
            if not z[-1] or (r - l) * (b - t) > 48**2:
                continue
            for _ in range(2):
                cx = int(np.clip((l + r) / 2 + rng.normal() * min(4, (r - l) * 0.16), 0, 319))
                cy = int(np.clip((t + b) / 2 + rng.normal() * min(4, (b - t) * 0.16), 0, 223))
                add(cx, cy)
    x = np.stack(inputs)
    y = np.array(labels, 'f4')
    print(split, len(x), y.sum(0), flush=True)
    np.savez(OUT / (split + '_local.npz'), x=x, y=y, props=props)


if __name__ == '__main__':
    for split in ['dev', 'train', 'cal', 'test', 'hw']:
        collect(split)
    local.train(OUT)
