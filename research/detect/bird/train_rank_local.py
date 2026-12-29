# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train on confusing native peaks, with eye supervision and periodic hard-example mining."""

import copy
import torch
import numpy as np
import torch.nn.functional as F
from rank_data import OUT, SPLITS
from dense_data import OUT as BASE
from train_p2_local import Local
import net_bird as nb
import export_bird as ex


def load(split):
    f = np.load(OUT / (split + '.npz'))
    return f['x'].reshape(-1, 32, 32), f['y'].reshape(-1, 5)


def batch(x, y):
    return torch.as_tensor(x, device='cuda'), torch.as_tensor(y, device='cuda')


@torch.no_grad()
def predict(m, x):
    return torch.cat([m(z.float()) for z in x.split(1024)])


def train(context=False):
    torch.manual_seed(17711)
    m = Local()
    m.load_state_dict(torch.load(BASE / 'local_float.pt', weights_only=True, map_location='cpu'))
    m = m.cuda()
    a = np.load(BASE / 'train_local.npz')
    views = [load('train'), load('mine'), (a['x'], a['y'])]
    if context:
        views_extra = np.load(OUT / 'views.npz')
        views.append((views_extra['x'], views_extra['y']))
    x, y = batch(*(np.concatenate(parts) for parts in zip(*views, strict=True)))
    valid = y[:, 4] > 0
    x, y = x[valid], y[valid]
    positive = torch.where(y[:, 0] > 0)[0]
    negative = torch.where(y[:, 0] == 0)[0]
    print('positive/negative', len(positive), len(negative), flush=True)
    dx, dy = batch(*load('dev'))
    f = np.load(OUT / 'dev.npz')
    mask = torch.tensor((f['src'] != 2).repeat(4), device='cuda') & (dy[:, 4] > 0)
    v = torch.tensor(f['props'][:, :, 2].flatten(), device='cuda')
    loc = torch.arange(16, device='cuda')
    grid = torch.stack([loc % 4, loc // 4], 1) - 1.5
    name = 'context' if context else 'native'
    if context:
        m.load_state_dict(torch.load(OUT / 'native_float.pt', weights_only=True, map_location='cpu'))
    for phase, epochs, lr in [('float', 16 if context else 13, 0.0016), ('qat', 5, 0.00028)]:
        if phase == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        ema = copy.deepcopy(m).eval()
        opt = torch.optim.AdamW(m.parameters(), lr=lr, weight_decay=0.015)
        steps = 154
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.2)
        best = -1
        for ep in range(epochs):
            if ep % 4 == 0:
                score = predict(ema, x)[:, :, 3].mean(1)
                fp = negative[score[negative].topk(len(negative) // 5).indices]
                miss = positive[score[positive].topk(len(positive) // 3, largest=False).indices]
                print('mine', phase, ep, len(fp), len(miss), flush=True)
            m.train()

            def sample(pool, count):
                return pool[torch.randint(len(pool), (steps, count), device='cuda')]

            ids = torch.cat([sample(positive, 154), sample(miss, 48), sample(negative, 216), sample(fp, 94)], 1)
            if context:
                ids = torch.cat(
                    [
                        sample(positive, 96),
                        sample(miss, 32),
                        sample(negative, 190),
                        sample(fp, 50),
                        sample(positive[-len(views_extra['y']) :], 144),
                    ],
                    1,
                )
            for j in ids:
                z = x[j].float()
                q = y[j]
                r = torch.rand(4, len(j), 1, 1, device='cuda')
                flip = r[0] < 0.5
                z = torch.where(flip, z.flip(2), z)
                q[:, 1] *= 1 - 2 * flip.flatten().float()
                z = ((z - 120) * (0.72 + 0.56 * r[1]) + 100 + 40 * r[2] + torch.randn_like(z) * r[3] * 3).clamp(0, 255)
                out = m(z)
                body = F.binary_cross_entropy_with_logits(out[:, :, 3].mean(1), q[:, 0], reduction='none')
                delta = q[:, None, 1:3] * 4 - grid
                soft = (-4 * delta.square().sum(2)).softmax(1) * q[:, 3:4]
                cls = F.binary_cross_entropy_with_logits(out[:, :, 0], soft, reduction='none')
                reg = F.smooth_l1_loss(out[:, :, 1:3], delta, beta=0.12, reduction='none').sum(-1)
                eye = (cls + reg * soft * 2.5).sum(1)
                loss = (body * q[:, 4].sqrt() + 0.42 * eye * torch.where(q[:, 3] > 0, 1.0, 0.10 * (1 - q[:, 0]))).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.018, 4 / (sched.last_epoch + 4))
                    )
                    for b, c in zip(ema.buffers(), m.buffers(), strict=True):
                        b.copy_(c)
            out = predict(ema, dx)
            score = out[:, :, 3].mean(1) + 0.06 * (v - 120)
            ids = score[mask].argsort(descending=True)
            h = dy[mask, 0][ids]
            ap = (h.cumsum(0) / torch.arange(1, len(h) + 1, device='cuda'))[h > 0].sum().item()
            k = out[:, :, 0].argmax(1)
            eye = (grid[k] + out[torch.arange(len(k)), k, 1:3]) / 4
            ok = ((eye - dy[:, 1:3]).norm(dim=1) < 0.06) & (dy[:, 3] > 0) & (dy[:, 4] > 0)
            metric = ap + 0.2 * int(ok.sum()) + 0.2 * int(h[:40].sum())
            print(phase, ep + 1, round(ap, 2), int(h[:40].sum()), int(ok.sum()), flush=True)
            if metric > best:
                best = metric
                state = copy.deepcopy(ema.state_dict())
                torch.save(state, OUT / (name + '_' + phase + '.pt'))
        m.load_state_dict(state)
    return m.eval().cpu()


def export(m, name='native'):
    for split in SPLITS:
        if split in ('train', 'mine'):
            continue
        x, y = load(split)
        h = nb._int_exec(m, x, 2, ['head'], 512, 'cuda')[0].permute(0, 2, 3, 1).numpy()
        np.save(OUT / (split + '_' + name + '.npy'), h.reshape(-1, 4, 16, 4))
        if split == 'dev':
            net = ex.model_to_qnn_net(m, False)
            net['shape'] = (16, 16, 4)
            t = ex.qnn.run(net, ex._unshuffle_np(x[0], 2))
            np.testing.assert_array_equal(t['head'], h[0])
            blob, info = ex.qnn.pack(net, t)
            (OUT / (name + '.qnn')).write_bytes(blob)
            print('native', len(blob), sum(info['macs']), flush=True)


if __name__ == '__main__':
    torch.set_num_threads(3)
    import sys

    if '--context' in sys.argv:
        export(train(True), 'context')
    else:
        export(train())
