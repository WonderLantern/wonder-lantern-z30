# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Independent whole-bird verifier on 32x32 grayscale crops."""

import copy
import json
import torch
from torch import nn
import torch.nn.functional as F
import numpy as np
import net_bird as nb
import export_bird as ex
from body_data import OUT
import sparse_data


class Body(nb._BaseV2):
    def __init__(self):
        super().__init__()
        self.config = 'body32'
        self.steps = []
        self.layers = nn.ModuleDict()
        self._add_conv('stem', nb.ConvV2(4, 16, 3, stride=2), 'input')
        s = 'stem'
        for i, (a, b, stride) in enumerate(
            [(16, 16, 1), (16, 28, 2), (28, 28, 1), (28, 28, 1), (28, 40, 2), (40, 40, 1)]
        ):
            s = self._dwsep('b' + str(i), s, a, b, stride=stride, res=stride == 1, rep=True)
        self._add_conv('head', nb.ConvV2(40, 4, head=True, lo=(-8.0,) * 4, hi=(8.0,) * 4), s)

    def forward(self, x):
        t = {'input': F.pixel_unshuffle(x[:, None], 2) * nb.STEP}
        for name, kind, ins in self.steps:
            z = t[ins[0]]
            t[name] = (z + t[ins[1]]).clamp(0, 6) if kind == nb.ADD_SIGNED else self.layers[name](z)
        return nb._quant_head(t['head'], (-8.0,) * 4, (8.0,) * 4, self.layers['head'].quant)[:, 0].mean((1, 2))


def infer(m, x):
    h = nb._int_exec(m, x, 2, ['head'], 512, 'cuda')[0]
    return ((h[:, 0].long().sum((1, 2)) + 2) >> 2).numpy()


def export(m):
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (16, 16, 4)
    frames = np.load(OUT / 'dev.npz')['x'][:8]
    refs = nb._int_exec(m, frames, 2, ['head'], 8)[0]
    for i, im in enumerate(frames):
        tensors = ex.qnn.run(net, ex._unshuffle_np(im, 2))
        np.testing.assert_array_equal(refs[i].permute(1, 2, 0), tensors['head'])
        if i == 0:
            blob, info = ex.qnn.pack(net, tensors)
            (OUT / 'body.qnn').write_bytes(blob)
            print('Bytes', len(blob), 'MACs', sum(info['macs']))


def train():
    torch.manual_seed(421)
    torch.set_num_threads(3)
    dev = np.load(OUT / 'dev.npz')
    idx = np.array([src for src, g in json.loads((sparse_data.OUT / 'dev.json').read_text())])
    a = np.load(sparse_data.OUT / 'dev.npz')['a']
    mask = (dev['y'] >= 0) & (idx[a[:, 0]] != 'fine') & (a[:, 1] >= 106)
    dx = torch.from_numpy(dev['x'][mask]).cuda().float()
    dy = dev['y'][mask]
    data = np.load(OUT / 'train.npz')
    k = data['y'] >= 0
    extra = np.load(OUT / 'extra.npy')
    x = torch.from_numpy(np.concatenate([data['x'][k], extra])).cuda().float()
    y = torch.from_numpy(np.r_[data['y'][k], np.ones(len(extra), np.float32)]).cuda().float()
    print('Training', len(x), 'dev', len(dy), dy.sum(), flush=True)
    m = Body().cuda()
    for phase, epochs, lr in [('float', 22, 0.004), ('qat', 7, 0.00036)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        ema = copy.deepcopy(m).eval()
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.015)
        steps = len(x) // 512
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.12)
        best = -1
        for ep in range(epochs):
            m.train()
            for j in torch.randperm(len(x), device='cuda')[: 512 * steps].split(512):
                z = x[j]
                r = torch.rand((4, len(j), 1, 1), device='cuda')
                z = torch.where(r[0] < 0.5, z.flip(2), z)
                z = ((z - 120) * (0.7 + 0.6 * r[1]) + 95 + 50 * r[2] + torch.randn_like(z) * r[3] * 5).clamp(0, 255)
                p = m(z)
                loss = F.binary_cross_entropy_with_logits(p, y[j])
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.018, 5 / (sched.last_epoch + 5))
                    )
                    for b, v in zip(ema.buffers(), m.buffers()):
                        b.copy_(v)
            with torch.no_grad():
                scores = torch.cat([ema(batch) for batch in dx.split(512)]).cpu().numpy()
                ordered = dy[np.argsort(-scores)]
                ap = np.mean((ordered.cumsum() / np.arange(1, len(dy) + 1))[ordered == 1])
                print(phase, ep + 1, round(ap, 4), ordered[:30].sum(), flush=True)
                if ap > best:
                    best = ap
                    state = copy.deepcopy(ema.state_dict())
                    torch.save(state, OUT / (phase + '.pt'))
        m.load_state_dict(state)
    export(m.eval().cpu())


if __name__ == '__main__':
    train()
