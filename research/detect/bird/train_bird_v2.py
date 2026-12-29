# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Sequential L4 training, resumable per epoch and phase."""

import argparse
import copy
import hashlib
import json
import math
import os
import sys
import struct
import time
import zipfile
from pathlib import Path

import numpy as np
import torch
from torch.utils.data import DataLoader, Dataset

import net_bird as nb
import export_bird as exporter
from train_bird import camera_look
import v2_data as data
import v2_candidates as cand
import v2_loss as losses


def pick(rng, seq):
    return seq[int(rng.integers(len(seq)))]


class Samples(Dataset):
    def __init__(self, cache, count, pools=None, split='train'):
        self.cache, self.count, self.pools, self.split = cache, count, pools, split
        self.seed = 0
        self.fine = [r for r in cache.groups[split, 'fine'] if r['gt'][0][7] > 0]
        self.neg = cache.groups[split, 'neg']
        assert self.fine and self.neg

    def __len__(self):
        return self.count

    def __getitem__(self, idx):
        rng = np.random.default_rng(self.seed + idx)
        u = rng.random()
        if self.pools is None:
            src = 'wild' if u < 0.4 else 'fine' if u < 0.8 else 'neg'
            r = pick(rng, self.cache.groups[self.split, src])
            return self.cache.frame(r, rng, small=0.7 <= u < 0.8)
        if u < 0.25 and self.pools['positive']:
            im, t = pick(rng, self.pools['positive'])
        elif u < 0.5:
            r = pick(rng, self.fine)
            g = np.array(r['gt'][0])
            xy = g[4:6] + rng.uniform(-0.25, 0.25, 2) * g[6]
            x, y = np.rint(xy * 16).astype(int)
            s = max(128, round(g[6] * 1.6 * rng.uniform(0.7, 1.4) * 16))
            t = cand.target(g, x, y, s)
            if t is None:
                x, y, s = round(g[4] * 16), round(g[5] * 16), max(16, round(g[6] * 25.6))
                t = cand.target(g, x, y, s)
            im = cand.crop(self.cache.raw(r), x, y, s)
        elif u < 0.8 and self.pools['hard']:
            im, t = pick(rng, self.pools['hard'])
        else:
            t = np.zeros(11, np.float32)
            if 0.8 <= u < 0.9:
                r = pick(rng, self.fine)
                g = np.asarray(r['gt'][0])
                # Use the region of the annotated body farthest from the head.
                wh = g[2:4] - g[:2]
                center = g[:2] + np.where(g[4:6] < (g[:2] + g[2:4]) / 2, 0.72, 0.28) * wh
                side = min(wh) * 0.44
                if side >= 8 and max(abs(center - g[4:6])) > (side + g[6]) / 2:
                    t[9] = 1
                    return cand.crop(self.cache.raw(r), *np.rint(center * 16), round(side * 16)), t
            img = self.cache.raw(pick(rng, self.neg))
            h, w = img.shape
            im = cand.crop(
                img, rng.integers(w * 16), rng.integers(h * 16), int(rng.uniform(128, max(129, min(w, h) * 12)))
            )
        if self.split == 'train' and rng.random() < 0.5:
            im, t = im[:, ::-1], t.copy()
            t[[0, 3, 6]] *= -1
            t[:6] = t[[3, 4, 5, 0, 1, 2]]
        return im, t


def collate(batch):
    ims, targets = zip(*batch)
    if targets[0].ndim == 1:
        gt = np.stack(targets)
    else:
        gt = np.full((len(batch), max(1, max(map(len, targets))), 15), -1, np.float32)
        for i, g in enumerate(targets):
            gt[i, : len(g)] = g
    return torch.from_numpy(np.stack(ims)), torch.from_numpy(gt)


@torch.no_grad()
def evaluate_eye(model, loader, dual):
    if not isinstance(dual, bool):
        raise TypeError('dual must be a boolean')
    device = next(model.parameters()).device
    ps, ts = [], []
    for x, t in loader:
        ps.append(model(nb.to_input_beye(x.to(device).float())).cpu())
        ts.append(t)
    p, t = torch.cat(ps), torch.cat(ts)
    score = torch.minimum(p[:, 6], p[:, 7]) if dual else p[:, 6]
    neg = score[t[:, 10] == 0]
    cut = torch.quantile(neg, 0.97) if len(neg) else 0.0
    keep = score > cut
    pos = t[:, 10] > 0
    eyes = t[:, :6].reshape(-1, 2, 3)
    err = torch.linalg.vector_norm(eyes[:, :, :2] - p[:, None, :2], dim=-1)
    err = err.masked_fill(eyes[:, :, 2] <= 0, 100).amin(1) * 1.6 / t[:, 8].exp()
    visible = (eyes[:, :, 2] > 0).any(1)
    landed = (keep & visible & (err <= 0.1) & (p[:, 2] >= 0)).sum() / visible.sum().clamp_min(1)
    recall = (keep & pos).sum() / pos.sum().clamp_min(1)
    return dict(score=float(0.65 * landed + 0.35 * recall), eye10=float(landed), head_recall=float(recall))


def atomic(obj, path):
    tmp = path.with_suffix('.tmp')
    torch.save(obj, tmp)
    os.replace(tmp, path)


def train(model, ds, evaluate, folder, args, eye=False, *, distill=None):
    folder.mkdir(exist_ok=True, parents=True)
    device = args.device
    batch = (128 if eye else 64) if not args.smoke else 4
    context = 'fork' if sys.platform == 'linux' and args.workers else None
    loader = DataLoader(
        ds,
        batch_size=batch,
        collate_fn=collate,
        num_workers=args.workers,
        multiprocessing_context=context,
        pin_memory=device == 'cuda',
        drop_last=True,
    )
    phases = [('float', args.eye_epochs if eye else args.epochs), ('qat', args.qat)]
    fine_tune = getattr(args, 'fine_tune', False)
    for phase, epochs in phases[1:] if fine_tune else phases:
        quant = phase == 'qat'
        if quant and not fine_tune:
            model.eval().fuse()
            model.limit(move=True)
            model.limit()
        model.to(device)
        final = folder / (phase + '.pt')
        if final.exists():
            model.load_state_dict(torch.load(final, map_location=device, weights_only=True)['state'])
            print('Restored completed', final, flush=True)
            continue
        ema = copy.deepcopy(model).eval()
        lr = 0.0003 if quant else 0.003 if eye else 0.006
        if fine_tune:
            lr = args.lr
        opt = torch.optim.AdamW(
            [
                dict(params=[p for p in model.parameters() if p.ndim > 1]),
                dict(params=[p for p in model.parameters() if p.ndim <= 1], weight_decay=0.0),
            ],
            lr=lr,
            weight_decay=0.01,
        )
        start, best, kept = 0, -1, None
        last = folder / (phase + '_last.pt')
        if last.exists():
            saved = torch.load(last, map_location=device, weights_only=True)
            model.load_state_dict(saved['model'])
            ema.load_state_dict(saved['ema'])
            opt.load_state_dict(saved['opt'])
            start, best, kept = saved['epoch'], saved['best'], saved['kept']
            print('Resume', folder, phase, start, flush=True)
        total = epochs * len(loader)
        for ep in range(start, epochs):
            ds.seed = args.seed + ep * 1000000 + int(quant) * 500000000
            torch.manual_seed(ds.seed)
            model.train()
            running = torch.zeros((), device=device)
            tick = time.monotonic()
            for i, (frames, gt) in enumerate(loader):
                step = ep * len(loader) + i + 1
                rate = lr * min(
                    step / max(1, min(total * 0.08, 5 * len(loader))),
                    0.02 + 0.98 * (1 + math.cos(math.pi * (step - 1) / total)) / 2,
                )
                for group in opt.param_groups:
                    group['lr'] = rate
                x = camera_look(frames.to(device, non_blocking=True).float())
                gt = gt.to(device, non_blocking=True)
                opt.zero_grad(set_to_none=True)
                inputs = nb.to_input_beye(x) if eye else nb.to_input_bird(x)
                with torch.autocast('cuda', dtype=torch.bfloat16, enabled=device == 'cuda' and not quant):
                    out = model(inputs)
                if distill is not None:
                    loss = distill(inputs, out, gt)
                elif fine_tune:
                    loss = args.objective(out, gt)
                else:
                    loss = losses.refinement(out.float(), gt, args.dual) if eye else losses.detection(out, gt)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 10.0, error_if_nonfinite=True)
                opt.step()
                model.limit()
                with torch.no_grad():
                    alpha = max(0.002, 9 / (step + 10))
                    for u, v in zip(ema.state_dict().values(), model.state_dict().values()):
                        if u.is_floating_point():
                            u.lerp_(v, alpha)
                running += loss.detach()
                if step % 200 == 0:
                    print(folder.name, phase, step, '/', total, 'loss', float(running) / (i + 1), flush=True)
            stats = evaluate(ema)
            row = dict(
                phase=phase,
                epoch=ep + 1,
                loss=float(running) / len(loader),
                seconds=round(time.monotonic() - tick, 2),
                **stats,
            )
            print(folder.name, row, flush=True)
            with (folder / 'log.jsonl').open('a') as f:
                print(json.dumps(row), file=f)
            if stats['score'] >= best:
                best, kept = stats['score'], copy.deepcopy(ema.state_dict())
            atomic(
                dict(
                    model=model.state_dict(),
                    ema=ema.state_dict(),
                    opt=opt.state_dict(),
                    epoch=ep + 1,
                    best=best,
                    kept=kept,
                ),
                last,
            )
        model.load_state_dict(kept)
        atomic(
            dict(
                state=kept,
                config=model.config,
                size=model.size,
                phase=phase,
                dual=eye and args.dual,
                rep=not quant,
                context=1.6,
                best=best,
            ),
            final,
        )
    return model.eval()


def export(model, path, eye):
    model = copy.deepcopy(model).cpu().eval()
    q = exporter.qnn
    net = exporter.model_to_qnn_net(model, not eye)
    blob = None
    for frame in [
        q.test_frame()[16:240, 32:352],
        np.full((224, 320), 110, np.uint8),
        np.random.default_rng(7).integers(256, size=(224, 320), dtype=np.uint8),
    ]:
        frame = np.ascontiguousarray(frame[:48, :48] if eye else frame)
        tensors = q.run(net, exporter._unshuffle_np(frame, 2 if eye else 4))
        refs = (
            [exporter._beye_int_head(model, frame[None])]
            if eye
            else [a[0].permute(1, 2, 0).numpy() for a in nb.int_forward_bird(model, frame[None])]
        )
        for name, ref in zip(net['outputs'], refs):
            np.testing.assert_array_equal(tensors[name], ref)
        for value in tensors.values():
            assert value.shape[0] * value.shape[1] % 2 == 0
        if blob is None:
            blob, _ = q.pack(net, tensors)
    path.write_bytes(blob)
    head = struct.unpack_from(q.HEAD, blob)
    info = dict(macs=head[13], arena=head[3], bytes=len(blob), checks=3, sha256=hashlib.sha256(blob).hexdigest())
    print(path, info, flush=True)
    return info


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--out', type=Path, default=Path('runs_v2'))
    p.add_argument('--smoke', action='store_true')
    p.add_argument('--dual', action='store_true')
    p.add_argument('--cub-only', action='store_true', help='skip NABirds, retain COCO')
    p.add_argument('--light', action='store_true', help='also train be16')
    p.add_argument('--seed', type=int, default=2027)
    p.add_argument('--workers', type=int, default=2)
    p.add_argument('--epochs', type=int, default=100)
    p.add_argument('--eye-epochs', type=int, default=70)
    p.add_argument('--qat', type=int, default=16)
    p.add_argument('--steps', type=int, default=320)
    p.add_argument('--cpu', action='store_true')
    args = p.parse_args()
    args.device = 'cpu' if args.cpu else 'cuda'
    torch.set_num_threads(2)
    torch.manual_seed(args.seed)
    if args.smoke:
        args.epochs = args.eye_epochs = args.qat = 1
        args.steps = 3
    if min(args.epochs, args.eye_epochs, args.qat, args.steps) < 1:
        p.error('all durations must be positive')
    if args.device == 'cuda':
        print(torch.cuda.get_device_name(), flush=True)
    if args.dual:
        nb.LO_BEYE = (*nb.LO_BEYE[:-1], -8.0)
        nb.HI_BEYE = (*nb.HI_BEYE[:-1], 8.0)
    out = args.out / ('smoke' if args.smoke else 'full')
    out.mkdir(parents=True, exist_ok=True)
    root = data.ROOT / ('synthetic' if args.smoke else 'cub' if args.cub_only else 'all')
    rows = data.build(root, args.smoke, not args.cub_only)
    cache = data.Cache(root, rows)
    config = {k: v for k, v in vars(args).items() if k not in ('out', 'workers', 'device')}
    config['manifest'] = hashlib.sha256((root / 'manifest.json').read_bytes()).hexdigest()
    config['version'] = 2
    cfg = out / 'config.json'
    if cfg.exists() and json.loads(cfg.read_text()) != config:
        raise RuntimeError('Different run or data manifest. Choose a new --out.')
    cfg.write_text(json.dumps(config, indent=2))
    count = args.steps * (4 if args.smoke else 64)
    limit = 8 if args.smoke else 512
    s1 = train(
        nb.BirdNet('b7m', size=(320, 224)),
        Samples(cache, count),
        lambda m: cand.evaluate_s1(m, cache, limit),
        out / 'b7m_320',
        args,
    )
    report = {'b7m_320': export(s1, out / 'b7m_320/bird.qnn', False)}
    pools, meta = cand.collect(s1, cache, 'mine')
    (out / 'candidates.json').write_text(json.dumps(meta))
    dev, _ = cand.collect(s1, cache, 'dev', limit)
    if not args.smoke and not all(pools.values()):
        raise RuntimeError('Empty mined pool. Check S1 training and data before training S2.')
    valid = DataLoader(Samples(cache, 64 if args.smoke else 4096, dev, 'dev'), batch_size=256, collate_fn=collate)
    for name in ['be24', 'be16'] if args.light else ['be24']:
        torch.manual_seed(args.seed)
        s2 = train(
            nb.BirdEyeNet(name),
            Samples(cache, count, pools),
            lambda m: evaluate_eye(m, valid, args.dual),
            out / name,
            args,
            True,
        )
        report[name] = export(s2, out / name / 'bird_eye.qnn', True)
        report[name]['calibration'] = cand.calibrate(s1, s2, cache, args.dual)
    (out / 'report.json').write_text(json.dumps(report, indent=2))
    result = out / 'bird_v2_results.zip'
    with zipfile.ZipFile(result, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in sorted(out.rglob('*')):
            if f.is_file() and f.suffix in ('.pt', '.qnn', '.json', '.jsonl') and not f.name.endswith('_last.pt'):
                z.write(f, f.relative_to(out))
    print('Done', result, flush=True)


if __name__ == '__main__':
    main()
