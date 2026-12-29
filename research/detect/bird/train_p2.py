# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""A shared sparse stride-4 classification head with joint box and eye supervision."""

import copy
import json
import numpy as np
import torch
from torch import nn
import torch.nn.functional as F
import net_bird as nb
import export_bird as ex
from p2_data import OUT, TOP

LO = (-8.0,) * 4 + (-1.0, -1.0, -1.0, -8.0)
HI = tuple(-v for v in LO)


class P2(nb._BaseV2):
    def __init__(self):
        super().__init__()
        self.config = 'p2'
        self.steps = []
        self.layers = nn.ModuleDict()
        self._add_conv('reduce', nb.ConvV2(240, 32), 'input')
        self._add_conv('mix', nb.ConvV2(32, 24), 'reduce')
        self._add_conv('head', nb.ConvV2(24, 8, head=True, lo=LO, hi=HI), 'mix')

    def forward(self, x):
        # Channels-last cells, all three pointwise layers share weights across cells.
        v = x.float().reshape(1, 1, -1, 240).permute(0, 3, 1, 2) * nb.STEP
        for layer in self.layers.values():
            v = layer(v)
        return nb._quant_head(v, LO, HI, self.layers['head'].quant)[0, :, 0].T


def targets(split):
    ds = np.load(OUT / (split + '.npz'))
    truth = json.loads((OUT / (split + '.json')).read_text())
    idx = ds['idx'].astype(int)
    center = np.stack([idx % 40, idx // 40], 2) * 8 + 4
    sub = center[:, :, None, :] + [[-2, -2], [2, -2], [-2, 2], [2, 2]]
    y = np.zeros((*idx.shape, 10), np.float32)
    y[:, :, 8] = 1
    for i, (src, gs) in enumerate(truth):
        if src == 'neg':
            continue
        y[i, :, 8] = 2.5 if src == 'wild' else 0.65
        for l, t, r, b, *g in gs:
            size = np.sqrt((r - l) * (b - t))
            x, z = center[i].T
            inside = (x >= l - 4) & (x <= r + 4) & (z >= t - 4) & (z <= b + 4)
            if g[-1] <= 0 or size > 58:
                y[i, inside, 8] = 0
                continue
            mid = np.array([(l + r) / 2, (t + b) / 2])
            radii = np.clip([0.27 * (r - l), 0.27 * (b - t)], 3, 9)
            d = (((sub[i] - mid) / radii) ** 2).sum(2)
            soft = np.exp(-d * 0.7)
            choose = (soft.max(1) > y[i, :, :4].max(1)) & (soft.max(1) > 0.16)
            y[i, :, :4] = np.maximum(y[i, :, :4], soft)
            y[i, choose, 4] = (size - 32) / 32
            eyes = np.reshape(g[4:10], (2, 3))
            vis = eyes[eyes[:, 2] > 0]
            if len(vis):
                y[i, choose, 5:7] = (vis[0, :2] - center[i, choose]) / 32
                y[i, choose, 7] = 1
            y[i, choose, 9] = 1
    return ds['x'], y


def infer(model, x):
    a = torch.tensor(x.reshape(-1, 240), device='cuda', dtype=torch.float32)
    for layer in model.layers.values():
        d = layer.integers()
        w, m, b = [torch.as_tensor(d[k], device='cuda') for k in ('w', 'M', 'B')]
        a = (((a @ w[:, :, 0, 0].float().T).round().long() * m + b) >> nb.SHIFT).clamp(0, 255).float()
    return a.byte().cpu().numpy().reshape(*x.shape[:-1], 8)


def export(m, x):
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (1, TOP, 240)
    t = ex.qnn.run(net, x[0:1].astype('i8'))
    np.testing.assert_array_equal(t['head'], infer(m, x[:1]))
    blob, info = ex.qnn.pack(net, t)
    print('p2', len(blob), sum(info['macs']))
    (OUT / 'p2.qnn').write_bytes(blob)


def main():
    torch.manual_seed(1701)
    torch.set_num_threads(4)
    torch.backends.cuda.matmul.allow_tf32 = False
    x, y = targets('train')
    dx, dy = targets('dev')
    iswild = np.array([s != 'fine' for s, g in json.loads((OUT / 'dev.json').read_text())])
    xt = torch.tensor(x.reshape(-1, 240), device='cuda')
    yt = torch.tensor(y.reshape(-1, 10), device='cuda')
    p = torch.where(yt[:, 9] > 0)[0]
    n = torch.where((yt[:, 9] == 0) & (yt[:, 8] > 0))[0]
    print('pos/neg', len(p), len(n), flush=True)
    m = P2().cuda()
    for phase, epochs, lr in [('float', 26, 0.005), ('qat', 8, 0.00052)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit()
        ema = copy.deepcopy(m).eval()
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.025)
        steps = 128
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.15)
        best = -1
        for ep in range(epochs):
            m.train()
            for _ in range(steps):
                idx = torch.cat(
                    [p[torch.randint(len(p), (1024,), device='cuda')], n[torch.randint(len(n), (7168,), device='cuda')]]
                )
                a = xt[idx].float()
                t = yt[idx]
                if phase == 'float':
                    a = a + torch.randn_like(a) * 1.4
                out = m(a)
                z = out[:, :4]
                q = t[:, :4]
                loss = F.binary_cross_entropy_with_logits(z, q, reduction='none') * ((z.sigmoid() - q).abs() + 0.1)
                w = t[:, 8]
                loss = (loss.sum(1) * w).mean()
                reg = F.smooth_l1_loss(out[:, 4:7], t[:, 4:7], beta=0.12, reduction='none')
                loss += ((reg[:, 0] + reg[:, 1:].sum(1) * t[:, 7]) * t[:, 9] * w).mean() * 0.75
                loss += (
                    0.12 * (F.binary_cross_entropy_with_logits(out[:, 7], t[:, 7], reduction='none') * t[:, 9]).mean()
                )
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.02, 4 / (sched.last_epoch + 4))
                    )
                    for b, v in zip(ema.buffers(), m.buffers(), strict=True):
                        b.copy_(v)
            test = copy.deepcopy(ema).cpu().eval()
            if phase == 'float':
                test.fuse()
                test.limit()
            preds = infer(test, dx)[:, :, :4]
            ids = preds.reshape(len(dx), -1).argmax(1)
            hit = dy[:, :, :4].reshape(len(dx), -1)[np.arange(len(dx)), ids] > 0.18
            score = preds.max((1, 2))
            order = np.argsort(-score[iswild].astype(int), kind='stable')
            h = hit[iswild][order]
            ap = (h.cumsum() / np.arange(1, len(h) + 1))[h].sum()
            if ap > best:
                best = ap
                state = copy.deepcopy(ema.state_dict())
                torch.save(state, OUT / ('p2_' + phase + '.pt'))
            print(phase, ep + 1, float(loss.detach()), round(ap, 3), h[:40].sum(), h.sum(), flush=True)
        m.load_state_dict(state)
    m = m.eval().cpu()
    export(m, dx)
    for split in ['train', 'dev', 'cal', 'hw', 'test']:
        data = np.load(OUT / (split + '.npz'))['x']
        np.save(
            OUT / (split + '_out.npy'),
            np.concatenate([infer(m, data[j : j + 2000]) for j in range(0, len(data), 2000)]),
        )


if __name__ == '__main__':
    main()
