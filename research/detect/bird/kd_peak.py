# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Distill stride-four peaks into a sparse context head for the shortlist."""

import copy
import torch
import numpy as np
from torch import nn
import torch.nn.functional as F
from kd_teacher import OUT, dd
from train_dense import LO, HI, exact, ex, nb


class Peak(nb._BaseV2):
    def __init__(self):
        super().__init__()
        self.steps = []
        self.config = 'kd_peak'
        self.layers = nn.ModuleDict()
        self._add_conv('proj', nb.ConvV2(240, 24), 'input')
        self._add_conv('mix', nb.ConvV2(24, 16), 'proj')
        self._add_conv('head', nb.ConvV2(16, 4, head=True, lo=LO, hi=HI), 'mix')

    def forward(self, x):
        v = x.float().permute(0, 2, 1)[:, :, :, None] * nb.STEP
        for layer in self.layers.values():
            v = layer(v)
        return nb._quant_head(v, LO, HI, self.layers['head'].quant)[:, :, :, 0].transpose(1, 2)


def data(split):
    from train_dense import targets

    f = np.load(dd.P2 / (split + '.npz'))
    idx = f['idx'].astype(int)
    ids = np.arange(len(idx))[:, None]
    y = targets(split)[0].reshape(len(idx), -1, 4)[ids, idx] / 255
    raw = np.load(OUT / (split + '_teacher.npy'), mmap_mode='r').reshape(len(idx), -1, 8)[ids, idx]
    z = (raw[:, :, :4] / 255 - 0.5) * 16
    w = np.array([2.4 if s == 'wild' else 0.68 if s == 'fine' else 1.0 for s, g in dd.truth(split)])
    return f['x'], y.astype('f4'), z.astype('f4'), w.astype('f4')


def train():
    torch.set_num_threads(3)
    torch.manual_seed(736)
    torch.backends.cuda.matmul.allow_tf32 = False
    x, y, z, w = [torch.tensor(v, device='cuda') for v in data('train')]
    print(x.shape, flush=True)
    dx, dy, _, wt = data('dev')
    dx = dx[wt >= 1]
    dy = dy[wt >= 1]
    m = Peak().cuda()
    for quant, epochs, lr in [(False, 18, 0.004), (True, 6, 0.00045)]:
        if quant:
            m.eval().fuse()
            m.limit()
        ema = copy.deepcopy(m).eval()
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.015, fused=True)
        steps = len(x) // 384
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.15)
        best = -1
        for ep in range(epochs):
            for i in torch.randperm(len(x), device='cuda')[: 384 * steps].split(384):
                v = x[i].float()
                if not quant:
                    v += torch.randn_like(v) * 2.5
                o = m(v)
                t = y[i] * 0.55 + 0.45 * (z[i] / 1.4).sigmoid()
                loss = (
                    F.binary_cross_entropy_with_logits(o, t, reduction='none')
                    * ((o.sigmoid() - t).abs() + 0.05)
                    * (1 + 5 * t)
                )
                loss = (loss.sum((1, 2)) * w[i]).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if quant:
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.04, 5 / (5 + sched.last_epoch))
                    )
                    for a, b in zip(ema.buffers(), m.buffers(), strict=True):
                        a.copy_(b)
            test = copy.deepcopy(ema).cpu()
            if not quant:
                test.fuse()
            test.limit()
            out = exact(test, dx).reshape(len(dx), -1).astype(int)
            hit = dy.reshape(len(dx), -1)[np.arange(len(dx)), out.argmax(1)] > 0.16
            hits = hit[np.argsort(-out.max(1))]
            ap = (hits.cumsum() / np.arange(1, len(hit) + 1))[hits].sum()
            score = ap + 0.15 * hit.sum() + 0.2 * hits[:40].sum()
            print(
                quant,
                ep,
                hit.sum(),
                hits[:40].sum(),
                round(ap, 3),
                np.percentile(out.max(1), [50, 90, 98, 99.5]),
                flush=True,
            )
            if score > best:
                best = score
                state = copy.deepcopy(ema.state_dict())
        m.load_state_dict(state)
    m = m.cpu()
    torch.save(m.state_dict(), OUT / 'peak.pt')
    export(m, dx[:1, :4])


def export(m, sample):
    shape = sample.shape
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = shape
    t = ex.qnn.run(net, sample.astype('i8'))
    np.testing.assert_array_equal(t['head'], exact(m, sample))
    blob, info = ex.qnn.pack(net, t)
    (OUT / 'peak4.qnn').write_bytes(blob)
    print('macs', sum(info['macs']), flush=True)


if __name__ == '__main__':
    train()
