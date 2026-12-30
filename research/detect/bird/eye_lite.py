# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Learn a nonlinear eye readout from the complete 6x6 final output map."""

import json
import torch
from torch import nn
import numpy as np
from sparse_data import OUT
import net_bird as nb
import usb_v2_check as usb
import v2_data as d
from sparse_eye import train_data, evaluation


def features(eye, crops):
    h = nb._int_exec(eye, np.stack(crops), 2, ['head'], 256, 'cuda')[0]
    x = h[:, :7].permute(0, 2, 3, 1).reshape(len(crops), -1)
    return x, (h[:, :2, 2:4, 2:4].long().sum((2, 3)) + 2) >> 2


def encode(model, center):
    a, b = model[0], model[2]
    w = (a.weight.detach() * 512).round().clamp(-127, 127)
    bias = (a.bias.detach() * 16384 - w @ center).round()
    v = (b.weight.detach() * 64).round().clamp(-127, 127)
    return dict(w=w.int(), b=bias.int(), v=v.int(), c=(b.bias.detach() * 4096).round().int())


def correct(x, p):
    h = ((x.int() @ p['w'].T + p['b'] + 128) >> 8).clamp(0, 384)
    return (h @ p['v'].T + p['c'] + 2048) >> 12


def main():
    torch.set_num_threads(3)
    torch.manual_seed(2030)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    eye = usb.model('be24')
    x, base, labels = train_data(cache, eye, features)
    baseline, dev = evaluation(cache, eye, 'dev', features, correct)
    x = x.float()
    mean = x.mean(0)
    x = (x - mean) / 32
    net = nn.Sequential(nn.Linear(252, 8), nn.ReLU6(), nn.Linear(8, 2))
    opt = torch.optim.AdamW(net.parameters(), lr=0.002)
    best = (-1, 0, None)
    eyes = labels[:, :6].reshape(-1, 2, 3)
    scale = labels[:, 8].exp() / 1.6
    for epoch in range(40):
        for j in torch.randperm(len(x)).split(384):
            delta = net(x[j])
            pred = ((base[j] + delta.clamp(-16, 16)) - 127.5) * (1.2 / 255)
            dist = torch.linalg.vector_norm(pred[:, None] - eyes[j, :, :2], dim=2) / scale[j, None]
            err = dist.masked_fill(eyes[j, :, 2] <= 0, 1e4).amin(1)
            loss = torch.sigmoid((err - 0.1) / 0.04).mean() + 0.2 * err.mean() + 0.00006 * delta.square().mean()
            opt.zero_grad()
            loss.backward()
            opt.step()
            with torch.no_grad():
                net[0].weight.clamp_(-0.246, 0.246)
                net[2].weight.clamp_(-1.98, 1.98)
        p = encode(net, mean)
        score = dev(p)
        if score > best[0]:
            best = score, epoch + 1, p
            print('dev', epoch + 1, score, baseline, flush=True)
    score, epoch, p = best
    np.savez(OUT / 'lite.npz', **{k: v.numpy() for k, v in p.items()})
    report = dict(epoch=epoch, dev=[baseline, score])
    for split in ('cal', 'test'):
        base, check = evaluation(cache, eye, split, features, correct)
        report[split] = [base, check(p)]
    (OUT / 'lite.json').write_text(json.dumps(report, indent=2))
    print(report)


if __name__ == '__main__':
    main()
