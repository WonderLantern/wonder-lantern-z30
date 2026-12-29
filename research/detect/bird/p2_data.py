# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Gather stride-4 luma and frozen P3/P4 activations for a sparse pixel-shuffle head."""

from itertools import islice
import json
import numpy as np
import torch
import torch.nn.functional as F
import net_bird as nb
import sparse_data
import usb_v2_check as usb
import v2_data as d

OUT = sparse_data.OUT.parent / 'p2_01'
TOP = 40


def examples(cache, split):
    if split != 'train':
        yield from sparse_data.examples(cache, split)
        return
    rng = np.random.default_rng(1617)
    for src, passes in [('wild', 4), ('fine', 1), ('neg', 1)]:
        pool = cache.groups['train', src]
        for j in range(passes):
            for idx in rng.permutation(len(pool))[:15000]:
                im, gt = cache.frame(pool[idx], rng if j or src == 'fine' else None, small=src == 'fine')
                yield src, im, gt


class Frozen:
    def __init__(self, model=None):
        self.m = model if model is not None else usb.model('b7m_320')
        self.names = ['head8', 'p3_pw', 'p4_pw']
        self.weights = {}
        torch.backends.cudnn.allow_tf32 = False
        for k, layer in self.m.layers.items():
            v = layer.integers()
            w = torch.tensor(v['w'], device='cuda', dtype=torch.float32)
            assert w[0].numel() * 127 * 255 < 2**24
            self.weights[k] = (
                w,
                *(torch.tensor(v[s], device='cuda', dtype=torch.int64).view(1, -1, 1, 1) for s in ('M', 'B')),
            )
        self.checked = False

    @torch.no_grad()
    def __call__(self, ims, dense=False, packed=False, keep_dw=False):
        x = torch.tensor(ims, device='cuda', dtype=torch.float32)
        t = {'input': F.pixel_unshuffle(x[:, None], 4)}
        for name, kind, ins in self.m.steps:
            a = t[ins[0]]
            if kind in (nb.ADD_SIGNED, nb.UPADD_SIGNED):
                b = t[ins[1]]
                if kind == nb.UPADD_SIGNED:
                    b = F.interpolate(b, scale_factor=2)
                t[name] = (a + b - 128).clamp(0, 255)
            else:
                c = self.m.layers[name].conv
                w, m, b = self.weights[name]
                acc = F.conv2d(a, w, None, c.stride, c.padding, c.dilation, c.groups).round().long()
                t[name] = ((acc * m + b) >> nb.SHIFT).clamp(0, 255).float()
            if name == 'head8' and not packed:
                break
        if not self.checked:
            refs = nb._int_exec(self.m, ims[:3].copy(), 4, self.names, 3, 'cpu')
            for k, r in zip(self.names, refs, strict=True):
                assert torch.equal(t[k][:3].byte().cpu(), r)
            self.checked = True
        if packed:
            names = ('head8', 'head16', 'head32', 'p3_pw', 'p4_pw')
            if keep_dw:
                names += ('p3_dw',)
            return torch.cat([t[k].permute(0, 2, 3, 1).flatten(1) for k in names], 1).byte().cpu().numpy()
        if dense:
            # Pixel-unshuffle packs four independent stride-4 luminance cells
            # next to each frozen stride-8 feature vector. No score filtering.
            y4 = F.pixel_unshuffle((F.avg_pool2d(x[:, None], 4, 4) + 0.5).floor(), 2)
            y4 = (y4 - ((y4.sum(1, keepdim=True) + 2) / 4).floor() + 128).clamp(0, 255)
            return torch.cat([t['p3_pw'], y4], 1).permute(0, 2, 3, 1).contiguous().byte().cpu().numpy()
        s = t['head8'][:, 0].flatten(1)
        ix = s.argsort(dim=1, descending=True, stable=True)[:, :TOP]
        y, x0 = ix // 40, ix % 40
        i = torch.arange(len(ims), device='cuda')[:, None]

        def gather(z, cy, cx, span):
            # P3 neighbours [-1, 1], or the six stride-4 samples [-2, 3].
            delta = torch.arange(span, device='cuda') - (span - 1) // 2
            yy = (cy[:, :, None, None] + delta[:, None]).clamp(0, z.shape[2] - 1)
            xx = (cx[:, :, None, None] + delta).clamp(0, z.shape[3] - 1)
            return z.permute(0, 2, 3, 1)[i[:, :, None, None], yy, xx].flatten(2)

        y4 = (F.avg_pool2d(x[:, None], 4, 4) + 0.5).floor()
        a = gather(t['p3_pw'], y, x0, 3)
        b = t['p4_pw'].permute(0, 2, 3, 1)[i, y // 2, x0 // 2]
        c = gather(y4, y * 2, x0 * 2, 6)
        c = (c - ((c.sum(2, keepdim=True) + 18) / 36).floor() + 128).clamp(0, 255)
        return torch.cat([a, b, c], 2).byte().cpu().numpy(), ix.short().cpu().numpy(), s[i, ix].byte().cpu().numpy()


def main():
    OUT.mkdir(exist_ok=True)
    torch.set_num_threads(4)
    root = d.ROOT / 'all'
    cache = d.Cache(root, d.build(root))
    net = Frozen()
    for split in ['hw', 'dev', 'train', 'cal', 'test']:
        if (OUT / (split + '.npz')).exists():
            continue
        gen = examples(cache, split)
        features = []
        truth = []
        with (OUT / (split + '.gray')).open('wb') as f:
            while batch := list(islice(gen, 128)):
                ims = np.stack([im for _, im, _ in batch])
                ims.tofile(f)
                features.append(net(ims))
                truth.extend([(src, gt.tolist()) for src, im, gt in batch])
                if len(truth) % 2048 == 0:
                    print(split, len(truth), flush=True)
        (OUT / (split + '.json')).write_text(json.dumps(truth))
        x, idx, s = map(np.concatenate, zip(*features, strict=True))
        assert x.shape[-1] == 240
        np.savez(OUT / (split + '.npz'), x=x, idx=idx, s=s)
        print(split, x.shape, flush=True)


if __name__ == '__main__':
    main()
