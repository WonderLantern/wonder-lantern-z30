# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Evaluate the four-candidate branch and a zero-extra-MAC eye readout."""

import json
import torch
import numpy as np
import inject_eyes
import inject_bird as inj
import v2_data as d
import v2_candidates as c
import usb_v2_check as usb
import net_bird as nb
from eval_sparse import Sparse, OUT


def run(split, cache, eye, params):
    r = Sparse(split, ranks=4)
    k, extra = r.run(*params)
    ids = np.flatnonzero(k)
    if split == 'hw':
        pics = np.load(inj.SET_DIR / 'pictures.npy')[:, 16:240, 32:352]
        crops = [c.crop(pics[r.i[j]], *r.a[j, 6:9]) for j in ids]
    else:
        rows = [row for src in d.SOURCES for row in cache.groups[split, src]]
        crops = [c.crop(cache.frame(rows[r.i[j]])[0], *r.a[j, 6:9]) for j in ids]
    o = nb._int_exec(eye, np.stack(crops), 2, ['head'], 256, 'cuda')[0]
    avg = ((o[:, :, 2:4, 2:4].long().sum((2, 3)) + 2) >> 2).numpy()
    np.testing.assert_array_equal(avg[:, 2:], r.a[ids, 12:])
    report = r.metrics(k, extra)
    r.ex[ids] = (r.a[ids, 6:8] + np.trunc(r.a[ids, 8:9] * (avg[:, :2] * 12 - 1530) / 2550)) / 16
    r.eye = r.good(r.ex)
    report['tuned_eye'] = r.score(k)[-1]
    if split == 'test':
        picked = [t['index'] for t in json.loads((inject_eyes.ROOT / 'truth.json').read_text())]
        report['subset_eye'] = int(np.isin(picked, r.i[k & r.eye]).sum())
    return report


if __name__ == '__main__':
    torch.set_num_threads(3)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    params = json.loads((OUT / 'report.json').read_text())['params']
    eye = usb.model('be24', OUT.parent / 'eye_xy_01')
    results = {}
    for split in ['dev', 'cal', 'hw', 'test']:
        results[split] = run(split, cache, eye, params)
        print(split, results[split], flush=True)
    (OUT / 'fast.json').write_text(json.dumps(results, indent=2))
