# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Calibrate on development images only. Evaluate the frozen gates on other splits."""

import json
import torch
import v2_data as d
import v2_candidates as c
import replay_targeted as rt
import usb_v2_check as usb
import gate_metrics as gm
from train_small_eye import OUT


def mask(r, small, normal, rescue):
    tiny = r.a[:, 4] * r.a[:, 5] <= 320**2
    return ((r.s >= small) & tiny & (r.g >= 56)) | ((r.s >= normal) & (r.g >= 120)) | ((r.s >= rescue) & (r.g >= 180))


def measure(r, cut):
    k = mask(r, *cut)
    fp, hit, _, _, _, eye = r.score(k)
    return dict(
        fp=fp,
        neg=sum(src == 'neg' for src, g in r.truth),
        hits=hit,
        eligible=r.wild,
        boxes=r.boxes(k),
        correct_eye=eye,
        visible=r.visible,
    )


def choose(r):
    best = None
    for small in range(120, 143):
        for normal in range(max(small, 126), 149):
            for rescue in range(max(small, normal - 6), normal + 1, 2):
                k = mask(r, small, normal, rescue)
                fp, hits, tiny, mid, large, eye = r.score(k)
                if fp > 55:
                    continue
                key = (hits / r.wild + eye / r.visible + tiny / 100, -fp, small, normal, rescue)
                if best is None or key > best:
                    best = key
    if best is None:
        raise ValueError('No safe gate')
    return best[-3:]


if __name__ == '__main__':
    torch.set_num_threads(3)
    rt.OUT = gm.ROOT = OUT / 'replay'
    rt.OUT.mkdir(exist_ok=True)
    usb.OUT = OUT
    s1 = usb.model('b7m_320').cuda()
    s2 = usb.model('be24').cuda()
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    report = {}
    for split in ['dev', 'cal', 'hw', 'test']:
        stream = rt.hw(s1) if split == 'hw' else c.replay(s1, cache, split, None, True)
        rt.collect(split, stream, s2)
        r = gm.Replay(split)
        if split == 'dev':
            cut = choose(r)
            print('Selected', cut)
            report['cut'] = cut
        report[split] = dict(fixed=measure(r, (126, 132, 128)), adjusted=measure(r, cut))
        print(split, report[split], flush=True)
        (OUT / 'validation.json').write_text(json.dumps(report, indent=2))
