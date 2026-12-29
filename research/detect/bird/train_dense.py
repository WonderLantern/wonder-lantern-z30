# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Prune whole filters, including BN statistics and downstream inputs, for full-frame detection."""

import copy
import json
import torch
import numpy as np
from torch import nn
import torch.nn.functional as F
from dense_data import OUT, truth, SPLITS
import net_bird as nb
import export_bird as ex

LO = (-8.0,) * 4
HI = (8.0,) * 4


class Dense(nb._BaseV2):
    def __init__(self, width):
        super().__init__()
        self.config = 'dense4'
        self.steps = []
        self.layers = nn.ModuleDict()
        self._add_conv('proj', nb.ConvV2(24, width), 'input')
        self._add_conv('head', nb.ConvV2(width, 4, head=True, lo=LO, hi=HI), 'proj')
        nn.init.constant_(self.layers['head'].conv.bias, -3.0)

    def forward(self, x):
        z = self.layers['proj'](x.float().permute(0, 3, 1, 2) * nb.STEP)
        out = nb._quant_head(self.layers['head'](z), LO, HI, self.layers['head'].quant)
        return out.permute(0, 2, 3, 1)


@torch.no_grad()
def prune(m, width):
    src = m.state_dict()
    # Expected contribution after normalization, weighted by outgoing L2 norm.
    gain = src['layers.proj.bn.weight'].square() + src['layers.proj.bn.bias'].relu().square()
    contribution = gain * src['layers.head.conv.weight'].square().sum((0, 2, 3))
    keep = contribution.topk(width).indices.sort().values
    small = Dense(width)
    dest = small.state_dict()
    for name, t in dest.items():
        a = src[name]
        if a.shape != t.shape:
            a = a.index_select(1 if name == 'layers.head.conv.weight' else 0, keep)
        t.copy_(a)
    return small, keep.cpu().tolist()


def targets(split):
    data = truth(split)
    y = np.zeros((len(data), 56, 80), np.uint8)
    w = np.ones(len(data), np.float32)
    for i, (src, gt) in enumerate(data):
        if src == 'neg':
            continue
        w[i] = 2.2 if src == 'wild' else 0.72
        for l, t, r, b, *q in gt:
            if not q[-1] or (r - l) * (b - t) > 56**2:
                continue
            cx = (l + r) / 8 - 0.5
            cy = (t + b) / 8 - 0.5
            x0 = max(0, int(cx) - 5)
            x1 = min(80, int(cx) + 7)
            y0 = max(0, int(cy) - 5)
            y1 = min(56, int(cy) + 7)
            sx = min(2.3, max(0.75, (r - l) * 0.052))
            sy = min(2.3, max(0.75, (b - t) * 0.052))
            d = ((np.arange(x0, x1) - cx) / sx) ** 2 + ((np.arange(y0, y1)[:, None] - cy) / sy) ** 2
            label = np.rint(255 * np.exp(-0.5 * (d - d.min()))).astype('u1')
            y[i, y0:y1, x0:x1] = np.maximum(y[i, y0:y1, x0:x1], label)
    return y.reshape(-1, 28, 2, 40, 2).transpose(0, 1, 3, 2, 4).reshape(-1, 28, 40, 4), w


@torch.no_grad()
def exact(m, x):
    w = []
    for layer in m.layers.values():
        d = layer.integers()
        w.append(
            (
                torch.tensor(d['w'][:, :, 0, 0].T, device='cuda', dtype=torch.float32),
                *[torch.tensor(d[k], device='cuda', dtype=torch.int64) for k in ('M', 'B')],
            )
        )
    out = []
    for i in range(0, len(x), 192):
        a = torch.as_tensor(x[i : i + 192], device='cuda').float()
        for v, g, b in w:
            a = (((a @ v).round().long() * g + b) >> nb.SHIFT).clamp(0, 255).float()
        out.append(a.byte().cpu().numpy())
    return np.concatenate(out)


def evaluate(pred, y):
    z = pred.reshape(len(y), -1)
    flat = y.reshape(len(y), -1)
    select = np.argpartition(-z.astype('i2'), 11, axis=1)[:, :12]
    ok = np.take_along_axis(flat, select, axis=1).max(1) >= 45
    win = flat[np.arange(len(y)), z.argmax(1)] >= 45
    order = np.argsort(-z.max(1).astype('i2'), kind='stable')
    h = win[order]
    ap = (h.cumsum() / np.arange(1, len(h) + 1))[h].sum()
    return dict(
        hit1=int(win.sum()),
        hit12=int(ok.sum()),
        targets=int((flat.max(1) > 0).sum()),
        top40=int(h[:40].sum()),
        ap_sum=float(ap),
    )


def export(width):
    m = Dense(width).eval().fuse()
    m.load_state_dict(torch.load(OUT / f'qat{width}.pt', weights_only=True, map_location='cpu'))
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (28, 40, 24)
    for split in SPLITS:
        x = np.load(OUT / (split + '.npy'), mmap_mode='c')
        pred = exact(m, x)
        np.save(OUT / f'{split}_{width}.npy', pred)
        if split == 'dev':
            t = ex.qnn.run(net, x[0].astype('i8'))
            np.testing.assert_array_equal(t['head'], pred[0])
            blob, info = ex.qnn.pack(net, t)
            print('export', width, len(blob), sum(info['macs']), flush=True)
            (OUT / f'dense{width}.qnn').write_bytes(blob)


def main():
    torch.set_num_threads(4)
    torch.manual_seed(20291)
    torch.backends.cuda.matmul.allow_tf32 = False
    x = torch.tensor(np.load(OUT / 'train.npy', mmap_mode='c'), device='cuda')
    labels, weights = targets('train')
    y = torch.tensor(labels, device='cuda')
    wt = torch.tensor(weights, device='cuda')
    ids = np.array([s != 'fine' for s, g in truth('dev')])
    dx = np.load(OUT / 'dev.npy')[ids]
    dy = targets('dev')[0][ids]
    m = Dense(32)
    report = {}
    for width, epochs in [(32, 12), (16, 6), (8, 7), (4, 7)]:
        if width != 32:
            m, keep = prune(m, width)
        else:
            keep = list(range(width))
        for phase, ne, lr in [('float', epochs, 0.009 if width == 32 else 0.005), ('qat', 4, 0.00085)]:
            if phase == 'qat':
                source = copy.deepcopy(m).cpu()
                m.eval().fuse()
                m.limit()
            m = m.cuda().to(memory_format=torch.channels_last)
            ema = copy.deepcopy(m).eval()
            opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.015)
            steps = len(x) // 192
            sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=ne, steps_per_epoch=steps, pct_start=0.15)
            best = -1
            for ep in range(ne):
                m.train()
                for j in torch.randperm(len(x), device='cuda')[: 192 * steps].split(192):
                    z = m(x[j])
                    q = y[j].float() / 255
                    bce = F.binary_cross_entropy_with_logits(z, q, reduction='none')
                    loss = (bce * (z.sigmoid() - q).square() * (1 + q * 4)).sum((1, 2, 3))
                    loss = (loss * wt[j]).mean()
                    opt.zero_grad(set_to_none=True)
                    loss.backward()
                    opt.step()
                    sched.step()
                    if phase == 'qat':
                        m.limit()
                    with torch.no_grad():
                        torch._foreach_lerp_(
                            list(ema.parameters()), list(m.parameters()), max(0.025, 5 / (sched.last_epoch + 5))
                        )
                        for b, v in zip(ema.buffers(), m.buffers(), strict=True):
                            b.copy_(v)
                test = copy.deepcopy(ema).cpu()
                if phase == 'float':
                    test.fuse()
                    test.limit()
                metrics = evaluate(exact(test, dx), dy)
                score = metrics['hit12'] + 0.7 * metrics['hit1'] + metrics['ap_sum']
                print(width, phase, ep + 1, round(loss.detach().item(), 3), metrics, flush=True)
                if score > best:
                    best = score
                    state = copy.deepcopy(ema.state_dict())
                    report[str(width) + phase] = dict(epoch=ep + 1, channels=keep, macs=1120 * width * 28, **metrics)
                    torch.save(state, OUT / f'{phase}{width}.pt')
            m.load_state_dict(state)
            m = m.cpu().eval()
        (OUT / 'pruning.json').write_text(json.dumps(report, indent=2))
        m = source
    for width in [8, 4, 16]:
        export(width)


if __name__ == '__main__':
    main()
