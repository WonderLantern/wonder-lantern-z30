# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fine-tune the entire fused B7M at fixed inference cost, with two teachers."""

import copy
import time
import torch
import numpy as np
from torch import nn
import torch.nn.functional as F
import net_bird as nb
import v2_data as d
import usb_v2_check as usb
from kd_teacher import OUT, dd


def dataset():
    cache = d.Cache(d.ROOT / 'all', d.build(d.ROOT / 'all'))
    # Natural-scale images are rehearsal examples, never synthetic negatives.
    large = np.stack([cache.frame(row)[0] for row in cache.groups['train', 'fine'][:5000]])
    x = dd.frames('train')
    y = np.load(OUT / 'train_targets.npy', mmap_mode='r')
    soft = np.load(OUT / 'train_teacher.npy', mmap_mode='r')
    assert len(x) == len(y) == len(soft)
    src = dd.truth('train')
    flags = np.array([(1.8 if s == 'wild' else 1.0, s == 'fine', s == 'neg') for s, _ in src], np.float32)
    return [torch.tensor(a, device='cuda') for a in (x, large, y, soft, flags)]


def objective(student, old, aux, batch, hard=False):
    x, large, y, soft, flags = batch
    n = len(x)
    inp = nb.to_input_bird(torch.cat([x, large]).float()).contiguous(memory_format=torch.channels_last)
    with torch.no_grad():
        ref, bases = old(inp, return_feats=True)
    outs, feats = student(inp, return_feats=True)
    # Preserve both the coarse detector and the feature distributions used by
    # downstream integer crop/rank modules. Emphasize the original local peaks.
    loss = 0
    for i, (a, b, f, g) in enumerate(zip(outs, ref, feats, bases, strict=True)):
        peak = (b[:, 0] + 2).sigmoid().square()
        diff = (a - b).square()
        err = diff[:, 1:].mean(1) * 2
        if i:
            err = err + diff[:, 0]
        else:
            loss = loss + diff[n:, 0].mean() + 0.18 * diff[:n, 0].mean()
        loss = loss + (0.15 * err.mean() + (err * peak).sum() / peak.sum().clamp_min(1)) * (1.5 if i else 0.7)
        loss = loss + 0.6 * (f - g).square().mean()
    # Train a disposable heatmap decoder on the same stride-8 features that
    # feed both the main detector and the on-device subpixel heads.
    z = aux(feats[0][:n]).permute(0, 2, 3, 1)
    label = y.float() / 255
    teacher = (soft.float() / 255 - 0.5) * 16
    q = 0.55 * label + 0.45 * (teacher / 1.3).sigmoid()
    prob = z.sigmoid()
    focal = F.binary_cross_entropy_with_logits(z, q, reduction='none') * (prob - q).square() * (1 + q * 3)
    mask = flags[:, 1] + 0.2 * flags[:, 2]
    kd = ((focal[:, :, :, :4].sum((1, 2, 3)) + 0.6 * mask * focal[:, :, :, 4:].sum((1, 2, 3))) * flags[:, 0]).mean()
    # Transfer teacher confidence and spatial ordering to deployed S8 logits.
    # A bounded residual keeps the original score units and rescuable boxes.
    pred = outs[0][:n, 0]
    base = ref[0][:n, 0]
    conf = q[:, :, :, :4].amax(3)
    evidence = F.max_pool2d(conf[:, None], 3, 1, 1)[:, 0]
    demand = (conf * 1.7 + evidence * 0.35) * (1.2 - base).clamp(0, 2.2)
    delta = demand.clamp_max(1.9) - 0.32 * flags[:, 2, None, None] * (base + 2).sigmoid()
    weight = (conf * 2 + 0.13 * evidence + 0.15 * (base + 1).sigmoid().square() + 0.0005) * flags[:, 0, None, None]
    response = ((pred - base - delta).square() * weight).sum() / weight.sum()
    if hard:
        # Retain the old upper tail on background images. A soft teacher
        # response alone would raise the background when labels are sparse.
        negative = flags[:, 2, None, None]
        strong = (base + 2.4).sigmoid().square()
        penalty = ((pred - base + 0.065 * negative).square() * strong * (0.1 + negative)).sum() / strong.sum()
        drift = (feats[0] - bases[0]).square().mean()
        loss = loss * 0.4 + penalty * 3 + drift * 10
        response = response * 0.65
    return loss + response + 0.004 * kd, torch.stack([loss, response, kd]).detach()


def train(epochs=9, hard=False):
    torch.manual_seed(1273)
    torch.set_num_threads(3)
    x, large, y, soft, flags = dataset()
    old = usb.model('b7m_320').to('cuda', memory_format=torch.channels_last)
    student = copy.deepcopy(old)
    old.requires_grad_(False)
    aux = nn.Sequential(nn.Conv2d(20, 32, 1), nn.BatchNorm2d(32), nn.SiLU(), nn.Conv2d(32, 8, 1)).cuda()
    nn.init.constant_(aux[-1].bias, -3.0)
    groups = [[], [], []]
    for name, layer in student.layers.items():
        idx = 0 if name.startswith(('stem', 's1', 's2', 's3')) else 1 if name.startswith(('p3', 'head8')) else 2
        groups[idx].extend(layer.parameters())
    rates = [0.00023, 0.0008, 0.00010, 0.004]
    if hard:
        rates = [0.000038, 0.00024, 0.00002, 0.004]
    opt = torch.optim.AdamW([{'params': p} for p in [*groups, list(aux.parameters())]], weight_decay=0, fused=True)
    ema = copy.deepcopy(student).requires_grad_(False)
    steps = len(x) // 112
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, rates, epochs=epochs, steps_per_epoch=steps, pct_start=0.13)
    for ep in range(epochs):
        start = time.monotonic()
        stats = []
        for ix in torch.randperm(len(x), device='cuda')[: 112 * steps].split(112):
            j = torch.randint(len(large), (16,), device='cuda')
            opt.zero_grad(set_to_none=True)
            loss, info = objective(student, old, aux, (x[ix], large[j], y[ix], soft[ix], flags[ix]), hard)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(student.parameters(), 4.0)
            opt.step()
            student.limit()
            sched.step()
            stats.append(info)
            with torch.no_grad():
                torch._foreach_lerp_(
                    list(ema.parameters()), list(student.parameters()), max(0.018, 5 / (sched.last_epoch + 5))
                )
            if len(stats) == 30 and ep == 0:
                print('warmup', info.tolist(), time.monotonic() - start, flush=True)
        dest = OUT / (('hard' if hard else 'ep') + '%02d' % (ep + 1)) / 'b7m_320'
        dest.mkdir(exist_ok=True, parents=True)
        avg = torch.stack(stats).mean(0)
        assert torch.isfinite(avg).all()
        torch.save(dict(state=ema.state_dict(), config='b7m', size=(320, 224), phase='qat', rep=False), dest / 'qat.pt')
        print(ep + 1, avg.tolist(), time.monotonic() - start, flush=True)


if __name__ == '__main__':
    import sys

    if '--hard' in sys.argv:
        train(5, True)
    else:
        train()
