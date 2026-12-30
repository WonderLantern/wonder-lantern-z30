# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Z30-matched grayscale dataset & augmentation (including Mosaic 4-in-1) for Z30TinyDet v1/v2.

Reads train.jsonl / val.jsonl / distill_train.jsonl where each line has:
  {"path": "...", "boxes": [[x1,y1,x2,y2] or [x1,y1,x2,y2,score]], "ignore": [...]}

Supports:
  - v1: 160x112 grayscale, single-scale stride-8 targets
  - v2: 192x128 grayscale, Mosaic 4-in-1 augmentation, dual-scale P3 (stride 8) + P4 (stride 16) targets
"""
import json
import random
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageFilter
from torch.utils.data import Dataset

from model import IN_H, IN_W, STRIDE


def load_manifest(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _clip_boxes(boxes: np.ndarray, w: float, h: float, min_side: float = 5.0) -> np.ndarray:
    if len(boxes) == 0:
        return np.zeros((0, 5), dtype=np.float32)
    b = boxes.copy()
    b[:, 0] = np.clip(b[:, 0], 0.0, w)
    b[:, 1] = np.clip(b[:, 1], 0.0, h)
    b[:, 2] = np.clip(b[:, 2], 0.0, w)
    b[:, 3] = np.clip(b[:, 3], 0.0, h)
    keep = (b[:, 2] - b[:, 0] >= min_side) & (b[:, 3] - b[:, 1] >= min_side)
    return b[keep]


def _normalize_boxes(raw_boxes) -> np.ndarray:
    if not raw_boxes:
        return np.zeros((0, 5), dtype=np.float32)
    out = []
    for b in raw_boxes:
        if len(b) == 4:
            out.append([float(b[0]), float(b[1]), float(b[2]), float(b[3]), 1.0])
        else:
            out.append([float(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4])])
    return np.asarray(out, dtype=np.float32)


def letterbox_grey(im: Image.Image, boxes: np.ndarray, ignore: np.ndarray, in_w: int = IN_W, in_h: int = IN_H):
    """Resize preserving aspect ratio into in_w x in_h grayscale with 114 padding."""
    ow, oh = im.size
    scale = min(in_w / ow, in_h / oh)
    nw, nh = max(1, int(round(ow * scale))), max(1, int(round(oh * scale)))
    resized = im.resize((nw, nh), Image.BILINEAR)
    canvas = Image.new('L', (in_w, in_h), 114)
    dx, dy = (in_w - nw) // 2, (in_h - nh) // 2
    canvas.paste(resized, (dx, dy))

    def map_b(b):
        if len(b) == 0:
            return b
        out = b.copy()
        out[:, [0, 2]] = out[:, [0, 2]] * scale + dx
        out[:, [1, 3]] = out[:, [1, 3]] * scale + dy
        return _clip_boxes(out, in_w, in_h, min_side=4.0)

    return np.asarray(canvas, dtype=np.float32), map_b(boxes), map_b(ignore)


def _photometric_grey(arr: np.ndarray) -> np.ndarray:
    contrast = random.uniform(0.65, 1.40)
    bright = random.uniform(-28.0, 28.0)
    arr = np.clip((arr - 127.5) * contrast + 127.5 + bright, 0.0, 255.0)
    if random.random() < 0.35:
        gamma = random.uniform(0.7, 1.4)
        arr = np.power(arr / 255.0, gamma) * 255.0
    if random.random() < 0.35:
        noise = np.random.normal(0.0, random.uniform(1.5, 6.0), size=arr.shape).astype(np.float32)
        arr = np.clip(arr + noise, 0.0, 255.0)
    return arr


def augment_grey(im: Image.Image, boxes: np.ndarray, ignore: np.ndarray, in_w: int = IN_W, in_h: int = IN_H):
    """Random scale/aspect/translate/flip + photometric/blur/noise into in_w x in_h grayscale."""
    ow, oh = im.size
    base_scale = min(in_w / ow, in_h / oh)
    scale = base_scale * random.uniform(0.50, 1.35)
    aspect = random.uniform(0.90, 1.12)
    nw = max(16, int(round(ow * scale * aspect)))
    nh = max(16, int(round(oh * scale / aspect)))
    sx, sy = nw / ow, nh / oh
    resized = im.resize((nw, nh), Image.BILINEAR)

    if random.random() < 0.15:
        resized = resized.filter(ImageFilter.GaussianBlur(radius=random.uniform(0.3, 1.0)))

    bg = random.randint(20, 220)
    canvas = Image.new('L', (in_w, in_h), bg)
    dx = random.randint(0, in_w - nw) if nw <= in_w else -random.randint(0, nw - in_w)
    dy = random.randint(0, in_h - nh) if nh <= in_h else -random.randint(0, nh - in_h)
    canvas.paste(resized, (dx, dy))

    arr = np.asarray(canvas, dtype=np.float32)

    def map_b(b):
        if len(b) == 0:
            return b
        out = b.copy()
        out[:, [0, 2]] = out[:, [0, 2]] * sx + dx
        out[:, [1, 3]] = out[:, [1, 3]] * sy + dy
        return _clip_boxes(out, in_w, in_h, min_side=5.0)

    boxes = map_b(boxes)
    ignore = map_b(ignore)

    if random.random() < 0.5:
        arr = arr[:, ::-1].copy()
        for b in (boxes, ignore):
            if len(b):
                x1, x2 = in_w - b[:, 2], in_w - b[:, 0]
                b[:, 0], b[:, 2] = x1, x2

    return _photometric_grey(arr), boxes, ignore


def mosaic_grey(samples: list[tuple[Image.Image, np.ndarray, np.ndarray]], in_w: int, in_h: int):
    """4-in-1 Mosaic stitching: turns large close-up cars into multi-car small/medium scenes."""
    cx = random.randint(int(in_w * 0.28), int(in_w * 0.72))
    cy = random.randint(int(in_h * 0.28), int(in_h * 0.72))
    quads = [
        (0, 0, cx, cy),
        (cx, 0, in_w, cy),
        (0, cy, cx, in_h),
        (cx, cy, in_w, in_h),
    ]
    canvas = np.full((in_h, in_w), random.randint(30, 210), dtype=np.float32)
    all_boxes, all_ign = [], []

    for (im, boxes, ignore), (qx1, qy1, qx2, qy2) in zip(samples, quads):
        qw, qh = qx2 - qx1, qy2 - qy1
        if qw < 8 or qh < 8:
            continue
        ow, oh = im.size
        scale = min(qw / ow, qh / oh) * random.uniform(0.85, 1.35)
        nw, nh = max(8, int(round(ow * scale))), max(8, int(round(oh * scale)))
        resized = np.asarray(im.resize((nw, nh), Image.BILINEAR), dtype=np.float32)

        # Crop or center-place inside quadrant
        ox = random.randint(0, max(0, nw - qw)) if nw > qw else 0
        oy = random.randint(0, max(0, nh - qh)) if nh > qh else 0
        pw, ph = min(nw, qw), min(nh, qh)
        px = qx1 + (qw - pw) // 2
        py = qy1 + (qh - ph) // 2
        canvas[py:py + ph, px:px + pw] = resized[oy:oy + ph, ox:ox + pw]

        sx, sy = nw / ow, nh / oh
        for src, dst_list in ((boxes, all_boxes), (ignore, all_ign)):
            if len(src) == 0:
                continue
            b = src.copy()
            b[:, [0, 2]] = b[:, [0, 2]] * sx - ox + px
            b[:, [1, 3]] = b[:, [1, 3]] * sy - oy + py
            b[:, [0, 2]] = np.clip(b[:, [0, 2]], qx1, qx2)
            b[:, [1, 3]] = np.clip(b[:, [1, 3]], qy1, qy2)
            b = _clip_boxes(b, in_w, in_h, min_side=5.0)
            if len(b):
                dst_list.append(b)

    boxes = np.concatenate(all_boxes, axis=0) if all_boxes else np.zeros((0, 5), dtype=np.float32)
    ignore = np.concatenate(all_ign, axis=0) if all_ign else np.zeros((0, 5), dtype=np.float32)

    if random.random() < 0.5:
        canvas = canvas[:, ::-1].copy()
        for b in (boxes, ignore):
            if len(b):
                x1, x2 = in_w - b[:, 2], in_w - b[:, 0]
                b[:, 0], b[:, 2] = x1, x2

    return _photometric_grey(canvas), boxes, ignore


def encode_targets(boxes: np.ndarray, ignore: np.ndarray, in_w: int = IN_W, in_h: int = IN_H,
                   stride: int = STRIDE, min_obj: float = 6.0, max_obj: float = 1e9):
    """Build anchor-free targets for one feature map level (grid = in_h//stride x in_w//stride)."""
    gh, gw = in_h // stride, in_w // stride
    obj_target = np.zeros((gh, gw), dtype=np.float32)
    pos_mask = np.zeros((gh, gw), dtype=bool)
    ign_mask = np.zeros((gh, gw), dtype=bool)
    box_target = np.zeros((4, gh, gw), dtype=np.float32)

    for x1, y1, x2, y2, _ in ignore:
        gx1 = max(0, int(x1 // stride))
        gy1 = max(0, int(y1 // stride))
        gx2 = min(gw - 1, int(x2 // stride))
        gy2 = min(gh - 1, int(y2 // stride))
        ign_mask[gy1:gy2 + 1, gx1:gx2 + 1] = True

    if len(boxes):
        areas = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
        boxes = boxes[np.argsort(-areas)]

    yy, xx = np.mgrid[0:gh, 0:gw]
    for x1, y1, x2, y2, score in boxes:
        bw, bh = x2 - x1, y2 - y1
        side = max(bw, bh)
        cx, cy = (x1 + x2) * 0.5, (y1 + y2) * 0.5
        gx = min(gw - 1, max(0, int(cx // stride)))
        gy = min(gh - 1, max(0, int(cy // stride)))

        if bw < 6.0 or bh < 6.0 or side < min_obj or side > max_obj:
            # Handled by another scale or too tiny: mark center as ignore so we don't fight it
            ign_mask[gy, gx] = True
            continue

        sig_x = max(0.8, (bw / stride) * 0.25)
        sig_y = max(0.8, (bh / stride) * 0.25)
        gauss = np.exp(-0.5 * (((xx - gx) / sig_x) ** 2 + ((yy - gy) / sig_y) ** 2)) * score
        obj_target = np.maximum(obj_target, gauss.astype(np.float32))

        pos_mask[gy, gx] = True
        ign_mask[gy, gx] = False
        box_target[:, gy, gx] = [x1, y1, x2, y2]

    return obj_target, pos_mask, ign_mask, box_target


class CarDataset(Dataset):
    def __init__(self, data_dir: Path, manifest: Path, train: bool = True, neg_ratio: float = 1.0,
                 in_w: int = IN_W, in_h: int = IN_H, multi_scale: bool = False, mosaic_prob: float = 0.0):
        self.data_dir = Path(data_dir)
        self.train = train
        self.in_w = in_w
        self.in_h = in_h
        self.multi_scale = multi_scale
        self.mosaic_prob = mosaic_prob if train else 0.0
        rows = load_manifest(manifest)
        if train and neg_ratio > 0:
            pos = [r for r in rows if r.get('boxes')]
            neg = [r for r in rows if not r.get('boxes')]
            max_neg = int(round(len(pos) * neg_ratio))
            self.pos_rows = pos
            self.neg_rows = neg
            self.max_neg = min(len(neg), max_neg)
            self.rows = pos + neg[:self.max_neg]
        else:
            self.pos_rows = []
            self.neg_rows = []
            self.max_neg = 0
            self.rows = rows

    def reshuffle_negatives(self):
        if self.train and self.neg_rows and self.max_neg < len(self.neg_rows):
            picked = random.sample(self.neg_rows, self.max_neg)
            self.rows = self.pos_rows + picked

    def __len__(self):
        return len(self.rows)

    def _load_one(self, idx: int):
        row = self.rows[idx]
        im = Image.open(self.data_dir / row['path']).convert('L')
        boxes = _normalize_boxes(row.get('boxes'))
        ignore = _normalize_boxes(row.get('ignore'))
        return im, boxes, ignore

    def __getitem__(self, idx: int):
        if self.train and self.mosaic_prob > 0 and random.random() < self.mosaic_prob:
            idxs = [idx] + [random.randrange(len(self.rows)) for _ in range(3)]
            samples = [self._load_one(i) for i in idxs]
            arr, boxes, ignore = mosaic_grey(samples, self.in_w, self.in_h)
        else:
            im, boxes, ignore = self._load_one(idx)
            if self.train:
                arr, boxes, ignore = augment_grey(im, boxes, ignore, self.in_w, self.in_h)
            else:
                arr, boxes, ignore = letterbox_grey(im, boxes, ignore, self.in_w, self.in_h)

        img_t = torch.from_numpy(arr * (1.0 / 255.0)).unsqueeze(0)
        if not self.multi_scale:
            obj_t, pos_m, ign_m, box_t = encode_targets(boxes, ignore, self.in_w, self.in_h, STRIDE)
            targets = [(torch.from_numpy(obj_t), torch.from_numpy(pos_m),
                        torch.from_numpy(ign_m), torch.from_numpy(box_t))]
        else:
            # P3 (stride 8): small & medium cars (<= 44px at 128x96); P4 (stride 16): medium & large (>= 28px)
            t3 = encode_targets(boxes, ignore, self.in_w, self.in_h, stride=8, min_obj=8.0, max_obj=44.0)
            t4 = encode_targets(boxes, ignore, self.in_w, self.in_h, stride=16, min_obj=28.0, max_obj=1e9)
            targets = [tuple(torch.from_numpy(x) for x in t3), tuple(torch.from_numpy(x) for x in t4)]
        return img_t, targets, boxes


def collate_fn(batch):
    imgs, targets_list, raw_boxes = zip(*batch)
    n_levels = len(targets_list[0])
    stacked_levels = []
    for lv in range(n_levels):
        objs = torch.stack([t[lv][0] for t in targets_list], dim=0)
        poss = torch.stack([t[lv][1] for t in targets_list], dim=0)
        igns = torch.stack([t[lv][2] for t in targets_list], dim=0)
        boxs = torch.stack([t[lv][3] for t in targets_list], dim=0)
        stacked_levels.append((objs, poss, igns, boxs))
    return torch.stack(imgs, dim=0), stacked_levels, list(raw_boxes)
