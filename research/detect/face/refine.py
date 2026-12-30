# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""A second look: a small network that checks each box the detector proposes on a 48 x 48 cut-out
of the full 384 x 256 frame (d192 and its like only see half of that resolution, s384 and its like all of it).

  python research/detect/face/refine.py --detector d192 --out research/detect/face/runs/r1 \
      --nets r24:1.5 r24:2.0 [--epochs 20 --qat-epochs 4]

NET:CONTEXT - the cut-out's side is CONTEXT times the box's. All nets of one call learn from the same
frames. The final score is a share SHARE of the detector's logit and the rest of the check's, one share for
small and one for larger boxes, chosen on dev with CHECKED checks a frame and without giving up medium or
large faces. A share of 1 means no check at all, which leaves the checks to the other boxes.
Uses only the operators of modules/qnn; the last map is 6 x 6 (the kernel wants an even number
of cells) and the cell just past its middle is the answer.
"""
import argparse
import copy
import json
import math
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

import net as fn
import screen_test as st
from data import Wider, batches
from net import Conv, qnn
from train import camera_look, export, load

HERE = Path(__file__).resolve().parent
SIDE = 48
FLOOR, MOST = 0.03, 12                 # proposals: lowest detector score, most per frame
SHARES = (0.35, 0.5, 0.6, 0.7, 0.8, 1.0)
LARGE = 40.0                           # frame pixels: boxes from here on use the second share
SLACK = 0.01                           # recall of medium and of large faces that may be lost at most
CHECKED = 4                            # boxes checked per frame at 30 frames/s; the rest would wait for the next frames
# stem channels and stride, then (channels, blocks) at 12 x 12, 6 x 6 and 6 x 6 dilated
NETS = {
    'r16': (16, 2, ((16, 1), (32, 2), (48, 1))),
    'r24': (24, 2, ((24, 1), (48, 2), (64, 1))),
    'r16f': (16, 1, ((24, 1), (48, 2), (64, 1))),
    'r24f': (24, 1, ((40, 2), (80, 3), (96, 2))),
    # cut-outs of 32 x 32, for small faces
    'r24s': (24, 1, ((40, 2), (80, 3), (96, 2)), 32),
    'r36s': (36, 1, ((56, 2), (112, 3), (128, 2)), 32),
    # never on the camera: shows what a second look could give at most
    'r80': (80, 2, ((80, 2), (240, 3), (256, 3))),
}


class Refine(fn.FaceNet):
    def __init__(self, config):
        nn.Module.__init__(self)
        c, stride, stages, *side = NETS[config]
        self.config, self.size, self.inputs = config, (side or [SIDE]) * 2, 4
        self.steps, self.layers = [], nn.ModuleDict()
        self._add('stem', Conv(4, c, 3, stride), 'input')
        last = 'stem'
        for s, (oc, blocks) in enumerate(stages, 1):
            if s > 1 or stride == 1:
                last = self._dwsep(f's{s}_0', last, c, oc, 1 if s == 3 else 2)
            for i in range(1, blocks + 1):
                last = self._dwsep(f's{s}_{i}', last, oc, oc, 1, 2 if s == 3 else 1)
            c = oc
        self._add('head', Conv(c, 8, head=True), last)

    def forward(self, x):
        t = {'input': x}
        for name, kind, ins in self.steps:
            a = t[ins[0]]
            t[name] = (a + t[ins[1]]).clamp(max=fn.TOP) if kind == qnn.ADD else self.layers[name](a)
        o = t['head'][:, :, self.size[0] // 16, self.size[0] // 16]
        lo, hi = o.new_tensor(fn.LO), o.new_tensor(fn.HI)
        if self.layers['head'].quant:
            o = fn.ste_round(((o - lo) / (hi - lo) * 255).clamp(0, 255)) / 255 * (hi - lo) + lo
        return o

    def qnn_net(self):
        return dict(super().qnn_net(), outputs=['head'])


def load_refine(path, device='cpu'):
    saved = torch.load(path, map_location=device, weights_only=True)
    model = Refine(saved['config'])
    if not any('.bn.' in k for k in saved['state']):
        model.fuse()
    model.load_state_dict(saved['state'])
    return model.to(device).eval(), saved['context'], saved.get('shares')


def cutouts(frames, which, boxes, context, size=SIDE):
    """SIZE x SIZE squares around BOXES of FRAMES (n, 256, 384), as network input, and (x, y, side).
    Large ones come from the frame halved once or twice, as the camera can do it cheaply."""
    centre = (boxes[:, :2] + boxes[:, 2:]) / 2
    side = (boxes[:, 2:] - boxes[:, :2]).clamp(min=1).prod(1).sqrt() * context
    corner = centre - side[:, None] / 2
    level = (side > size * 1.5).long() + (side > size * 3).long()
    out, at = frames.new_empty(len(boxes), size, size), (torch.arange(size, device=frames.device) + 0.5) / size
    pic = frames[:, None]
    for k in range(3):
        m = level == k
        if m.any():
            h, w = pic.shape[2:]
            x = (corner[m, :1] + at * side[m, None]) / 384 * w - 0.5
            y = (corner[m, 1:] + at * side[m, None]) / 256 * h - 0.5
            x0, y0 = x.floor(), y.floor()
            fx, fy = (x - x0)[:, None], (y - y0)[:, :, None]
            n = which[m][:, None, None]
            g = lambda dy, dx: pic[n, 0, (y0 + dy).long().clamp(0, h - 1)[:, :, None], (x0 + dx).long().clamp(0, w - 1)[:, None]]
            out[m] = (g(0, 0) * (1 - fx) + g(0, 1) * fx) * (1 - fy) + (g(1, 0) * (1 - fx) + g(1, 1) * fx) * fy
        pic = torch.floor(F.avg_pool2d(pic, 2) + 0.5)
    return F.pixel_unshuffle(torch.floor(out + 0.5).clamp(0, 255)[:, None], 2) * fn.STEP, torch.cat([corner, side[:, None]], 1)


def box_in(out, size=SIDE):
    """The answered box inside the cut-out, 0..SIZE."""
    lo, hi = out.new_tensor(fn.LO), out.new_tensor(fn.HI)
    o = torch.minimum(torch.maximum(out, lo), hi)
    mid, half = size / 2 + o[:, 1:3] * 8, torch.exp(o[:, 3:5]) * 4
    return torch.cat([mid - half, mid + half], 1)


def proposals(detector, frames, floor=FLOOR, most=MOST):
    with torch.no_grad():
        found = fn.detect(detector(fn.to_input(frames, detector)), detector.size, floor=floor, keep=most)
    which = torch.tensor(np.repeat(np.arange(len(found)), [len(f) for f in found]), device=frames.device)
    return which, torch.tensor(np.concatenate(found), device=frames.device, dtype=torch.float32)


def label(which, boxes, gts):
    """1 face, 0 not, -1 unsure; and the face each box is closest to."""
    g = gts[which]
    v, _ = fn.iou(boxes[:, None, :4], g[..., :4])
    inter = (torch.minimum(boxes[:, None, 2:4], g[..., 2:4]) - torch.maximum(boxes[:, None, :2], g[..., :2])).clamp(min=0).prod(-1)
    part = inter / (boxes[:, 2:4] - boxes[:, :2]).prod(1).clamp(min=1)[:, None]
    real, unsure = g[..., 4] == 0, g[..., 4] == 1
    best, index = (v * real).max(1)
    skip = (unsure & ((v > 0.3) | (part > 0.5))).any(1) | (best >= 0.3)
    return torch.where(best >= 0.5, 1, torch.where(skip, -1, 0)), g[torch.arange(len(g)), index, :4]


def loss_of(out, kind, target, focus, size=SIDE, taught=None):
    """TAUGHT: a larger net's logits, which then count as much as the marking, and alone where that is unsure."""
    logit, pos = out[:, 0], kind == 1
    t = pos.float()
    weight = (kind >= 0).float() * (t - logit.sigmoid().detach()).abs() ** focus
    score = (F.binary_cross_entropy_with_logits(logit, t, reduction='none') * weight).sum()
    if taught is not None:
        t = taught.sigmoid()
        score = score + (F.binary_cross_entropy_with_logits(logit, t, reduction='none') * (t - logit.sigmoid().detach()).abs() ** focus).sum()
    box = (1 - fn.iou(box_in(out, size)[pos], target[pos])[1]).sum()
    return (2 * score + box) / pos.sum().clamp(min=1)


@torch.no_grad()
def second_look(model, context, frames, which, boxes):
    """Logits of the check and its boxes in frame pixels."""
    size = model.size[0]
    x, where = cutouts(frames, which, boxes[:, :4], context, size)
    out = torch.cat([model(p) for p in x.split(1024)]) if len(x) else x.new_zeros(0, 8)
    return out[:, 0], box_in(out, size) * (where[:, 2:] / size) + where[:, [0, 1, 0, 1]]


def combine(which, first, logit, boxes, shares, count, checked=CHECKED):
    """Per frame [(cx, cy, size, score)] as screen_test scores them. FIRST: the detector's boxes and scores,
    best first in each frame. Boxes that are due a check and come after the first CHECKED are dropped."""
    large = (first[:, 2:4] - first[:, :2]).clamp(min=0).prod(1).sqrt() >= LARGE
    share = torch.where(large, shares[1], shares[0])
    due = share < 1
    order = torch.cumsum(due, 0) - due.long()                     # checks before this one, all frames
    start = torch.searchsorted(which, which)
    keep = ~due | (order - order[start] < checked) if len(which) else due
    s = (1 - share) * logit + share * torch.logit(first[:, 4].clamp(1e-4, 1 - 1e-4))
    b = torch.where(due[:, None], boxes, first[:, :4])
    size = (b[:, 2:] - b[:, :2]).clamp(min=1e-3).prod(1).sqrt()
    rows = torch.stack([(b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2, size, s], 1)
    out = [[] for _ in range(count)]
    for n, row in zip(which[keep].tolist(), rows[keep].tolist()):
        out[n].append(row)
    return out


def summary(found, truths, rates=(0.02, 0.1)):
    """Recall (all, by size) at so many false alarms per picture."""
    rows, _ = st.tally(found, truths)
    out = {}
    for r in rates:
        _, got, of, parts = st.numbers(rows, st.level_for(rows, round(r * len(truths))))
        out[r] = [got / of] + [a / max(b, 1) for a, b in parts]
    return out


def show(name, s):
    return f'{name:24}' + '   '.join(f'{r}: ' + ' '.join(f'{100 * v:5.1f}' for v in row) for r, row in s.items())


class Dev:
    """The dev pictures with the detector's proposals, kept for every evaluation."""
    def __init__(self, detector, device, limit=None, floor=FLOOR, most=MOST):
        self.frames, self.which, self.boxes, self.truths = [], [], [], []
        for frames, gts in batches(Wider('dev', False, limit), 128):
            frames = torch.from_numpy(frames).to(device).float()
            which, boxes = proposals(detector, frames, floor, most)
            self.which.append(which + len(self.truths))
            self.frames.append(frames)
            self.boxes.append(boxes)
            self.truths += [t[t[:, 4] >= 0] for t in gts]
        self.frames, self.which, self.boxes = map(torch.cat, (self.frames, self.which, self.boxes))
        self.base = self.summary((1.0, 1.0))

    def summary(self, shares, logit=None, boxes=None, checked=CHECKED):
        if logit is None:
            logit, boxes = self.boxes[:, 4], self.boxes[:, :4]
        return summary(combine(self.which, self.boxes, logit, boxes, shares, len(self.truths), checked), self.truths)

    def value(self, s):
        """Mean recall, less ten times what medium or large faces lose beyond SLACK."""
        lost = sum(max(0.0, b - SLACK - v) for r in s for b, v in zip(self.base[r][2:], s[r][2:]))
        return sum(r[0] for r in s.values()) / len(s) - 10 * lost

    def score(self, model, context):
        """The best shares, their summary with CHECKED checks, and with all."""
        logit, boxes = second_look(model.eval(), context, self.frames, self.which, self.boxes)
        tried = {(a, b): self.summary((a, b), logit, boxes) for a in SHARES[:-1] for b in SHARES}
        best = max(tried, key=lambda k: self.value(tried[k]))
        return best, tried[best], self.summary(best, logit, boxes, 1000)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--detector', default='d192')
    p.add_argument('--nets', nargs='+', default=['r24:1.5'], help='NET:CONTEXT[:FOCUS]')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--epochs', type=int, default=20)
    p.add_argument('--qat-epochs', type=int, default=4)
    p.add_argument('--batch', type=int, default=64)
    p.add_argument('--lr', type=float, default=3e-3)
    p.add_argument('--limit', type=int)
    p.add_argument('--floor', type=float, default=FLOOR, help='lowest detector score of a proposal')
    p.add_argument('--most', type=int, default=MOST, help='most proposals per frame')
    p.add_argument('--below', type=float, default=1e9, help='learn from boxes smaller than this many frame pixels only')
    p.add_argument('--teacher', type=Path, help='a trained net of this file (.best.pt) that the others also learn from')
    p.add_argument('--hard', type=Path, help='mine.py output: also crops around places a detector took for faces; missed faces are ignored')
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(1)
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    detector = load(HERE / 'runs' / a.detector / 'qat.pt', device)
    train, dev = Wider('train', True, a.limit, hard=a.hard), Dev(detector, device, a.limit, a.floor, a.most)
    rounds = len(train) // a.batch
    per = len(dev.which) / len(dev.truths)
    print(f'{len(dev.truths)} dev pictures, {per:.1f} proposals each; recall in % (all, 20-40, 40-80, 80+) at false alarms per picture')
    print(show('detector alone', dev.base), flush=True)
    jobs, teacher = [], load_refine(a.teacher, device)[:2] if a.teacher else None
    for spec in a.nets:
        name, context, focus = (spec.split(':') + ['1.5', '1.0'])[:3] if spec.count(':') < 2 else spec.split(':')
        model = Refine(name).to(device)
        jobs.append(dict(key=spec.replace(':', '_'), model=model, context=float(context), focus=float(focus), best=-99.0))
        print(f'{spec}: {model.cost()[0]:.2f} M multiply-accumulates, about {model.cost()[1]:.1f} ms a face', flush=True)

    for phase, epochs, lr, decay, warm in (('float', a.epochs, a.lr, 0.999, 300), ('quantized', a.qat_epochs, a.lr * 0.05, 0.998, 50)):
        steps, step = epochs * rounds, 0
        for j in jobs:
            if phase == 'quantized':
                j['model'] = j['kept'].fuse().requires_grad_(True)
                j['model'].limit(move=True)
                j['best'] = -99.0
            j['opt'] = torch.optim.AdamW(j['model'].parameters(), lr=lr, weight_decay=0.01)
            j['plan'] = torch.optim.lr_scheduler.LambdaLR(
                j['opt'], lambda s: min((s + 1) / warm, 0.02 + 0.98 * (1 + math.cos(math.pi * s / max(steps, 1))) / 2))
            j['mean'] = copy.deepcopy(j['model']).eval()
        for epoch in range(1, epochs + 1):
            began = time.time()
            for frames, gts in batches(train, a.batch, True):
                frames, gts = torch.from_numpy(frames).to(device), torch.from_numpy(gts).to(device)
                frames = camera_look(frames.float())
                which, boxes = proposals(detector, frames, a.floor, a.most)
                # every real face too, roughly boxed, so that those the detector misses are learned as well
                n, k = (gts[..., 4] == 0).nonzero(as_tuple=True)
                g = gts[n, k, :4]
                wh = g[:, 2:] - g[:, :2]
                mid = (g[:, :2] + g[:, 2:]) / 2 + wh * (torch.rand_like(wh) - 0.5) * 0.3
                half = wh * torch.exp((torch.rand_like(wh) - 0.5) * 0.5) / 2
                which, boxes = torch.cat([which, n]), torch.cat([boxes[:, :4], torch.cat([mid - half, mid + half], 1)])
                small = (boxes[:, 2:] - boxes[:, :2]).clamp(min=0).prod(1).sqrt() < a.below
                which, boxes = which[small], boxes[small]
                kind, face = label(which, boxes, gts)
                taught = second_look(*teacher, frames, which, boxes)[0] if teacher else None
                step += 1
                d = min(decay, (step + 1) / (step + 10))
                for j in jobs:
                    size = j['model'].size[0]
                    x, where = cutouts(frames, which, boxes, j['context'], size)
                    target = (face - where[:, [0, 1, 0, 1]]) / where[:, 2:] * size
                    loss = loss_of(j['model'].train()(x), kind, target, j['focus'], size, taught)
                    j['opt'].zero_grad(set_to_none=True)
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(j['model'].parameters(), 10.0)
                    j['opt'].step()
                    j['model'].limit()
                    j['plan'].step()
                    with torch.no_grad():
                        for m, q in zip(j['mean'].state_dict().values(), j['model'].state_dict().values()):
                            m.lerp_(q, 1 - d) if m.dtype.is_floating_point else m.copy_(q)
            if epoch % 4 and epoch != epochs and phase == 'float':
                continue
            for j in jobs:
                shares, s, every = dev.score(j['mean'], j['context'])
                value = dev.value(s)
                if value > j['best']:
                    j.update(best=value, kept=copy.deepcopy(j['mean']), result=dict(shares=shares, value=value, recall=s, all_checked=every))
                    torch.save(dict(config=j['model'].config, context=j['context'], shares=shares, state=j['kept'].state_dict()),
                               a.out / f"{j['key']}.{'best' if phase == 'float' else 'qat'}.pt")
                print(show(f"{phase[0]}{epoch} {j['key']} {shares[0]}/{shares[1]}", s), f'  value {100 * value:.1f}  all checked: '
                      + ' '.join(f'{100 * r[0]:.1f}' for r in every.values()), flush=True)
            print(f'  {time.time() - began:.0f} s an epoch', flush=True)
    if a.qat_epochs:
        for j in jobs:
            size = export(j['kept'], a.out / f"{j['key']}.qnn")
            print(f"{j['key']}: {size} bytes")
    (a.out / 'result.json').write_text(json.dumps({j['key']: j['result'] for j in jobs}, indent=1) + '\n')


if __name__ == '__main__':
    main()
