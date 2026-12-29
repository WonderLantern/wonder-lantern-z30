# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Freeze an additional synthetic sample after the firmware build, and replay natural small wild scenes."""

import sys
import json
import numpy as np
import inject_bird as inj
import inject_eyes
import p2_tiny_eyes as tiny
import dense_data
from verify_p2 import compare, eyes, sparse_timing

FRESH = inj.HERE / 'data/inject_dense_fresh'
WILD = inj.HERE / 'data/inject_dense_wild'
GROUPS = {'fresh': FRESH, 'wild': WILD}


def make():
    tiny.make(FRESH, 714568, tiny.ROOT)
    test = dense_data.truth('test')
    pics = dense_data.frames('test')
    wild = [
        i
        for i, (s, gt) in enumerate(test)
        if s == 'wild' and any(g[-1] > 0 and (g[2] - g[0]) * (g[3] - g[1]) < 1600 for g in gt)
    ]
    neg = [i for i, (s, gt) in enumerate(test) if s == 'neg']
    rng = np.random.default_rng(7202)
    ids = rng.permutation(wild + rng.choice(neg, 250 - len(wild), replace=False).tolist())
    frames = np.full((len(ids), 256, 384), 110, np.uint8)
    frames[:, 16:240, 32:352] = pics[ids]
    truth = []
    for i in ids:
        s, gt = test[i]
        boxes = [(np.array(g[:4]) + [32, 16, 32, 16]).tolist() for g in gt if g[14] > 0]
        truth.append(dict(index=int(i), boxes=boxes, is_bird=s == 'wild'))
    WILD.mkdir(exist_ok=True)
    np.save(WILD / 'pictures.npy', frames)
    (WILD / 'truth.json').write_text(json.dumps(truth))


def assess():
    import torch

    torch.set_num_threads(3)
    report = {}
    for group, root in GROUPS.items():
        base, new = [group + '_' + tag for tag in ('p2', 'dense')]
        a = dict(pairs=compare(group, root, base, new, folder=dense_data.OUT, labels=('p2', 'dense')))
        if root == FRESH:
            a['eyes'] = eyes(root, dict(p2=base, dense=new))
        a['time'] = sparse_timing.check(root, dict(p2=[base], dense=[new]))
        report[group] = a
        print(group, a)
    (dense_data.OUT / 'extra.json').write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    if sys.argv[1] == 'make':
        make()
    elif sys.argv[1] == 'assess':
        assess()
    elif sys.argv[1] == 'run':
        assert inj.MODE in ('dense', 'p2', 'rank', 'kd', 'guard', 'real', 'wide', 'flow')
        for group, root in GROUPS.items():
            path = inj.OUT_NPZ.with_name(group + '_' + inj.MODE + '.npz')
            inj.run_usb(set_dir=root, out_npz=path)
            if root == FRESH:
                inject_eyes.score(path, root)
