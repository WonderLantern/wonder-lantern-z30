# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""A training-only high-resolution residual detector. Both targets use stride 4."""

import copy
import json
import time
import numpy as np
import torch
from torch import nn
import torch.nn.functional as F
import dense_data as dd
from train_dense import targets, evaluate

OUT = dd.OUT.parent / 'kd01'


def block(a, b, stride=1, k=3):
    return nn.Sequential(nn.Conv2d(a, b, k, stride, k // 2, bias=False), nn.BatchNorm2d(b), nn.SiLU())


class Residual(nn.Module):
    def __init__(self, c):
        super().__init__()
        self.net = nn.Sequential(block(c, c), nn.Conv2d(c, c, 3, padding=1, bias=False), nn.BatchNorm2d(c))

    def forward(self, x):
        return F.silu(x + self.net(x))


class Teacher(nn.Module):
    def __init__(self):
        super().__init__()
        self.high = nn.Sequential(block(16, 32), Residual(32), block(32, 64, 2), Residual(64))
        self.merge = nn.Sequential(block(88, 64, k=1), Residual(64))
        self.context = nn.Sequential(block(64, 96, 2), Residual(96), Residual(96), block(96, 64, k=1))
        self.out = nn.Sequential(Residual(64), block(64, 48), nn.Conv2d(48, 8, 1))
        nn.init.constant_(self.out[-1].bias, -3.0)

    def forward(self, im, p3):
        v = F.pixel_unshuffle(im[:, None], 4).contiguous(memory_format=torch.channels_last)
        z = self.high((v.float() - 120) / 50)
        f = self.merge(torch.cat([z, (p3.float().permute(0, 3, 1, 2) - 100) / 64], 1))
        return self.out(f + F.interpolate(self.context(f), scale_factor=2)).permute(0, 2, 3, 1).float()


def maps(split):
    body, w = targets(split)
    truth = dd.truth(split)
    eye = np.zeros((len(w), 56, 80), np.uint8)
    vis = np.zeros(len(w), 'f4')
    for i, (src, boxes) in enumerate(truth):
        if src == 'neg':
            vis[i] = 0.3
        for g in boxes:
            if not g[14] or (g[2] - g[0]) * (g[3] - g[1]) > 56**2:
                continue
            for x, y, v in np.reshape(g[8:14], (2, 3)):
                if v <= 0:
                    continue
                cx = x / 4 - 0.5
                cy = y / 4 - 0.5
                d = (np.arange(80) - cx) ** 2 + (np.arange(56)[:, None] - cy) ** 2
                label = np.rint(255 * np.exp(-(d - d.min()) / 1.1)).astype('u1')
                eye[i] = np.maximum(eye[i], label)
                vis[i] = 1.0
    eye = eye.reshape(-1, 28, 2, 40, 2).transpose(0, 1, 3, 2, 4).reshape(-1, 28, 40, 4)
    return np.concatenate([body, eye], 3), w, vis


def data(split):
    return dd.frames(split), np.load(dd.OUT / (split + '.npy'), mmap_mode='c')


@torch.no_grad()
def evaluate_dev(m, dev):
    x, p, y, mask = dev
    o = torch.cat([m(a, b) for a, b in zip(x.split(96), p.split(96), strict=True)])
    pred = ((o / 16 + 0.5) * 255).round().clip(0, 255).byte().cpu().numpy()
    result = evaluate(pred[mask, :, :, :4], y[mask, :, :, :4])
    result['eye_hit1'] = evaluate(pred[:, :, :, 4:], y[:, :, :, 4:])['hit1']
    return result


def train():
    torch.manual_seed(20715)
    torch.set_num_threads(4)
    OUT.mkdir(exist_ok=True)
    x, p = [torch.tensor(v, device='cuda') for v in data('train')]
    y, w, vis = maps('train')
    np.save(OUT / 'train_targets.npy', y)
    y, w, vis = [torch.tensor(v, device='cuda') for v in (y, w, vis)]
    dev = (
        *[torch.tensor(v, device='cuda') for v in data('dev')],
        maps('dev')[0],
        np.array([s != 'fine' for s, g in dd.truth('dev')]),
    )
    m = Teacher().to(device='cuda', memory_format=torch.channels_last)
    print('data', len(x), 'params', sum(v.numel() for v in m.parameters()), flush=True)
    ema = copy.deepcopy(m).eval()
    steps = len(x) // 128
    epochs = 16
    opt = torch.optim.AdamW(m.parameters(), lr=0.003, weight_decay=0.02, fused=True)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, 0.003, epochs=epochs, steps_per_epoch=steps, pct_start=0.12)
    best = -1
    for ep in range(epochs):
        tick = time.monotonic()
        for i, j in enumerate(torch.randperm(len(x), device='cuda')[: steps * 128].split(128)):
            im = x[j].float()
            rand = torch.rand(3, len(j), 1, 1, device='cuda')
            im = ((im - 120) * (0.75 + 0.50 * rand[0]) + 104 + 32 * rand[1] + torch.randn_like(im) * rand[2] * 3).clamp(
                0, 255
            )
            with torch.autocast('cuda', dtype=torch.bfloat16):
                z = m(im, p[j])
            q = y[j].float() / 255
            focal = (
                F.binary_cross_entropy_with_logits(z, q, reduction='none') * (z.sigmoid() - q).square() * (1 + q * 4)
            )
            loss = (
                (focal[:, :, :, :4].sum((1, 2, 3)) + 0.7 * focal[:, :, :, 4:].sum((1, 2, 3)) * vis[j]) * w[j]
            ).mean()
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(m.parameters(), 5.0)
            opt.step()
            sched.step()
            with torch.no_grad():
                torch._foreach_lerp_(
                    list(ema.parameters()), list(m.parameters()), max(0.012, 5 / (sched.last_epoch + 5))
                )
                for u, v in zip(ema.buffers(), m.buffers(), strict=True):
                    u.copy_(v)
            if i == 50 and ep == 0:
                print('50 steps', float(loss.detach()), time.monotonic() - tick, flush=True)
        stats = evaluate_dev(ema, dev)
        score = stats['hit1'] + 0.5 * stats['hit12'] + stats['ap_sum'] + 0.35 * stats['eye_hit1']
        print(ep + 1, round(time.monotonic() - tick, 1), round(float(loss.detach()), 2), stats, flush=True)
        if score > best:
            best = score
            torch.save(ema.state_dict(), OUT / 'teacher.pt')
            (OUT / 'teacher.json').write_text(json.dumps(dict(epoch=ep + 1, **stats), indent=2))
    ema.load_state_dict(torch.load(OUT / 'teacher.pt', weights_only=True))
    with torch.no_grad():
        for split in ['train', 'dev', 'cal']:
            xx, pp = (x, p) if split == 'train' else [torch.tensor(v, device='cuda') for v in data(split)]
            arr = np.lib.format.open_memmap(
                OUT / (split + '_teacher.npy'), mode='w+', dtype='u1', shape=(len(xx), 28, 40, 8)
            )
            for i in range(0, len(xx), 96):
                arr[i : i + 96] = (
                    ((ema(xx[i : i + 96], pp[i : i + 96]) / 16 + 0.5) * 255).round().clip(0, 255).byte().cpu().numpy()
                )
            del arr
            print('saved', split, flush=True)


if __name__ == '__main__':
    train()
