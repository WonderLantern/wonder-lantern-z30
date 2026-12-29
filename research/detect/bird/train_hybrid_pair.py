# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Learn two ordered pupil locations on difficult 32px or 48px head crops."""

import argparse
import copy
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import torch
import torch.nn.functional as F

from train_hybrid_peak import PeakNet, grid, export


def samples(folder, *splits, pixels=32):
    records = []
    for split in splits:
        if split not in ('dev', 'train', 'mine', 'cal'):
            raise ValueError('Expected a development or training partition')
        with np.load(folder / (split + '.npz')) as z:
            x, t = z['x'], z['t']
        if pixels not in (32, 48) or x.shape[1:] != (pixels, pixels):
            raise ValueError('Expected matching 32px or 48px grayscale crops')
        coords = t[:, 5:11].reshape(-1, 2, 3)
        front = (t[:, 1] > 0) & (coords[:, :, 2] > 0).all(1)
        xy = np.take_along_axis(coords[:, :, :2], coords[:, :, 0].argsort(1)[:, :, None], axis=1)
        hard = front & (t[:, 2] == 0) & (t[:, 3] > 0)
        fields = np.column_stack([front, t[:, 0], hard, t[:, 13], xy.reshape(-1, 4)])
        records.append((x, fields.astype('f4')))
    return [torch.from_numpy(np.concatenate(a)).cuda() for a in zip(*records, strict=True)]


def targets(y, flip):
    eyes = y[:, 4:8].reshape(-1, 2, 2)
    flipped = eyes.flip(1).clone()
    flipped[:, :, 0].neg_()
    return torch.where(flip[:, None, None], flipped, eyes)


def objective(out, y, eyes, g):
    z = out.reshape(len(y), len(g), 2, 4)
    df = eyes[:, None] * int(len(g) ** 0.5) - g[None, :, None]
    d2 = df.square().sum(-1)
    positive = y[:, 0, None, None]
    heat = torch.exp(-1.85 * d2) * positive
    logits = z[:, :, :, 0]
    error = F.binary_cross_entropy_with_logits(logits, heat, reduction='none')
    regression = F.smooth_l1_loss(z[:, :, :, 1:3], df.clamp(-1, 1), beta=0.16, reduction='none').sum(-1)
    loc = (error * (0.28 + 1.3 * heat) + 2.7 * heat * regression).sum((1, 2))
    pose = F.binary_cross_entropy_with_logits(out[:, :, 7].mean(1), y[:, 0], reduction='none')
    bird = F.binary_cross_entropy_with_logits(out[:, :, 3].mean(1), y[:, 1], reduction='none')
    return (loc + 1.6 * pose + 1.35 * bird + 0.4 * (1 - y[:, 0]) * F.softplus(logits.amax((1, 2)) + 1.6)).mean()


@torch.no_grad()
def inspect_pair(model, x, y):
    p = torch.cat([model(v.float()) for v in x.split(512)])
    z = p.reshape(-1, model.width**2, 2, 4)
    level, j = z[:, :, :, 0].max(1)
    xy = grid(x.device, model.width)[j] + z.gather(1, j[:, None, :, None].expand(-1, 1, 2, 4))[:, 0, :, 1:3]
    dist = (xy / model.width - y[:, 4:8].reshape(-1, 2, 2)).norm(dim=2) / y[:, 3, None].clamp_min(0.05)
    conf = level.min(1).values + 0.65 * p[:, :, 7].mean(1) + 0.6 * p[:, :, 3].mean(1)
    return dist, conf


def augment(im, eyes):
    """Apply a shared small roll, scale and subpixel shift to the image and both pupils."""
    r = torch.rand((len(im), 5), device=im.device) - 0.5
    angle = r[:, 0] * 0.32
    scale = 1 + r[:, 1] * 0.23
    c, s = angle.cos(), angle.sin()
    rot = torch.stack((c, -s, s, c), 1).reshape(-1, 2, 2)
    shift = r[:, 2:4, None] * 0.12
    xy = eyes @ rot.transpose(1, 2) * scale[:, None, None] + shift.transpose(1, 2)
    inv = rot.transpose(1, 2) / scale[:, None, None]
    # grid_sample uses coordinates twice the offsets relative to the crop centre.
    affine = torch.cat([inv, -2 * (inv @ shift)], dim=2)
    grid_xy = F.affine_grid(affine, im[:, None].shape, align_corners=False)
    warped = F.grid_sample(im[:, None], grid_xy, padding_mode='border', align_corners=False)[:, 0]
    use = ((xy.abs().flatten(1).amax(1) < 0.46) & (r[:, 4] < 0.2))[:, None, None]
    return torch.where(use, warped, im), torch.where(use, xy, eyes)


def train(data, initial, out, pixels=32):
    torch.manual_seed(282405)
    torch.set_num_threads(3)
    out.mkdir(exist_ok=True, parents=True)
    x, y = samples(data, 'train', 'mine', pixels=pixels)
    dx, dy = samples(data, 'dev', pixels=pixels)
    model = PeakNet(True, pixels)
    model.load_state_dict(torch.load(initial, weights_only=True, map_location='cpu'))
    model.cuda()
    g = grid('cuda', model.width)
    front = y[:, 0] > 0
    pos = y[:, 1] > 0
    denied = y[:, 2] > 0
    pools = [torch.where(v)[0] for v in (front, denied, pos & ~front, ~pos)]
    print('regions', len(x), 'pools', [len(p) for p in pools], 'dev', len(dx), flush=True)
    for phase, epochs, lr in [('float', 19, 0.00165), ('qat', 7, 0.00025)]:
        if phase == 'qat':
            model.eval().fuse()
            model.limit(move=True)
            model.limit()
        ema = copy.deepcopy(model).eval()
        opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.016, fused=True)
        steps = 90
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.14)
        path = out / ('pair_' + phase + '.pt')
        best = -float('inf')
        for epoch in range(epochs):
            if epoch % 4 == 0:
                ids = torch.cat([pools[0], pools[3]])
                err, conf = inspect_pair(ema, x[ids], y[ids])
                n = len(pools[0])
                weak = pools[0][(err[:n].amax(1).clamp(max=0.4) - 0.02 * conf[:n]).topk(n // 3).indices]
                false = pools[3][conf[n:].topk(len(pools[3]) // 6).indices]
            ids = torch.cat(
                [
                    p[torch.randint(len(p), (steps, n), device='cuda')]
                    for p, n in zip([*pools, weak, false], (88, 24, 86, 46, 48, 28), strict=True)
                ],
                dim=1,
            )
            model.train()
            for idx in ids:
                im, labels = x[idx].float(), y[idx]
                r = torch.rand(4, len(idx), 1, 1, device='cuda')
                flip = r[0] > 0.5
                eyes = targets(labels, flip.flatten())
                im = torch.where(flip, im.flip(2), im)
                im = ((im - 120) * (0.68 + 0.64 * r[1]) + 95 + 50 * r[2] + torch.randn_like(im) * r[3] * 4).clamp(
                    0, 255
                )
                if pixels == 48:
                    im, eyes = augment(im, eyes)
                loss = objective(model(im), labels, eyes, g)
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    model.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(model.parameters()), max(0.023, 4 / (4 + sched.last_epoch))
                    )
                    for u, v in zip(ema.buffers(), model.buffers(), strict=True):
                        u.copy_(v)
            dist, conf = inspect_pair(ema, dx, dy)
            valid = dy[:, 0] > 0
            high = conf > conf[~valid].max()
            good = valid & (dist.max(1).values <= 0.1)
            one = valid & (dist.min(1).values <= 0.1)
            counts = [int(t.sum()) for t in (valid, good, one, high & good, high & one, high & good & (dy[:, 2] > 0))]
            score = sum(a * b for a, b in zip(counts, (0, 2, 1, 2, 1, 2), strict=True))
            print(phase, epoch + 1, round(loss.item(), 3), counts, score, flush=True)
            if score > best:
                torch.save(ema.state_dict(), path)
                best = score
        model.load_state_dict(torch.load(path, weights_only=True))
    # The shared exporter names its result peak.qnn. Keep any 48px verifier
    # in the output directory intact, including on a failed export.
    with TemporaryDirectory(dir=out) as tmp:
        export(model, dx, Path(tmp))
        (Path(tmp) / 'peak.qnn').replace(out / ('pair.qnn' if pixels == 32 else 'stereo.qnn'))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data', type=Path, required=True)
    ap.add_argument('--initial', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--pixels', type=int, choices=(32, 48), default=32)
    args = ap.parse_args()
    train(args.data, args.initial, args.out, args.pixels)
