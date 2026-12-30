# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train a sparse crop classifier with a 4x4 conditional eye heatmap and subpixel offsets."""

import copy
import json
import numpy as np
import torch
from torch import nn
import torch.nn.functional as F
import export_bird as ex
import net_bird as nb
from p2_data import OUT

LO = (-8.0, -1.0, -1.0, -8.0)
HI = tuple(-v for v in LO)


class Local(nb._BaseV2):
    def __init__(self, channels=1):
        super().__init__()
        self.config = 'p2_local'
        self.steps = []
        self.layers = nn.ModuleDict()
        if channels != 1:
            self._add_conv('views', nb.ConvV2(channels * 4, 4), 'input')
        self._add_conv('stem', nb.ConvV2(4, 24, 3, stride=2), 'views' if channels != 1 else 'input')
        s = 'stem'
        for i, (a, b, stride) in enumerate(
            [(24, 24, 1), (24, 24, 1), (24, 40, 2), (40, 40, 1), (40, 40, 1), (40, 40, 1), (40, 40, 1)]
        ):
            s = self._dwsep('b' + str(i), s, a, b, stride=stride, res=stride == 1, rep=True)
        self._add_conv('head', nb.ConvV2(40, 4, head=True, lo=LO, hi=HI), s)

    def forward(self, x):
        t = {'input': F.pixel_unshuffle(x[:, None] if x.ndim == 3 else x, 2) * nb.STEP}
        for name, kind, ins in self.steps:
            a = t[ins[0]]
            t[name] = (a + t[ins[1]]).clamp(0, 6) if kind == nb.ADD_SIGNED else self.layers[name](a)
        return nb._quant_head(t['head'], LO, HI, self.layers['head'].quant).flatten(2).transpose(1, 2)


def export(m, folder=OUT):
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (16, 16, 4)
    for split in ['dev', 'hw', 'cal', 'test']:
        x = np.load(folder / (split + '_local.npz'))['x']
        refs = nb._int_exec(m, x, 2, ['head'], 512, 'cuda')[0].permute(0, 2, 3, 1).numpy()
        t = ex.qnn.run(net, ex._unshuffle_np(x[0], 2))
        np.testing.assert_array_equal(t['head'], refs[0])
        if split == 'dev':
            blob, info = ex.qnn.pack(net, t)
            (folder / 'local.qnn').write_bytes(blob)
            print(len(blob), sum(info['macs']), flush=True)
        np.save(folder / (split + '_verify.npy'), refs.reshape(-1, 16, 4))


def train(folder=OUT):
    torch.manual_seed(809)
    torch.set_num_threads(3)

    def dataset(name):
        f = np.load(folder / (name + '_local.npz'))
        use = f['y'][:, 4] > 0 if name == 'train' else np.ones(len(f['y']), bool)
        return [torch.tensor(f[k][use], device='cuda', dtype=torch.float32) for k in ('x', 'y')]

    x, y = dataset('train')
    dx, dy = dataset('dev')
    f = np.load(folder / 'dev_local.npz')
    truth = json.loads((OUT / 'dev.json').read_text())
    neg = torch.tensor([s == 'neg' for s, g in truth], device='cuda')
    wild = torch.tensor([s == 'wild' for s, g in truth], device='cuda')
    rank = torch.tensor(f['props'][:, 3 if folder == OUT else 2], device='cuda')
    m = Local().cuda()
    grid = torch.arange(16, device='cuda')
    grid = torch.stack([grid % 4, grid // 4], 1) - 1.5
    for phase, epochs, lr in [('float', 24, 0.0045), ('qat', 7, 0.00045)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        ema = copy.deepcopy(m).eval()
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.018)
        steps = len(x) // 512
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.13)
        best = -1
        for ep in range(epochs):
            m.train()
            for j in torch.randperm(len(x), device='cuda')[: 512 * steps].split(512):
                z = x[j]
                q = y[j]
                r = torch.rand(4, len(j), 1, 1, device='cuda')
                flip = r[0] < 0.5
                z = torch.where(flip, z.flip(2), z)
                q[:, 1] *= 1 - 2 * flip.flatten().float()
                z = ((z - 120) * (0.75 + 0.5 * r[1]) + 100 + 40 * r[2] + torch.randn_like(z) * r[3] * 4).clamp(0, 255)
                out = m(z)
                body = F.binary_cross_entropy_with_logits(out[:, :, 3].mean(1), q[:, 0], reduction='none')
                delta = q[:, None, 1:3] * 4 - grid
                soft = (-3 * delta.square().sum(2)).softmax(1) * q[:, 3:4]
                cls = F.binary_cross_entropy_with_logits(out[:, :, 0], soft, reduction='none')
                reg = F.smooth_l1_loss(out[:, :, 1:3], delta, beta=0.15, reduction='none').sum(-1)
                eye = (cls + reg * soft * 2).sum(1)
                loss = (body * q[:, 4] + 0.28 * eye * torch.where(q[:, 3] > 0, 1.0, 0.18 * (1 - q[:, 0]))).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.015, 5 / (sched.last_epoch + 5))
                    )
                    for b, v in zip(ema.buffers(), m.buffers(), strict=True):
                        b.copy_(v)
            with torch.no_grad():
                out = torch.cat([ema(b) for b in dx.split(512)])
                score = out[:, :, 3].mean(1) + 0.12 * (rank - 120)
                elig = neg | (wild & (dy[:, 4] > 0))
                ids = score[elig].argsort(descending=True)
                h = dy[elig, 0][ids]
                ap = (h.cumsum(0) / torch.arange(1, len(h) + 1, device='cuda'))[h > 0].sum().item()
                k = out[:, :, 0].argmax(1)
                eye = (grid[k] + out[torch.arange(len(k)), k, 1:3]) / 4
                ok = ((eye - dy[:, 1:3]).norm(dim=1) < 0.065) & (dy[:, 3] > 0) & (dy[:, 4] > 0)
                metric = ap + 0.1 * ok.sum().item()
                if metric > best:
                    best = metric
                    state = copy.deepcopy(ema.state_dict())
                    torch.save(state, folder / ('local_' + phase + '.pt'))
                print(phase, ep + 1, round(ap, 2), int(ok.sum()), int(h[:24].sum()), flush=True)
        m.load_state_dict(state)
    export(m.eval().cpu(), folder)


if __name__ == '__main__':
    train()
