# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train the optional hybrid small-bird locator, pupil refiner and scene verifier.

The locator and pupil models see native-resolution 48px and 24px crops.
Use the same sampling and integer checks as the firmware. The scene
classifier sees context around positive sites and false detections,
including composites with no birds to control for paste edges.
Requires PyTorch with CUDA and the field01 training checkpoint.
"""

import argparse
import copy
from pathlib import Path
import time
import numpy as np
import torch
from torch import nn
import torch.nn.functional as F

import export_bird as ex
import hybrid_tiny_data as data
import net_bird as nb
import rank_data as rd
from train_p2_local import Local, LO, HI

DEFAULT = rd.OUT.parent / 'hybrid01'


def dataset(cache, parts, train=False):
    pools = []
    for name in parts:
        a = np.load(cache / (name + '.npz'))
        x = a['x'].reshape(-1, 56, 56)
        y = a['y'].reshape(-1, 8)
        keep = (y[:, 0] >= 0) if train else np.ones(len(y), bool)
        if name == 'fine_aug':
            keep &= (y[:, 0] > 0) | (np.random.default_rng(5).random(len(y)) < 0.24)
        pools.append(
            (
                torch.from_numpy(x[keep]).cuda(),
                torch.from_numpy(y[keep]).cuda(),
                torch.from_numpy(a['p'].reshape(-1, 5)[keep]).cuda(),
            )
        )
    return [torch.cat(z) for z in zip(*pools, strict=True)]


def grid():
    k = torch.arange(36, device='cuda')
    return torch.stack([k % 6, k // 6], 1) - 2.5


@torch.no_grad()
def predict(m, x):
    return torch.cat([m(i[:, 4:52, 4:52].float()) for i in x.split(768)])


@torch.no_grad()
def valid(m, x, y, p):
    o = predict(m, x)
    score = o[:, :, 3].mean(1).view(-1, 4)
    peak, idx = o[:, :, 0].max(1)
    loc = (grid()[idx] + o[torch.arange(len(o)), idx, 1:3]) * 8
    err = ((loc - y[:, 1:3]).norm(dim=1) / y[:, 4].clamp(min=1)).view(-1, 4)
    eye = (y[:, 3] > 0).view(-1, 4) & (err <= 0.1)
    true = (y[:, 0] > 0).view(-1, 4)
    v = score + 0.035 * (p[:, 2].reshape(-1, 4) - 120)
    i = torch.arange(len(score), device='cuda')
    w = v.argmax(1)
    val = v[i, w]
    hit = eye[i, w]
    found = true[i, w]
    bg = (y[:, 0] == 0).view(-1, 4).all(1)
    metric = 0.0
    summary = []
    for rate in [0.002, 0.01, 0.035]:
        cutoff = torch.quantile(val[bg], 1 - rate)
        ok = val >= cutoff
        a = int((ok & found).sum())
        b = int((ok & hit).sum())
        c = int((ok & ~found).sum())
        summary.append([a, b, c, round(float(cutoff), 2)])
        metric += 0.45 * a + b - 0.55 * c
    return metric, summary


def export_tiny(model, dx, folder):
    m = copy.deepcopy(model).cpu().eval()
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (24, 24, 4)
    for j in [0, 23, 30, -1]:
        pic = dx[j, 4:52, 4:52].cpu().numpy()
        t = ex.qnn.run(net, ex._unshuffle_np(pic, 2))
        ref = nb._int_exec(m, pic[None], 2, ['head'], 1)[0][0].permute(1, 2, 0)
        np.testing.assert_array_equal(t['head'], ref)
        if j == 0:
            b, info = ex.qnn.pack(net, t)
            print('qnn', len(b), sum(info['macs']), np.frombuffer(b, '<u4', 16).tolist())
            assert np.frombuffer(b, '<u4', 16)[3] <= 25280
            (folder.parent / 'tiny.qnn').write_bytes(b)


def fit_tiny(cache, dest, smoke):
    torch.manual_seed(6827)
    torch.set_num_threads(3)
    folder = dest / 'tiny'
    folder.mkdir(parents=True, exist_ok=True)
    x, y, p = dataset(cache, ['train', 'mine'] if smoke else ['train', 'mine', 'fine_aug', 'neg_aug'], True)
    dx, dy, dp = dataset(cache, ['dev', 'dev_aug'])
    pos = torch.where(y[:, 0] > 0)[0]
    eye = torch.where(y[:, 3] > 0)[0]
    neg = torch.where(y[:, 0] == 0)[0]
    print('training', len(x), len(pos), len(eye), len(neg), 'dev', len(dx), flush=True)
    m = Local()
    m.load_state_dict(torch.load(rd.OUT.parent / 'field01/float.pt', map_location='cpu', weights_only=True))
    m = m.cuda()
    axis = torch.arange(48, device='cuda')
    g = grid()
    for phase, epochs, lr in [('float', 25, 0.0019), ('qat', 8, 0.0003)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        if smoke:
            epochs = 1
        steps = 12 if smoke else 225
        ema = copy.deepcopy(m).eval()
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.012, fused=True)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.19)
        best = -1e9
        for ep in range(epochs):
            start = time.monotonic()
            if not ep % 4:
                hard = neg[torch.randperm(len(neg), device='cuda')[: 4096 if smoke else 70000]]
                score = predict(ema, x[hard])[:, :, 3].mean(1)
                hard = hard[score.topk(min(len(hard) // 7, 4000)).indices]
            ids = torch.cat(
                [
                    v[torch.randint(len(v), (steps, k), device='cuda')]
                    for v, k in [(eye, 156), (pos, 92), (neg, 218), (hard, 46)]
                ],
                1,
            )
            for j in ids:
                q = y[j].clone()
                r = torch.rand(7, len(j), 1, 1, device='cuda')
                offset = ((r[:2] - 0.5) * 7).round().int().reshape(2, -1)
                offset[:, q[:, 0] > 0] = offset[:, q[:, 0] > 0].clamp(-2, 2)
                z = x[
                    j[:, None, None], 4 + axis[:, None] + offset[1, :, None, None], 4 + axis + offset[0, :, None, None]
                ].float()
                q[:, 1:3] -= offset.T
                flip = r[2] < 0.5
                z = torch.where(flip, z.flip(2), z)
                q[:, 1] *= 1 - 2 * flip.flatten().float()
                z = ((z - 120) * (0.75 + 0.55 * r[3]) + 97 + 46 * r[4] + torch.randn_like(z) * r[5] * 4).clamp(0, 255)
                pred = m(z)
                conf = pred[:, :, 3].mean(1)
                body = F.binary_cross_entropy_with_logits(conf, q[:, 0], reduction='none')
                delta = q[:, None, 1:3] / 8.0 - g
                heat = (-4.8 * delta.square().sum(-1)).softmax(1) * q[:, 3:4]
                cls = F.binary_cross_entropy_with_logits(pred[:, :, 0], heat, reduction='none')
                err = F.smooth_l1_loss(pred[:, :, 1:3], delta, beta=0.09, reduction='none').sum(2)
                weight = (16 / q[:, 4].clamp(10, 24)).sqrt()
                point = ((cls + heat * err * 4.1).sum(1)) * torch.where(q[:, 3] > 0, weight, 0.05 * (1 - q[:, 0]))
                loss = (1.15 * body + 0.47 * point).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.017, 4 / (4 + sched.last_epoch))
                    )
                    for u, v in zip(ema.buffers(), m.buffers(), strict=True):
                        u.copy_(v)
            metric, summary = valid(ema, dx, dy, dp)
            print(
                phase,
                ep + 1,
                round(float(loss.detach()), 3),
                round(time.monotonic() - start, 2),
                's',
                summary,
                flush=True,
            )
            if metric > best:
                torch.save(ema.state_dict(), folder / (phase + '.pt'))
                best = metric
        m.load_state_dict(torch.load(folder / (phase + '.pt'), map_location='cuda', weights_only=True))
    export_tiny(m, dx, folder)


class SmallEye(Local):
    def __init__(self):
        nb._BaseV2.__init__(self)
        self.config = 'small_eye24'
        self.layers = nn.ModuleDict()
        self.steps = []
        self._add_conv('stem', nb.ConvV2(4, 16, 3, stride=1), 'input')
        a = 'stem'
        for i, (ic, oc, s) in enumerate([(16, 16, 1), (16, 16, 1), (16, 28, 2), (28, 28, 1), (28, 28, 1), (28, 28, 1)]):
            a = self._dwsep('ref' + str(i), a, ic, oc, stride=s, res=s == 1, rep=True)
        self._add_conv('head', nb.ConvV2(28, 4, head=True, lo=LO, hi=HI), a)


def jitter(x, y):
    n = len(x)
    a = torch.arange(24, device='cuda')
    center = y[:, 1:3]
    visible = y[:, 3].bool()
    offset = torch.randn_like(center) * (1.2 + torch.rand(n, 1, device='cuda') * 2.65)
    offset = torch.where(visible[:, None], offset.clamp(-7, 7), offset * 2.8)
    pt = (center + offset).round().int().clamp(-16, 16)
    v = x[
        torch.arange(n, device='cuda')[:, None, None],
        16 + a[:, None] + pt[:, 1, None, None],
        16 + a + pt[:, 0, None, None],
    ].float()
    t = center - pt
    return v, t


@torch.no_grad()
def assess(m, dx, dy):
    pred = torch.cat([m(a) for a in dx.split(1024)])
    peak, j = pred[:, :, 0].max(1)
    gate = pred[:, :, 3].mean(1)
    idx = torch.arange(len(pred), device='cuda')
    val = (grid()[j] + pred[idx, j, 1:3]) * 4
    target = dy[:, 1:3]
    err = (val - target).norm(dim=1) / dy[:, 4].clamp(4, 60)
    okay = (gate >= 1) & (peak >= -2)
    pos = dy[:, 3] > 0
    stats = [
        int(k.sum()) for k in [pos, okay & pos, okay & pos & (err <= 0.10), okay & pos & (err <= 0.05), okay & ~pos]
    ]
    return stats[2] + 0.45 * stats[3] - 0.5 * stats[4], stats


def fit_pupil(cache, folder, smoke):
    torch.manual_seed(28001)
    torch.set_num_threads(3)
    dest = folder / 'pupil'
    dest.mkdir(parents=True, exist_ok=True)
    x, y, _ = dataset(cache, ['train', 'mine', 'fine_aug', 'neg_aug'], True)
    tx, ty, _ = dataset(cache, ['dev', 'dev_aug'])
    pos = torch.where((y[:, 3] > 0) & (y[:, 4] >= 6))[0]
    neg = torch.where(y[:, 0] == 0)[0]
    rows = torch.cat([torch.where((ty[:, 3] > 0) & (ty[:, 4] >= 6))[0].repeat(2), torch.where(ty[:, 0] == 0)[0][:6000]])
    ty = ty[rows].clone()
    tx, ty[:, 1:3] = jitter(tx[rows], ty)
    print('Train', len(pos), len(neg), 'dev', len(tx), flush=True)
    m = SmallEye().cuda()
    g = grid()
    for phase, epochs, lr in [('float', 32, 0.0035), ('qat', 8, 0.00045)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        steps = 6 if smoke else 165
        if smoke:
            epochs = 1
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.01, fused=True)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.17)
        ema = copy.deepcopy(m).eval()
        best = -1e9
        for ep in range(epochs):
            start = time.monotonic()
            batch = torch.cat(
                [k[torch.randint(len(k), (steps, c), device='cuda')] for k, c in [(pos, 380), (neg, 132)]], 1
            )
            for j in batch:
                q = y[j]
                v, t = jitter(x[j], q)
                z = torch.rand(4, len(j), 1, 1, device='cuda')
                flip = z[0] < 0.5
                v = torch.where(flip, v.flip(2), v)
                t[:, 0] *= 1 - 2 * flip.flatten().float()
                v = ((v - 120) * (0.7 + 0.63 * z[1]) + 100 + 42 * z[2] + torch.randn_like(v) * z[3] * 5).clamp(0, 255)
                pred = m(v)
                loss_gate = F.binary_cross_entropy_with_logits(pred[:, :, 3].mean(1), q[:, 3])
                residual = t[:, None] / 4 - g
                target = (-4.2 * residual.square().sum(-1)).softmax(1) * q[:, 3:4]
                bce = F.binary_cross_entropy_with_logits(pred[:, :, 0], target, reduction='none')
                reg = F.smooth_l1_loss(pred[:, :, 1:3], residual, reduction='none', beta=0.11).sum(-1)
                w = (14 / q[:, 4].clamp(7, 32)).sqrt() * (0.08 + 0.92 * q[:, 3])
                loss = 0.85 * loss_gate + ((bce + 3.8 * reg * target).sum(1) * w).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.022, 4 / (4 + sched.last_epoch))
                    )
                    for u, v1 in zip(ema.buffers(), m.buffers(), strict=True):
                        u.copy_(v1)
            metric, stats = assess(ema, tx, ty)
            print(phase, ep + 1, round(float(loss.detach()), 3), round(time.monotonic() - start, 1), stats, flush=True)
            if metric > best:
                torch.save(ema.state_dict(), dest / (phase + '.pt'))
                best = metric
        m.load_state_dict(torch.load(dest / (phase + '.pt'), weights_only=True))
    m = m.cpu().eval()
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (12, 12, 4)
    for j in (0, 25, 371, 1161, -1):
        im = tx[j].byte().cpu().numpy()
        t = ex.qnn.run(net, ex._unshuffle_np(im, 2))
        ref = nb._int_exec(m, im[None], 2, ['head'], 1)[0][0].permute(1, 2, 0)
        np.testing.assert_array_equal(t['head'], ref)
        if j == 0:
            b, info = ex.qnn.pack(net, t)
            print('qnn', len(b), sum(info['macs']), np.frombuffer(b, '<u4', 16).tolist())
            (folder / 'pupil.qnn').write_bytes(b)


def sets(folder, keys):
    sets = [np.load(folder / (k + '.npz')) for k in keys]
    return [torch.from_numpy(np.concatenate([a[k] for a in sets])).cuda() for k in ['x', 't']]


@torch.no_grad()
def predict_scene(m, x):
    return torch.cat([m(i.float())[:, :, 3].mean(1) for i in x.split(1024)])


@torch.no_grad()
def valid_scene(m, x, t):
    s = predict_scene(m, x)
    y = t[:, 0] > 0
    summary = []
    metric = 0.0
    for which in [t[:, 1] == 1, t[:, 1] == 2]:
        good = s[which & y]
        bg = s[which & ~y]
        a, b = torch.quantile(good, torch.tensor([0.005, 0.035], device='cuda'))
        q = torch.quantile(bg, 0.97)
        bvals = [int((bg <= a).sum()), int((bg <= b).sum()), int((good > q).sum())]
        summary.append([len(good), len(bg), *bvals])
        metric += bvals[0] / len(bg) + bvals[1] / len(bg) + bvals[2] / len(good)
    return metric, summary


def export_scene(m, x, dest):
    m = copy.deepcopy(m).cpu().eval()
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (16, 16, 4)
    for j in [0, 17, 32, -1]:
        pic = x[j].cpu().numpy()
        t = ex.qnn.run(net, ex._unshuffle_np(pic, 2))
        ref = nb._int_exec(m, pic[None], 2, ['head'], 1)[0][0].permute(1, 2, 0)
        np.testing.assert_array_equal(t['head'], ref)
        if j == 0:
            b, info = ex.qnn.pack(net, t)
            print('qnn', len(b), sum(info['macs']), np.frombuffer(b, '<u4', 16).tolist())
            (dest.parent / 'scene.qnn').write_bytes(b)


def fit_scene(cache, folder, smoke):
    torch.manual_seed(871)
    torch.set_num_threads(3)
    dest = folder / 'confirm'
    dest.mkdir(parents=True, exist_ok=True)
    x, y = sets(
        cache / 'scene',
        ['native_train', 'native_mine', 'train', 'fine_aug', 'neg_aug'] if not smoke else ['train', 'native_mine'],
    )
    dx, dy = sets(cache / 'scene', ['dev_actual', 'dev_aug_actual', 'dev', 'dev_aug'])
    orig = y[:, 1] != 2
    fg = y[:, 0] > 0
    groups = [torch.where(mask)[0] for mask in [orig & fg, ~orig & fg, ~fg, (y[:, 1] == 1) & ~fg]]
    print('groups', [len(j) for j in groups], len(x), len(dx), flush=True)
    m = Local()
    m.load_state_dict(torch.load(rd.OUT.parent / 'field01/float.pt', map_location='cpu', weights_only=True))
    m = m.cuda()
    for phase, epochs, lr in [('float', 22, 0.0025), ('qat', 7, 0.00038)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        steps = 195 if not smoke else 12
        if smoke:
            epochs = 1
        ema = copy.deepcopy(m).eval()
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.018, fused=True)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.21)
        best = -1e9
        for ep in range(epochs):
            start = time.monotonic()
            if not ep % 4:
                pool = groups[2]
                subset = pool[torch.randperm(len(pool), device='cuda')[: 4096 if smoke else 64000]]
                score = predict_scene(ema, x[subset])
                hard = subset[score.topk(min(len(score) // 8, 4200)).indices]
            ids = torch.cat(
                [
                    v[torch.randint(len(v), (steps, k), device='cuda')]
                    for v, k in zip([*groups, hard], [136, 112, 192, 28, 44], strict=True)
                ],
                1,
            )
            axis = torch.arange(32, device='cuda')
            for j in ids:
                r = torch.rand(7, len(j), 1, 1, device='cuda')
                off = ((r[:2] - 0.5) * 4).round().int()
                z = x[j[:, None, None], (axis[:, None] + off[0]).clamp(0, 31), (axis + off[1]).clamp(0, 31)].float()
                z = torch.where(r[2] < 0.5, z.flip(2), z)
                z = ((z - 120) * (0.72 + 0.58 * r[3]) + 95 + 50 * r[4] + torch.randn_like(z) * r[5] * 5).clamp(0, 255)
                pred = m(z)[:, :, 3].mean(1)
                label = y[j, 0].float()
                loss = F.binary_cross_entropy_with_logits(pred, label * 0.99 + 0.005)
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.018, 4 / (4 + sched.last_epoch))
                    )
                    for u, v in zip(ema.buffers(), m.buffers(), strict=True):
                        u.copy_(v)
            metric, summary = valid_scene(ema, dx, dy)
            print(
                phase,
                ep + 1,
                round(float(loss.detach()), 3),
                round(time.monotonic() - start, 2),
                's',
                round(metric, 3),
                summary,
                flush=True,
            )
            if metric > best:
                torch.save(ema.state_dict(), dest / (phase + '.pt'))
                best = metric
        m.load_state_dict(torch.load(dest / (phase + '.pt'), map_location='cuda', weights_only=True))
    export_scene(m, dx, dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--cache', type=Path, help='Precomputed training data directory')
    parser.add_argument('--prepare', action='store_true', help='Build missing training caches')
    parser.add_argument('--models', choices=['tiny', 'pupil', 'scene'], nargs='+', default=['tiny', 'pupil', 'scene'])
    parser.add_argument('--smoke', action='store_true', help='Write short test runs to an isolated smoke folder')
    args = parser.parse_args()
    cache = args.cache or args.out / 'tiny_cache'
    if args.prepare:
        data.prepare(cache)
    if not (cache / 'train.npz').is_file():
        parser.error('Use --prepare to create the training cache')
    dest = args.out / 'smoke' if args.smoke else args.out
    jobs = {'tiny': fit_tiny, 'pupil': fit_pupil, 'scene': fit_scene}
    for model in args.models:
        jobs[model](cache, dest, args.smoke)


if __name__ == '__main__':
    main()
