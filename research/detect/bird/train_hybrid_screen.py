# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Distil the three full-view objectness maps into a small empty-scene verifier.

Use only the pre-existing P2 train/dev caches and the frozen 320x224 teacher.
The verifier sees every 4x4 luma block and cannot produce boxes or eye points.
The production worker also requires a recent empty full pass and low local
image change. No hard-negative or test pictures are added to the training set.
"""

import argparse
import copy
from pathlib import Path
import time

import numpy as np
import torch
from torch import nn
import torch.nn.functional as F

import dense_data as dd
import export_bird as ex
import net_bird as nb
from p2_data import Frozen

DEFAULT = Path(__file__).resolve().parent / 'runs_v2/hybrid01'
LO = (-8.0,) * 4
HI = (8.0,) * 4


class Mini(nb._BaseV2):
    def __init__(self, st=8, ch=12, repeat=2):
        super().__init__()
        self.config = 'bird_scan'
        self.layers = nn.ModuleDict()
        self.steps = []
        self._add_conv('stem', nb.ConvV2(4, st, 3, stride=2), 'input')
        s = self._dwsep('pre', 'stem', st, ch, rep=True)
        for i in range(repeat):
            s = self._dwsep('unit' + str(i), s, ch, ch, res=True, rep=True)
        self._add_conv('head', nb.ConvV2(ch, 4, head=True, lo=LO, hi=HI), s)

    def forward(self, x):
        v = {'input': F.pixel_unshuffle(x.float()[:, None], 2) * nb.STEP}
        for name, k, ins in self.steps:
            a = v[ins[0]]
            v[name] = (a + v[ins[1]]).clamp(0.0, 6.0) if k == nb.ADD_SIGNED else self.layers[name](a)
        return nb._quant_head(v['head'], LO, HI, self.layers['head'].quant)


def prepare(folder, teacher, split):
    frames = dd.frames(split)
    images = np.empty((len(frames), 56, 80), 'u1')
    score = np.empty((len(frames), 3, 14, 20), 'u1')
    for i in range(0, len(frames), 128):
        batch = frames[i : i + 128]
        n = len(batch)
        # Frozen(packed=True) concatenates HWC heads with two feature maps.
        y = teacher(batch, packed=True)
        small = y[:, :13440:12].reshape(n, 14, 2, 20, 2).max((2, 4))
        medium = y[:, 13440:16800:12].reshape(n, 14, 20)
        large = y[:, 16800:17640:12].reshape(n, 7, 10).repeat(2, 1).repeat(2, 2)
        score[i : i + n] = np.stack([small, medium, large], 1)
        sums = batch.reshape(n, 56, 4, 80, 4).sum((2, 4), dtype=np.uint16)
        images[i : i + n] = (sums + 8) // 16
    np.savez(folder / (split + '.npz'), images=images, score=score)


def data(folder, split):
    with np.load(folder / (split + '.npz')) as cache:
        x = torch.tensor(cache['images'], device='cuda')
        y = torch.tensor(cache['score'], device='cuda', dtype=torch.float32)
    return x, (torch.cat([y.amax(1, keepdim=True), y], 1) - 127.5) * (16 / 255)


def train(folder, cache, smoke):
    torch.manual_seed(32816)
    torch.set_num_threads(3)
    folder.mkdir(parents=True, exist_ok=True)
    x, y = data(cache, 'train')
    dx, dy = data(cache, 'dev')
    tags = np.array([t[0] for t in dd.truth('dev')]) == 'neg'
    actual = dy[:, 0].amax((1, 2)).cpu().numpy() >= (117 - 127.5) * (16 / 255)
    model = Mini().cuda().to(memory_format=torch.channels_last)
    print('training', len(x), len(dx), flush=True)
    for phase, epochs, lr in [('float', 45, 0.004), ('qat', 12, 0.00065)]:
        if phase == 'qat':
            model.eval().fuse()
            model.limit(move=True)
            model.limit()
        opt = torch.optim.AdamW(model.parameters(), lr=lr, fused=True)
        batch = 512
        if smoke:
            epochs = 1
        sched = torch.optim.lr_scheduler.OneCycleLR(
            opt, lr, epochs=epochs, steps_per_epoch=(len(x) + batch - 1) // batch, pct_start=0.14
        )
        ema = copy.deepcopy(model).eval()
        best = -1e6
        for epoch in range(epochs):
            t = time.monotonic()
            for ix in torch.randperm(len(x), device='cuda').split(batch):
                pred = model(x[ix])
                yb = y[ix]
                w = 0.01 + torch.sigmoid((yb + 1.7) * 5)
                loc = F.smooth_l1_loss(pred, yb, reduction='none')
                gap = pred.amax((2, 3)) - yb.amax((2, 3))
                loss = (loc * w).sum() / w.sum() + 0.6 * gap.square().mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    model.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(model.parameters()), max(0.035, 6 / (6 + sched.last_epoch))
                    )
                    for a, b in zip(ema.buffers(), model.buffers(), strict=True):
                        a.copy_(b)
                if smoke and sched.last_epoch > 5:
                    break
            with torch.no_grad():
                s = torch.cat([ema(v)[:, 0].amax((1, 2)) for v in dx.split(512)])
                score = -float((s - dy[:, 0].amax((1, 2))).square().mean())
                if score > best:
                    best = score
                    torch.save(ema.state_dict(), folder / ('screen_' + phase + '.pt'))
                if epoch % 5 == 0 or epoch == epochs - 1:
                    a = s.cpu().numpy() * 255 / 16 + 127.5
                    print(
                        phase,
                        epoch + 1,
                        'sec',
                        round(time.monotonic() - t, 1),
                        round(score, 4),
                        'neg',
                        np.round(np.percentile(a[tags], [10, 50, 90]), 1),
                        'proposals',
                        np.round(np.percentile(a[actual], [0.1, 5, 50]), 1),
                        flush=True,
                    )
        model.load_state_dict(torch.load(folder / ('screen_' + phase + '.pt'), weights_only=True))
    m = model.cpu().eval()
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (28, 40, 4)
    for i in [0, 21, 91, -1]:
        sample = dx[i].cpu().numpy()
        tensors = ex.qnn.run(net, ex._unshuffle_np(sample, 2))
        refs = nb._int_exec(m, sample[None], 2, ['head'], 1)[0]
        np.testing.assert_array_equal(tensors['head'], refs[0].permute(1, 2, 0))
        if not i:
            blob, info = ex.qnn.pack(net, tensors)
            print('MAC', sum(info['macs']), np.frombuffer(blob, '<u4', 16).tolist(), flush=True)
            (folder / 'scout.qnn').write_bytes(blob)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=DEFAULT)
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--rebuild-data', action='store_true')
    args = parser.parse_args()
    cache = args.out / 'screen_cache'
    cache.mkdir(exist_ok=True, parents=True)
    torch.set_num_threads(3)
    teacher = None
    for split in ('dev', 'train'):
        if args.rebuild_data or not (cache / (split + '.npz')).exists():
            if teacher is None:
                teacher = Frozen()
            prepare(cache, teacher, split)
    train(args.out / 'smoke_screen' if args.smoke else args.out, cache, args.smoke)
