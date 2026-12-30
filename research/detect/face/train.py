# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train the face detector (net.py) on WIDER FACE: float, then quantized, then a QNN1 file.

  python research/detect/face/train.py --config s192 --out research/detect/face/runs/s192

Writes best.pt (float), qat.pt, face.qnn and log.jsonl. The reported numbers are on whole
images shrunk to the camera's 384 x 256 frame, faces of 20 frame pixels and up. While training
they are of the `dev` images (held out of the training set); evaluate.py scores the finished
models on WIDER FACE's own validation set, which nothing here looks at.
"""
import argparse
import copy
import json
import math
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

import net as fn
from data import Wider, batches
from net import qnn

SPLIT_SMALL, SPLIT_LARGE = 26.0, 36.0    # input pixels: stride 8 takes faces below 36, stride 16 above 26
BUCKETS = ((20, 40), (40, 80), (80, 400))


def blur(x, sigma_x, sigma_y):
    n, r = len(x), 4
    t = torch.arange(-r, r + 1, device=x.device).float()
    for s, shape, pad in ((sigma_x, (n, 1, 1, -1), (r, r, 0, 0)), (sigma_y, (n, 1, -1, 1), (0, 0, r, r))):
        k = torch.exp(-0.5 * (t[None] / s[:, None]) ** 2)
        x = F.conv2d(F.pad(x[None], pad, mode='replicate'), (k / k.sum(1, keepdim=True)).view(shape), groups=n)[0]
    return x


def camera_look(x, strength=1.0):
    """Exposure, contrast, defocus or shake, and noise on frames (n, 256, 384) in 0..255."""
    n = len(x)
    u = lambda lo, hi: torch.empty(n, device=x.device).uniform_(lo, hi)
    some = lambda p: torch.rand(n, device=x.device) < p
    k = strength
    soft = some(0.4 * k)
    x = blur(x, torch.where(soft, u(0.2, 2.2), 0.15), torch.where(soft, u(0.2, 2.2), 0.15))
    x = 255 * (x / 255).clamp(0, 1) ** torch.exp(u(-0.7 * k, 0.7 * k))[:, None, None]
    x = (x - 128) * u(1 - 0.5 * k, 1 + 0.4 * k)[:, None, None] + 128 + u(-45 * k, 45 * k)[:, None, None]
    noise = torch.where(some(0.5 * k), u(0, 14), 1.0)[:, None, None]
    return (x + torch.randn_like(x) * noise).round().clamp(0, 255)


def assign(gts, shape, stride):
    """For every cell: the face it answers for (index or -1) and whether it is ignored."""
    centre = fn.grid(shape, stride, gts.device)[None, :, :, None]             # 1, h, w, 1, 2
    b, flag = gts[:, None, None, :, :4], gts[:, None, None, :, 4]
    side = ((b[..., 2] - b[..., 0]) * (b[..., 3] - b[..., 1])).clamp(min=0).sqrt()
    mine = side < SPLIT_LARGE if stride == 8 else side >= SPLIT_SMALL
    reach = (0.2 * side).clamp(0.6 * stride, 1.5 * stride)
    mid = (b[..., :2] + b[..., 2:]) / 2
    hit = ((centre - mid).abs().amax(-1) < reach) & (flag == 0) & mine
    cost = torch.where(hit, side, torch.inf)
    best, index = cost.min(-1)
    inside = ((centre >= b[..., :2]) & (centre <= b[..., 2:])).all(-1)
    # a face the other stride answers for, or just beside the centre: not counted as background
    ignored = (inside & (flag == 1)).any(-1) | (inside & (flag == 0) & (~mine | (((centre - mid).abs().amax(-1) < 2 * reach)))).any(-1)
    return torch.where(best < torch.inf, index, -1), ignored


def loss_of(outs, gts, box_weight=1.5, background=0.75):
    """gts in input pixels. Quality focal loss on the score, generalized IoU on the box."""
    score_loss = box_loss = 0.0
    positives = 0
    for o, stride in zip(outs, fn.STRIDES):
        logit = o[:, 0].float()
        index, ignored = assign(gts, o.shape[2:], stride)
        pos = index >= 0
        target = torch.zeros_like(logit)
        if pos.any():
            n = pos.nonzero()[:, 0]
            v, g = fn.iou(fn.boxes_of(o, stride)[pos], gts[n, index[pos], :4])
            box_loss = box_loss + (1 - g).sum()
            target[pos] = v.detach().clamp(0.1, 1)
            positives += int(pos.sum())
        p = logit.sigmoid()
        weight = torch.where(pos, (target - p.detach()).abs() + 0.25, background * p.detach() ** 2) * (pos | ~ignored)
        score_loss = score_loss + (F.binary_cross_entropy_with_logits(logit, target, reduction='none') * weight).sum()
    return (score_loss * 2 + box_loss * box_weight) / max(positives, 1)


def distill_loss(outs, teacher, gts=None):
    """Follow the teacher's scores everywhere and its boxes where it sees a face. With GTS, not where it
    sees one on plain background: those are its own mistakes."""
    total = weight = 0.0
    for o, t, stride in zip(outs, teacher, fn.STRIDES):
        logit, want = o[:, 0].float(), t[:, 0].float().sigmoid()
        trust = torch.ones_like(want)
        if gts is not None:
            index, ignored = assign(gts, o.shape[2:], stride)
            trust = ((index >= 0) | ignored | (want < 0.2)).float()
        total = total + 2 * (F.binary_cross_entropy_with_logits(logit, want, reduction='none') * (want - logit.sigmoid().detach()).abs() * trust).sum()
        _, g = fn.iou(fn.boxes_of(o, stride), fn.boxes_of(t, stride))
        sure = want * (want > 0.2) * trust
        total = total + 1.5 * ((1 - g) * sure).sum()
        weight = weight + sure.sum()
    return total / weight.clamp(min=1.0)


def load(path, device='cpu'):
    """A saved model: best.pt (float) or qat.pt (quantized)."""
    saved = torch.load(path, map_location=device, weights_only=True)
    model = fn.FaceNet(saved['config'])
    if not any('.bn.' in k for k in saved['state']):
        model.fuse()
    model.load_state_dict(saved['state'])
    return model.to(device).eval()


def average_precision(hits, scores, total):
    order = np.argsort(-scores, kind='stable')
    tp = np.cumsum(hits[order])
    recall, precision = tp / max(total, 1), tp / np.arange(1, len(tp) + 1)
    precision = np.maximum.accumulate(precision[::-1])[::-1]
    return float(np.sum(np.diff(np.concatenate([[0], recall])) * precision)) if len(tp) else 0.0


def score_detections(dets, truths, smallest=20):
    """AP at IoU 0.5, and the recall at one false alarm in ten images, overall and by face size."""
    scores, kinds, found, sizes = [], [], [], []
    for d, t in zip(dets, truths):
        t = t[t[:, 4] >= 0]
        side = np.sqrt((t[:, 2] - t[:, 0]) * (t[:, 3] - t[:, 1]))
        real = (t[:, 4] == 0) & (side >= smallest)
        taken = np.full(len(t), -np.inf)
        for x1, y1, x2, y2, s in d:
            kind = 0
            if len(t):
                iw = np.clip(np.minimum(t[:, 2], x2) - np.maximum(t[:, 0], x1), 0, None)
                ih = np.clip(np.minimum(t[:, 3], y2) - np.maximum(t[:, 1], y1), 0, None)
                inter = iw * ih
                v = inter / (side ** 2 + (x2 - x1) * (y2 - y1) - inter + 1e-6)
                free = np.where(np.isneginf(taken) & real, v, 0)
                k = int(free.argmax())
                if free[k] >= 0.5:
                    kind, taken[k] = 1, s
                elif (v[~real] >= 0.3).any() or ((inter / max((x2 - x1) * (y2 - y1), 1e-6))[~real] >= 0.5).any():
                    kind = -1                          # on a face that is not asked for
            scores.append(s)
            kinds.append(kind)
        found += list(taken[real])
        sizes += list(side[real])
    scores, kinds, found, sizes = map(np.array, (scores, kinds, found, sizes))
    keep = kinds >= 0
    false = np.sort(scores[kinds == 0])[::-1]
    k = len(dets) // 10
    level = float(false[k]) if len(false) > k else 0.0
    strict = float(false[len(dets) // 50]) if len(false) > len(dets) // 50 else 0.0
    out = dict(ap50=average_precision(kinds[keep] == 1, scores[keep], len(found)), recall=float((found > level).mean()),
               strict=float((found > strict).mean()), threshold=level, faces=len(found))     # strict: one in fifty
    for lo, hi in BUCKETS:
        m = (sizes >= lo) & (sizes < hi)
        out[f'recall_{lo}'] = float((found[m] > level).mean()) if m.any() else 0.0
    return out


def overall(row, least=None, slack=0.01):
    """AP50 and both recalls together; losing medium or large faces against LEAST costs far more than it can win."""
    value = (row['ap50'] + row['recall'] + row['strict']) / 3
    return value - (10 * sum(max(0.0, least[k] - slack - row[k]) for k in ('recall_40', 'recall_80')) if least else 0.0)


@torch.no_grad()
def evaluate(model, dataset, device):
    model.eval()
    dets, truths = [], []
    for frames, gts in batches(dataset, 128):
        with torch.autocast(device.type, torch.bfloat16, enabled=device.type == 'cuda' and not next(iter(model.layers.values())).quant):
            outs = model(fn.to_input(torch.from_numpy(frames).to(device).float(), model))
        dets += fn.detect(outs, model.size)
        truths += list(gts)
    return score_detections(dets, truths)


def quantized_run(model, x):
    """The integer reference (research/detect/qnn.py) on network inputs: raw heads as net.detect takes them."""
    description = model.qnn_net()
    lo, hi = np.array(fn.LO), np.array(fn.HI)
    outs = [[], []]
    for one in torch.round(x / fn.STEP).permute(0, 2, 3, 1).long().cpu().numpy():
        t = qnn.run(description, one)
        for k, name in enumerate(description['outputs']):
            outs[k].append((t[name] / 255 * (hi - lo) + lo).transpose(2, 0, 1))
    return [torch.tensor(np.stack(o)) for o in outs]


def export(model, path):
    description = model.qnn_net()
    w, h = model.size
    x = np.random.default_rng(0).integers(0, 256, (h // 2, w // 2, model.inputs))
    blob, info = qnn.pack(description, qnn.run(description, x))        # the hash is of this input
    path.write_bytes(blob)
    return len(blob)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--config', choices=fn.CONFIGS, required=True)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--epochs', type=int, default=120)
    p.add_argument('--qat-epochs', type=int, default=12)
    p.add_argument('--batch', type=int, default=64)
    p.add_argument('--lr', type=float, default=2e-3)
    p.add_argument('--look', type=float, default=1.0, help='strength of the exposure, blur and noise changes')
    p.add_argument('--turn', type=float, default=0.25, help='share of frames lying on their side')
    p.add_argument('--box', type=float, default=1.5)
    p.add_argument('--background', type=float, default=0.75)
    p.add_argument('--teacher', type=Path)
    p.add_argument('--distill', type=float, default=1.0)
    p.add_argument('--distrust', action='store_true', help="do not copy the teacher's false alarms")
    p.add_argument('--start', type=Path, help='a best.pt: skip the float training and only quantize it')
    p.add_argument('--tune', action='store_true', help='train --start further before quantizing it')
    p.add_argument('--hard', type=Path, help='a file of mine.py: half as many frames again around these places')
    p.add_argument('--pick', choices=('ap50', 'recall', 'overall'), default='ap50', help='which best goes on to be quantized and exported')
    p.add_argument('--least', type=Path, help='a model whose recall of medium and large faces must be kept (for overall)')
    p.add_argument('--threads', type=int, default=8)
    p.add_argument('--limit', type=int, help='only this many images of each split')
    a = p.parse_args()
    a.out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(1)
    torch.backends.cudnn.benchmark = True
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    train, val = Wider('train', True, a.limit, a.turn, a.hard), Wider('dev', False, a.limit)
    rounds = len(train) // a.batch
    model = fn.FaceNet(a.config).to(device)
    teacher = load(a.teacher, device) if a.teacher else None
    print(a.config, '%.2f M multiply-accumulates, about %.1f ms' % model.cost(), flush=True)
    least = evaluate(load(a.least, device), val, device) if a.least else None
    log = (a.out / 'log.jsonl').open('a', encoding='utf-8')

    def run(model, epochs, lr, name, decay, warm):
        """Trains `model`; returns the best averaged copy."""
        params = [[q for q in model.parameters() if q.ndim > 1], [q for q in model.parameters() if q.ndim <= 1]]
        opt = torch.optim.AdamW([dict(params=params[0], weight_decay=0.01), dict(params=params[1], weight_decay=0.0)], lr=lr)
        steps = epochs * rounds
        plan = torch.optim.lr_scheduler.LambdaLR(
            opt, lambda s: min((s + 1) / max(warm, 1), 0.02 + 0.98 * (1 + math.cos(math.pi * s / steps)) / 2))
        mean = copy.deepcopy(model).eval()
        best, kept, step = dict(ap50=-9.0, recall=-9.0, overall=-9.0), {}, 0
        for epoch in range(1, epochs + 1):
            model.train()
            began, total = time.time(), 0.0
            for frames, gts in batches(train, a.batch, True, a.threads):
                frames, gts = torch.from_numpy(frames).to(device), torch.from_numpy(gts).to(device)
                seen = camera_look(frames.float(), a.look)
                x = fn.to_input(seen, model)
                gts[..., :4] *= model.size[0] / 384
                with torch.autocast(device.type, torch.bfloat16, enabled=device.type == 'cuda' and not next(iter(model.layers.values())).quant):
                    outs = model(x)
                    guide = None
                    if teacher:
                        with torch.no_grad():
                            guide = teacher(fn.to_input(seen, teacher))
                loss = loss_of(outs, gts, a.box, a.background)
                if teacher:
                    loss = loss + a.distill * distill_loss(outs, guide, gts if a.distrust else None)
                opt.zero_grad(set_to_none=True)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 10.0)
                opt.step()
                model.limit()
                plan.step()
                step += 1
                d = min(decay, (step + 1) / (step + 10))
                with torch.no_grad():
                    for m, q in zip(mean.state_dict().values(), model.state_dict().values()):
                        if m.dtype.is_floating_point:
                            m.lerp_(q, 1 - d)
                        else:
                            m.copy_(q)
                total += loss.detach()
            row = dict(phase=name, epoch=epoch, loss=float(total) / rounds, seconds=round(time.time() - began, 1))
            if epoch % 5 == 0 or epoch in (1, epochs) or name == 'quantized':
                row.update(evaluate(mean, val, device))
                values = dict(ap50=row['ap50'], recall=row['recall'], overall=overall(row, least))
                row['overall'] = values['overall']
                for by, value in values.items():
                    if value > best[by]:
                        best[by], kept[by] = value, copy.deepcopy(mean)
                        saved = dict(config=a.config, state=mean.state_dict(), result=row)
                        torch.save(saved, a.out / f"{'best' if name == 'float' else 'qat'}-{by}.pt")
                        if by == a.pick:
                            torch.save(saved, a.out / ('best.pt' if name == 'float' else 'qat.pt'))
            print(json.dumps({k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()}), flush=True)
            log.write(json.dumps(row) + '\n')
            log.flush()
        return kept[a.pick], best[a.pick]

    if a.tune:
        model.load_state_dict(torch.load(a.start, map_location=device, weights_only=True)['state'])
        kept, best = run(model, a.epochs, a.lr, 'float', 0.9995, 500)
    elif a.start:
        kept = load(a.start, device)
        row = evaluate(kept, val, device)
        best = dict(row, overall=overall(row, least))[a.pick]
    else:
        kept, best = run(model, a.epochs, a.lr, 'float', 0.9995, 500)
    final, quantized = kept, best
    if a.qat_epochs:
        kept.train().fuse().limit(move=True)
        kept.requires_grad_(True)
        final, quantized = run(kept, a.qat_epochs, a.lr * 0.05, 'quantized', 0.998, 100)
    size = export(final, a.out / 'face.qnn') if a.qat_epochs else 0
    result = dict(config=a.config, pick=a.pick, best=best, quantized=quantized, bytes=size, args={k: str(v) for k, v in vars(a).items()})
    (a.out / 'result.json').write_text(json.dumps(result, indent=1) + '\n')
    print(f'{a.pick} on dev: float {best:.4f}, quantized {quantized:.4f}; face.qnn {size} bytes', flush=True)


if __name__ == '__main__':
    main()
