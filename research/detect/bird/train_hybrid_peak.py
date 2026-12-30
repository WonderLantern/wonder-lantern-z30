# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train stride-four eye and head heatmaps. Never fit to the test partition."""

import argparse
import copy
from pathlib import Path
import time

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F

import export_bird as ex
import net_bird as nb
from train_p2_local import LO, HI, Local


class PeakNet(nb._BaseV2):
    """Preserve stride four. Each visible pupil can create a distinct peak."""

    def __init__(self, fusion=False, pixels=32):
        super().__init__()
        self.config = 'hybrid_peak'
        self.width = pixels // 4
        if pixels == 48:
            base = nb.BirdEyeNet('be24')
            self.steps = base.steps[:-1]
            self.layers = base.layers
            del self.layers['head']
            self._add_conv('lat', nb.ConvV2(40, 16), 's1_2')
            self._add_conv('up', nb.ConvV2(80, 16, signed=True), 's2_3')
            self.steps.append(('merge', nb.UPADD_SIGNED, ('lat', 'up')))
            stage = self._dwsep('fine', 'merge', 16, 16, res=True)
            self._add_conv('head', nb.ConvV2(16, 8, head=True, lo=LO * 2, hi=HI * 2), stage)
            return
        if fusion:
            base = Local()
            self.steps = base.steps[:-1]
            self.layers = base.layers
            del self.layers['head']
            self._add_conv('up', nb.ConvV2(40, 24, signed=True), 'b6')
            self.steps.append(('merge', nb.UPADD_SIGNED, ('b1', 'up')))
            stage = self._dwsep('fine', 'merge', 24, 24, res=True)
            self._add_conv('head', nb.ConvV2(24, 8, head=True, lo=LO * 2, hi=HI * 2), stage)
            return
        self.steps = []
        self.layers = nn.ModuleDict()
        self._add_conv('stem', nb.ConvV2(4, 20, 3, stride=2), 'input')
        stage = 'stem'
        for j in range(6):
            stage = self._dwsep('p' + str(j), stage, 20, 20, res=True)
        self._add_conv('head', nb.ConvV2(20, 8, head=True, lo=LO * 2, hi=HI * 2), stage)

    def forward(self, x):
        saved = {'input': F.pixel_unshuffle(x[:, None], 2) * nb.STEP}
        for name, kind, ins in self.steps:
            a = saved[ins[0]]
            if kind == nb.UPADD_SIGNED:
                saved[name] = (a + F.interpolate(saved[ins[1]], scale_factor=2)).clamp(0, 6)
            else:
                saved[name] = (a + saved[ins[1]]).clamp(0, 6) if kind == nb.ADD_SIGNED else self.layers[name](a)
        return nb._quant_head(saved['head'], LO * 2, HI * 2, self.layers['head'].quant).flatten(2).transpose(1, 2)


def grid(device, width=8):
    ix = torch.arange(width * width, device=device)
    return torch.stack((ix % width, ix // width), 1).float() - (width - 1) * 0.5


def distances(eyes, xy, width=8):
    dxy = eyes[:, None, :, :2] * width - xy[:, :, None]
    d2 = dxy.square().sum(-1).masked_fill(eyes[:, None, :, 2] == 0, 1000)
    best, which = d2.min(-1)
    return best, dxy.gather(2, which[:, :, None, None].expand(-1, -1, 1, 2)).squeeze(2)


def heat_loss(out, d2, shift, sigma):
    target = torch.exp(-0.5 * d2 / (sigma**2))
    heat = F.binary_cross_entropy_with_logits(out[:, :, 0], target, reduction='none')
    move = F.smooth_l1_loss(out[:, :, 1:3], shift.clamp(-1, 1), beta=0.18, reduction='none').sum(-1)
    w = torch.exp(-1.7 * d2)
    return (heat * (0.36 + 1.25 * target) + 2.8 * w * move).sum(1).mean()


def loss_fn(out, y, grid_xy, width=8):
    valid, front = y[:, 0], y[:, 1]
    d2, shift = distances(y[:, 5:11].reshape(-1, 2, 3), grid_xy[None], width)
    loss = heat_loss(out, d2, shift, 0.48)
    delta = width * y[:, None, 11:13] - grid_xy
    dist = delta.square().sum(2) + 1000 * (1 - valid[:, None])
    loss += 0.35 * heat_loss(out[:, :, 4:], dist, delta, 0.66)
    bird = out[:, :, 3].mean(1)
    loss += 1.6 * F.binary_cross_entropy_with_logits(bird, valid)
    loss += 0.8 * F.binary_cross_entropy_with_logits(out[:, :, 7].mean(1), front)
    loss += 0.4 * ((1 - valid) * F.softplus(out[:, :, 0].amax(1) + 1.4)).mean()
    return loss


def read_data(folder, *parts):
    if not set(parts) <= {'train', 'mine', 'dev'}:
        raise ValueError(parts)
    records = []
    for split in parts:
        with np.load(folder / (split + '.npz')) as data:
            records.append((data['x'], data['t']))
    return [torch.from_numpy(np.concatenate(a)).cuda() for a in zip(*records, strict=True)]


@torch.no_grad()
def validation(model, x, y):
    p = torch.cat([model(b.float()) for b in x.split(512)])
    heat, which = p[:, :, 0].max(1)
    xy = grid(x.device, model.width)[which] + p[torch.arange(len(p), device=x.device), which, 1:3]
    d2, _ = distances(y[:, 5:11].reshape(-1, 2, 3), xy[:, None], model.width)
    ratio = d2[:, 0].sqrt() / (y[:, 13] * model.width).clamp_min(0.01)
    confidence = p[:, :, 3].mean(1) + heat + p[:, :, 4].amax(1) * 0.5
    neg = y[:, 0] == 0
    usable = confidence > confidence[neg].topk(3).values[-1]
    front = y[:, 1] > 0
    other = (~front) & (~neg)
    ok = ratio <= 0.1
    score = ((ok.float() + 0.25 * usable + 0.34 * (ratio <= 0.05)) * (4 * front.float() + other.float())).sum()
    return float(score), [int((ok & m).sum()) for m in (front, other, usable & front, usable & other)]


def export(model, image, folder):
    model = model.cpu().eval()
    net = ex.model_to_qnn_net(model, False)
    net['shape'] = (model.width * 2, model.width * 2, 4)
    for k in (0, 12, -1):
        im = image[k].cpu().numpy()
        trace = ex.qnn.run(net, ex._unshuffle_np(im, 2))
        ref = nb._int_exec(model, im[None], 2, ['head'], 1)[0][0].permute(1, 2, 0)
        np.testing.assert_array_equal(ref, trace['head'])
        if k == 0:
            blob, info = ex.qnn.pack(net, trace)
            print('qnn', len(blob), 'MACs', sum(info['macs']), flush=True)
            (folder / 'peak.qnn').write_bytes(blob)


def train(folder, out, smoke=False, fusion=False):
    torch.manual_seed(712319)
    torch.set_num_threads(3)
    out.mkdir(exist_ok=True, parents=True)
    x, y = read_data(folder, 'train', 'mine')
    dx, dy = read_data(folder, 'dev')
    pixels = x.shape[1]
    g = grid(x.device, pixels // 4)
    model = PeakNet(fusion, pixels)
    if pixels == 48:
        weight = Path(__file__).resolve().parent / 'runs_v2/local01/full/be24/float.pt'
        state = torch.load(weight, weights_only=True, map_location='cpu')['state']
        missing, extra = model.load_state_dict(
            {k: v for k, v in state.items() if not k.startswith('layers.head.')}, strict=False
        )
        if extra or any(not k.startswith(('layers.fine', 'layers.up', 'layers.lat', 'layers.head')) for k in missing):
            raise ValueError('Unexpected be24 model layout')
    elif fusion:
        weight = Path(__file__).resolve().parent / 'runs_v2/hybrid01/residual_float.pt'
        state = torch.load(weight, weights_only=True, map_location='cpu')
        missing, extra = model.load_state_dict(
            {k: v for k, v in state.items() if not k.startswith('layers.head.')}, strict=False
        )
        if extra or any(not k.startswith(('layers.fine', 'layers.up', 'layers.head')) for k in missing):
            raise ValueError('Unexpected local model layout')
    model.cuda()
    pos, front, actual = y[:, 0] > 0, y[:, 1] > 0, y[:, 3] > 0
    groups = [
        torch.where(mask)[0] for mask in (front, actual & front, pos & ~front, ~pos, pos & actual & (y[:, 2] == 0))
    ]
    print('pools', [len(k) for k in groups], 'dev', len(dx), flush=True)
    for phase, epochs, lr in [('float', 32 if fusion else 28, 0.002 if fusion else 0.0034), ('qat', 9, 0.00042)]:
        steps = 120
        if smoke:
            epochs, steps = 1, 10
        if phase == 'qat':
            model.eval().fuse()
            model.limit(move=True)
            model.limit()
        ema = copy.deepcopy(model).eval()
        opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=0.018, fused=True)
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.15)
        path = out / ('peak_' + phase + '.pt')
        best = -1e9
        for epoch in range(epochs):
            start = time.monotonic()
            if epoch % 4 == 0:
                with torch.no_grad():
                    neg = groups[3]
                    p = torch.cat([ema(x[b].float()) for b in neg.split(512)])
                    high = p[:, :, 3].mean(1) + p[:, :, 0].amax(1)
                    hard = neg[high.topk(max(1, len(neg) // 6)).indices]
            amounts = (64, 24, 170, 72, 30, 24)
            ids = torch.cat(
                [
                    pool[torch.randint(len(pool), (steps, n), device='cuda')]
                    for pool, n in zip([*groups, hard], amounts, strict=True)
                ],
                1,
            )
            model.train()
            for index in ids:
                im, labels = x[index].float(), y[index].clone()
                r = torch.rand(4, len(index), 1, 1, device='cuda')
                flip = r[0] > 0.5
                im = torch.where(flip, im.flip(2), im)
                labels[:, [5, 8, 11]] *= 1 - 2 * flip[:, :, 0].float()
                im = ((im - 120) * (0.65 + 0.7 * r[1]) + 95 + 52 * r[2] + torch.randn_like(im) * r[3] * 5).clamp(0, 255)
                loss = loss_fn(model(im), labels, g, model.width)
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    model.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(model.parameters()), max(0.022, 4 / (4 + sched.last_epoch))
                    )
                    for u, v in zip(ema.buffers(), model.buffers(), strict=True):
                        u.copy_(v)
            score, stats = validation(ema, dx, dy)
            print(
                phase,
                epoch + 1,
                round(time.monotonic() - start, 2),
                round(loss.item(), 3),
                round(score, 2),
                stats,
                flush=True,
            )
            if score > best:
                torch.save(ema.state_dict(), path)
                best = score
        model.load_state_dict(torch.load(path, weights_only=True))
    export(model, dx, out)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--fusion', action='store_true', help='Fuse 4x4 context into the 8x8 eye features')
    args = parser.parse_args()
    train(args.data, args.out, args.smoke, args.fusion)
