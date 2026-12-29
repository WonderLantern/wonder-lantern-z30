# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Train Stage-1 BirdNet (384 x 256 grayscale, stride 8/16/32, body+head+eye).

  python research/detect/bird/train_bird.py --config b4m --out research/detect/bird/runs/b4m
  python research/detect/bird/train_bird.py --config b4m --out ... --resume
  python research/detect/bird/train_bird.py --check-data

Training mix:
  - 60% single-bird crop (random scale, shift, 20% rot90, 50% hflip)
  - 20% small-bird synthetic composite (16..55 px bird pasted onto neg_train)
  - 20% pure bird-free background from neg_train

Eye supervision rule:
  Birds are predominantly seen in side profile (1 visible eye). When both eyes are
  visible, we use min-loss over visible eyes rather than averaging left and right eyes
  onto the beak, keeping predictions locked onto a real visible eye.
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

HERE = Path(__file__).resolve().parent
CACHE = HERE / 'data' / 'cache'
W, H = 384, 256
BUCKETS = ((16.0, 40.0), (40.0, 80.0), (80.0, 9999.0))


def load_bird(path, device='cpu'):
    saved = torch.load(path, map_location=device, weights_only=True)
    rep = saved.get('rep', any('.rbr_' in k for k in saved['state']))
    model = nb.BirdNet(saved['config'], rep=rep)
    if not any('.bn.' in k for k in saved['state']):
        model.fuse()
    model.load_state_dict(saved['state'])
    return model.to(device).eval()


def camera_look(frames, strength=0.5):
    """Lightweight grayscale camera/exposure/noise augmentation on GPU tensor [0, 255]."""
    if strength <= 0:
        return frames
    n = frames.shape[0]
    dev = frames.device
    x = frames.float() / 255.0
    shape = (n,) + (1,) * (x.ndim - 1)
    gamma = torch.empty(shape, device=dev).uniform_(1.0 - 0.35 * strength, 1.0 + 0.45 * strength)
    gain = torch.empty(shape, device=dev).uniform_(1.0 - 0.25 * strength, 1.0 + 0.25 * strength)
    bias = torch.empty(shape, device=dev).uniform_(-0.08 * strength, 0.08 * strength)
    x = (x.clamp(1e-4, 1.0) ** gamma) * gain + bias
    if torch.rand(1).item() < 0.5 * strength:
        sigma = torch.empty(shape, device=dev).uniform_(0.0, 0.03 * strength)
        x = x + torch.randn_like(x) * sigma
    return (x * 255.0).clamp(0.0, 255.0)


def _ahead(pool, fn, items, depth):
    queue = []
    it = iter(items)
    for _ in range(depth):
        try:
            queue.append(pool.submit(fn, next(it)))
        except StopIteration:
            break
    while queue:
        yield queue.pop(0).result()
        try:
            queue.append(pool.submit(fn, next(it)))
        except StopIteration:
            break


def _warp_gray(img, x, y, scale, fw, fh, fill):
    h, w = img.shape
    x0, y0 = max(x, 0.0), max(y, 0.0)
    x1, y1 = min(x + fw / scale, float(w)), min(y + fh / scale, float(h))
    frame = np.full((fh, fw), fill, np.uint8)
    if x1 - x0 > 1.0 and y1 - y0 > 1.0:
        left = max(int(round((x0 - x) * scale)), 0)
        top = max(int(round((y0 - y) * scale)), 0)
        right = min(int(round((x1 - x) * scale)), fw)
        bottom = min(int(round((y1 - y) * scale)), fh)
        if right > left and bottom > top:
            cx, cy = int(x0), int(y0)
            part = Image.fromarray(np.asarray(img[cy : int(np.ceil(y1)), cx : int(np.ceil(x1))]))
            frame[top:bottom, left:right] = np.asarray(
                part.resize(
                    (right - left, bottom - top), Image.Resampling.BILINEAR, (x0 - cx, y0 - cy, x1 - cx, y1 - cy)
                )
            )
    return frame


def _transform_points(box_xyxy, head, eye, x, y, scale, fw, fh):
    b = np.array(
        [
            (box_xyxy[0] - x) * scale,
            (box_xyxy[1] - y) * scale,
            (box_xyxy[2] - x) * scale,
            (box_xyxy[3] - y) * scale,
        ],
        np.float32,
    )
    hcx = (head[0] - x) * scale
    hcy = (head[1] - y) * scale
    hs = head[2] * scale
    hvis = float(head[3]) if (0.0 <= hcx < fw and 0.0 <= hcy < fh and head[3] > 0.5) else 0.0

    ex1 = (eye[0] - x) * scale if eye[2] > 0.5 else -1.0
    ey1 = (eye[1] - y) * scale if eye[2] > 0.5 else -1.0
    ev1 = 1.0 if (eye[2] > 0.5 and 0.0 <= ex1 < fw and 0.0 <= ey1 < fh) else 0.0

    ex2 = (eye[3] - x) * scale if eye[5] > 0.5 else -1.0
    ey2 = (eye[4] - y) * scale if eye[5] > 0.5 else -1.0
    ev2 = 1.0 if (eye[5] > 0.5 and 0.0 <= ex2 < fw and 0.0 <= ey2 < fh) else 0.0

    cx, cy = (b[0] + b[2]) * 0.5, (b[1] + b[3]) * 0.5
    b = np.clip(b, 0.0, [fw, fh, fw, fh])
    bw, bh = b[2] - b[0], b[3] - b[1]
    inside = (0.0 <= cx < fw) and (0.0 <= cy < fh) and (bw >= 4.0) and (bh >= 4.0)
    return (
        inside,
        b,
        np.array([hcx, hcy, hs, hvis], np.float32),
        np.array([ex1, ey1, ev1, ex2, ey2, ev2], np.float32),
    )


def _apply_rot90(frame, box, head, eye, fw, fh, ccw=True):
    if ccw:
        # (px, py) -> (py, fw - px)
        frame = np.rot90(frame)
        box = np.array([box[1], fw - box[2], box[3], fw - box[0]], np.float32)
        head = np.array([head[1], fw - head[0], head[2], head[3]], np.float32)
        e1 = (eye[1], fw - eye[0]) if eye[2] > 0.5 else (-1.0, -1.0)
        e2 = (eye[4], fw - eye[3]) if eye[5] > 0.5 else (-1.0, -1.0)
    else:
        # CW: (px, py) -> (fh - py, px)
        frame = np.rot90(frame, -1)
        box = np.array([fh - box[3], box[0], fh - box[1], box[2]], np.float32)
        head = np.array([fh - head[1], head[0], head[2], head[3]], np.float32)
        e1 = (fh - eye[1], eye[0]) if eye[2] > 0.5 else (-1.0, -1.0)
        e2 = (fh - eye[4], eye[3]) if eye[5] > 0.5 else (-1.0, -1.0)
    eye = np.array([e1[0], e1[1], eye[2], e2[0], e2[1], eye[5]], np.float32)
    return frame, box, head, eye


def _apply_hflip(frame, box, head, eye):
    frame = frame[:, ::-1]
    box = np.array([W - box[2], box[1], W - box[0], box[3]], np.float32)
    head = np.array([W - head[0], head[1], head[2], head[3]], np.float32)
    ex1 = (W - eye[3]) if eye[5] > 0.5 else -1.0
    ey1 = eye[4] if eye[5] > 0.5 else -1.0
    ev1 = eye[5]
    ex2 = (W - eye[0]) if eye[2] > 0.5 else -1.0
    ey2 = eye[1] if eye[2] > 0.5 else -1.0
    ev2 = eye[2]
    eye = np.array([ex1, ey1, ev1, ex2, ey2, ev2], np.float32)
    return frame, box, head, eye


def _feather_mask(h, w, border=3):
    yy = np.minimum(np.arange(h), np.arange(h)[::-1]).astype(np.float32)
    xx = np.minimum(np.arange(w), np.arange(w)[::-1]).astype(np.float32)
    my = np.clip((yy + 0.5) / max(border, 1), 0.0, 1.0)
    mx = np.clip((xx + 0.5) / max(border, 1), 0.0, 1.0)
    return my[:, None] * mx[None, :]


class BirdDetDataset:
    def __init__(self, split, train, limit=None, turn=0.20, cache_dir=CACHE, seed=1):
        self.train = train
        self.turn = turn
        self.cache_dir = Path(cache_dir)
        self.seed = seed

        pos_z = np.load(self.cache_dir / f'{split}.npz')
        self.pos_idx = pos_z['index']
        self.pos_boxes = pos_z['boxes']
        self.pos_heads = pos_z['heads']
        self.pos_eyes = pos_z['eyes']
        self.pos_pix = np.memmap(self.cache_dir / f'{split}.gray', np.uint8, 'r')

        neg_name = 'neg_train' if train else 'neg_val'
        neg_path = self.cache_dir / f'{neg_name}.npz'
        if neg_path.exists():
            self.neg_idx = np.load(neg_path)['index']
            self.neg_pix = np.memmap(self.cache_dir / f'{neg_name}.gray', np.uint8, 'r')
        else:
            self.neg_idx = np.zeros((0, 4), np.int64)
            self.neg_pix = None

        self.pick = np.arange(len(self.pos_idx))
        if limit is not None:
            self.pick = self.pick[: min(limit, len(self.pick))]
        self.neg_eval = (not train) and len(self.neg_idx) > 0

    def __len__(self):
        return len(self.pick)

    def _get_pos(self, i):
        at, h, w, _ = self.pos_idx[i]
        return self.pos_pix[at : at + h * w].reshape(h, w), self.pos_boxes[i], self.pos_heads[i], self.pos_eyes[i]

    def _get_neg(self, j):
        at, h, w, _ = self.neg_idx[j]
        return self.neg_pix[at : at + h * w].reshape(h, w)

    def _pack(self, valid, box, head, eye):
        # gt_box: [x1, y1, x2, y2, flag], gt_extra: [hcx, hcy, hs, hvis, ex1, ey1, ev1, ex2, ey2, ev2]
        gb = np.array([0.0, 0.0, 0.0, 0.0, -1.0], np.float32)
        ge = np.zeros(10, np.float32)
        if valid:
            gb = np.array([box[0], box[1], box[2], box[3], 0.0], np.float32)
            ge = np.concatenate([head, eye], 0).astype(np.float32)
        return gb, ge

    def _fit_pos(self, img, box, head, eye):
        h, w = img.shape
        scale = min(W / float(w), H / float(h))
        x = (w - W / scale) * 0.5
        y = (h - H / scale) * 0.5
        frame = _warp_gray(img, x, y, scale, W, H, 110)
        bxyxy = np.array([box[0], box[1], box[0] + box[2], box[1] + box[3]], np.float32)
        valid, b, hd, ey = _transform_points(bxyxy, head, eye, x, y, scale, W, H)
        gb, ge = self._pack(valid, b, hd, ey)
        return frame, gb, ge

    def _sample_single(self, img, box, head, eye, rng):
        h, w = img.shape
        turn = rng.random() < self.turn
        fw, fh = (H, W) if turn else (W, H)
        bx, by, bw, bh = box
        bxyxy = np.array([bx, by, bx + bw, by + bh], np.float32)
        bside = float(np.sqrt(max(bw * bh, 1.0)))
        whole = min(fw / float(w), fh / float(h))
        target = float(np.exp(rng.uniform(np.log(32.0), np.log(230.0))))
        scale = float(np.clip(target / bside, whole * 0.55, max(2.2, whole * 1.4)))
        x = bx + bw * 0.5 - rng.uniform(0.15, 0.85) * fw / scale
        y = by + bh * 0.5 - rng.uniform(0.15, 0.85) * fh / scale
        frame = _warp_gray(img, x, y, scale, fw, fh, int(rng.integers(0, 256)))
        valid, b, hd, ey = _transform_points(bxyxy, head, eye, x, y, scale, fw, fh)
        if turn:
            frame, b, hd, ey = _apply_rot90(frame, b, hd, ey, fw, fh, ccw=(rng.random() < 0.5))
        if rng.random() < 0.5:
            frame, b, hd, ey = _apply_hflip(frame, b, hd, ey)
        gb, ge = self._pack(valid, b, hd, ey)
        return np.ascontiguousarray(frame), gb, ge

    def _sample_bg(self, rng):
        if len(self.neg_idx) == 0:
            return np.full((H, W), int(rng.integers(0, 256)), np.uint8)
        img = self._get_neg(int(rng.integers(len(self.neg_idx))))
        h, w = img.shape
        whole = min(W / float(w), H / float(h))
        scale = whole * float(np.exp(rng.uniform(np.log(0.9), np.log(2.4))))
        max_x = max(w - W / scale, 0.0)
        max_y = max(h - H / scale, 0.0)
        x = rng.uniform(0.0, max_x) if max_x > 0 else (w - W / scale) * 0.5
        y = rng.uniform(0.0, max_y) if max_y > 0 else (h - H / scale) * 0.5
        frame = _warp_gray(img, x, y, scale, W, H, int(rng.integers(0, 256)))
        if rng.random() < 0.5:
            frame = frame[:, ::-1]
        return np.ascontiguousarray(frame)

    def _sample_composite(self, img, box, head, eye, rng):
        """Paste a small (16..55 px) bird crop onto a random neg_train background."""
        bg = self._sample_bg(rng).copy()
        h, w = img.shape
        bx, by, bw, bh = box
        pad = 0.20 * max(bw, bh)
        x0 = max(int(np.floor(bx - pad)), 0)
        y0 = max(int(np.floor(by - pad)), 0)
        x1 = min(int(np.ceil(bx + bw + pad)), w)
        y1 = min(int(np.ceil(by + bh + pad)), h)
        if x1 - x0 < 6 or y1 - y0 < 6:
            return self._sample_single(img, box, head, eye, rng)
        patch = img[y0:y1, x0:x1]
        ph, pw = patch.shape
        bside = float(np.sqrt(max(bw * bh, 1.0)))
        target = float(np.exp(rng.uniform(np.log(16.0), np.log(55.0))))
        scale = float(np.clip(target / bside, 0.08, 1.0))
        nw = max(8, min(W - 8, int(round(pw * scale))))
        nh = max(8, min(H - 8, int(round(ph * scale))))
        sx = nw / float(pw)
        sy = nh / float(ph)
        small = np.asarray(Image.fromarray(np.asarray(patch)).resize((nw, nh), Image.Resampling.BILINEAR), np.float32)

        px = int(rng.integers(0, max(W - nw + 1, 1)))
        py = int(rng.integers(0, max(H - nh + 1, 1)))
        alpha = _feather_mask(nh, nw, border=max(2, min(5, min(nw, nh) // 6)))
        dst = bg[py : py + nh, px : px + nw].astype(np.float32)
        bg[py : py + nh, px : px + nw] = np.clip(small * alpha + dst * (1.0 - alpha), 0, 255).astype(np.uint8)

        nbx0 = px + (bx - x0) * sx
        nby0 = py + (by - y0) * sy
        nbx1 = px + (bx + bw - x0) * sx
        nby1 = py + (by + bh - y0) * sy
        b = np.clip(np.array([nbx0, nby0, nbx1, nby1], np.float32), 0.0, [W, H, W, H])
        hd = np.array(
            [
                px + (head[0] - x0) * sx,
                py + (head[1] - y0) * sy,
                head[2] * float(np.sqrt(sx * sy)),
                head[3],
            ],
            np.float32,
        )
        if not (0.0 <= hd[0] < W and 0.0 <= hd[1] < H):
            hd[3] = 0.0
        ex1 = px + (eye[0] - x0) * sx if eye[2] > 0.5 else -1.0
        ey1 = py + (eye[1] - y0) * sy if eye[2] > 0.5 else -1.0
        ev1 = 1.0 if (eye[2] > 0.5 and 0.0 <= ex1 < W and 0.0 <= ey1 < H) else 0.0
        ex2 = px + (eye[3] - x0) * sx if eye[5] > 0.5 else -1.0
        ey2 = py + (eye[4] - y0) * sy if eye[5] > 0.5 else -1.0
        ev2 = 1.0 if (eye[5] > 0.5 and 0.0 <= ex2 < W and 0.0 <= ey2 < H) else 0.0
        ey = np.array([ex1, ey1, ev1, ex2, ey2, ev2], np.float32)

        if rng.random() < 0.5:
            bg, b, hd, ey = _apply_hflip(bg, b, hd, ey)
        valid = (b[2] - b[0] >= 4.0) and (b[3] - b[1] >= 4.0)
        gb, ge = self._pack(valid, b, hd, ey)
        return np.ascontiguousarray(bg), gb, ge

    def __getitem__(self, i):
        idx = int(self.pick[i])
        img, box, head, eye = self._get_pos(idx)
        if not self.train:
            return self._fit_pos(img, box, head, eye)
        rng = np.random.default_rng()
        r = rng.random()
        if r < 0.20 and len(self.neg_idx) > 0:
            bg = self._sample_bg(rng)
            gb, ge = self._pack(False, np.zeros(4, np.float32), np.zeros(4, np.float32), np.zeros(6, np.float32))
            return bg, gb, ge
        if r < 0.40 and len(self.neg_idx) > 0:
            return self._sample_composite(img, box, head, eye, rng)
        return self._sample_single(img, box, head, eye, rng)


def bird_batches(ds, size, shuffle=False, threads=8):
    order = np.random.default_rng().permutation(len(ds)) if shuffle else np.arange(len(ds))
    groups = [order[i : i + size] for i in range(0, len(order), size)]
    if shuffle and len(groups[-1]) < size:
        groups.pop()

    def load(group):
        rows = [ds[i] for i in group]
        return (
            np.stack([r[0] for r in rows]),
            np.stack([r[1] for r in rows]),
            np.stack([r[2] for r in rows]),
        )

    with ThreadPoolExecutor(threads) as pool:
        yield from _ahead(pool, load, groups, 2 * threads)


def neg_val_frames(cache_dir=CACHE, limit=None):
    neg_p = Path(cache_dir) / 'neg_val.npz'
    if not neg_p.exists():
        return []
    idx = np.load(neg_p)['index']
    pix = np.memmap(Path(cache_dir) / 'neg_val.gray', np.uint8, 'r')
    n = len(idx) if limit is None else min(limit, len(idx))
    frames = []
    for i in range(n):
        at, h, w, _ = idx[i]
        img = pix[at : at + h * w].reshape(h, w)
        scale = min(W / float(w), H / float(h))
        frames.append(_warp_gray(img, (w - W / scale) * 0.5, (h - H / scale) * 0.5, scale, W, H, 110))
    return frames


def check_data_transforms(cache_dir=CACHE):
    ds = BirdDetDataset('pos_train', True, turn=0.8, cache_dir=cache_dir)
    total = inside = head_ok = head_tot = 0
    for i in range(min(400, len(ds))):
        _, gb, ge = ds[i]
        if gb[4] != 0:
            continue
        bw, bh = gb[2] - gb[0], gb[3] - gb[1]
        tol = 0.08 * max(bw, bh) + 2.0
        if ge[3] > 0.5:
            head_tot += 1
            if (gb[0] - tol <= ge[0] <= gb[2] + tol) and (gb[1] - tol <= ge[1] <= gb[3] + tol):
                head_ok += 1
        for ex, ey, ev in ((ge[4], ge[5], ge[6]), (ge[7], ge[8], ge[9])):
            if ev > 0.5:
                total += 1
                if (gb[0] - tol <= ex <= gb[2] + tol) and (gb[1] - tol <= ey <= gb[3] + tol):
                    inside += 1
    epct = inside / max(total, 1)
    hpct = head_ok / max(head_tot, 1)
    print(
        f'Bird transform check: eyes {inside}/{total} ({epct:.2%}), heads {head_ok}/{head_tot} ({hpct:.2%}) (turn=0.8 + hflip)'
    )
    assert total > 30 and epct > 0.96, f'Eye transform check failed: {inside}/{total}'
    assert head_tot > 30 and hpct > 0.96, f'Head transform check failed: {head_ok}/{head_tot}'


@torch.no_grad()
def simota_assign(pred_boxes, pred_logits, centres, strides, gts):
    """Vectorized GPU SimOTA for single-box-per-frame bird detection."""
    n, a, _ = pred_boxes.shape
    gb = gts[:, None, :4]  # (N, 1, 4)
    real = (gts[:, 4] == 0)[:, None]  # (N, 1)
    side = ((gb[..., 2] - gb[..., 0]) * (gb[..., 3] - gb[..., 1])).clamp(min=0.0).sqrt()
    mid = (gb[..., :2] + gb[..., 2:]) * 0.5

    c = centres[None, :, :]  # (1, A, 2)
    st = strides[None, :]  # (1, A)
    in_box = ((c >= gb[:, :, :2]) & (c <= gb[:, :, 2:])).all(-1)
    in_rad = (c - mid).abs().amax(-1) <= (2.0 * st)
    scale_ok = (
        ((st == 8) & (side <= 64.0)) | ((st == 16) & (side >= 20.0) & (side <= 140.0)) | ((st == 32) & (side >= 48.0))
    )
    raw_cand = (in_box | in_rad) & real
    cand = raw_cand & scale_ok
    empty = (~cand.any(1)) & real[:, 0]
    cand = torch.where(empty[:, None], raw_cand, cand)

    iou, eiou_loss = nb.iou_eiou(pred_boxes, gb.expand(n, a, 4))
    cls_cost = F.binary_cross_entropy_with_logits(pred_logits, iou.clamp(0.0, 1.0), reduction='none')
    cost = cls_cost + 3.0 * eiou_loss + (~cand).float() * 1e5

    top_vals, _ = torch.topk(iou * cand.float(), k=min(10, a), dim=1)
    dyn_k = top_vals.sum(1).round().long().clamp(1, min(6, a))
    max_k = min(6, a)
    _, topk_idx = torch.topk(-cost, k=max_k, dim=1)
    k_range = torch.arange(max_k, device=cost.device)[None, :]
    sel = k_range < dyn_k[:, None]
    matching = torch.zeros_like(cand)
    matching.scatter_(1, topk_idx, sel)
    pos = matching & cand
    ignored = in_box & real & (~pos)
    return pos, ignored


def compute_bird_losses(outs, gts, gex, box_w=2.5, head_w=1.5, eye_w=2.0, bg_w=1.5):
    """outs: list of 3 heads; gts: (N, 5); gex: (N, 10) [hcx, hcy, hs, hvis, ex1, ey1, ev1, ex2, ey2, ev2]."""
    device = outs[0].device
    bx_l, hx_l, hs_l, ex_l, lg_l, ev_l, hv_l = [], [], [], [], [], [], []
    c_l, st_l = [], []
    for o, s in zip(outs, nb.STRIDES):
        bx, hx, h_s, ex, lg, ev, hv = nb.decode_bird_head(o, s)
        bx_l.append(bx.flatten(1, 2))
        hx_l.append(hx.flatten(1, 2))
        hs_l.append(h_s.flatten(1))
        ex_l.append(ex.flatten(1, 2))
        lg_l.append(lg.flatten(1))
        ev_l.append(ev.flatten(1))
        hv_l.append(hv.flatten(1))
        g = nb.grid(o.shape[2:], s, device).flatten(0, 1)
        c_l.append(g)
        st_l.append(torch.full((g.shape[0],), float(s), device=device))

    pred_bx = torch.cat(bx_l, 1)
    pred_hx = torch.cat(hx_l, 1)
    pred_hs = torch.cat(hs_l, 1)
    pred_ex = torch.cat(ex_l, 1)
    pred_lg = torch.cat(lg_l, 1)
    pred_ev = torch.cat(ev_l, 1)
    pred_hv = torch.cat(hv_l, 1)
    centres = torch.cat(c_l, 0)
    strides = torch.cat(st_l, 0)

    pos, ignored = simota_assign(pred_bx.detach(), pred_lg.detach(), centres, strides, gts)
    target = torch.zeros_like(pred_lg)
    n_pos = int(pos.sum())
    box_loss = pred_lg.new_tensor(0.0)
    head_loss = pred_lg.new_tensor(0.0)
    eye_loss = pred_lg.new_tensor(0.0)

    if n_pos > 0:
        bn, an = pos.nonzero(as_tuple=True)
        gb = gts[bn, :4]
        ge = gex[bn]
        iou, eiou_l = nb.iou_eiou(pred_bx[bn, an], gb)
        box_loss = eiou_l.sum()
        target[bn, an] = iou.detach().clamp(0.1, 1.0)

        bside = ((gb[:, 2] - gb[:, 0]) * (gb[:, 3] - gb[:, 1])).clamp(min=4.0).sqrt()
        # Head localization + visibility
        hvis = ge[:, 3].clamp(0.0, 1.0)
        hv_bce = F.binary_cross_entropy_with_logits(pred_hv[bn, an], hvis, reduction='none').mean()
        if hvis.sum() > 0:
            hm = hvis > 0.5
            h_xy = F.smooth_l1_loss(
                pred_hx[bn, an][hm] / bside[hm, None], ge[hm, 0:2] / bside[hm, None], beta=0.05, reduction='none'
            ).mean(-1)
            h_sc = F.smooth_l1_loss(
                torch.log(pred_hs[bn, an][hm].clamp(min=1.0)),
                torch.log(ge[hm, 2].clamp(min=1.0)),
                beta=0.1,
                reduction='none',
            )
            head_loss = ((h_xy + 0.5 * h_sc).mean() + 0.25 * hv_bce) * n_pos
        else:
            head_loss = 0.25 * hv_bce * n_pos

        # Primary visible bird eye: min-loss across visible eyes (never average onto beak!)
        ev1 = ge[:, 6] > 0.5
        ev2 = ge[:, 9] > 0.5
        any_eye = ev1 | ev2
        ev_tgt = any_eye.float()
        ev_bce = F.binary_cross_entropy_with_logits(pred_ev[bn, an], ev_tgt, reduction='none').mean()
        if any_eye.any():
            hside = ge[:, 2].clamp(min=4.0)
            pe = pred_ex[bn, an]
            d1 = F.smooth_l1_loss(pe / hside[:, None], ge[:, 4:6] / hside[:, None], beta=0.04, reduction='none').mean(
                -1
            )
            d2 = F.smooth_l1_loss(pe / hside[:, None], ge[:, 7:9] / hside[:, None], beta=0.04, reduction='none').mean(
                -1
            )
            big = torch.full_like(d1, 1e6)
            d1_m = torch.where(ev1, d1, big)
            d2_m = torch.where(ev2, d2, big)
            best_d = torch.minimum(d1_m, d2_m)[any_eye]
            eye_loss = (best_d.mean() + 0.25 * ev_bce) * n_pos
        else:
            eye_loss = 0.25 * ev_bce * n_pos

    p = pred_lg.sigmoid()
    cls_w = torch.where(pos, (target - p.detach()).abs() + 0.25, bg_w * (p.detach() ** 2))
    cls_w = cls_w * (pos | ~ignored).float()
    cls_loss = (F.binary_cross_entropy_with_logits(pred_lg, target, reduction='none') * cls_w).sum()

    denom = max(n_pos, 1)
    total = (2.0 * cls_loss + box_w * box_loss + head_w * head_loss + eye_w * eye_loss) / denom
    return total, dict(
        cls=float(cls_loss.detach() / denom),
        box=float(box_loss.detach() / denom),
        head=float(head_loss.detach() / denom),
        eye=float(eye_loss.detach() / denom),
    )


def score_bird_dets(dets, gts, gex):
    """Compute body AP50, recall@0.3, bucket recall, head hit rate, and primary eye error."""
    rows = []  # (score, is_tp, side)
    n_gt = 0
    bucket_hit = {b: [0, 0] for b in BUCKETS}
    head_hits = head_tot = 0
    eye_errs = []

    for d, gb, ge in zip(dets, gts, gex):
        if gb[4] != 0:
            continue
        n_gt += 1
        side = float(np.sqrt(max((gb[2] - gb[0]) * (gb[3] - gb[1]), 1.0)))
        matched = False
        best_i = -1
        best_iou = 0.0
        if len(d) > 0:
            bx = d[:, :4]
            iw = np.clip(np.minimum(bx[:, 2], gb[2]) - np.maximum(bx[:, 0], gb[0]), 0.0, None)
            ih = np.clip(np.minimum(bx[:, 3], gb[3]) - np.maximum(bx[:, 1], gb[1]), 0.0, None)
            inter = iw * ih
            area_d = np.maximum((bx[:, 2] - bx[:, 0]) * (bx[:, 3] - bx[:, 1]), 1e-6)
            ious = inter / (area_d + side * side - inter + 1e-6)
            for idx in np.argsort(-d[:, 4]):
                sc = float(d[idx, 4])
                if ious[idx] >= 0.5 and not matched:
                    matched = True
                    best_i = int(idx)
                    best_iou = float(ious[idx])
                    rows.append((sc, 1, side))
                else:
                    rows.append((sc, 0, side))
            if not matched and len(d) > 0:
                best_i = int(ious.argmax())
                best_iou = float(ious[best_i])

        for b in BUCKETS:
            if b[0] <= side < b[1]:
                bucket_hit[b][1] += 1
                if matched and d[best_i, 4] >= 0.3:
                    bucket_hit[b][0] += 1

        if matched and best_iou >= 0.5:
            if ge[3] > 0.5:
                head_tot += 1
                dist_h = np.hypot(d[best_i, 5] - ge[0], d[best_i, 6] - ge[1])
                if dist_h <= 0.5 * max(ge[2], 1.0):
                    head_hits += 1
            ev1, ev2 = ge[6] > 0.5, ge[9] > 0.5
            if ev1 or ev2:
                hs = max(float(ge[2]), 1.0)
                cands = []
                if ev1:
                    cands.append(np.hypot(d[best_i, 8] - ge[4], d[best_i, 9] - ge[5]) / hs)
                if ev2:
                    cands.append(np.hypot(d[best_i, 8] - ge[7], d[best_i, 9] - ge[8]) / hs)
                eye_errs.append(float(min(cands)))

    ap50 = 0.0
    if rows and n_gt > 0:
        arr = np.array(rows, np.float32)
        arr = arr[np.argsort(-arr[:, 0])]
        tp = np.cumsum(arr[:, 1])
        fp = np.cumsum(1.0 - arr[:, 1])
        rec = tp / float(n_gt)
        prec = tp / np.maximum(tp + fp, 1e-6)
        mrec = np.concatenate([[0.0], rec, [1.0]])
        mpre = np.concatenate([[0.0], prec, [0.0]])
        for i in range(len(mpre) - 2, -1, -1):
            mpre[i] = max(mpre[i], mpre[i + 1])
        idx = np.flatnonzero(mrec[1:] != mrec[:-1])
        ap50 = float(np.sum((mrec[idx + 1] - mrec[idx]) * mpre[idx + 1]))

    r_at_03 = 0.0
    if rows and n_gt > 0:
        r_at_03 = sum(1 for sc, tp, _ in rows if tp == 1 and sc >= 0.3) / float(n_gt)

    ea = np.array(eye_errs, np.float32) if eye_errs else np.zeros((0,), np.float32)
    return dict(
        ap50=ap50,
        recall=r_at_03,
        r_small=bucket_hit[BUCKETS[0]][0] / max(bucket_hit[BUCKETS[0]][1], 1),
        r_med=bucket_hit[BUCKETS[1]][0] / max(bucket_hit[BUCKETS[1]][1], 1),
        r_large=bucket_hit[BUCKETS[2]][0] / max(bucket_hit[BUCKETS[2]][1], 1),
        head_hit=head_hits / max(head_tot, 1),
        eye_med=float(np.median(ea) * 100.0) if len(ea) else 0.0,
        eye_w5=float((ea <= 0.05).mean()) if len(ea) else 0.0,
        eye_w10=float((ea <= 0.10).mean()) if len(ea) else 0.0,
    )


@torch.no_grad()
def evaluate_bird(model, ds, neg_frames, device):
    model.eval()
    dets, truths, extras = [], [], []
    is_quant = next(iter(model.layers.values())).quant
    for frames, gts, gex in bird_batches(ds, 64):
        x = nb.to_input_bird(torch.from_numpy(frames).to(device).float())
        with torch.autocast(device.type, torch.bfloat16, enabled=device.type == 'cuda' and not is_quant):
            outs = model(x)
        dets += nb.detect_bird(outs)
        truths += list(gts)
        extras += list(gex)
    res = score_bird_dets(dets, truths, extras)
    if neg_frames:
        fp03 = fp05 = 0
        for i in range(0, len(neg_frames), 64):
            batch = np.stack(neg_frames[i : i + 64])
            x = nb.to_input_bird(torch.from_numpy(batch).to(device).float())
            with torch.autocast(device.type, torch.bfloat16, enabled=device.type == 'cuda' and not is_quant):
                outs = model(x)
            for d in nb.detect_bird(outs, floor=0.3):
                if len(d) > 0:
                    fp03 += 1
                    if float(d[:, 4].max()) >= 0.5:
                        fp05 += 1
        res['neg_fp03'] = fp03 / float(len(neg_frames))
        res['neg_fp05'] = fp05 / float(len(neg_frames))
    return res


def overall_bird(row):
    return 0.5 * row['ap50'] + 0.3 * row['recall'] + 0.2 * row['head_hit']


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--config', choices=nb.BIRD_CONFIGS, default='b4m')
    p.add_argument('--out', type=Path)
    p.add_argument('--epochs', type=int, default=160)
    p.add_argument('--qat-epochs', type=int, default=20)
    p.add_argument('--batch', type=int, default=64)
    p.add_argument('--lr', type=float, default=6e-3)
    p.add_argument('--look', type=float, default=0.5)
    p.add_argument('--turn', type=float, default=0.20)
    p.add_argument('--box-w', type=float, default=2.5)
    p.add_argument('--head-w', type=float, default=1.5)
    p.add_argument('--eye-w', type=float, default=2.0)
    p.add_argument('--bg-w', type=float, default=1.5)
    p.add_argument('--threads', type=int, default=8)
    p.add_argument('--save-every', type=int, default=10)
    p.add_argument('--resume', action='store_true')
    p.add_argument('--cache-dir', type=Path, default=CACHE)
    p.add_argument('--limit', type=int)
    p.add_argument('--check-data', action='store_true')
    a = p.parse_args()

    if a.check_data:
        check_data_transforms(a.cache_dir)
        return

    a.out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(1)
    torch.backends.cudnn.benchmark = True
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')

    train_ds = BirdDetDataset('pos_train', True, a.limit, a.turn, cache_dir=a.cache_dir)
    val_ds = BirdDetDataset('pos_val', False, min(a.limit, 1024) if a.limit else None, cache_dir=a.cache_dir)
    n_frames = neg_val_frames(cache_dir=a.cache_dir, limit=min(a.limit, 512) if a.limit else 1000)
    rounds = max(len(train_ds) // a.batch, 1)

    model = nb.BirdNet(a.config, rep=True).to(device)
    macs, est_ms = model.cost()
    print(
        f'BirdNet {a.config}: {macs:.2f} M MACs, ~{est_ms:.1f} ms SMLAD, '
        f'{len(train_ds)} train / {len(val_ds)} val / {len(n_frames)} neg_val, device={device}',
        flush=True,
    )

    log_path = a.out / 'log.jsonl'
    last_path = a.out / 'last.pt'
    log = log_path.open('a', encoding='utf-8')

    def run_phase(phase, net_m, epochs, lr, decay, warm, resume_ckpt=None):
        pw = [q for q in net_m.parameters() if q.ndim > 1]
        pb = [q for q in net_m.parameters() if q.ndim <= 1]
        opt = torch.optim.AdamW([dict(params=pw, weight_decay=0.01), dict(params=pb, weight_decay=0.0)], lr=lr)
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
            best_val = resume_ckpt['best']
            step = resume_ckpt['step']
            start_ep = resume_ckpt['epoch'] + 1
            bf = a.out / ('best.pt' if phase == 'float' else 'qat.pt')
            if bf.exists():
                kept.load_state_dict(torch.load(bf, map_location=device, weights_only=True)['state'])
            print(f'Resumed {phase} from epoch {start_ep} (best={best_val:.4f})', flush=True)

        is_quant = phase == 'quantized'
        for epoch in range(start_ep, epochs + 1):
            net_m.train()
            t0 = time.time()
            tot_loss = 0.0
            tot_parts = dict(cls=0.0, box=0.0, head=0.0, eye=0.0)
            for frames, gts, gex in bird_batches(train_ds, a.batch, True, a.threads):
                frames = torch.from_numpy(frames).to(device).float()
                gts = torch.from_numpy(gts).to(device)
                gex = torch.from_numpy(gex).to(device)
                seen = camera_look(frames, a.look)
                x = nb.to_input_bird(seen)
                with torch.autocast(device.type, torch.bfloat16, enabled=device.type == 'cuda' and not is_quant):
                    outs = net_m(x)
                loss, parts = compute_bird_losses(outs, gts, gex, a.box_w, a.head_w, a.eye_w, a.bg_w)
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
                head=tot_parts['head'] / rounds,
                eye=tot_parts['eye'] / rounds,
                seconds=round(time.time() - t0, 1),
            )
            if epoch % 5 == 0 or epoch in (1, epochs) or is_quant:
                row.update(evaluate_bird(mean, val_ds, n_frames, device))
                row['overall'] = overall_bird(row)
                if row['overall'] > best_val:
                    best_val = row['overall']
                    kept = copy.deepcopy(mean)
                    torch.save(
                        dict(config=a.config, rep=(phase == 'float'), state=mean.state_dict(), result=row),
                        a.out / ('best.pt' if phase == 'float' else 'qat.pt'),
                    )
            if epoch % a.save_every == 0 or epoch == epochs:
                torch.save(
                    dict(
                        phase=phase,
                        epoch=epoch,
                        step=step,
                        best=best_val,
                        config=a.config,
                        rep=(phase == 'float'),
                        state=net_m.state_dict(),
                        mean=mean.state_dict(),
                        opt=opt.state_dict(),
                        sched=sched.state_dict(),
                    ),
                    last_path,
                )
            print(json.dumps({k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()}), flush=True)
            log.write(json.dumps(row) + '\n')
            log.flush()
        return kept, best_val

    ckpt = torch.load(last_path, map_location=device, weights_only=False) if (a.resume and last_path.exists()) else None
    if ckpt is not None and ckpt.get('phase') == 'quantized':
        best_float = float(torch.load(a.out / 'best.pt', map_location='cpu', weights_only=True)['result']['overall'])
        model.fuse()
        final, best_q = run_phase('quantized', model, a.qat_epochs, a.lr * 0.05, 0.998, 100, ckpt)
    else:
        kept, best_float = run_phase('float', model, a.epochs, a.lr, 0.9995, 400, ckpt)
        final, q_best = kept, best_float
        if a.qat_epochs > 0:
            kept.train().fuse().limit(move=True)
            kept.requires_grad_(True)
            final, best_q = run_phase('quantized', kept, a.qat_epochs, a.lr * 0.05, 0.998, 100, None)
        else:
            best_q = best_float

    result = dict(
        config=a.config,
        macs=round(macs, 3),
        est_smlad_ms=round(est_ms, 2),
        best_float=best_float,
        best_qat=best_q,
        args={k: str(v) for k, v in vars(a).items()},
    )
    (a.out / 'result.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(f'Done BirdNet: float overall {best_float:.4f}, quantized overall {best_q:.4f}', flush=True)


if __name__ == '__main__':
    main()
