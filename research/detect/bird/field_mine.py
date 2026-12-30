# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Collect BE24 activations jointly with context for sparse calibration."""

import numpy as np
import torch
from kd_replay import build, Replay
import v2_data as d
from field_data import OUT


def run():
    torch.set_num_threads(3)
    build(collect=True)
    m = Replay(collect=True)
    root = d.ROOT / 'all'
    rows = d.build(root)
    cache = d.Cache(root, rows)
    for split in ('dev', 'cal', 'train'):
        patches = []
        stats = []
        frames = []
        labels = []

        def flush():
            raw = m.raw(np.stack(frames))
            for w, (idx, r, gt) in zip(raw, labels, strict=True):
                for row in w[128:].reshape(2, 148):
                    if not row[3]:
                        continue
                    x, y, g = row[:3].view('i4')
                    size = 0
                    for l, t, rr, b, *q in gt:
                        if q[-1] and l <= x / 16 <= rr and t <= y / 16 <= b:
                            size = np.sqrt((rr - l) * (b - t))
                            break
                    if not size and r['src'] != 'neg':
                        continue
                    patches.append(row[4:].view('u1').copy())
                    stats.append([idx, g, size, int(w[30] > 0), r['src'] == 'wild'])
            frames.clear()
            labels.clear()

        for idx, r in enumerate(rows):
            if r['split'] != split and not (split == 'train' and r['split'] == 'mine'):
                continue
            im, gt = cache.frame(r)
            frames.append(im)
            labels.append((idx, r, gt))
            if len(frames) == 256:
                flush()
        if frames:
            flush()
        z = np.array(stats)
        np.savez(OUT / (split + '_joint.npz'), x=np.stack(patches), y=z)
        print(split, len(z), 'negative', sum(z[:, 2] == 0), 'small', sum((z[:, 2] > 0) & (z[:, 2] < 40)), flush=True)


if __name__ == '__main__':
    run()
