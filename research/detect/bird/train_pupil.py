# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Predict the eye's local heatmap and subcell offsets in a 16x16 crop."""

import copy
import numpy as np
import torch
from torch import nn
import torch.nn.functional as F
import net_bird as nb
import export_bird as ex
import v2_data as d
from body_data import OUT, crop

LO = (-8.0, -1.0, -1.0, -8.0)
HI = (8.0, 1.0, 1.0, 8.0)


class Pupil(nb._BaseV2):
    def __init__(self):
        super().__init__()
        self.config = 'pupil16'
        self.steps = []
        self.layers = nn.ModuleDict()
        self._add_conv('stem', nb.ConvV2(4, 12, 3), 'input')
        s = self._dwsep('a', 'stem', 12, 24, stride=2, rep=True)
        for i in range(3):
            s = self._dwsep('b' + str(i), s, 24, 24, res=True, rep=True)
        self._add_conv('head', nb.ConvV2(24, 4, head=True, lo=LO, hi=HI), s)

    def forward(self, x):
        t = {'input': F.pixel_unshuffle(x[:, None], 2) * nb.STEP}
        for name, kind, ins in self.steps:
            z = t[ins[0]]
            t[name] = (z + t[ins[1]]).clamp(0, 6) if kind == nb.ADD_SIGNED else self.layers[name](z)
        return nb._quant_head(t['head'], LO, HI, self.layers['head'].quant).flatten(2).transpose(1, 2)


def samples(cache, split, count):
    path = OUT / ('pupil_' + split + '.npz')
    if not path.exists():
        rng = np.random.default_rng(173)
        x, y = [], []
        for row in cache.groups[split, 'fine']:
            im, g = cache.frame(row)
            t = g[0]
            eyes = t[8:14].reshape(2, 3)
            eyes = eyes[eyes[:, 2] > 0, :2]
            if t[6] < 12 or not len(eyes) or not t[14]:
                continue
            for _ in range(count):
                side = round(t[6] * 16 * rng.uniform(0.43, 0.94))
                pt = eyes[rng.integers(len(eyes))]
                center = np.rint(pt * 16 + rng.normal(0, 0.177, 2) * side).astype(int)
                uv = (eyes * 16 - center) / side
                near = uv[np.argmin(np.linalg.norm(uv, axis=1))]
                x.append(crop(im, *center, side, 16))
                y.append(near)
        np.savez(path, x=np.stack(x), y=np.stack(y))
    data = np.load(path)
    return [torch.from_numpy(data[k]).float().cuda() for k in ('x', 'y')]


def export(model, frame, folder=OUT):
    net = ex.model_to_qnn_net(model, False)
    net['shape'] = (8, 8, 4)
    tensors = ex.qnn.run(net, ex._unshuffle_np(frame, 2))
    raw = nb._int_exec(model, frame[None], 2, ['head'], 1)[0]
    np.testing.assert_array_equal(raw[0].permute(1, 2, 0), tensors['head'])
    blob, info = ex.qnn.pack(net, tensors)
    (folder / 'pupil.qnn').write_bytes(blob)
    print('Bytes', len(blob), 'MACs', sum(info['macs']))


def train(small=None, folder=OUT):
    torch.manual_seed(1949)
    torch.set_num_threads(3)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    if small is None:
        x, y = samples(cache, 'train', 3)
        dx, dy = samples(cache, 'dev', 1)
    else:
        (x, y), (dx, dy) = small(cache)
    print('train', len(x), 'dev', len(dx), flush=True)
    k = torch.arange(16, device='cuda')
    grid = torch.stack([k % 4, k // 4], 1).float() - 1.5
    m = Pupil().cuda()
    schedule = [('float', 20, 0.005), ('qat', 5, 0.0004)]
    if small is not None:
        m.load_state_dict(torch.load(OUT / 'pupil_float.pt', weights_only=True, map_location='cpu'))
        schedule = [('float', 10, 0.0015), ('qat', 5, 0.0003)]
    for phase, epochs, lr in schedule:
        if phase == 'qat':
            m.eval().fuse()
            m.limit(move=True)
            m.limit()
        ema = copy.deepcopy(m).eval()
        opt = torch.optim.AdamW(m.parameters(), lr=lr)
        steps = len(x) // 512
        sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, epochs=epochs, steps_per_epoch=steps, pct_start=0.13)
        best = -1
        for ep in range(epochs):
            m.train()
            for j in torch.randperm(len(x), device='cuda')[: steps * 512].split(512):
                z = x[j]
                r = torch.rand(4, len(j), 1, 1, device='cuda')
                flip = r[0] < 0.5
                z = torch.where(flip, z.flip(2), z)
                truth = y[j].clone()
                truth[:, 0] *= 1 - 2 * flip[:, 0, 0].float()
                z = ((z - 120) * (0.72 + 0.56 * r[1]) + 95 + 50 * r[2] + torch.randn_like(z) * r[3] * 4).clamp(0, 255)
                pred = m(z)
                delta = truth[:, None] * 4 - grid
                dist = delta.square().sum(-1)
                soft = (-dist * 3).softmax(1) * (truth.abs().amax(1, keepdim=True) < 0.48)
                cls = F.binary_cross_entropy_with_logits(pred[:, :, 0], soft, reduction='none')
                reg = F.smooth_l1_loss(pred[:, :, 1:3], delta, beta=0.15, reduction='none').sum(-1)
                loss = (cls + soft * reg * 2).sum(1).mean()
                opt.zero_grad(set_to_none=True)
                loss.backward()
                opt.step()
                sched.step()
                if phase == 'qat':
                    m.limit()
                with torch.no_grad():
                    torch._foreach_lerp_(
                        list(ema.parameters()), list(m.parameters()), max(0.02, 5 / (sched.last_epoch + 5))
                    )
                    for b, v in zip(ema.buffers(), m.buffers()):
                        b.copy_(v)
            with torch.no_grad():
                z = torch.cat([ema(batch) for batch in dx.split(512)])
                at = z[:, :, 0].argmax(1)
                peak = z[torch.arange(len(dx)), at]
                pt = (grid[at] + peak[:, 1:3]) / 4
                pt[peak[:, 0] < -1] = 0
                score = int(((pt - dy).norm(dim=1) < 0.155).sum())
                print(phase, ep + 1, score, flush=True)
                if score > best:
                    state = copy.deepcopy(ema.state_dict())
                    best = score
        m.load_state_dict(state)
        torch.save(state, folder / ('pupil_' + phase + '.pt'))
    export(m.eval().cpu(), dx[0].byte().cpu().numpy(), folder)


if __name__ == '__main__':
    train()
