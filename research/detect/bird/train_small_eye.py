# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Targeted QAT fine-tuning. No injection or evaluation frames enter training."""

from pathlib import Path
from types import SimpleNamespace
import os
import json
import numpy as np
import torch
from torch.utils.data import DataLoader
import v2_data as data
import v2_candidates as cand
import v2_loss as loss
from usb_v2_check import model
from train_bird_v2 import Samples, train, export, evaluate_eye, pick, collate
import net_bird as nb

OUT = Path(__file__).parent / 'runs_v2' / os.environ.get('WL_BIRD_RUN', 'small_eye_02')


class Tiny(Samples):
    def __init__(self, cache):
        super().__init__(cache, 128 * 64)
        self.small = []
        for r in cache.groups['train', 'wild']:
            h, w = r['shape']
            s = min(320 / w, 228 / h)
            if any(
                t[14] and min(t[2] - t[0], t[3] - t[1]) * s >= 12 and (t[2] - t[0]) * (t[3] - t[1]) * s * s < 1600
                for t in r['gt']
            ):
                self.small.append(r)
        print('Small wild train images', len(self.small))

    def __getitem__(self, idx):
        rng = np.random.default_rng(self.seed + idx)
        v = rng.random()
        if v < 0.22:
            return self.cache.frame(pick(rng, self.small), rng)
        if v < 0.38:
            return self.cache.frame(pick(rng, self.fine), rng, small=True)
        # Independent seed avoids conditioning the parent sampler on v.
        return super().__getitem__(idx + 100000)


def score(m):
    neg = []
    wild = []
    small = []
    heads = []
    for r, im, g, ds in cand.replay(m, cache, 'dev', 320):
        if r['src'] == 'neg':
            neg.append(ds[0][0] if ds else 0)
            continue
        sz = np.sqrt(np.prod(g[:, 2:4] - g[:, :2], axis=1))
        if not (g[:, 14] > 0).any():
            continue
        found = np.zeros(len(g))
        for q in ds[:2]:
            hit = cand.inside(g, q[1] / 16, q[2] / 16)
            found[hit] = np.maximum(found[hit], q[0])
        if r['src'] == 'wild':
            wild.append(found.max())
            small.extend(found[(sz < 40) & (g[:, 14] > 0)])
        elif g[0, 7] > 0:
            heads.append(any(cand.target(g[0], *q[5:8]) is not None and q[0] >= 128 for q in ds[:2]))
    cut = np.percentile(neg, 90)
    w, s, h = float(np.mean(np.array(wild) > cut)), float(np.mean(np.array(small) > cut)), float(np.mean(heads))
    return dict(score=0.4 * w + 0.3 * s + 0.3 * h, wild=w, small=s, heads=h, cut=float(cut))


def eye_loss(p, t):
    # Normalize localization by the actual head width after crop jitter.
    width = t[:, 8].exp() / 1.6
    return loss.refinement(p, t, False) + loss.eye_loss(p[:, :2], p[:, 2], t[:, :6].reshape(-1, 2, 3), width)


def mine_eye(m, pools):
    pix, labels = zip(*pools['positive'])
    t = np.stack(labels)
    p = nb.int_forward_bird_eye(m, np.stack(pix))
    eyes = t[:, :6].reshape(-1, 2, 3)
    e = np.linalg.norm(eyes[:, :, :2] - p[:, None, :2], axis=2)
    err = np.where(eyes[:, :, 2] > 0, e, 100).min(1) * 1.6 / np.exp(t[:, 8])
    difficult = (err > 0.1) & (err < 0.32)
    pools['positive'] += [item for item, flag in zip(pools['positive'], difficult) if flag]
    print('Reweighted near-miss eye crops', int(difficult.sum()), 'of', len(pix))
    assert difficult.any()


if __name__ == '__main__':
    torch.set_num_threads(3)
    torch.manual_seed(2029)
    root = data.ROOT / 'all'
    cache = data.Cache(root, data.build(root))
    args = SimpleNamespace(
        device='cuda',
        workers=0,
        smoke=False,
        dual=False,
        seed=2029,
        epochs=0,
        eye_epochs=0,
        qat=8,
        lr=0.00008,
        fine_tune=True,
        objective=lambda o, t: loss.detection(o, t, small_gain=1.35),
    )
    s1 = model('b7m_320').cuda()
    print('Previous S1', score(s1))
    s1 = train(s1, Tiny(cache), score, OUT / 'b7m_320', args)
    report = {'b7m_320': export(s1, OUT / 'b7m_320/bird.qnn', False)}
    pools, meta = cand.collect(s1, cache, 'mine')
    dev, _ = cand.collect(s1, cache, 'dev', 512)
    (OUT / 'candidates.json').write_text(json.dumps(meta))
    s2 = model('be24').cuda()
    mine_eye(s2, pools)
    args.qat = 10
    args.lr = 0.00012
    args.objective = eye_loss
    valid = DataLoader(Samples(cache, 4096, dev, 'dev'), batch_size=256, collate_fn=collate)
    print('Previous eye on new proposals', evaluate_eye(s2, valid, dual=args.dual))
    s2 = train(
        s2, Samples(cache, 128 * 128, pools), lambda m: evaluate_eye(m, valid, dual=args.dual), OUT / 'be24', args, True
    )
    report['be24'] = export(s2, OUT / 'be24/bird_eye.qnn', True)
    (OUT / 'report.json').write_text(json.dumps(report, indent=2))
    print('Training and integer export complete')
