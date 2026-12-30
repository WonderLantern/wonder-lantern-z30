# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
import json
from pathlib import Path
import numpy as np
import torch
import v2_candidates as c
import v2_data as d
from usb_v2_check import model
import net_bird as nb

OUT = Path('runs_v2/targeted')


def hw(m):
    root = Path('data/inject_bird')
    pics = np.load(root / 'pictures.npy')[:, 16:240, 32:352].copy()
    truth = json.loads((root / 'truth.json').read_text())
    vs = torch.cat([v.flatten(2) for v in nb.int_forward_bird(m, pics)], 2).transpose(1, 2).numpy()
    for im, r, v in zip(pics, truth, vs):
        g = np.zeros((len(r['boxes']), 15))
        g[:, :4] = np.array(r['boxes']).reshape(-1, 4) - [32, 16, 32, 16]
        g[:, 14] = 1
        yield dict(src='wild' if r['is_bird'] else 'neg'), im, g, c.decode(v)


def collect(split, stream, eye):
    crops, rows, gt = [], [], []
    for i, (r, im, g, ds) in enumerate(stream):
        src = r['src']
        gt.append((src, g.tolist()))
        for q in ds[:2]:
            crops.append(c.crop(im, *q[5:8]))
            rows.append([i, *q])
    heads = nb._int_exec(eye, np.stack(crops), 2, ['head'], 256)[0]
    avg = ((heads[:, :, 2:4, 2:4].long().sum((2, 3)) + 2) >> 2).numpy()
    np.save(OUT / (split + '.npy'), np.column_stack([rows, avg]))
    (OUT / (split + '.json')).write_text(json.dumps(gt))
    print(split, len(gt), len(rows), flush=True)


if __name__ == '__main__':
    torch.set_num_threads(3)
    OUT.mkdir(exist_ok=True, parents=True)
    s1 = model('b7m_320').cuda()
    s2 = model('be24').cuda()
    collect('hw', hw(s1), s2)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    for split in ['dev', 'cal', 'test']:
        collect(split, c.replay(s1, cache, split, None, True), s2)
