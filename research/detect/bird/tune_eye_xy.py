# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fit only two rows of be24 on mine crops. Select by integer dev hits."""

import json
from copy import deepcopy
import numpy as np
import torch
import gate_metrics as gm
import net_bird as nb
import usb_v2_check as usb
import v2_candidates as c
import v2_data as d
from train_bird_v2 import export

OUT = usb.OUT.parents[1] / 'eye_xy_01' / 'be24'


def features(model, crops):
    name = model.steps[-1][2][0]
    x = nb._int_exec(model, np.stack(crops), 2, [name], 256)[0]
    return x[:, :, 2:4, 2:4].flatten(2).transpose(1, 2).contiguous()


def train_pairs(cache):
    index = {r['id']: r for r in cache.groups['mine', 'fine']}
    crops, labels = [], []
    for key, kind, rank, q in json.loads((usb.OUT / 'candidates.json').read_text()):
        if kind != 'positive' or q[0] < 126:
            continue
        im, gt = cache.frame(index[key])
        t = c.target(gt[0], *q[5:8])
        if t is not None and max(t[2], t[5]) > 0:
            crops.append(c.crop(im, *q[5:8]))
            labels.append(t)
    return crops, torch.from_numpy(np.stack(labels))


def byte_xy(head, x):
    h = head.integers()
    raw = x.long() @ torch.from_numpy(h['w'][:2, :, 0, 0]).T
    v = (raw * torch.from_numpy(h['M'][:2]) + torch.from_numpy(h['B'][:2])) >> nb.SHIFT
    return ((v.clamp(0, 255).sum(1) + 2) >> 2).numpy()


def validator(model, cache, split):
    r = gm.Replay(split)
    rows = [row for src in d.SOURCES for row in cache.groups[split, src]]
    k = r.targeted()
    j = np.flatnonzero(k & r.hit & (r.v >= 128) & (r.eyes[:, :, 2] > 0).any(1))
    x = features(model, [c.crop(cache.frame(rows[r.i[i]])[0], *r.a[i, 6:9]) for i in j])
    head = model.layers['head']
    np.testing.assert_array_equal(byte_xy(head, x), r.a[j, 10:12])

    def hits():
        xy = r.ex.copy()
        xy[j] = (r.a[j, 6:8] + np.trunc(r.a[j, 8:9] * (byte_xy(head, x) * 12 - 1530) / 2550)) / 16
        return r.score(k, r.good(xy))[-1]

    return hits


def main():
    torch.set_num_threads(3)
    torch.manual_seed(2029)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    model = usb.model('be24').cuda()
    crops, t = train_pairs(cache)
    x = features(model, crops).float() * nb.STEP
    dev = validator(model, cache, 'dev')
    head = model.layers['head']
    head.cpu()
    head.quant = True
    eyes = t[:, :6].reshape(-1, 2, 3)
    scale = t[:, 8].exp() / 1.6
    initial = deepcopy(head.state_dict())
    best = dev(), 0, initial
    print('mine', len(t), 'dev baseline', best[0], flush=True)
    optimizer = torch.optim.Adam(head.parameters(), lr=0.00012)
    for epoch in range(1, 41):
        for j in torch.randperm(len(t)).split(256):
            pred = head(x[j].transpose(1, 2).unsqueeze(-1))
            xy = nb._quant_head(pred, nb.LO_BEYE, nb.HI_BEYE, True)[:, :2].mean((2, 3))
            dist = torch.linalg.vector_norm(xy[:, None] - eyes[j, :, :2], dim=2) / scale[j, None]
            err = dist.masked_fill(eyes[j, :, 2] <= 0, 1e4).amin(1)
            loss = torch.sigmoid((err - 0.1) / 0.035).mean() + 0.2 * err.mean()
            optimizer.zero_grad()
            loss.backward()
            optimizer.step()
        score = dev()
        if score > best[0]:
            best = score, epoch, deepcopy(head.state_dict())
            print('epoch', epoch, 'dev', score, flush=True)
    head.load_state_dict(best[2])
    for name, value in head.state_dict().items():
        assert torch.equal(value[2:], initial[name][2:])
    report = dict(epoch=best[1], dev=best[0], training_crops=len(t))
    model.cuda()
    for split in ['cal', 'test']:
        head.load_state_dict(initial)
        check = validator(model, cache, split)
        base = check()
        head.load_state_dict(best[2])
        report[split] = dict(base=base, tuned=check())
    print(report)
    OUT.mkdir(exist_ok=True, parents=True)
    torch.save({'state': model.cpu().state_dict()}, OUT / 'qat.pt')
    report['export'] = export(model, OUT / 'bird_eye.qnn', True)
    (OUT / 'report.json').write_text(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
