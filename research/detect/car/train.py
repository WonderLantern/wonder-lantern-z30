# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train Z30TinyDet v1 (160x112) or v2 (192x128 dual-scale + Mosaic, <=80KB INT8) for Nikon Z30.

Usage:
  python research/detect/car/train.py --v2 --epochs 180 --batch 64
  python research/detect/car/train.py --v2 --smoke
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
from PIL import Image, ImageDraw
from torch.utils.data import DataLoader
from tqdm import tqdm

from dataset import CarDataset, collate_fn
from model import (IN_H, IN_W, STRIDE, Z30TinyDet, Z30TinyDetV2,
                   count_params_and_macs, decode_predictions_multi)

HERE = Path(__file__).resolve().parent


def ciou_loss(pred_boxes: torch.Tensor, gt_boxes: torch.Tensor,
              weights: torch.Tensor | None = None, eps: float = 1e-6) -> torch.Tensor:
    px1, py1, px2, py2 = pred_boxes.unbind(-1)
    gx1, gy1, gx2, gy2 = gt_boxes.unbind(-1)

    ix1, iy1 = torch.maximum(px1, gx1), torch.maximum(py1, gy1)
    ix2, iy2 = torch.minimum(px2, gx2), torch.minimum(py2, gy2)
    inter = (ix2 - ix1).clamp(min=0) * (iy2 - iy1).clamp(min=0)

    pw, ph = (px2 - px1).clamp(min=eps), (py2 - py1).clamp(min=eps)
    gw, gh = (gx2 - gx1).clamp(min=eps), (gy2 - gy1).clamp(min=eps)
    union = pw * ph + gw * gh - inter + eps
    iou = inter / union

    pcx, pcy = (px1 + px2) * 0.5, (py1 + py2) * 0.5
    gcx, gcy = (gx1 + gx2) * 0.5, (gy1 + gy2) * 0.5
    rho2 = (pcx - gcx) ** 2 + (pcy - gcy) ** 2

    cx1, cy1 = torch.minimum(px1, gx1), torch.minimum(py1, gy1)
    cx2, cy2 = torch.maximum(px2, gx2), torch.maximum(py2, gy2)
    c2 = (cx2 - cx1) ** 2 + (cy2 - cy1) ** 2 + eps

    v = (4.0 / (math.pi ** 2)) * (torch.atan(gw / gh) - torch.atan(pw / ph)) ** 2
    with torch.no_grad():
        alpha = v / (1.0 - iou + v + eps)
    ciou = iou - rho2 / c2 - alpha * v
    loss = 1.0 - ciou
    if weights is not None:
        return (loss * weights).sum() / weights.sum().clamp(min=1e-4)
    return loss.mean()


def detection_loss_level(pred: torch.Tensor, obj_t: torch.Tensor, pos_m: torch.Tensor,
                         ign_m: torch.Tensor, box_t: torch.Tensor, stride: int):
    device = pred.device
    _, _, gh, gw = pred.shape
    obj_logit = pred[:, 0].float()
    obj_prob = torch.sigmoid(obj_logit).clamp(1e-5, 1.0 - 1e-5)

    is_pos = pos_m
    is_neg = (~pos_m) & (~ign_m)

    pos_loss = -((1.0 - obj_prob) ** 2) * torch.log(obj_prob) * obj_t
    neg_weight = (1.0 - obj_t).clamp(min=0.0) ** 4
    neg_loss = -(obj_prob ** 2) * torch.log(1.0 - obj_prob) * neg_weight

    num_pos = is_pos.sum().float().clamp(min=1.0)
    loss_obj = (pos_loss[is_pos].sum() + neg_loss[is_neg].sum()) / num_pos

    if is_pos.any():
        ys, xs = torch.meshgrid(torch.arange(gh, device=device),
                                torch.arange(gw, device=device), indexing='ij')
        cx = (xs.unsqueeze(0) + torch.sigmoid(pred[:, 1].float())) * stride
        cy = (ys.unsqueeze(0) + torch.sigmoid(pred[:, 2].float())) * stride
        bw = torch.exp(pred[:, 3].float().clamp(-2.5, 4.0)) * stride
        bh = torch.exp(pred[:, 4].float().clamp(-2.5, 4.0)) * stride
        pbox = torch.stack([cx - 0.5 * bw, cy - 0.5 * bh, cx + 0.5 * bw, cy + 0.5 * bh], dim=1)
        pbox_pos = pbox.permute(0, 2, 3, 1)[is_pos]
        gbox_pos = box_t.permute(0, 2, 3, 1)[is_pos].float()
        box_w = obj_t[is_pos].float().clamp(min=0.1)
        loss_box = ciou_loss(pbox_pos, gbox_pos, weights=box_w)
    else:
        loss_box = pred.new_tensor(0.0, dtype=torch.float32)

    return loss_obj, loss_box


def detection_loss_multi(preds, targets_levels, strides):
    if isinstance(preds, torch.Tensor):
        preds = (preds,)
    tot_obj = preds[0].new_tensor(0.0, dtype=torch.float32)
    tot_box = preds[0].new_tensor(0.0, dtype=torch.float32)
    for pred, (obj_t, pos_m, ign_m, box_t), stride in zip(preds, targets_levels, strides):
        lo, lb = detection_loss_level(pred, obj_t, pos_m, ign_m, box_t, stride)
        tot_obj = tot_obj + lo
        tot_box = tot_box + lb
    total = tot_obj + 2.0 * tot_box
    return total, float(tot_obj.detach()), float(tot_box.detach())


def box_iou_np(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ix1 = np.maximum(a[:, None, 0], b[None, :, 0])
    iy1 = np.maximum(a[:, None, 1], b[None, :, 1])
    ix2 = np.minimum(a[:, None, 2], b[None, :, 2])
    iy2 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.maximum(0.0, ix2 - ix1) * np.maximum(0.0, iy2 - iy1)
    area_a = np.maximum(0.0, a[:, 2] - a[:, 0]) * np.maximum(0.0, a[:, 3] - a[:, 1])
    area_b = np.maximum(0.0, b[:, 2] - b[:, 0]) * np.maximum(0.0, b[:, 3] - b[:, 1])
    return inter / (area_a[:, None] + area_b[None, :] - inter + 1e-6)


def _save_preview_png(img_tensor: torch.Tensor, gt_boxes, dets, out_path: Path,
                      in_w: int, in_h: int, score_thr: float = 0.35, label: str = ''):
    arr = (img_tensor.detach().cpu().numpy() * 255.0).clip(0, 255).astype(np.uint8)
    im = Image.fromarray(arr, mode='L').convert('RGB').resize((in_w * 2, in_h * 2), Image.NEAREST)
    draw = ImageDraw.Draw(im)
    for g in gt_boxes:
        draw.rectangle([g[0] * 2, g[1] * 2, g[2] * 2, g[3] * 2], outline=(255, 70, 70), width=1)
    for d in dets:
        if d[4] >= score_thr:
            draw.rectangle([d[0] * 2, d[1] * 2, d[2] * 2, d[3] * 2], outline=(50, 245, 110), width=2)
            draw.text((d[0] * 2 + 2, max(0, d[1] * 2 - 10)), f'{d[4]:.2f}', fill=(50, 245, 110))
    if label:
        draw.rectangle([0, 0, len(label) * 6 + 8, 13], fill=(10, 15, 25))
        draw.text((4, 1), label, fill=(220, 235, 255))
    tmp = out_path.with_suffix('.tmp.png')
    im.save(tmp)
    try:
        tmp.replace(out_path)
    except OSError:
        pass


@torch.no_grad()
def evaluate(model: nn.Module, loader: DataLoader, device: torch.device,
             strides=(STRIDE,), in_w: int = IN_W, in_h: int = IN_H,
             score_thr: float = 0.35, iou_thr: float = 0.50,
             preview_dir: Path | None = None, preview_offset: int = 0, max_batches: int | None = None):
    model.eval()
    all_dets = []
    total_gt = 0
    tp_thr = fp_thr = fn_thr = 0
    neg_imgs = neg_fp_imgs = 0
    saved = 0
    seen_pos = 0

    if preview_dir is not None:
        preview_dir.mkdir(parents=True, exist_ok=True)

    for bidx, (imgs, _, raw_boxes) in enumerate(loader):
        if max_batches is not None and bidx >= max_batches:
            break
        pred = model(imgs.to(device, non_blocking=True))
        dets_batch = decode_predictions_multi(pred, strides=strides, in_w=in_w, in_h=in_h,
                                              score_thr=0.05, nms_iou=0.45, max_det=12)

        for i, (dets, gt) in enumerate(zip(dets_batch, raw_boxes)):
            gt_valid = gt[(gt[:, 2] - gt[:, 0] >= 6.0) & (gt[:, 3] - gt[:, 1] >= 6.0)] if len(gt) else gt
            total_gt += len(gt_valid)

            if len(gt_valid) == 0:
                neg_imgs += 1
                if any(d[4] >= score_thr for d in dets):
                    neg_fp_imgs += 1

            matched = np.zeros(len(gt_valid), dtype=bool)
            for d in dets:
                sc = d[4]
                is_tp = False
                if len(gt_valid):
                    ious = box_iou_np(np.asarray([d[:4]], dtype=np.float32), gt_valid[:, :4])[0]
                    best = int(np.argmax(ious))
                    if ious[best] >= iou_thr and not matched[best]:
                        matched[best] = True
                        is_tp = True
                all_dets.append((sc, is_tp))
                if sc >= score_thr:
                    if is_tp:
                        tp_thr += 1
                    else:
                        fp_thr += 1

            matched_thr = np.zeros(len(gt_valid), dtype=bool)
            for d in dets:
                if d[4] < score_thr or not len(gt_valid):
                    continue
                ious = box_iou_np(np.asarray([d[:4]], dtype=np.float32), gt_valid[:, :4])[0]
                best = int(np.argmax(ious))
                if ious[best] >= iou_thr and not matched_thr[best]:
                    matched_thr[best] = True
            fn_thr += int((~matched_thr).sum())

            if preview_dir is not None and len(gt_valid) > 0:
                if seen_pos >= preview_offset and saved < 12:
                    _save_preview_png(imgs[i, 0], gt_valid, dets, preview_dir / f'val_{saved:02d}.png',
                                      in_w, in_h, score_thr=score_thr, label=f'val #{seen_pos}')
                    saved += 1
                seen_pos += 1

    ap = 0.0
    if total_gt > 0 and all_dets:
        all_dets.sort(key=lambda x: -x[0])
        tps = np.cumsum([1.0 if x[1] else 0.0 for x in all_dets])
        fps = np.cumsum([0.0 if x[1] else 1.0 for x in all_dets])
        rec = tps / total_gt
        prec = tps / np.maximum(tps + fps, 1e-6)
        mrec = np.concatenate(([0.0], rec, [1.0]))
        mpre = np.concatenate(([0.0], prec, [0.0]))
        for k in range(len(mpre) - 2, -1, -1):
            mpre[k] = max(mpre[k], mpre[k + 1])
        idx = np.where(mrec[1:] != mrec[:-1])[0]
        ap = float(np.sum((mrec[idx + 1] - mrec[idx]) * mpre[idx + 1]))

    prec_thr = tp_thr / max(tp_thr + fp_thr, 1)
    rec_thr = tp_thr / max(tp_thr + fn_thr, 1)
    f1 = 2 * prec_thr * rec_thr / max(prec_thr + rec_thr, 1e-6)
    fpr = neg_fp_imgs / max(neg_imgs, 1)
    return dict(ap50=ap, prec=prec_thr, rec=rec_thr, f1=f1, neg_fpr=fpr, total_gt=total_gt)


class ModelEMA:
    def __init__(self, model: nn.Module, decay: float = 0.995):
        self.ema = copy.deepcopy(model).eval()
        self.decay = decay
        for p in self.ema.parameters():
            p.requires_grad_(False)

    @torch.no_grad()
    def update(self, model: nn.Module):
        msd = model.state_dict()
        for k, v in self.ema.state_dict().items():
            if v.dtype.is_floating_point:
                v.mul_(self.decay).add_(msd[k], alpha=1.0 - self.decay)
            else:
                v.copy_(msd[k])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--data-dir', type=Path, default=HERE / 'data')
    ap.add_argument('--train-manifest', type=Path, default=None)
    ap.add_argument('--val-manifest', type=Path, default=None)
    ap.add_argument('--out-dir', type=Path, default=HERE / 'runs' / 'car_v2')
    ap.add_argument('--v2', action='store_true', help='Use Z30TinyDetV2 (192x128, dual-scale P3+P4, Mosaic, <=80KB INT8)')
    ap.add_argument('--mosaic', type=float, default=0.5, help='Mosaic 4-in-1 probability for --v2 (default 0.5)')
    ap.add_argument('--epochs', type=int, default=180)
    ap.add_argument('--batch', type=int, default=64)
    ap.add_argument('--lr', type=float, default=3e-3)
    ap.add_argument('--width', type=float, default=1.0)
    ap.add_argument('--neg-ratio', type=float, default=1.5)
    ap.add_argument('--workers', type=int, default=4)
    ap.add_argument('--resume', type=Path, default=None)
    ap.add_argument('--status-file', type=Path, default=None)
    ap.add_argument('--smoke', action='store_true')
    args = ap.parse_args()

    def write_status(payload: dict):
        if args.status_file is None:
            return
        args.status_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = args.status_file.with_suffix('.tmp')
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')
        for _ in range(5):
            try:
                tmp.replace(args.status_file)
                return
            except PermissionError:
                time.sleep(0.02)
        try:
            args.status_file.write_text(tmp.read_text(encoding='utf-8'), encoding='utf-8')
        except OSError:
            pass

    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    print(f'Device: {device}' + (f' ({torch.cuda.get_device_name(0)})' if device.type == 'cuda' else ''))

    if args.v2:
        arch = 'v2'
        in_w, in_h, strides = Z30TinyDetV2.IN_W, Z30TinyDetV2.IN_H, Z30TinyDetV2.STRIDES
        model = Z30TinyDetV2(width=args.width).to(device)
        mosaic_prob = args.mosaic
    else:
        arch = 'v1'
        in_w, in_h, strides = IN_W, IN_H, (STRIDE,)
        model = Z30TinyDet(width=args.width).to(device)
        mosaic_prob = 0.0

    params, macs = count_params_and_macs(model, in_w=in_w, in_h=in_h)
    print(f'Z30TinyDet({arch}, width={args.width}): {params:,} params (~{params / 1024:.1f} KB INT8), '
          f'{macs / 1e6:.2f} MMACs @ {in_w}x{in_h}')

    if args.train_manifest is not None:
        train_manifest = args.train_manifest
    elif (args.data_dir / 'distill_train.jsonl').exists():
        train_manifest = args.data_dir / 'distill_train.jsonl'
    else:
        train_manifest = args.data_dir / 'train.jsonl'
    val_manifest = args.val_manifest or (args.data_dir / 'val.jsonl')
    print(f'Train manifest: {train_manifest.name} (mosaic={mosaic_prob}), Val manifest: {val_manifest.name}')

    train_ds = CarDataset(args.data_dir, train_manifest, train=True, neg_ratio=args.neg_ratio,
                          in_w=in_w, in_h=in_h, multi_scale=args.v2, mosaic_prob=mosaic_prob)
    val_ds = CarDataset(args.data_dir, val_manifest, train=False,
                        in_w=in_w, in_h=in_h, multi_scale=args.v2, mosaic_prob=0.0)
    print(f'Dataset: {len(train_ds)} train/epoch ({len(train_ds.pos_rows)} pos + {train_ds.max_neg}/{len(train_ds.neg_rows)} neg), '
          f'{len(val_ds)} val')

    workers = 0 if args.smoke else args.workers
    dl_kw = dict(num_workers=workers, pin_memory=(device.type == 'cuda'), collate_fn=collate_fn)
    if workers > 0:
        dl_kw.update(persistent_workers=True, prefetch_factor=4)
    train_loader = DataLoader(train_ds, batch_size=args.batch, shuffle=True, drop_last=not args.smoke, **dl_kw)
    val_loader = DataLoader(val_ds, batch_size=args.batch, shuffle=False, **dl_kw)

    opt = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=1e-4)
    warmup_epochs = 3 if args.epochs >= 10 else 0
    def lr_lambda(ep):
        if warmup_epochs > 0 and ep < warmup_epochs:
            return float(ep + 1) / float(warmup_epochs)
        prog = float(ep - warmup_epochs) / max(1.0, float(args.epochs - warmup_epochs))
        return 0.02 + 0.98 * 0.5 * (1.0 + math.cos(math.pi * min(1.0, prog)))
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lr_lambda=lr_lambda)
    ema = ModelEMA(model)
    start_epoch = 0
    best_ap = -1.0

    if args.resume and args.resume.exists():
        ckpt = torch.load(args.resume, map_location=device, weights_only=False)
        model.load_state_dict(ckpt['model'])
        ema.ema.load_state_dict(ckpt.get('ema', ckpt['model']))
        opt.load_state_dict(ckpt['opt'])
        start_epoch = ckpt.get('epoch', 0) + 1
        best_ap = ckpt.get('best_ap', -1.0)
        sched = torch.optim.lr_scheduler.LambdaLR(opt, lr_lambda=lr_lambda, last_epoch=start_epoch - 1)
        print(f'Resumed from {args.resume} (epoch {start_epoch}, best AP50={best_ap:.4f})')

    args.out_dir.mkdir(parents=True, exist_ok=True)
    use_amp = device.type == 'cuda'
    amp_dtype = torch.bfloat16 if (use_amp and torch.cuda.is_bf16_supported()) else torch.float16

    epochs = 1 if args.smoke else args.epochs
    history = []
    t_train0 = time.time()
    live_dir = args.out_dir / 'live_train'
    if not args.smoke:
        live_dir.mkdir(parents=True, exist_ok=True)
    live_ring = 0
    live_ver = 0
    val_ver = 0
    for epoch in range(start_epoch, epochs):
        t0 = time.time()
        # Disable Mosaic in final 15% epochs (standard YOLOX/YOLOv8 clean fine-tune)
        if args.v2 and epoch >= int(epochs * 0.85):
            train_ds.mosaic_prob = 0.0
        train_ds.reshuffle_negatives()
        model.train()
        sum_loss = sum_obj = sum_box = 0.0
        steps = 0
        total_steps = max(len(train_loader), 1)
        last_stat = 0.0
        last_live_img = 0.0
        pbar = tqdm(train_loader, desc=f'Epoch {epoch + 1}/{epochs}', leave=False)
        for imgs, targets_levels, raw_boxes in pbar:
            imgs = imgs.to(device, non_blocking=True)
            t_gpu = [tuple(x.to(device, non_blocking=True) for x in lv) for lv in targets_levels]

            opt.zero_grad(set_to_none=True)
            with torch.amp.autocast('cuda', enabled=use_amp, dtype=amp_dtype):
                pred = model(imgs)
                loss, l_obj, l_box = detection_loss_multi(pred, t_gpu, strides)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 10.0)
            opt.step()
            ema.update(model)

            sum_loss += float(loss.detach())
            sum_obj += l_obj
            sum_box += l_box
            steps += 1
            pbar.set_postfix(loss=f'{sum_loss / steps:.3f}', obj=f'{sum_obj / steps:.3f}', box=f'{sum_box / steps:.3f}')
            now = time.time()
            # Stream live augmented training samples + current model predictions to dashboard
            if not args.smoke and args.status_file and (now - last_live_img >= 1.8):
                last_live_img = now
                with torch.no_grad():
                    dets_live = decode_predictions_multi(
                        tuple(p[:8].float() for p in pred) if isinstance(pred, tuple) else pred[:8].float(),
                        strides=strides, in_w=in_w, in_h=in_h, score_thr=0.25, nms_iou=0.45, max_det=8,
                    )
                picked = [k for k in range(min(8, len(raw_boxes))) if len(raw_boxes[k]) > 0][:2]
                if not picked:
                    picked = [0]
                for k in picked:
                    _save_preview_png(
                        imgs[k, 0], raw_boxes[k], dets_live[k],
                        live_dir / f'train_{live_ring % 12:02d}.png', in_w, in_h,
                        score_thr=0.25, label=f'ep{epoch + 1} s{steps}',
                    )
                    live_ring += 1
                live_ver += 1

            if args.status_file and (now - last_stat >= 1.2 or steps == total_steps):
                last_stat = now
                ep_dt = max(now - t0, 1e-3)
                ips = (steps * args.batch) / ep_dt
                ep_eta = max(0.0, (total_steps - steps) * (ep_dt / max(steps, 1)))
                write_status(dict(
                    epoch=epoch + 1, epochs=epochs, step=steps, steps_per_epoch=total_steps,
                    phase='train', rate_ips=round(ips, 1), ep_eta_s=round(ep_eta, 1),
                    loss=round(sum_loss / steps, 4), obj_loss=round(sum_obj / steps, 4),
                    box_loss=round(sum_box / steps, 4), lr=opt.param_groups[0]['lr'],
                    best_ap50=round(max(best_ap, 0.0), 4), params=params, macs_m=round(macs / 1e6, 2),
                    train_imgs=len(train_ds), val_imgs=len(val_ds), manifest=f'{train_manifest.name} ({arch})',
                    elapsed_s=round(now - t_train0, 1), history=history,
                    live_ver=live_ver, val_ver=val_ver, finished=False,
                ))
            if args.smoke:
                break

        sched.step()
        eval_model = model if args.smoke else ema.ema
        val_off = (epoch * 12) % 300
        metrics = evaluate(eval_model, val_loader, device, strides=strides, in_w=in_w, in_h=in_h,
                           preview_dir=(args.out_dir / 'val_preview') if not args.smoke else None,
                           preview_offset=val_off,
                           max_batches=1 if args.smoke else None)
        val_ver += 1
        dt = time.time() - t0
        print(f'Epoch {epoch + 1:03d}/{epochs:03d} ({dt:4.1f}s) | '
              f'loss={sum_loss / max(steps, 1):.3f} (obj={sum_obj / max(steps, 1):.3f} box={sum_box / max(steps, 1):.3f}) | '
              f'AP50={metrics["ap50"]:.4f} P={metrics["prec"]:.3f} R={metrics["rec"]:.3f} '
              f'F1={metrics["f1"]:.3f} NegFPR={metrics["neg_fpr"]:.3f}', flush=True)

        if args.smoke:
            print('Smoke test passed!')
            return

        history.append(dict(
            epoch=epoch + 1, loss=round(sum_loss / max(steps, 1), 4),
            obj_loss=round(sum_obj / max(steps, 1), 4), box_loss=round(sum_box / max(steps, 1), 4),
            ap50=round(metrics['ap50'], 4), prec=round(metrics['prec'], 4),
            rec=round(metrics['rec'], 4), f1=round(metrics['f1'], 4),
            neg_fpr=round(metrics['neg_fpr'], 4), dt_s=round(dt, 1),
        ))
        ckpt = dict(arch=arch, epoch=epoch, width=args.width, model=model.state_dict(), ema=ema.ema.state_dict(),
                    opt=opt.state_dict(), best_ap=max(best_ap, metrics['ap50']), metrics=metrics)
        torch.save(ckpt, args.out_dir / 'last.pt')
        if metrics['ap50'] > best_ap:
            best_ap = metrics['ap50']
            torch.save(ckpt, args.out_dir / 'best.pt')
            print(f'  -> Saved new best.pt (AP50={best_ap:.4f})', flush=True)
        write_status(dict(
            epoch=epoch + 1, epochs=epochs, step=total_steps, steps_per_epoch=total_steps,
            phase='val_done', rate_ips=round(len(train_ds) / max(dt, 1e-3), 1), ep_eta_s=0.0,
            loss=round(sum_loss / max(steps, 1), 4), obj_loss=round(sum_obj / max(steps, 1), 4),
            box_loss=round(sum_box / max(steps, 1), 4), lr=opt.param_groups[0]['lr'],
            best_ap50=round(max(best_ap, 0.0), 4), params=params, macs_m=round(macs / 1e6, 2),
            train_imgs=len(train_ds), val_imgs=len(val_ds), manifest=f'{train_manifest.name} ({arch})',
            elapsed_s=round(time.time() - t_train0, 1), history=history,
            live_ver=live_ver, val_ver=val_ver, finished=(epoch + 1 == epochs),
        ))


if __name__ == '__main__':
    main()
