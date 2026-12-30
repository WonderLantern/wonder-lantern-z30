# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Gather QNN pyramid features at NMS peaks, without changing the dense detector."""

from pathlib import Path
import json
import torch
import numpy as np
import net_bird as nb
import v2_data as d
import v2_candidates as c
import usb_v2_check as usb

OUT = Path(__file__).parent / 'runs_v2/sparse01'
WIDTH = 12 + 3 * 9 * 12


def features(v, q, at):
    # Offset to the predicted centre, not the winning grid cell.
    xy = q[1:3]
    parts = [v[at]]
    start = 0
    for stride in nb.STRIDES:
        h, w = d.H // stride, d.W // stride
        x, y = (n // (16 * stride) for n in xy)
        for j in (-1, 0, 1):
            lo = start + max(0, min(y + j, h - 1)) * w
            for i in (-1, 0, 1):
                parts.append(v[lo + max(0, min(x + i, w - 1))])
        start += h * w
    return np.concatenate(parts)


def examples(cache, split):
    rng = np.random.default_rng(419)
    if split == 'hw':
        root = Path(__file__).parent / 'data/inject_bird'
        pics = np.load(root / 'pictures.npy')[:, 16:240, 32:352]
        for im, r in zip(pics, json.loads((root / 'truth.json').read_text())):
            g = np.zeros((len(r['boxes']), 15))
            g[:, :4] = np.array(r['boxes']).reshape(-1, 4) - [32, 16, 32, 16]
            g[:, 14] = 1
            yield ('wild' if r['is_bird'] else 'neg'), im, g
    elif split == 'train':
        for src, count, aug in [
            ('wild', 2137, False),
            ('wild', 5000, True),
            ('neg', 9000, True),
            ('fine', 4800, True),
            ('fine', 1200, False),
        ]:
            pool = cache.groups[split, src]
            for i in rng.choice(len(pool), count, replace=count > len(pool)):
                yield src, *cache.frame(pool[i], rng if aug else None, small=aug and src == 'fine')
    else:
        for src in d.SOURCES:
            for row in cache.groups[split, src]:
                yield src, *cache.frame(row)


def collect(cache, split, model, eye):
    from itertools import islice

    rows, xs, labels, truth, heads = [], [], [], [], []
    gen = examples(cache, split)
    while batch := list(islice(gen, 128)):
        ims = np.stack([im for src, im, g in batch])
        outs = nb._int_exec(model, ims, 4, model.head_names, 64, 'cuda')
        vs = torch.cat([o.flatten(2) for o in outs], 2).transpose(1, 2).contiguous().numpy()
        crops = []
        for (src, im, g), v in zip(batch, vs):
            idx = len(truth)
            truth.append((src, g.tolist()))
            indices = []
            qs = c.decode(v, indices=indices)
            for rank, (q, at) in enumerate(zip(qs, indices, strict=True)):
                if rank >= 2 and (q[0] < 106 or q[3] * q[4] > 448**2):
                    continue
                rows.append([idx, *q, rank])
                xs.append(features(v, q, at))
                hit = c.inside(g, q[1] / 16, q[2] / 16)
                labels.append(int(hit.any()))
                if split != 'train':
                    crops.append(c.crop(im, *q[5:8]))
        if crops:
            o = nb._int_exec(eye, np.stack(crops), 2, ['head'], 256, 'cuda')[0][:, :, 2:4, 2:4]
            heads.extend(o.numpy())
        if len(truth) % 4096 == 0:
            print(split, len(truth), len(rows), flush=True)
    np.savez(OUT / (split + '.npz'), a=np.asarray(rows), x=np.stack(xs), y=np.asarray(labels), heads=np.asarray(heads))
    (OUT / (split + '.json')).write_text(json.dumps(truth))
    print(split, len(truth), len(rows), sum(labels), flush=True)


if __name__ == '__main__':
    torch.set_num_threads(3)
    OUT.mkdir(parents=True, exist_ok=True)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    net, eye = usb.model('b7m_320'), usb.model('be24')
    for split in ('dev', 'cal', 'hw', 'train', 'test'):
        if not (OUT / (split + '.json')).is_file():
            collect(cache, split, net, eye)
