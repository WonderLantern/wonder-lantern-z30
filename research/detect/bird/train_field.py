# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train on real-context positives, false rejections and verified empty scenes."""

import copy
import time
import torch
import numpy as np
import torch.nn.functional as F
from train_p2_local import Local
from train_rank_local import predict
import export_bird as ex
import net_bird as nb
from field_data import OUT
from rank_data import OUT as RANK


def data():
    patches = []
    targets = []
    groups = []

    def add(a, b, name):
        print(name, len(a), flush=True)
        if len(a):
            patches.append(a)
            targets.append(b[:, :4])
            groups.extend([name] * len(a))

    for src in ['wild', 'fine', 'extra']:
        path = OUT / (src + '.npz')
        if src == 'extra' and not path.exists():
            continue
        f = np.load(path)
        x, y = f['x'], f['y']
        if src == 'fine':
            mask = y[:, 3] > 0
            x, y = x[mask], y[mask]
        add(x, y, 'eye' if src != 'wild' else src)
    for split in ['train', 'mine']:
        f = np.load(RANK / (split + '.npz'))
        x = f['x'].reshape(-1, 32, 32)
        y = f['y'].reshape(-1, 5)
        neg = f['src'].repeat(4) == 0
        pos = (y[:, 0] > 0) & (y[:, 4] > 0)
        add(x[neg], y[neg], 'neg')
        add(x[pos], y[pos], 'cand')
    f = np.load(OUT / 'mined.npz')
    x, y = f['x'], f['y']
    for name, mask in [
        ('miss', (y[:, 0] > 0) & (y[:, 4] > 0)),
        ('cand', (y[:, 0] > 0) & (y[:, 4] == 0)),
        ('hard', y[:, 0] == 0),
    ]:
        add(x[mask], y[mask], name)
    groups = np.array(groups)
    idx = {name: torch.as_tensor(np.flatnonzero(groups == name), device='cuda') for name in np.unique(groups)}
    return (
        torch.tensor(np.concatenate(patches), device='cuda'),
        torch.tensor(np.concatenate(targets), dtype=torch.float32, device='cuda'),
        idx,
    )


def export(m, name):
    m = copy.deepcopy(m).cpu().eval()
    torch.save(m.state_dict(), OUT / (name + '.pt'))
    if not m.layers['head'].quant:
        m.fuse()
        m.limit(move=True)
        m.limit()
    net = ex.model_to_qnn_net(m, False)
    net['shape'] = (16, 16, 4)
    x = np.load(RANK / 'dev.npz')['x'][0, 0]
    t = ex.qnn.run(net, ex._unshuffle_np(x, 2))
    np.testing.assert_array_equal(
        t['head'], nb._int_exec(m, x[None], 2, ['head'], 1, 'cpu')[0][0].permute(1, 2, 0).numpy()
    )
    blob, info = ex.qnn.pack(net, t)
    (OUT / (name + '.qnn')).write_bytes(blob)


def train():
    torch.manual_seed(27109)
    torch.set_num_threads(3)
    x, y, ids = data()
    f = np.load(RANK / 'dev.npz')
    dx = torch.tensor(f['x'].reshape(-1, 32, 32), device='cuda')
    dy = torch.tensor(f['y'].reshape(-1, 5), device='cuda')
    valid = torch.tensor(f['src'].repeat(4) != 2, device='cuda') & (dy[:, 4] > 0)
    grid = torch.arange(16, device='cuda')
    grid = torch.stack([grid % 4, grid // 4], 1) - 1.5
    m = Local()
    m.load_state_dict(torch.load(RANK / 'context_float.pt', weights_only=True, map_location='cpu'))
    m = m.cuda()
    for name, epochs, lr in [('float', 16, 0.0013), ('qat', 6, 0.00021)]:
        if name == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        steps = 156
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
            for k, n in dict(eye=112, wild=52, weak=20, cand=44, miss=28, neg=174, hard=46, fp=36).items():
                pool = ids[k]
                batches.append(pool[torch.randint(len(pool), (steps, n), device='cuda')])
            for j in torch.cat(batches, 1):
                im = x[j].float()
                q = y[j]
                r = torch.rand(5, len(j), 1, 1, device='cuda')
                flip = r[0] < 0.5
                im = torch.where(flip, im.flip(2), im)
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
                export(ema, name)
        m.load_state_dict(state)


if __name__ == '__main__':
    train()
