# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train the dedicated 48 x 48 int8 EyeNet refiner on RetinaFace human eye labels.

  python research/detect/face/train_eye.py --config e16 --out research/detect/face/runs/eye_e16
  python research/detect/face/train_eye.py --config e16 --out ... --resume

Note: RetinaFace five-point landmarks (data/cache/eyes-train.npz) are licensed for
non-commercial research only. Uses the exact same DEV=1280 train/dev split (seed=2026)
as data.py so evaluation never leaks.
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

import net_v2 as nv
from data import CACHE, DEV, _ahead
from train import camera_look

SIDE = 48
CONTEXT = 1.4
MIN_EYE_FACE = 14.0


def load_eye(path, device='cpu'):
    saved = torch.load(path, map_location=device, weights_only=True)
    rep = saved.get('rep', any('.rbr_' in k for k in saved['state']))
    model = nv.EyeNet(saved['config'], rep=rep)
    if not any('.bn.' in k for k in saved['state']):
        model.fuse()
    model.load_state_dict(saved['state'])
    return model.to(device).eval()


def crop_eye_sample(img, box, eye, context=CONTEXT, train=True, force_turn=None):
    """Extract a 48 x 48 crop around `box` (x, y, w, h) with normalized eye target [-0.6, 0.6].

    Returns (crop_u8 (48, 48), target (7,) = [ex1, ey1, ex2, ey2, flag, vis1, vis2], face_side).
    """
    rng = np.random.default_rng()
    bx, by, bw, bh = box[:4]
    cx, cy = bx + bw * 0.5, by + bh * 0.5
    fside = float(np.sqrt(max(bw * bh, 1.0)))
    if train:
        cx += rng.uniform(-0.15, 0.15) * fside
        cy += rng.uniform(-0.15, 0.15) * fside
        side = fside * context * float(np.exp(rng.uniform(-0.20, 0.20)))
    else:
        side = fside * context
    side = max(side, 8.0)

    x0, y0 = cx - side * 0.5, cy - side * 0.5
    x1, y1 = x0 + side, y0 + side
    h, w = img.shape
    cx0, cy0 = max(x0, 0.0), max(y0, 0.0)
    cx1, cy1 = min(x1, float(w)), min(y1, float(h))
    fill = int(rng.integers(0, 256)) if train else 110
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

    # Normalized coords relative to crop center in [-0.5, 0.5] (inside crop)
    e1x = (eye[0] - cx) / side
    e1y = (eye[1] - cy) / side
    e2x = (eye[2] - cx) / side
    e2y = (eye[3] - cy) / side
    v1 = 1.0 if (-0.5 <= e1x <= 0.5 and -0.5 <= e1y <= 0.5) else 0.0
    v2 = 1.0 if (-0.5 <= e2x <= 0.5 and -0.5 <= e2y <= 0.5) else 0.0

    turn = force_turn if force_turn is not None else (rng.random() < 0.20 if train else False)
    if turn:
        if (force_turn is not None and force_turn == 1) or (force_turn is None and rng.random() < 0.5):
            # 90 deg CCW: (x, y) -> (y, -x)
            canvas = np.rot90(canvas)
            e1x, e1y = e1y, -e1x
            e2x, e2y = e2y, -e2x
        else:
            # 90 deg CW: (x, y) -> (-y, x)
            canvas = np.rot90(canvas, -1)
            e1x, e1y = -e1y, e1x
            e2x, e2y = -e2y, e2x

    if train and rng.random() < 0.5:
        canvas = canvas[:, ::-1]
        # Horizontal flip swaps left/right anatomical eye!
        e1x, e1y, e2x, e2y = -e2x, e2y, -e1x, e1y
        v1, v2 = v2, v1

    tgt = np.array([e1x, e1y, e2x, e2y, eye[4], v1, v2], np.float32)
    return np.ascontiguousarray(canvas), tgt, fside


class EyeDataset:
    def __init__(self, split, train, limit=None, context=CONTEXT, force_turn=None):
        z = np.load(CACHE / 'train.npz')
        ez = np.load(CACHE / 'eyes-train.npz')['eyes']
        self.index = z['index']
        self.pixels = np.memmap(CACHE / 'train.gray', np.uint8, 'r')
        self.train = train
        self.context = context
        self.force_turn = force_turn
        order = np.random.default_rng(2026).permutation(len(self.index))
        img_pick = set((order[:DEV] if split == 'dev' else order[DEV:]).tolist())

        boxes = z['boxes']
        cuts = np.cumsum(self.index[:, 3])[:-1]
        starts = np.concatenate([[0], cuts])
        items = []
        for img_i in range(len(self.index)):
            if img_i not in img_pick:
                continue
            s0 = int(starts[img_i])
            n_b = int(self.index[img_i, 3])
            b_sub = boxes[s0 : s0 + n_b]
            e_sub = ez[s0 : s0 + n_b]
            side = np.sqrt(np.maximum(b_sub[:, 2] * b_sub[:, 3], 0.0))
            ok = (b_sub[:, 4] == 0) & (e_sub[:, 4] >= 0) & (side >= MIN_EYE_FACE)
            for k in np.flatnonzero(ok):
                items.append((img_i, s0 + int(k)))
        self.items = items
        self.boxes = boxes
        self.eyes = ez
        if limit is not None:
            rng = np.random.default_rng(123 if split == 'dev' else 456)
            idx = rng.permutation(len(self.items))[:limit]
            self.items = [self.items[i] for i in idx]

    def __len__(self):
        return len(self.items)

    def __getitem__(self, i):
        img_i, box_i = self.items[i]
        at, h, w, _ = self.index[img_i]
        img = self.pixels[at : at + h * w].reshape(h, w)
        return crop_eye_sample(img, self.boxes[box_i], self.eyes[box_i], self.context, self.train, self.force_turn)


def eye_batches(ds, size, shuffle=False, threads=8):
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


def eye_loss(pred, tgt):
    """pred: (N, 8), tgt: (N, 7) [ex1, ey1, ex2, ey2, flag, vis1, vis2]."""
    w = torch.where(tgt[:, 4] == 0, 1.0, 0.3)
    v1, v2 = tgt[:, 5], tgt[:, 6]
    d1 = F.smooth_l1_loss(pred[:, 0:2], tgt[:, 0:2], beta=0.03, reduction='none').mean(-1)
    d2 = F.smooth_l1_loss(pred[:, 2:4], tgt[:, 2:4], beta=0.03, reduction='none').mean(-1)
    loc = ((d1 * w * v1).sum() + (d2 * w * v2).sum()) / ((w * v1).sum() + (w * v2).sum()).clamp(min=1.0)
    vt1 = torch.where(tgt[:, 4] == 0, v1, 0.5 * v1)
    vt2 = torch.where(tgt[:, 4] == 0, v2, 0.5 * v2)
    vis = (
        F.binary_cross_entropy_with_logits(pred[:, 4], vt1) + F.binary_cross_entropy_with_logits(pred[:, 5], vt2)
    ) * 0.1
    return loc + vis


@torch.no_grad()
def evaluate_eye(model, ds, device, context=CONTEXT):
    model.eval()
    preds, tgts, sides = [], [], []
    is_quant = next(iter(model.layers.values())).quant
    for crops, tgt, side in eye_batches(ds, 512):
        x = nv.to_input_eye(torch.from_numpy(crops).to(device).float())
        with torch.autocast(device.type, torch.bfloat16, enabled=device.type == 'cuda' and not is_quant):
            out = model(x)
        preds.append(out.float().cpu().numpy())
        tgts.append(tgt)
        sides.append(side)
    preds = np.concatenate(preds, 0)
    tgts = np.concatenate(tgts, 0)
    sides = np.concatenate(sides, 0)

    # Convert crop-relative error into % of face side (multiply by context)
    e1 = np.hypot(preds[:, 0] - tgts[:, 0], preds[:, 1] - tgts[:, 1]) * context * 100.0
    e2 = np.hypot(preds[:, 2] - tgts[:, 2], preds[:, 3] - tgts[:, 3]) * context * 100.0
    clear = (tgts[:, 4] == 0) & (tgts[:, 5] > 0.5) & (tgts[:, 6] > 0.5)
    hard = (tgts[:, 4] == 1) & (tgts[:, 5] > 0.5) & (tgts[:, 6] > 0.5)

    def stats(mask):
        if not mask.any():
            return dict(med=0.0, w5=0.0, w10=0.0, n=0)
        e = np.concatenate([e1[mask], e2[mask]])
        return dict(
            med=float(np.median(e)), w5=float((e <= 5.0).mean()), w10=float((e <= 10.0).mean()), n=int(mask.sum())
        )

    res = dict(clear=stats(clear), hard=stats(hard))
    for lo, hi in ((20, 40), (40, 80), (80, 999)):
        res[f'clear_{lo}'] = stats(clear & (sides >= lo) & (sides < hi))
    return res


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--config', choices=nv.EYE_CONFIGS, default='e16')
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--epochs', type=int, default=60)
    p.add_argument('--qat-epochs', type=int, default=10)
    p.add_argument('--batch', type=int, default=256)
    p.add_argument('--lr', type=float, default=6e-3)
    p.add_argument('--context', type=float, default=CONTEXT)
    p.add_argument('--threads', type=int, default=8)
    p.add_argument('--save-every', type=int, default=10)
    p.add_argument('--resume', action='store_true')
    p.add_argument('--limit', type=int)
    a = p.parse_args()

    a.out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(1)
    torch.backends.cudnn.benchmark = True
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')

    train_ds = EyeDataset('train', True, a.limit, a.context)
    dev_ds = EyeDataset('dev', False, min(a.limit, 2048) if a.limit else None, a.context)
    rounds = max(len(train_ds) // a.batch, 1)

    model = nv.EyeNet(a.config, rep=True).to(device)
    macs, est_ms = model.cost()
    print(
        f'EyeNet {a.config}: {macs:.2f} M MACs, ~{est_ms:.1f} ms SMLAD, '
        f'{len(train_ds)} train / {len(dev_ds)} dev crops, device={device}',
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
            best_file = a.out / ('best.pt' if phase == 'float' else 'qat.pt')
            if best_file.exists():
                kept.load_state_dict(torch.load(best_file, map_location=device, weights_only=True)['state'])
            print(f'Resumed {phase} from epoch {start_ep} (best med={best_med:.2f}%)', flush=True)

        is_quant = phase == 'quantized'
        for epoch in range(start_ep, epochs + 1):
            net_m.train()
            t0 = time.time()
            tot_loss = 0.0
            for crops, tgt, _ in eye_batches(train_ds, a.batch, True, a.threads):
                crops = torch.from_numpy(crops).to(device).float()
                tgt = torch.from_numpy(tgt).to(device)
                seen = camera_look(crops, 0.5)
                x = nv.to_input_eye(seen)
                with torch.autocast(device.type, torch.bfloat16, enabled=device.type == 'cuda' and not is_quant):
                    out = net_m(x)
                loss = eye_loss(out.float(), tgt)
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
                ev = evaluate_eye(mean, dev_ds, device, a.context)
                med = ev['clear']['med']
                row.update(
                    clear_med=round(med, 2),
                    clear_w5=round(ev['clear']['w5'], 4),
                    clear_w10=round(ev['clear']['w10'], 4),
                    hard_med=round(ev['hard']['med'], 2),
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
        best_float = float(
            torch.load(a.out / 'best.pt', map_location='cpu', weights_only=True)['result']['clear']['med']
        )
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
        best_float_clear_med=round(best_float, 3),
        best_qat_clear_med=round(best_q, 3),
    )
    (a.out / 'result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(f'Done EyeNet: float clear median err {best_float:.2f}%, QAT clear median err {best_q:.2f}%', flush=True)


if __name__ == '__main__':
    main()
