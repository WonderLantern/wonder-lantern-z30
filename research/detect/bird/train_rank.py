# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Four-way listwise ranking with an independent background logit per candidate."""

import copy
import numpy as np
import torch
from torch import nn
import torch.nn.functional as F
from rank_data import OUT, K, SPLITS
import net_bird as nb
import export_bird as ex
from train_dense import exact, LO, HI


def inputs(f):
    heat = (f['heat'].astype(int) - 110) * 4 + 128
    return np.concatenate([f['feat'], heat.clip(0, 255)], 2).astype('u1')


class Rank(nb._BaseV2):
    def __init__(self):
        super().__init__()
        self.config = 'rank'
        self.steps = []
        self.layers = nn.ModuleDict()
        self._add_conv('proj', nb.ConvV2(244, 32), 'input')
        self._add_conv('mix', nb.ConvV2(32, 20), 'proj')
        self._add_conv('head', nb.ConvV2(20, 4, head=True, lo=LO, hi=HI), 'mix')

    def forward(self, x):
        z = x.float().permute(2, 0, 1)[None] * nb.STEP
        for layer in self.layers.values():
            z = layer(z)
        return nb._quant_head(z, LO, HI, self.layers['head'].quant)[0].permute(1, 2, 0)


def data(split):
    f = np.load(OUT / f'{split}.npz')
    return inputs(f), f['y'], f['src']


def run():
    torch.manual_seed(61252)
    torch.set_num_threads(3)
    torch.backends.cuda.matmul.allow_tf32 = False
    m = Rank()
    x, y, src = [torch.tensor(np.concatenate(z), device='cuda') for z in zip(data('train'), data('mine'), strict=True)]
    dx, dy, ds = data('dev')
    valid = ds != 2
    dx, dy = dx[valid], dy[valid]
    for phase, epochs, lr in [('float', 30, 0.005), ('qat', 8, 0.0006)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit()
        m = m.cuda()
        ema = copy.deepcopy(m).eval()
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.02)
        steps = len(x) // 512
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.13)
        best = -1
        for ep in range(epochs):
            m.train()
            for j in torch.randperm(len(x), device='cuda')[: steps * 512].split(512):
                a = x[j].float()
                if phase == 'float':
                    a = a + torch.randn_like(a) * 1.5
                pred = m(a)
                q = y[j, :, 0]
                w = y[j, :, 4]
                z = pred[:, :, 0]
                b = F.binary_cross_entropy_with_logits(z, q, reduction='none')
                focal = (b * ((z.sigmoid() - q).abs() + 0.25) * w).mean(1)
                tgt = q / (q.sum(1, keepdim=True).clamp_min(1))
                order = -(F.log_softmax(z.masked_fill(w == 0, -100), dim=1) * tgt).sum(1)
                aux = F.binary_cross_entropy_with_logits(pred[:, :, 1], y[j, :, 3], reduction='none')
                loss = (
                    (focal + 0.24 * order + 0.12 * (aux * (w > 0)).mean(1)) * torch.where(src[j] == 1, 1.8, 1.0)
                ).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.03, 5 / (sched.last_epoch + 5))
                    )
                    for a, b in zip(ema.buffers(), m.buffers(), strict=True):
                        a.copy_(b)
            test = copy.deepcopy(ema).eval().cpu()
            if phase == 'float':
                test.fuse()
                test.limit()
            scores = exact(test, dx)[:, :, 0].astype(int)
            selected = scores.argmax(1)
            hit = dy[np.arange(len(dx)), selected, 0]
            h = hit[np.argsort(-scores.max(1), kind='stable')]
            ap = (h.cumsum() / np.arange(1, len(h) + 1))[h > 0].sum()
            metric = ap + 0.15 * h.sum() + 0.25 * h[:40].sum()
            if metric > best:
                best = metric
                state = copy.deepcopy(ema.state_dict())
                torch.save(state, OUT / ('rank_' + phase + '.pt'))
            print(phase, ep + 1, round(ap, 3), h.sum(), h[:40].sum(), flush=True)
        m.load_state_dict(state)
        m = m.cpu().eval()
    for split in SPLITS:
        x = inputs(np.load(OUT / f'{split}.npz'))
        v = exact(m, x)
        np.save(OUT / (split + '_rank.npy'), v)
        if split == 'dev':
            net = ex.model_to_qnn_net(m, False)
            net['shape'] = (1, K, 244)
            t = ex.qnn.run(net, x[:1].astype('i8'))
            np.testing.assert_array_equal(v[:1], t['head'])
            blob, info = ex.qnn.pack(net, t)
            (OUT / 'rank.qnn').write_bytes(blob)
            print('rank', len(blob), sum(info['macs']))


if __name__ == '__main__':
    run()
