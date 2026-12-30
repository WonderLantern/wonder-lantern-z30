# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train Stage-2 BirdEyeNet (48 x 48 head crop refiner + eye localizer + bird verifier).

  python research/detect/bird/train_bird_eye.py --config be16 --out research/detect/bird/runs/be16
  python research/detect/bird/train_bird_eye.py --config be16 --out ... --resume

Training mix:
  - 70% jittered bird-head crops (+-18% shift, +-25% scale, context=1.6x, 20% rot90, 50% hflip)
  - 30% negatives (15% bird-body-without-head + 15% neg_train random crops)

Outputs 8 channels:
  [eye_x, eye_y, eye_vis, head_dx, head_dy, head_log_s, is_bird_logit, unused]
"""

import argparse
import copy
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image

import net_bird as nb
from train_bird import _ahead, camera_look

HERE = Path(__file__).resolve().parent
CACHE = HERE / 'data' / 'cache'
SIDE = 48
CONTEXT = 1.6


def load_bird_eye(path, device='cpu'):
    saved = torch.load(path, map_location=device, weights_only=True)
    rep = saved.get('rep', any('.rbr_' in k for k in saved['state']))
    model = nb.BirdEyeNet(saved['config'], rep=rep)
    if not any('.bn.' in k for k in saved['state']):
        model.fuse()
    model.load_state_dict(saved['state'])
    return model.to(device).eval()


def _extract_square(img, cx, cy, side, fill):
    side = max(float(side), 8.0)
    x0, y0 = cx - side * 0.5, cy - side * 0.5
    x1, y1 = x0 + side, y0 + side
    h, w = img.shape
    cx0, cy0 = max(x0, 0.0), max(y0, 0.0)
    cx1, cy1 = min(x1, float(w)), min(y1, float(h))
    canvas = np.full((SIDE, SIDE), fill, np.uint8)
    if cx1 - cx0 > 1.0 and cy1 - cy0 > 1.0:
        lx = max(int(round((cx0 - x0) / side * SIDE)), 0)
        ly = max(int(round((cy0 - y0) / side * SIDE)), 0)
        rx = min(int(round((cx1 - x0) / side * SIDE)), SIDE)
        ry = min(int(round((cy1 - y0) / side * SIDE)), SIDE)
        if rx > lx and ry > ly:
            ix0, iy0 = int(cx0), int(cy0)
            part = Image.fromarray(np.asarray(img[iy0 : int(np.ceil(cy1)), ix0 : int(np.ceil(cx1))]))
            canvas[ly:ry, lx:rx] = np.asarray(
                part.resize((rx - lx, ry - ly), Image.Resampling.BILINEAR, (cx0 - ix0, cy0 - iy0, cx1 - ix0, cy1 - iy0))
            )
    return canvas


def crop_head_sample(img, head, eye, context=CONTEXT, train=True):
    """Return (crop_u8 (48, 48), tgt (11,)).

    tgt: [ex1, ey1, ev1, ex2, ey2, ev2, head_dx, head_dy, head_log_s, is_bird, has_head]
    All coords normalized relative to crop center & crop side.
    """
    rng = np.random.default_rng()
    thcx, thcy, ths = float(head[0]), float(head[1]), max(float(head[2]), 6.0)
    if train:
        jcx = thcx + rng.uniform(-0.18, 0.18) * ths
        jcy = thcy + rng.uniform(-0.18, 0.18) * ths
        scale_j = float(np.exp(rng.uniform(np.log(0.75), np.log(1.25))))
        side = ths * context * scale_j
    else:
        jcx, jcy = thcx, thcy
        side = ths * context
    side = max(side, 8.0)

    fill = int(rng.integers(0, 256)) if train else 110
    canvas = _extract_square(img, jcx, jcy, side, fill)

    hdx = float(np.clip((thcx - jcx) / side, -0.5, 0.5))
    hdy = float(np.clip((thcy - jcy) / side, -0.5, 0.5))
    hlogs = float(np.clip(np.log(max(ths * context, 1.0) / side), -0.8, 0.8))

    def norm_eye(ex, ey, ev):
        if ev <= 0.5:
            return 0.0, 0.0, 0.0
        nx = (ex - jcx) / side
        ny = (ey - jcy) / side
        v = 1.0 if (-0.5 <= nx <= 0.5 and -0.5 <= ny <= 0.5) else 0.0
        return float(nx), float(ny), v

    e1x, e1y, v1 = norm_eye(eye[0], eye[1], eye[2])
    e2x, e2y, v2 = norm_eye(eye[3], eye[4], eye[5])

    if train and rng.random() < 0.20:
        if rng.random() < 0.5:
            canvas = np.rot90(canvas)
            e1x, e1y = e1y, -e1x
            e2x, e2y = e2y, -e2x
            hdx, hdy = hdy, -hdx
        else:
            canvas = np.rot90(canvas, -1)
            e1x, e1y = -e1y, e1x
            e2x, e2y = -e2y, e2x
            hdx, hdy = -hdy, hdx

    if train and rng.random() < 0.5:
        canvas = canvas[:, ::-1]
        e1x, e1y, v1, e2x, e2y, v2 = -e2x, e2y, v2, -e1x, e1y, v1
        hdx = -hdx

    tgt = np.array([e1x, e1y, v1, e2x, e2y, v2, hdx, hdy, hlogs, 1.0, float(head[3] > 0.5)], np.float32)
    return np.ascontiguousarray(canvas), tgt


def crop_body_neg(img, box, head, rng):
    """Crop a bird body region away from the head square as a hard negative."""
    bx, by, bw, bh = box
    hcx, hcy, hs = float(head[0]), float(head[1]), max(float(head[2]), 6.0)
    side = max(hs * CONTEXT, 12.0)
    for _ in range(8):
        cx = bx + rng.uniform(0.1, 0.9) * bw
        cy = by + rng.uniform(0.1, 0.9) * bh
        if np.hypot(cx - hcx, cy - hcy) >= 0.95 * hs:
            break
    else:
        return None
    canvas = _extract_square(img, cx, cy, side, int(rng.integers(0, 256)))
    if rng.random() < 0.5:
        canvas = canvas[:, ::-1]
    return np.ascontiguousarray(canvas), np.zeros(11, np.float32)


def crop_bg_neg(img, rng):
    h, w = img.shape
    side = float(rng.uniform(0.18, 0.65) * min(h, w))
    cx = float(rng.uniform(0.15, 0.85) * w)
    cy = float(rng.uniform(0.15, 0.85) * h)
    canvas = _extract_square(img, cx, cy, side, int(rng.integers(0, 256)))
    if rng.random() < 0.5:
        canvas = canvas[:, ::-1]
    return np.ascontiguousarray(canvas), np.zeros(11, np.float32)


class BirdEyeDataset:
    def __init__(self, split, train, limit=None, context=CONTEXT, cache_dir=CACHE):
        self.train = train
        self.context = context
        self.cache_dir = Path(cache_dir)
        z = np.load(self.cache_dir / f'{split}.npz')
        self.index = z['index']
        self.boxes = z['boxes']
        self.heads = z['heads']
        self.eyes = z['eyes']
        self.pix = np.memmap(self.cache_dir / f'{split}.gray', np.uint8, 'r')

        ok = np.flatnonzero(self.heads[:, 3] > 0.5)
        if not train:
            ok = ok[(self.eyes[ok, 2] > 0.5) | (self.eyes[ok, 5] > 0.5)]
        if limit is not None:
            ok = ok[: min(limit, len(ok))]
        self.pick = ok

        neg_name = 'neg_train' if train else 'neg_val'
        neg_p = self.cache_dir / f'{neg_name}.npz'
        if neg_p.exists():
            self.neg_idx = np.load(neg_p)['index']
            self.neg_pix = np.memmap(self.cache_dir / f'{neg_name}.gray', np.uint8, 'r')
        else:
            self.neg_idx = np.zeros((0, 4), np.int64)
            self.neg_pix = None

    def __len__(self):
        return len(self.pick)

    def __getitem__(self, i):
        idx = int(self.pick[i])
        at, h, w, _ = self.index[idx]
        img = self.pix[at : at + h * w].reshape(h, w)
        if not self.train:
            crop, tgt = crop_head_sample(img, self.heads[idx], self.eyes[idx], self.context, train=False)
            return crop, tgt, float(self.heads[idx, 2])
        rng = np.random.default_rng()
        r = rng.random()
        if r < 0.15 and len(self.neg_idx) > 0:
            j = int(rng.integers(len(self.neg_idx)))
            nat, nh, nw, _ = self.neg_idx[j]
            nimg = self.neg_pix[nat : nat + nh * nw].reshape(nh, nw)
            crop, tgt = crop_bg_neg(nimg, rng)
            return crop, tgt, 0.0
        if r < 0.30:
            res = crop_body_neg(img, self.boxes[idx], self.heads[idx], rng)
            if res is not None:
                return res[0], res[1], 0.0
        crop, tgt = crop_head_sample(img, self.heads[idx], self.eyes[idx], self.context, train=True)
        return crop, tgt, float(self.heads[idx, 2])


def beye_batches(ds, size, shuffle=False, threads=8):
    order = np.random.default_rng().permutation(len(ds)) if shuffle else np.arange(len(ds))
    groups = [order[i : i + size] for i in range(0, len(order), size)]
    if shuffle and len(groups[-1]) < size:
        groups.pop()

    def load(group):
        rows = [ds[i] for i in group]
        return (
            np.stack([r[0] for r in rows]),
            np.stack([r[1] for r in rows]),
            np.array([r[2] for r in rows], np.float32),
        )

    with ThreadPoolExecutor(threads) as pool:
        yield from _ahead(pool, load, groups, 2 * threads)


def bird_eye_loss(pred, tgt):
    """pred: (N, 8) [eye_x, eye_y, eye_vis, head_dx, head_dy, head_log_s, is_bird_logit, unused]."""
    is_bird = tgt[:, 9]
    pos_m = is_bird > 0.5
    ev1 = (tgt[:, 2] > 0.5) & pos_m
    ev2 = (tgt[:, 5] > 0.5) & pos_m
    any_eye = ev1 | ev2

    bird_bce = F.binary_cross_entropy_with_logits(pred[:, 6], is_bird)
    evis_bce = F.binary_cross_entropy_with_logits(pred[:, 2], any_eye.float())

    loc_loss = pred.new_tensor(0.0)
    if any_eye.any():
        d1 = F.smooth_l1_loss(pred[:, 0:2], tgt[:, 0:2], beta=0.03, reduction='none').mean(-1)
        d2 = F.smooth_l1_loss(pred[:, 0:2], tgt[:, 3:5], beta=0.03, reduction='none').mean(-1)
        big = torch.full_like(d1, 1e6)
        d1_m = torch.where(ev1, d1, big)
        d2_m = torch.where(ev2, d2, big)
        loc_loss = torch.minimum(d1_m, d2_m)[any_eye].mean()

    head_loss = pred.new_tensor(0.0)
    if pos_m.any():
        h_xy = F.smooth_l1_loss(pred[pos_m, 3:5], tgt[pos_m, 6:8], beta=0.04)
        h_s = F.smooth_l1_loss(pred[pos_m, 5], tgt[pos_m, 8], beta=0.08)
        head_loss = h_xy + 0.5 * h_s

    return loc_loss + 0.5 * head_loss + 0.15 * evis_bce + 0.25 * bird_bce


@torch.no_grad()
def evaluate_bird_eye(model, ds, device, context=CONTEXT):
    model.eval()
    preds, tgts = [], []
    is_quant = next(iter(model.layers.values())).quant
    for crops, tgt, _ in beye_batches(ds, 512):
        x = nb.to_input_beye(torch.from_numpy(crops).to(device).float())
        with torch.autocast(device.type, torch.bfloat16, enabled=device.type == 'cuda' and not is_quant):
            out = model(x)
        preds.append(out.float().cpu().numpy())
        tgts.append(tgt)
    preds = np.concatenate(preds, 0)
    tgts = np.concatenate(tgts, 0)

    errs = []
    for p, t in zip(preds, tgts):
        cands = []
        if t[2] > 0.5:
            cands.append(np.hypot(p[0] - t[0], p[1] - t[1]) * context * 100.0)
        if t[5] > 0.5:
            cands.append(np.hypot(p[0] - t[3], p[1] - t[4]) * context * 100.0)
        if cands:
            errs.append(min(cands))
    ea = np.array(errs, np.float32) if errs else np.zeros((0,), np.float32)
    bird_acc = float(((1.0 / (1.0 + np.exp(-preds[:, 6]))) >= 0.5).mean()) if len(preds) else 0.0
    return dict(
        med=float(np.median(ea)) if len(ea) else 0.0,
        w5=float((ea <= 5.0).mean()) if len(ea) else 0.0,
        w10=float((ea <= 10.0).mean()) if len(ea) else 0.0,
        bird_tpr=bird_acc,
        n=int(len(ea)),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--config', choices=nb.BEYE_CONFIGS, default='be16')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--epochs', type=int, default=60)
    p.add_argument('--qat-epochs', type=int, default=12)
    p.add_argument('--batch', type=int, default=256)
    p.add_argument('--lr', type=float, default=6e-3)
    p.add_argument('--context', type=float, default=CONTEXT)
    p.add_argument('--threads', type=int, default=8)
    p.add_argument('--save-every', type=int, default=10)
    p.add_argument('--resume', action='store_true')
    p.add_argument('--cache-dir', type=Path, default=CACHE)
    p.add_argument('--limit', type=int)
    a = p.parse_args()

    a.out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(1)
    torch.backends.cudnn.benchmark = True
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')

    train_ds = BirdEyeDataset('pos_train', True, a.limit, a.context, cache_dir=a.cache_dir)
    val_ds = BirdEyeDataset('pos_val', False, min(a.limit, 2048) if a.limit else None, a.context, cache_dir=a.cache_dir)
    rounds = max(len(train_ds) // a.batch, 1)

    model = nb.BirdEyeNet(a.config, rep=True).to(device)
    macs, est_ms = model.cost()
    print(
        f'BirdEyeNet {a.config}: {macs:.2f} M MACs, ~{est_ms:.1f} ms SMLAD, '
        f'{len(train_ds)} train / {len(val_ds)} val crops, device={device}',
        flush=True,
    )

    log_path = a.out / 'log.jsonl'
    last_path = a.out / 'last.pt'
    log = log_path.open('a', encoding='utf-8')

    def run_phase(phase, net_m, epochs, lr, decay, warm, resume_ckpt=None):
        opt = torch.optim.AdamW(net_m.parameters(), lr=lr, weight_decay=0.01)
        steps = max(epochs * rounds, 1)
        sched = torch.optim.lr_scheduler.LambdaLR(
            opt, lambda s: min((s + 1) / max(warm, 1), 0.02 + 0.98 * (1 + math.cos(math.pi * s / steps)) / 2)
        )
        mean = copy.deepcopy(net_m).eval()
        best_med = 1e9
        kept = copy.deepcopy(mean)
        start_ep = 1
        step = 0
        if resume_ckpt is not None and resume_ckpt.get('phase') == phase:
            net_m.load_state_dict(resume_ckpt['state'])
            mean.load_state_dict(resume_ckpt['mean'])
            opt.load_state_dict(resume_ckpt['opt'])
            sched.load_state_dict(resume_ckpt['sched'])
            best_med = resume_ckpt['best']
            step = resume_ckpt['step']
            start_ep = resume_ckpt['epoch'] + 1
            bf = a.out / ('best.pt' if phase == 'float' else 'qat.pt')
            if bf.exists():
                kept.load_state_dict(torch.load(bf, map_location=device, weights_only=True)['state'])
            print(f'Resumed {phase} from epoch {start_ep} (best med={best_med:.2f}%)', flush=True)

        is_quant = phase == 'quantized'
        for epoch in range(start_ep, epochs + 1):
            net_m.train()
            t0 = time.time()
            tot_loss = 0.0
            for crops, tgt, _ in beye_batches(train_ds, a.batch, True, a.threads):
                crops = torch.from_numpy(crops).to(device).float()
                tgt = torch.from_numpy(tgt).to(device)
                seen = camera_look(crops, 0.5)
                x = nb.to_input_beye(seen)
                with torch.autocast(device.type, torch.bfloat16, enabled=device.type == 'cuda' and not is_quant):
                    out = net_m(x)
                loss = bird_eye_loss(out.float(), tgt)
                opt.zero_grad(set_to_none=True)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(net_m.parameters(), 10.0)
                opt.step()
                net_m.limit()
                sched.step()
                step += 1
                d = min(decay, (step + 1) / (step + 10))
                with torch.no_grad():
                    for m, q in zip(mean.state_dict().values(), net_m.state_dict().values()):
                        if m.dtype.is_floating_point:
                            m.lerp_(q, 1.0 - d)
                        else:
                            m.copy_(q)
                tot_loss += float(loss.detach())

            row = dict(phase=phase, epoch=epoch, loss=round(tot_loss / rounds, 5), seconds=round(time.time() - t0, 1))
            if epoch % 4 == 0 or epoch in (1, epochs) or is_quant:
                ev = evaluate_bird_eye(mean, val_ds, device, a.context)
                med = ev['med']
                row.update(
                    med=round(med, 2), w5=round(ev['w5'], 4), w10=round(ev['w10'], 4), bird_tpr=round(ev['bird_tpr'], 4)
                )
                if med < best_med:
                    best_med = med
                    kept = copy.deepcopy(mean)
                    torch.save(
                        dict(
                            config=a.config,
                            context=a.context,
                            rep=(phase == 'float'),
                            state=mean.state_dict(),
                            result=ev,
                        ),
                        a.out / ('best.pt' if phase == 'float' else 'qat.pt'),
                    )
            if epoch % a.save_every == 0 or epoch == epochs:
                torch.save(
                    dict(
                        phase=phase,
                        epoch=epoch,
                        step=step,
                        best=best_med,
                        config=a.config,
                        context=a.context,
                        rep=(phase == 'float'),
                        state=net_m.state_dict(),
                        mean=mean.state_dict(),
                        opt=opt.state_dict(),
                        sched=sched.state_dict(),
                    ),
                    last_path,
                )
            print(json.dumps(row), flush=True)
            log.write(json.dumps(row) + '\n')
            log.flush()
        return kept, best_med

    ckpt = torch.load(last_path, map_location=device, weights_only=False) if (a.resume and last_path.exists()) else None
    if ckpt is not None and ckpt.get('phase') == 'quantized':
        best_float = float(torch.load(a.out / 'best.pt', map_location='cpu', weights_only=True)['result']['med'])
        model.fuse()
        final, best_q = run_phase('quantized', model, a.qat_epochs, a.lr * 0.05, 0.998, 50, ckpt)
    else:
        kept, best_float = run_phase('float', model, a.epochs, a.lr, 0.999, 200, ckpt)
        final, best_q = kept, best_float
        if a.qat_epochs > 0:
            kept.train().fuse().limit(move=True)
            kept.requires_grad_(True)
            final, best_q = run_phase('quantized', kept, a.qat_epochs, a.lr * 0.05, 0.998, 50, None)

    result = dict(
        config=a.config,
        context=a.context,
        macs=round(macs, 3),
        est_smlad_ms=round(est_ms, 2),
        best_float_med=round(best_float, 3),
        best_qat_med=round(best_q, 3),
    )
    (a.out / 'result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(f'Done BirdEyeNet: float med err {best_float:.2f}%, QAT med err {best_q:.2f}%', flush=True)


if __name__ == '__main__':
    main()
