# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train FaceNetV2 (stride 8/16/32, signed residuals, RepDW, joint face+eye) on WIDER FACE.

  python research/detect/face/train_v2.py --config v2_5m --out research/detect/face/runs/v2_5m
  python research/detect/face/train_v2.py --config v2_5m --out ... --resume
  python research/detect/face/train_v2.py --check-data

Key upgrades over v1 train.py:
  - SCRFD Sample Redistribution (50% small 16..45 px crops, 50% 40..220 px crops).
  - Dynamic SimOTA label assignment across strides 8 / 16 / 32.
  - EIoU box regression loss (YuNet's localization upgrade over GIoU).
  - Joint eye regression + per-eye visibility loss from RetinaFace labels (non-commercial).
  - On-the-fly GPU YuNetTeacher (MIT) distillation: response score, box EIoU, eye
    landmarks (where GT lacks clear eyes), and CWD feature distillation on (p3, p4, p5).
  - Full --resume support for Google Colab disconnects.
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
from PIL import Image

import net_v2 as nv
from data import CACHE, DEV, H, MAX_BOXES, MIN_FACE, W
from train import camera_look, score_detections
from yunet_teacher import YuNetTeacher

SCALE_BANDS = (
    (0.0, 64.0),  # stride 8
    (20.0, 140.0),  # stride 16
    (48.0, 1000.0),  # stride 32
)


def load_v2(path, device='cpu'):
    saved = torch.load(path, map_location=device, weights_only=True)
    rep = saved.get('rep', any('.rbr_' in k for k in saved['state']))
    model = nv.FaceNetV2(saved['config'], rep=rep)
    if not any('.bn.' in k for k in saved['state']):
        model.fuse()
    model.load_state_dict(saved['state'])
    return model.to(device).eval()


class WiderV2:
    """WIDER FACE + aligned RetinaFace eye landmarks with SCRFD Sample Redistribution."""

    def __init__(self, split, train, limit=None, turn=0.20, hard=None, share=0.5, small_prob=0.5):
        name = 'val' if split == 'val' else 'train'
        z = np.load(CACHE / f'{name}.npz')
        self.index = z['index']
        self.train = train
        self.turn = turn
        self.small_prob = small_prob
        self.pixels = np.memmap(CACHE / f'{name}.gray', np.uint8, 'r')
        cuts = np.cumsum(self.index[:, 3])[:-1]
        self.boxes = np.split(z['boxes'], cuts)

        eyes_path = CACHE / 'eyes-train.npz'
        if name == 'train' and eyes_path.exists():
            ez = np.load(eyes_path)['eyes']
            assert len(ez) == len(z['boxes']), 'eyes-train.npz length mismatch vs train.npz'
            self.eyes = np.split(ez, cuts)
        else:
            self.eyes = [np.full((len(b), 5), -1.0, np.float32) for b in self.boxes]

        self.pick = np.arange(len(self.index))
        if name == 'train':
            order = np.random.default_rng(2026).permutation(len(self.index))
            self.pick = np.sort(order[:DEV] if split == 'dev' else order[DEV:])
        self.pick = self.pick[:limit]

        self.spots = None
        if hard is not None:
            hz = np.load(hard)
            m = np.isin(hz['image'], self.pick)
            self.where, self.spots = hz['image'][m], hz['spot'][m]
            for i, (x, y, s) in zip(hz['missed_image'], hz['missed'][:, :3]):
                self.boxes[i] = np.concatenate([self.boxes[i], [[x - s / 2, y - s / 2, s, s, 1]]], 0).astype(np.float32)
                self.eyes[i] = np.concatenate([self.eyes[i], [[-1, -1, -1, -1, -1]]], 0).astype(np.float32)
            self.plain = len(self.pick)
            self.extra = int(len(self.pick) * share)

    def __len__(self):
        return len(self.pick) if self.spots is None else self.plain + self.extra

    @staticmethod
    def view(img, boxes, eyes, x, y, scale, fw, fh, fill):
        h, w = img.shape
        x0, y0 = max(x, 0.0), max(y, 0.0)
        x1, y1 = min(x + fw / scale, float(w)), min(y + fh / scale, float(h))
        frame = np.full((fh, fw), fill, np.uint8)
        if x1 - x0 > 1 and y1 - y0 > 1:
            left, top = round((x0 - x) * scale), round((y0 - y) * scale)
            right, bottom = min(round((x1 - x) * scale), fw), min(round((y1 - y) * scale), fh)
            cx, cy = int(x0), int(y0)
            part = Image.fromarray(np.asarray(img[cy : int(np.ceil(y1)), cx : int(np.ceil(x1))]))
            frame[top:bottom, left:right] = np.asarray(
                part.resize(
                    (right - left, bottom - top), Image.Resampling.BILINEAR, (x0 - cx, y0 - cy, x1 - cx, y1 - cy)
                )
            )
        b = np.concatenate([boxes[:, :2], boxes[:, :2] + boxes[:, 2:4]], 1)
        b = (b - [x, y, x, y]) * scale
        centre = (b[:, :2] + b[:, 2:]) * 0.5
        inside = ((centre > 0) & (centre < [fw, fh])).all(1)
        touching = (b[:, 2] > 0) & (b[:, 3] > 0) & (b[:, 0] < fw) & (b[:, 1] < fh)
        flag = np.where(inside, boxes[:, 4], 1.0)
        b = np.clip(b, 0, [fw, fh, fw, fh])
        b_out = np.concatenate([b, flag[:, None]], 1).astype(np.float32)[touching]

        ey = eyes[touching].copy().astype(np.float32)
        if len(ey):
            has = ey[:, 4] >= 0
            e1 = (ey[:, 0:2] - [x, y]) * scale
            e2 = (ey[:, 2:4] - [x, y]) * scale
            v1 = has & (e1[:, 0] >= 0) & (e1[:, 0] < fw) & (e1[:, 1] >= 0) & (e1[:, 1] < fh)
            v2 = has & (e2[:, 0] >= 0) & (e2[:, 0] < fw) & (e2[:, 1] >= 0) & (e2[:, 1] < fh)
            ey_out = np.full((len(ey), 7), -1.0, np.float32)
            ey_out[:, 0:2] = np.where(has[:, None], e1, -1.0)
            ey_out[:, 2:4] = np.where(has[:, None], e2, -1.0)
            ey_out[:, 4] = ey[:, 4]
            ey_out[:, 5] = v1.astype(np.float32)
            ey_out[:, 6] = v2.astype(np.float32)
        else:
            ey_out = np.zeros((0, 7), np.float32)
        return frame, b_out, ey_out

    def fit(self, img, boxes, eyes):
        h, w = img.shape
        scale = min(W / w, H / h)
        return self.view(img, boxes, eyes, (w - W / scale) * 0.5, (h - H / scale) * 0.5, scale, W, H, 110)

    def crop(self, img, boxes, eyes, spot=None):
        rng = np.random.default_rng()
        h, w = img.shape
        turn = rng.random() < self.turn
        fw, fh = (H, W) if turn else (W, H)
        good = boxes[(boxes[:, 4] == 0) & (np.minimum(boxes[:, 2], boxes[:, 3]) >= 8)]
        whole = min(fw / w, fh / h)
        if spot is not None:
            scale = spot[3] / spot[2] * np.exp(rng.uniform(-0.35, 0.35))
            x = spot[0] - rng.uniform(0.1, 0.9) * fw / scale
            y = spot[1] - rng.uniform(0.1, 0.9) * fh / scale
        elif len(good) and rng.random() < 0.85:
            f = good[rng.integers(len(good))]
            size = np.sqrt(f[2] * f[3])
            # SCRFD Sample Redistribution: bias 50% of face crops toward small 16..45 px faces
            if rng.random() < self.small_prob:
                target = np.exp(rng.uniform(np.log(16.0), np.log(45.0)))
            else:
                target = np.exp(rng.uniform(np.log(40.0), np.log(220.0)))
            scale = np.clip(target / size, whole * 0.7, max(2.2, whole))
            x = f[0] + f[2] * 0.5 - rng.uniform(0.1, 0.9) * fw / scale
            y = f[1] + f[3] * 0.5 - rng.uniform(0.1, 0.9) * fh / scale
        else:
            scale = whole * np.exp(rng.uniform(np.log(0.8), np.log(3.0)))
            x = rng.uniform(0.0, 1.0) * (w - fw / scale)
            y = rng.uniform(0.0, 1.0) * (h - fh / scale)
        frame, b, ey = self.view(img, boxes, eyes, x, y, scale, fw, fh, int(rng.integers(0, 256)))
        if turn and len(b):
            if rng.random() < 0.5:
                # 90 deg CCW: (px, py) -> (py, fw - px)
                frame = np.rot90(frame)
                b = np.stack([b[:, 1], fw - b[:, 2], b[:, 3], fw - b[:, 0], b[:, 4]], 1)
                e1 = np.stack([ey[:, 1], fw - ey[:, 0]], 1)
                e2 = np.stack([ey[:, 3], fw - ey[:, 2]], 1)
            else:
                # 90 deg CW: (px, py) -> (fh - py, px)
                frame = np.rot90(frame, -1)
                b = np.stack([fh - b[:, 3], b[:, 0], fh - b[:, 1], b[:, 2], b[:, 4]], 1)
                e1 = np.stack([fh - ey[:, 1], ey[:, 0]], 1)
                e2 = np.stack([fh - ey[:, 3], ey[:, 2]], 1)
            has = ey[:, 4] >= 0
            ey[:, 0:2] = np.where(has[:, None], e1, -1.0)
            ey[:, 2:4] = np.where(has[:, None], e2, -1.0)
        elif turn:
            frame = np.rot90(frame, 1 if rng.random() < 0.5 else -1)
        if rng.random() < 0.5:
            frame = frame[:, ::-1]
            if len(b):
                b = np.stack([W - b[:, 2], b[:, 1], W - b[:, 0], b[:, 3], b[:, 4]], 1)
                has = ey[:, 4] >= 0
                ex1 = np.where(has, W - ey[:, 2], -1.0)
                ey1 = np.where(has, ey[:, 3], -1.0)
                ex2 = np.where(has, W - ey[:, 0], -1.0)
                ey2 = np.where(has, ey[:, 1], -1.0)
                v1, v2 = ey[:, 6].copy(), ey[:, 5].copy()
                ey[:, 0], ey[:, 1], ey[:, 2], ey[:, 3] = ex1, ey1, ex2, ey2
                ey[:, 5], ey[:, 6] = v1, v2
        return np.ascontiguousarray(frame), b.astype(np.float32), ey.astype(np.float32)

    def __getitem__(self, i):
        spot = None
        if self.spots is not None and i >= self.plain:
            k = np.random.default_rng().integers(len(self.spots))
            i, spot = self.where[k], self.spots[k]
        else:
            i = self.pick[i]
        at, h, w, _ = self.index[i]
        img = self.pixels[at : at + h * w].reshape(h, w)
        boxes, eyes = self.boxes[i], self.eyes[i]
        if self.train:
            frame, boxes, eyes = self.crop(img, boxes, eyes, spot)
        else:
            frame, boxes, eyes = self.fit(img, boxes, eyes)
        size = np.sqrt(np.maximum(boxes[:, 2] - boxes[:, 0], 0) * np.maximum(boxes[:, 3] - boxes[:, 1], 0))
        boxes[size < MIN_FACE, 4] = 1.0
        order = np.lexsort((-size, boxes[:, 4]))[:MAX_BOXES]
        boxes, eyes = boxes[order], eyes[order]
        b_out = np.zeros((MAX_BOXES, 5), np.float32)
        b_out[:, 4] = -1.0
        b_out[: len(boxes)] = boxes
        e_out = np.full((MAX_BOXES, 7), -1.0, np.float32)
        e_out[: len(eyes)] = eyes
        return frame, b_out, e_out


def batches_v2(dataset, size, shuffle=False, threads=8):
    from concurrent.futures import ThreadPoolExecutor
    from data import _ahead

    order = np.random.default_rng().permutation(len(dataset)) if shuffle else np.arange(len(dataset))
    groups = [order[i : i + size] for i in range(0, len(order), size)]
    if shuffle and len(groups[-1]) < size:
        groups.pop()

    def load(group):
        rows = [dataset[i] for i in group]
        return (
            np.stack([r[0] for r in rows]),
            np.stack([r[1] for r in rows]),
            np.stack([r[2] for r in rows]),
        )

    with ThreadPoolExecutor(threads) as pool:
        yield from _ahead(pool, load, groups, 2 * threads)


def check_data_transforms():
    """Verify eyes remain inside transformed boxes under crop, 90-deg rotate, and hflip."""
    ds = WiderV2('train', True, turn=0.8, small_prob=0.5)
    total = inside = 0
    for i in range(300):
        _, boxes, eyes = ds[i]
        m = (boxes[:, 4] == 0) & (eyes[:, 4] == 0) & (eyes[:, 5] > 0.5) & (eyes[:, 6] > 0.5)
        for b, e in zip(boxes[m], eyes[m]):
            bw, bh = b[2] - b[0], b[3] - b[1]
            tol = 0.08 * max(bw, bh) + 2.0
            ok1 = (b[0] - tol <= e[0] <= b[2] + tol) and (b[1] - tol <= e[1] <= b[3] + tol)
            ok2 = (b[0] - tol <= e[2] <= b[2] + tol) and (b[1] - tol <= e[3] <= b[3] + tol)
            inside += int(ok1 and ok2)
            total += 1
    pct = inside / max(total, 1)
    print(f'Transform check: {inside}/{total} ({pct:.2%}) valid eyes inside boxes (turn=0.8 + hflip)')
    assert total > 50 and pct > 0.98, f'Broken eye coordinate transform: {inside}/{total}'


@torch.no_grad()
def simota_assign(pred_boxes, pred_logits, centres, strides, gts):
    """Fully vectorized GPU SimOTA dynamic assignment across all 3 scales.

    pred_boxes:  (N, A, 4) detached float
    pred_logits: (N, A) detached float
    centres:     (A, 2)
    strides:     (A,)
    gts:         (N, G, 5)
    Returns (gt_idx (N, A) long in [-1, G-1], ignored (N, A) bool).
    """
    n, a, _ = pred_boxes.shape
    g = gts.shape[1]
    gb = gts[..., :4]
    gf = gts[..., 4]
    real = gf == 0
    ig = gf == 1
    side = ((gb[..., 2] - gb[..., 0]) * (gb[..., 3] - gb[..., 1])).clamp(min=0.0).sqrt()
    mid = (gb[..., :2] + gb[..., 2:]) * 0.5

    c = centres[None, :, None, :]  # (1, A, 1, 2)
    st = strides[None, :, None]  # (1, A, 1)
    in_box = ((c >= gb[:, None, :, :2]) & (c <= gb[:, None, :, 2:])).all(-1)
    in_rad = (c - mid[:, None, :, :]).abs().amax(-1) <= (2.0 * st)
    s_exp = side[:, None, :]
    scale_ok = (
        ((st == 8) & (s_exp <= 64.0))
        | ((st == 16) & (s_exp >= 20.0) & (s_exp <= 140.0))
        | ((st == 32) & (s_exp >= 48.0))
    )
    raw_cand = (in_box | in_rad) & real[:, None, :]
    cand = raw_cand & scale_ok
    empty = (~cand.any(1)) & real
    cand = torch.where(empty[:, None, :], raw_cand, cand)

    # Ignore cells inside ignored faces or real GT interiors (positives cleared below)
    ignored = (in_box & (ig | real)[:, None, :]).any(2)

    iou, eiou_loss = nv.iou_eiou(pred_boxes[:, :, None, :], gb[:, None, :, :])
    cls_cost = F.binary_cross_entropy_with_logits(
        pred_logits[:, :, None].expand(n, a, g),
        iou.clamp(0.0, 1.0),
        reduction='none',
    )
    cost = cls_cost + 3.0 * eiou_loss + (~cand).float() * 1e5

    # Dynamic-k selection per GT without Python loops
    top_vals, _ = torch.topk(iou * cand.float(), k=min(10, a), dim=1)
    dyn_k = top_vals.sum(1).round().long().clamp(1, min(6, a))  # (N, G)
    # Only top-6 lowest cost anchors per GT can possibly be selected
    max_k = min(6, a)
    _, topk_idx = torch.topk(-cost, k=max_k, dim=1)  # (N, max_k, G)
    k_range = torch.arange(max_k, device=cost.device)[None, :, None]
    sel_valid = k_range < dyn_k[:, None, :]
    matching = torch.zeros_like(cand)
    matching.scatter_(1, topk_idx, sel_valid)
    matching = matching & cand

    # Resolve multi-GT collisions by lowest cost
    _, best_g = (cost + (~matching).float() * 1e6).min(2)
    chosen = matching.any(2)
    gt_idx = torch.where(chosen, best_g, torch.full_like(best_g, -1))
    ignored = ignored & (~chosen)
    return gt_idx, ignored


class CWDAdapters(nn.Module):
    """Training-only 1x1 adapters mapping student neck channels -> YuNet's 64 channels."""

    def __init__(self, student):
        super().__init__()
        self.adapters = nn.ModuleList(
            [nn.Conv2d(student.layers[h].conv.in_channels, 64, 1, bias=False) for h in student.head_names]
        )

    def forward(self, feats):
        return [a(f.float()) for a, f in zip(self.adapters, feats)]


def cwd_loss(student_feats, teacher_feats, tau=4.0):
    """Channel-Wise Distillation: spatial softmax KL divergence per channel."""
    total = 0.0
    for s, t in zip(student_feats, teacher_feats):
        n, c, h, w = t.shape
        sf = s.float().flatten(2) / tau
        tf = t.float().flatten(2) / tau
        p_t = F.softmax(tf, dim=-1)
        log_p_s = F.log_softmax(sf, dim=-1)
        total = total + F.kl_div(log_p_s, p_t, reduction='sum') * (tau * tau) / (n * c)
    return total / len(teacher_feats)


def compute_losses(
    outs,
    feats,
    gts,
    gt_eyes,
    teacher_out=None,
    adapters=None,
    box_weight=2.0,
    eye_weight=2.0,
    bg_weight=1.2,
    distill_weight=1.0,
    cwd_weight=0.5,
):
    device = outs[0].device
    pred_bx_l, pred_ey_l, pred_lg_l, pred_ev_l = [], [], [], []
    centres_l, strides_l = [], []
    for o, s in zip(outs, nv.STRIDES):
        bx, ey, lg, ev = nv.decode_head(o, s)
        pred_bx_l.append(bx.flatten(1, 2))
        pred_ey_l.append(ey.flatten(1, 2))
        pred_lg_l.append(lg.flatten(1))
        pred_ev_l.append(ev.flatten(1, 2))
        g = nv.grid(o.shape[2:], s, device).flatten(0, 1)
        centres_l.append(g)
        strides_l.append(torch.full((g.shape[0],), float(s), device=device))

    pred_bx = torch.cat(pred_bx_l, 1)
    pred_ey = torch.cat(pred_ey_l, 1)
    pred_lg = torch.cat(pred_lg_l, 1)
    pred_ev = torch.cat(pred_ev_l, 1)
    centres = torch.cat(centres_l, 0)
    strides = torch.cat(strides_l, 0)

    gt_idx, ignored = simota_assign(pred_bx.detach(), pred_lg.detach(), centres, strides, gts)
    pos = gt_idx >= 0
    target = torch.zeros_like(pred_lg)
    box_loss = pred_lg.new_tensor(0.0)
    eye_loc_loss = pred_lg.new_tensor(0.0)
    eye_vis_loss = pred_lg.new_tensor(0.0)
    n_pos = int(pos.sum())

    if n_pos > 0:
        bn, an = pos.nonzero(as_tuple=True)
        gi = gt_idx[bn, an]
        gb = gts[bn, gi, :4]
        iou, eiou_l = nv.iou_eiou(pred_bx[bn, an], gb)
        box_loss = eiou_l.sum()
        target[bn, an] = iou.detach().clamp(0.1, 1.0)

        # Joint eye supervision on matched positives with RetinaFace labels
        ge = gt_eyes[bn, gi]  # (P, 7): ex1, ey1, ex2, ey2, flag, vis1, vis2
        side = ((gb[:, 2] - gb[:, 0]) * (gb[:, 3] - gb[:, 1])).clamp(min=4.0).sqrt()
        has_eye = ge[:, 4] >= 0
        if has_eye.any():
            e_w = torch.where(ge[:, 4] == 0, 1.0, 0.3) * has_eye.float()
            v1 = ge[:, 5].clamp(0.0, 1.0)
            v2 = ge[:, 6].clamp(0.0, 1.0)
            d1 = F.smooth_l1_loss(
                pred_ey[bn, an, 0:2] / side[:, None], ge[:, 0:2] / side[:, None], beta=0.05, reduction='none'
            ).mean(-1)
            d2 = F.smooth_l1_loss(
                pred_ey[bn, an, 2:4] / side[:, None], ge[:, 2:4] / side[:, None], beta=0.05, reduction='none'
            ).mean(-1)
            w_loc = (e_w * v1).sum() + (e_w * v2).sum()
            if w_loc > 0:
                eye_loc_loss = ((d1 * e_w * v1).sum() + (d2 * e_w * v2).sum()) / w_loc * n_pos
            vt1 = torch.where(ge[:, 4] == 0, v1, 0.5 * v1)
            vt2 = torch.where(ge[:, 4] == 0, v2, 0.5 * v2)
            vl = F.binary_cross_entropy_with_logits(
                pred_ev[bn, an, 0], vt1, reduction='none'
            ) + F.binary_cross_entropy_with_logits(pred_ev[bn, an, 1], vt2, reduction='none')
            eye_vis_loss = (vl * has_eye.float()).sum() / has_eye.float().sum().clamp(min=1.0) * 0.25 * n_pos

    p = pred_lg.sigmoid()
    cls_w = torch.where(pos, (target - p.detach()).abs() + 0.25, bg_weight * (p.detach() ** 2))
    cls_w = cls_w * (pos | ~ignored).float()
    cls_loss = (F.binary_cross_entropy_with_logits(pred_lg, target, reduction='none') * cls_w).sum()

    denom = max(n_pos, 1)
    total = (2.0 * cls_loss + box_weight * box_loss + eye_weight * (eye_loc_loss + eye_vis_loss)) / denom

    d_cls = d_box = d_eye = d_cwd = 0.0
    if teacher_out is not None and distill_weight > 0:
        t_sc = torch.cat([v.flatten(1) for v in teacher_out['score']], 1).float()
        t_bx = torch.cat([v.flatten(1, 2) for v in teacher_out['boxes']], 1).float()
        t_ey = torch.cat([v.flatten(1, 2) for v in teacher_out['eyes']], 1).float()

        # Distrust teacher where it fires strongly on clean background away from all GT/ignored faces
        trust = (pos | ignored | (t_sc < 0.25)).float()
        d_cls = (
            2.0
            * (
                F.binary_cross_entropy_with_logits(pred_lg, t_sc, reduction='none') * (t_sc - p.detach()).abs() * trust
            ).sum()
        )
        sure = t_sc * (t_sc > 0.25).float() * trust
        _, t_eiou = nv.iou_eiou(pred_bx, t_bx)
        d_box = 1.5 * (t_eiou * sure).sum()
        d_w = sure.sum().clamp(min=1.0)

        # Eye distillation from YuNet where confident and GT lacks clear human eyes
        gt_clear_eye = torch.zeros_like(pos)
        if n_pos > 0:
            bn, an = pos.nonzero(as_tuple=True)
            gt_clear_eye[bn, an] = gt_eyes[bn, gt_idx[bn, an], 4] == 0
        e_mask = (t_sc > 0.45) & trust.bool() & (~gt_clear_eye)
        if e_mask.any():
            ts = ((t_bx[e_mask, 2] - t_bx[e_mask, 0]) * (t_bx[e_mask, 3] - t_bx[e_mask, 1])).clamp(min=8.0).sqrt()
            ed = F.smooth_l1_loss(
                pred_ey[e_mask] / ts[:, None], t_ey[e_mask] / ts[:, None], beta=0.05, reduction='none'
            ).mean(-1)
            d_eye = 0.5 * (ed * t_sc[e_mask]).sum() / t_sc[e_mask].sum().clamp(min=1.0) * d_w

        dist = (d_cls + d_box + d_eye) / d_w
        if adapters is not None and cwd_weight > 0:
            d_cwd = cwd_loss(adapters(feats), teacher_out['feats'])
            dist = dist + cwd_weight * d_cwd
        total = total + distill_weight * dist

    return total, dict(
        cls=float(cls_loss.detach() / denom),
        box=float(box_loss.detach() / denom),
        eye=float((eye_loc_loss + eye_vis_loss).detach() / denom),
        cwd=float(d_cwd) if isinstance(d_cwd, float) else float(d_cwd.detach()),
    )


@torch.no_grad()
def evaluate_v2(model, dataset, device):
    """Evaluate face detection + eye localization on `dev` (or face-only on `val`)."""
    model.eval()
    dets, truths, eyes_gt = [], [], []
    is_quant = next(iter(model.layers.values())).quant
    for frames, gts, g_eyes in batches_v2(dataset, 64):
        x = nv.to_input_face(torch.from_numpy(frames).to(device).float())
        with torch.autocast(device.type, torch.bfloat16, enabled=device.type == 'cuda' and not is_quant):
            outs = model(x)
        dets += nv.detect_v2(outs)
        truths += list(gts)
        eyes_gt += list(g_eyes)
    res = score_detections([d[:, :5] for d in dets], truths)

    # Eye error on matched faces with clear human labels (flag == 0)
    errs = []
    for d, t, e in zip(dets, truths, eyes_gt):
        m = (t[:, 4] == 0) & (e[:, 4] == 0) & (e[:, 5] > 0.5) & (e[:, 6] > 0.5)
        if not m.any() or len(d) == 0:
            continue
        tb, te = t[m, :4], e[m, :4]
        side = np.sqrt(np.maximum((tb[:, 2] - tb[:, 0]) * (tb[:, 3] - tb[:, 1]), 1.0))
        keep_m = side >= 20.0
        tb, te, side = tb[keep_m], te[keep_m], side[keep_m]
        for k in range(len(tb)):
            bx = d[:, :4]
            iw = np.clip(np.minimum(bx[:, 2], tb[k, 2]) - np.maximum(bx[:, 0], tb[k, 0]), 0, None)
            ih = np.clip(np.minimum(bx[:, 3], tb[k, 3]) - np.maximum(bx[:, 1], tb[k, 1]), 0, None)
            inter = iw * ih
            union = (bx[:, 2] - bx[:, 0]) * (bx[:, 3] - bx[:, 1]) + side[k] ** 2 - inter + 1e-6
            ious = inter / union
            best = int(ious.argmax())
            if ious[best] >= 0.5:
                pe = d[best, 5:9]
                e1 = np.hypot(pe[0] - te[k, 0], pe[1] - te[k, 1]) / side[k]
                e2 = np.hypot(pe[2] - te[k, 2], pe[3] - te[k, 3]) / side[k]
                errs.extend((float(e1), float(e2)))
    if errs:
        ea = np.array(errs)
        res['eye_err_med'] = float(np.median(ea) * 100.0)
        res['eye_within_5'] = float((ea <= 0.05).mean())
        res['eye_within_10'] = float((ea <= 0.10).mean())
    else:
        res['eye_err_med'] = 0.0
        res['eye_within_5'] = 0.0
        res['eye_within_10'] = 0.0
    return res


def overall_v2(row):
    return (row['ap50'] + row['recall'] + row['strict']) / 3.0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--config', choices=nv.FACE_CONFIGS, default='v2_5m')
    p.add_argument('--out', type=Path)
    p.add_argument('--epochs', type=int, default=200)
    p.add_argument('--qat-epochs', type=int, default=20)
    p.add_argument('--batch', type=int, default=64)
    p.add_argument('--lr', type=float, default=6e-3)
    p.add_argument('--look', type=float, default=0.5)
    p.add_argument('--turn', type=float, default=0.20)
    p.add_argument('--small-prob', type=float, default=0.5)
    p.add_argument('--box-w', type=float, default=2.0)
    p.add_argument('--eye-w', type=float, default=2.0)
    p.add_argument('--bg-w', type=float, default=1.2)
    p.add_argument('--distill', type=float, default=1.0)
    p.add_argument('--cwd-w', type=float, default=0.5)
    p.add_argument('--no-teacher', action='store_true')
    p.add_argument('--no-rep', action='store_true')
    p.add_argument('--hard', type=Path)
    p.add_argument('--threads', type=int, default=8)
    p.add_argument('--save-every', type=int, default=10)
    p.add_argument('--resume', action='store_true')
    p.add_argument('--limit', type=int)
    p.add_argument('--check-data', action='store_true')
    a = p.parse_args()

    if a.check_data:
        check_data_transforms()
        return

    a.out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(1)
    torch.backends.cudnn.benchmark = True
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')

    train_ds = WiderV2('train', True, a.limit, a.turn, a.hard, small_prob=a.small_prob)
    dev_ds = WiderV2('dev', False, a.limit)
    rounds = max(len(train_ds) // a.batch, 1)

    teacher = None if a.no_teacher else YuNetTeacher().to(device).eval()
    model = nv.FaceNetV2(a.config, rep=not a.no_rep).to(device)
    adapters = CWDAdapters(model).to(device) if (teacher is not None and a.cwd_w > 0) else None
    macs, est_ms = model.cost()
    print(
        f'{a.config} (rep={not a.no_rep}): {macs:.2f} M MACs, ~{est_ms:.1f} ms SMLAD, '
        f'{len(train_ds)} train / {len(dev_ds)} dev images, device={device}',
        flush=True,
    )

    log_path = a.out / 'log.jsonl'
    last_path = a.out / 'last.pt'
    log = log_path.open('a', encoding='utf-8')

    def run_phase(phase, net_m, epochs, lr, decay, warm, resume_ckpt=None):
        params_w = [q for q in net_m.parameters() if q.ndim > 1]
        params_b = [q for q in net_m.parameters() if q.ndim <= 1]
        groups = [dict(params=params_w, weight_decay=0.01), dict(params=params_b, weight_decay=0.0)]
        if adapters is not None and phase == 'float':
            groups.append(dict(params=list(adapters.parameters()), weight_decay=0.01))
        opt = torch.optim.AdamW(groups, lr=lr)
        steps = max(epochs * rounds, 1)
        sched = torch.optim.lr_scheduler.LambdaLR(
            opt, lambda s: min((s + 1) / max(warm, 1), 0.02 + 0.98 * (1 + math.cos(math.pi * s / steps)) / 2)
        )
        mean = copy.deepcopy(net_m).eval()
        best_val = -9.0
        kept = copy.deepcopy(mean)
        start_ep = 1
        step = 0
        if resume_ckpt is not None and resume_ckpt.get('phase') == phase:
            net_m.load_state_dict(resume_ckpt['state'])
            mean.load_state_dict(resume_ckpt['mean'])
            opt.load_state_dict(resume_ckpt['opt'])
            sched.load_state_dict(resume_ckpt['sched'])
            if adapters is not None and resume_ckpt.get('adapters') is not None:
                adapters.load_state_dict(resume_ckpt['adapters'])
            best_val = resume_ckpt['best']
            step = resume_ckpt['step']
            start_ep = resume_ckpt['epoch'] + 1
            best_file = a.out / ('best.pt' if phase == 'float' else 'qat.pt')
            if best_file.exists():
                kept.load_state_dict(torch.load(best_file, map_location=device, weights_only=True)['state'])
            print(f'Resumed {phase} from epoch {start_ep} (best={best_val:.4f})', flush=True)

        is_quant = phase == 'quantized'
        for epoch in range(start_ep, epochs + 1):
            net_m.train()
            if adapters is not None:
                adapters.train()
            t0 = time.time()
            tot_loss = 0.0
            tot_parts = dict(cls=0.0, box=0.0, eye=0.0, cwd=0.0)
            for frames, gts, g_eyes in batches_v2(train_ds, a.batch, True, a.threads):
                frames = torch.from_numpy(frames).to(device).float()
                gts = torch.from_numpy(gts).to(device)
                g_eyes = torch.from_numpy(g_eyes).to(device)
                seen = camera_look(frames, a.look)
                x = nv.to_input_face(seen)
                with torch.autocast(device.type, torch.bfloat16, enabled=device.type == 'cuda' and not is_quant):
                    outs, feats = net_m(x, return_feats=True)
                    t_out = None
                    if teacher is not None:
                        with torch.no_grad():
                            t_out = teacher(seen)
                loss, parts = compute_losses(
                    outs,
                    feats,
                    gts,
                    g_eyes,
                    t_out,
                    adapters if phase == 'float' else None,
                    a.box_w,
                    a.eye_w,
                    a.bg_w,
                    a.distill,
                    a.cwd_w,
                )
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
                for k in tot_parts:
                    tot_parts[k] += parts[k]

            row = dict(
                phase=phase,
                epoch=epoch,
                loss=tot_loss / rounds,
                cls=tot_parts['cls'] / rounds,
                box=tot_parts['box'] / rounds,
                eye=tot_parts['eye'] / rounds,
                cwd=tot_parts['cwd'] / rounds,
                seconds=round(time.time() - t0, 1),
            )
            if epoch % 5 == 0 or epoch in (1, epochs) or is_quant:
                row.update(evaluate_v2(mean, dev_ds, device))
                row['overall'] = overall_v2(row)
                if row['overall'] > best_val:
                    best_val = row['overall']
                    kept = copy.deepcopy(mean)
                    saved = dict(
                        config=a.config, rep=(not a.no_rep) and phase == 'float', state=mean.state_dict(), result=row
                    )
                    torch.save(saved, a.out / ('best.pt' if phase == 'float' else 'qat.pt'))
            if epoch % a.save_every == 0 or epoch == epochs:
                torch.save(
                    dict(
                        phase=phase,
                        epoch=epoch,
                        step=step,
                        best=best_val,
                        config=a.config,
                        rep=(not a.no_rep) and phase == 'float',
                        state=net_m.state_dict(),
                        mean=mean.state_dict(),
                        opt=opt.state_dict(),
                        sched=sched.state_dict(),
                        adapters=adapters.state_dict() if adapters is not None else None,
                    ),
                    last_path,
                )
            print(json.dumps({k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()}), flush=True)
            log.write(json.dumps(row) + '\n')
            log.flush()
        return kept, best_val

    ckpt = torch.load(last_path, map_location=device, weights_only=False) if (a.resume and last_path.exists()) else None
    if ckpt is not None and ckpt.get('phase') == 'quantized':
        best_float_val = float(
            torch.load(a.out / 'best.pt', map_location='cpu', weights_only=True)['result']['overall']
        )
        model.fuse()
        final, q_best = run_phase('quantized', model, a.qat_epochs, a.lr * 0.05, 0.998, 100, ckpt)
    else:
        kept, best_float_val = run_phase('float', model, a.epochs, a.lr, 0.9995, 500, ckpt)
        final, q_best = kept, best_float_val
        if a.qat_epochs > 0:
            kept.train().fuse().limit(move=True)
            kept.requires_grad_(True)
            final, q_best = run_phase('quantized', kept, a.qat_epochs, a.lr * 0.05, 0.998, 100, None)

    result = dict(
        config=a.config,
        macs=round(macs, 3),
        est_smlad_ms=round(est_ms, 2),
        best_float=best_float_val,
        best_qat=q_best,
        args={k: str(v) for k, v in vars(a).items()},
    )
    (a.out / 'result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(f'Done: float overall {best_float_val:.4f}, quantized overall {q_best:.4f}', flush=True)


if __name__ == '__main__':
    main()
