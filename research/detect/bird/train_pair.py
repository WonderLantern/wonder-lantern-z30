# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train a single dual-scale verifier for uncertain scenes."""

import copy
import time
import numpy as np
import torch
import torch.nn.functional as F
from train_p2_local import Local
from train_rank_local import predict
import export_bird as ex
from wide_data import OUT


def samples(split):
    f = np.load(OUT / (split + '.npz'))
    x = np.load(OUT / (split + '_pairs.npy')).reshape(-1, 2, 32, 32)
    y = f['y'].reshape(-1, 5)
    g = (f['local'][:, :, :, 3].astype(int).sum(2).ravel() + 8) // 16
    return x, y, f['src'].repeat(4), g


def export(model, name, x):
    m = copy.deepcopy(model).cpu().eval()
    torch.save(m.state_dict(), OUT / ('pair_' + name + '.pt'))
    if name != 'qat':
        return
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (16, 16, 8)
    frame = F.pixel_unshuffle(x.cpu().float(), 2)[0].permute(1, 2, 0).numpy().astype('i8')
    t = ex.qnn.run(net, frame)
    blob, info = ex.qnn.pack(net, t)
    (OUT / 'pair.qnn').write_bytes(blob)


def train():
    torch.manual_seed(92735)
    torch.set_num_threads(3)
    x, y, src, g = [np.concatenate(z) for z in zip(samples('train'), samples('mine'), strict=True)]
    pos = y[:, 0] > 0
    masks = dict(
        eye=y[:, 3] > 0,
        wild=pos & (src == 1),
        cand=pos,
        miss=pos & (g < 130),
        neg=src == 0,
        hard=(src == 0) & (g >= 133),
    )
    ids = {k: torch.tensor(np.flatnonzero(mask), device='cuda') for k, mask in masks.items()}
    print({k: len(v) for k, v in ids.items()}, flush=True)
    x, y = torch.tensor(x, device='cuda'), torch.tensor(y, device='cuda')
    dx, dy, ds, _ = samples('dev')
    dx, dy = torch.tensor(dx, device='cuda'), torch.tensor(dy, device='cuda')
    valid = torch.tensor(ds != 2, device='cuda') & (dy[:, 4] > 0)
    grid = torch.arange(16, device='cuda')
    grid = torch.stack([grid % 4, grid // 4], 1) - 1.5
    m = Local(2)
    state = torch.load(OUT.parent / 'field01/float.pt', weights_only=True, map_location='cpu')
    baseline = m.state_dict()
    baseline.update(state)
    m.load_state_dict(baseline)
    with torch.no_grad():
        views = m.layers['views']
        views.conv.weight.copy_(torch.cat([torch.eye(4) * 0.9, torch.eye(4) * 0.1], 1)[:, :, None, None])
        views.bn.bias.fill_(2.85)
        views.bn.weight.fill_(1.2)
    m = m.cuda()
    for name, epochs, lr in [('float', 13, 0.0011), ('qat', 5, 0.00017)]:
        if name == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        steps = 130
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.01, fused=True)
        sch = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.17)
        ema = copy.deepcopy(m).eval()
        best = -1
        for ep in range(epochs):
            start = time.monotonic()
            if ep % 4 == 0:
                v = predict(ema, x)[:, :, 3].mean(1)
                ids['fp'] = ids['neg'][v[ids['neg']].topk(len(ids['neg']) // 8).indices]
                ids['weak'] = ids['wild'][v[ids['wild']].topk(len(ids['wild']) // 4, largest=False).indices]
            m.train()
            batches = []
            for k, n in dict(eye=100, wild=58, weak=26, cand=32, miss=40, neg=156, hard=56, fp=44).items():
                pool = ids[k]
                batches.append(pool[torch.randint(len(pool), (steps, n), device='cuda')])
            for j in torch.cat(batches, 1):
                im = x[j].float()
                q = y[j]
                r = torch.rand(5, len(j), 1, 1, 1, device='cuda')
                flip = r[0] < 0.5
                im = torch.where(flip, im.flip(3), im)
                q[:, 1] *= 1 - 2 * flip.flatten().float()
                im = ((im - 120) * (0.7 + 0.6 * r[1]) + 105 + 30 * r[2] + torch.randn_like(im) * r[3] * 4).clamp(0, 255)
                out = m(im)
                logit = out[:, :, 3].mean(1)
                body = F.binary_cross_entropy_with_logits(logit, q[:, 0], reduction='none')
                focal = body * (0.7 + (logit.sigmoid() - q[:, 0]).abs())
                # Ranking margin against high-scoring empty crops.
                pair = F.softplus(0.6 + logit[256:] - logit[:256]).mean()
                delta = q[:, None, 1:3] * 4 - grid
                soft = (-5 * delta.square().sum(2)).softmax(1) * q[:, 3:4]
                cls = F.binary_cross_entropy_with_logits(out[:, :, 0], soft, reduction='none')
                reg = F.smooth_l1_loss(out[:, :, 1:3], delta, beta=0.08, reduction='none').sum(-1)
                eye = ((cls + reg * soft * 3.2).sum(1) * (q[:, 3] + 0.06 * (1 - q[:, 0]))).mean()
                loss = focal.mean() + 0.16 * pair + 0.55 * eye
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sch.step()
                if name == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.016, 4 / (4 + sch.last_epoch))
                    )
                    for u, v in zip(ema.buffers(), m.buffers(), strict=True):
                        u.copy_(v)
            o = predict(ema, dx)
            score = o[:, :, 3].mean(1)
            order = score[valid].argsort(descending=True)
            hit = dy[valid, 0][order]
            ap = float((hit.cumsum(0) / torch.arange(1, len(hit) + 1, device='cuda'))[hit > 0].sum())
            k = o[:, :, 0].argmax(1)
            eye = (grid[k] + o[torch.arange(len(k)), k, 1:3]) / 4
            ok = int((((eye - dy[:, 1:3]).norm(dim=1) < 0.05) & (dy[:, 3] > 0)).sum())
            metric = ap + 0.25 * float(hit[:50].sum()) + 0.18 * ok
            print(
                name,
                ep + 1,
                'APsum',
                round(ap, 2),
                'top50',
                int(hit[:50].sum()),
                'eye',
                ok,
                'sec',
                round(time.monotonic() - start, 1),
                flush=True,
            )
            if metric > best:
                state = copy.deepcopy(ema.state_dict())
                best = metric
                export(ema, name, dx[:1])
        m.load_state_dict(state)


if __name__ == '__main__':
    train()
