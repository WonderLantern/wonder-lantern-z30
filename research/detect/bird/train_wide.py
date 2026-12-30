# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Context score and visible-eye prior for four competing small-bird candidates."""

import copy
import torch
import numpy as np
from torch import nn
import torch.nn.functional as F
import net_bird as nb
import export_bird as ex
from train_rank import Rank
from train_dense import exact, LO, HI
from wide_data import OUT


class Wide(Rank):
    def __init__(self):
        nb._BaseV2.__init__(self)
        self.config = 'wide'
        self.steps = []
        self.layers = nn.ModuleDict()
        self._add_conv('proj', nb.ConvV2(508, 28), 'input')
        self._add_conv('mix', nb.ConvV2(28, 16), 'proj')
        self._add_conv('head', nb.ConvV2(16, 4, head=True, lo=LO, hi=HI), 'mix')


def data(split):
    f = np.load(OUT / (split + '.npz'))
    h = f['local'].astype(int)
    gate = (h[:, :, :, 3].sum(2) + 8) // 16
    # Upweight true rejections and false positives of the former narrow verifier.
    q = f['y']
    y = np.concatenate([q, gate[:, :, None]], axis=2).astype('f4')
    return f['features'], y, f['src']


def export(m):
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (1, 4, 508)
    for split in ('dev', 'cal', 'mine', 'train'):
        x = np.load(OUT / (split + '.npz'))['features']
        v = exact(m, x)
        np.save(OUT / (split + '_wide.npy'), v)
        if split == 'dev':
            t = ex.qnn.run(net, x[:1].astype('i8'))
            np.testing.assert_array_equal(v[:1], t['head'])
            blob, info = ex.qnn.pack(net, t)
            (OUT / 'wide.qnn').write_bytes(blob)
            print('wide', len(blob), sum(info['macs']))


def train():
    torch.manual_seed(31371)
    torch.set_num_threads(3)
    torch.backends.cuda.matmul.allow_tf32 = False
    x, y, src = [torch.tensor(np.concatenate(a), device='cuda') for a in zip(data('train'), data('mine'), strict=True)]
    dx, dy, ds = data('dev')
    valid = ds != 2
    dx, dy = dx[valid], dy[valid]
    m = Wide()
    for phase, epochs, lr in [('float', 26, 0.004), ('qat', 7, 0.00052)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit()
        m = m.cuda()
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.04)
        ema = copy.deepcopy(m).eval()
        steps = len(x) // 384
        sch = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.15)
        best = -1
        for epoch in range(epochs):
            m.train()
            for j in torch.randperm(len(x), device='cuda')[: steps * 384].split(384):
                inp = x[j].float()
                if phase == 'float':
                    inp = (inp + torch.randn_like(inp) * 2).clamp(0, 255)
                out = m(inp)
                q = y[j, :, 0]
                valid = y[j, :, 4] > 0
                g = y[j, :, 5]
                hard = (q > 0) & (g < 145) | (q == 0) & (g >= 142)
                z = out[:, :, 0]
                focal = F.binary_cross_entropy_with_logits(z, q, reduction='none') * (0.35 + (z.sigmoid() - q).abs())
                tgt = q / q.sum(1, keepdim=True).clamp_min(1)
                order = -(F.log_softmax(z.masked_fill(~valid, -100), 1) * tgt).sum(1)
                eye = F.binary_cross_entropy_with_logits(out[:, :, 1], y[j, :, 3], reduction='none')
                aux = F.binary_cross_entropy_with_logits(out[:, :, 2], (g >= 144).float(), reduction='none')
                terms = (focal * (1 + hard * 0.6) + eye * 0.15 + aux * 0.09) * valid
                source = torch.where(src[j] == 1, 2.2, torch.where(src[j] == 2, 0.64, 1.3))
                loss = (source * (terms.mean(1) + 0.25 * order)).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sch.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.035, 5 / (sch.last_epoch + 5))
                    )
                    for a, b in zip(ema.buffers(), m.buffers(), strict=True):
                        a.copy_(b)
            test = copy.deepcopy(ema).eval().cpu()
            if phase == 'float':
                test.fuse()
                test.limit()
            scores = exact(test, dx)[:, :, 0].astype(int)
            ids = scores.argmax(1)
            hit = dy[np.arange(len(dx)), ids, 0]
            h = hit[np.argsort(-scores.max(1), kind='stable')]
            ap = (h.cumsum() / np.arange(1, len(h) + 1))[h > 0].sum()
            metric = ap + 0.18 * h.sum() + 0.25 * h[:40].sum()
            if metric > best:
                best = metric
                state = copy.deepcopy(ema.state_dict())
                torch.save(state, OUT / (phase + '.pt'))
            print(phase, epoch + 1, round(ap, 3), h.sum(), h[:40].sum(), flush=True)
        m.load_state_dict(state)
        m = m.cpu().eval()
    export(m)


if __name__ == '__main__':
    train()
