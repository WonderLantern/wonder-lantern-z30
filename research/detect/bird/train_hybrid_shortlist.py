# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fit a within-image ranker to choose a single 48px recheck. No test labels."""

import argparse
from pathlib import Path
import numpy as np
import torch
from torch import nn
import torch.nn.functional as F
from train_hybrid_hint import integer_model
from train_hybrid_peak import PeakNet, grid


def pairs(image, quality):
    """Contrast a preferred crop with weaker locations from exactly the same source."""
    indices = np.arange(len(image))
    choice = np.full(int(image.max()) + 1, -1)
    # Select one winner per image. Tied regions are never contrasted with each other.
    order = np.argsort(quality, kind='stable')
    choice[image[order]] = indices[order]
    winner = choice[image]
    use = quality[winner] > quality + 0.18
    return np.stack([winner[use], indices[use]], 1)


@torch.no_grad()
def read(folder, split, model):
    if split not in ('dev', 'cal', 'train', 'mine'):
        raise ValueError('Only training and calibration partitions are allowed')
    with np.load(folder / (split + '.npz')) as d:
        x, gt, c, tag, im, patch, selected = [
            d[k] for k in ('features', 'gt', 'cand', 'front', 'image', 'patch', 'selected')
        ]
    p = torch.cat([model(z.float()) for z in torch.from_numpy(patch).cuda().split(384)])
    heat, ix = p[:, :, 0].max(1)
    point = grid('cuda', 12)[ix] + p[torch.arange(len(p), device='cuda'), ix, 1:3]
    pred = c[:, 4:6] / 16 + point.cpu().numpy() * ((c[:, 6:7] * 3 // 2) / 192)
    eyes = gt[:, 8:14].reshape(-1, 2, 3)
    errors = np.linalg.norm(eyes[:, :, :2] - pred[:, None, :], axis=2)
    err = np.where(eyes[:, :, 2] > 0, errors, np.inf).min(1) / np.maximum(gt[:, 6], 1)
    dist = np.linalg.norm(c[:, 4:6] / 16 - gt[:, 4:6], axis=1) / np.maximum(gt[:, 6], 1)
    ratio = c[:, 6] / (16 * np.maximum(gt[:, 6], 1))
    near = (dist < 0.5) & (ratio > 0.45) & (ratio < 1.8) & (gt[:, 6] > 0)
    fit = np.exp(-3 * dist**2 - 0.9 * np.log(ratio) ** 2)
    good = (err <= 0.10) & near
    teacher = (
        (torch.sigmoid(p[:, :, 7].mean(1)) * torch.sigmoid(p[:, :, 3].mean(1)) * torch.sigmoid(heat + 1)).cpu().numpy()
    )
    target = (0.16 * near + 0.32 * fit + 0.30 * good + 0.22 * teacher) * tag + 0.10 * near * (1 - tag)
    target = np.where(gt[:, 6] > 0, target, 0)
    print(
        split,
        'regions',
        len(x),
        'front',
        int(tag.sum()),
        'accurate',
        sum(tag * good),
        'neg',
        sum(gt[:, 6] == 0),
        flush=True,
    )
    return x, target, im, near & tag.astype(bool), good & tag.astype(bool), gt[:, 6] == 0, selected == 0


def train(folder, teacher):
    torch.manual_seed(101623)
    torch.set_num_threads(3)
    net = PeakNet(True, 48).eval().fuse()
    net.load_state_dict(torch.load(teacher, weights_only=True, map_location='cpu'))
    net.cuda()
    a, b, d, c = [read(folder, k, net) for k in ('train', 'mine', 'dev', 'cal')]
    data = np.concatenate([a[0], b[0]])
    target = np.concatenate([a[1], b[1]])
    image = np.concatenate([a[2], b[2] + 1 + a[2].max()])
    pair = torch.as_tensor(pairs(image, target), device='cuda')
    x = torch.tensor(data, dtype=torch.float32, device='cuda')
    y = torch.tensor(target, dtype=torch.float32, device='cuda')
    center = x.mean(0)
    den = x.std(0).clamp_min(6)
    xn = (x - center) / den
    m = nn.Sequential(nn.Dropout(0.10), nn.Linear(416, 16), nn.ReLU(), nn.Linear(16, 1)).cuda()
    opt = torch.optim.AdamW(m.parameters(), lr=0.0018, weight_decay=0.07, fused=True)
    pos = torch.where(y > 0.25)[0]
    print('pairs', len(pair), 'preferred', len(pos), flush=True)
    best = -float('inf')
    for epoch in range(20):
        m.train()
        for _ in range(100):
            ids = torch.cat(
                [pos[torch.randint(len(pos), (80,), device='cuda')], torch.randint(len(x), (304,), device='cuda')]
            )
            ij = pair[torch.randint(len(pair), (96,), device='cuda')]
            pred = m(xn[ids])[:, 0]
            margin = m(xn[ij]).squeeze(-1)
            loss = (
                F.binary_cross_entropy_with_logits(pred, y[ids]) + 0.23 * F.softplus(margin[:, 1] - margin[:, 0]).mean()
            )
            opt.zero_grad(set_to_none=True)
            loss.backward()
            opt.step()
        m.eval()
        with torch.no_grad():
            h = m((torch.tensor(d[0], device='cuda').float() - center) / den)[:, 0].cpu().numpy()
            mask = d[6]
            top = np.argsort(-h)
            _, idx = np.unique(d[2][top], return_index=True)
            pick = top[np.sort(idx)]
            pick = pick[mask[pick]]
            val = sum(
                (d[3][pick[:k]].sum() + 2 * d[4][pick[:k]].sum() - 0.2 * d[5][pick[:k]].sum())
                for k in [30, 80, 160, 350]
            )
            if val > best:
                best = val
                w, bias, v, base = integer_model(m, center, den)
                print('best', epoch + 1, val, flush=True)
    limits = []
    for z in (d, c):
        score = ((z[0].astype('i8') @ w.T + bias).clip(0) // 1024) @ v + base
        # Reject 90% of background regions before invoking either expensive check.
        limits.append(int(np.percentile(score[z[5]], 90)))
        print(
            'background',
            np.percentile(score[z[5]], [50, 90, 95, 98, 99, 100]),
            'front',
            np.percentile(score[z[3] & z[6]], [10, 25, 50, 75, 90]),
            flush=True,
        )
    limit = max(limits)
    np.savez(folder / 'shortlist.npz', w=w, b=bias, v=v, base=base, limit=limit)
    print('limit', limit, flush=True)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data', type=Path, required=True)
    ap.add_argument('--teacher', type=Path, required=True)
    args = ap.parse_args()
    train(args.data, args.teacher)
