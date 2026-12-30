# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""WIDER FACE as the camera would see it: 384 x 256 grey frames.

  python research/detect/face/data.py        once, after download.py: grey images, longest side
                                             768, in one file per split (data/cache)

Training frames are random crops that put a random face at a random size; blur, noise and
exposure are added on the GPU (train.py). Validation frames are whole images, fitted and padded.
Boxes: x1, y1, x2, y2 in frame pixels and a flag, 1 = ignore (marked invalid, or under MIN_FACE).
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

DATA = Path(__file__).resolve().parent / 'data'
CACHE = DATA / 'cache'
LONGEST = 768
W, H = 384, 256
MIN_FACE = 14          # frame pixels, sqrt(w * h); smaller faces are not asked for
MAX_BOXES = 40
DEV = 1280             # training images set aside to choose recipes and epochs; `val` is only for the final score


def annotations(split):
    """[(image path, (n, 5) x, y, w, h, invalid)]."""
    lines = (DATA / 'wider_face_split' / f'wider_face_{split}_bbx_gt.txt').read_text().splitlines()
    out, i = [], 0
    while i < len(lines):
        name, n = lines[i].strip(), int(lines[i + 1])
        rows = [[int(v) for v in line.split()] for line in lines[i + 2:i + 2 + max(n, 1)]]
        i += 2 + max(n, 1)
        boxes = np.array([r[:4] + [r[7]] for r in rows if r[2] > 0 and r[3] > 0], np.float32).reshape(-1, 5)
        out.append((DATA / f'WIDER_{split}' / 'images' / name, boxes))
    return out


def _shrink(path):
    img = Image.open(path).convert('L')
    k = LONGEST / max(img.size)
    if k < 1:
        img = img.resize((round(img.width * k), round(img.height * k)), Image.Resampling.BOX, reducing_gap=None)
    return np.asarray(img), min(k, 1.0)


def make_cache(split):
    CACHE.mkdir(parents=True, exist_ok=True)
    items = annotations(split)
    index, boxes, at = [], [], 0
    part = CACHE / f'{split}.part'
    with part.open('wb') as f, ThreadPoolExecutor(8) as pool:
        for (pic, k), (_, b) in zip(_ahead(pool, _shrink, [p for p, _ in items], 64), items):
            f.write(pic.tobytes())
            b = b.copy()
            b[:, :4] *= k
            index.append((at, *pic.shape, len(b)))
            boxes.append(b)
            at += pic.size
    np.savez(CACHE / f'{split}.npz', index=np.array(index, np.int64), boxes=np.concatenate(boxes))
    part.replace(CACHE / f'{split}.gray')
    print(f'{split}: {len(items)} images, {sum(map(len, boxes))} faces, {at / 1e9:.1f} GB', flush=True)


def _ahead(pool, work, items, depth):
    """pool.map in order, but only `depth` results ahead of the reader."""
    waiting = deque()
    for item in items:
        waiting.append(pool.submit(work, item))
        if len(waiting) >= depth:
            yield waiting.popleft().result()
    while waiting:
        yield waiting.popleft().result()


def batches(dataset, size, shuffle=False, threads=8):
    """(frames, boxes) arrays. Threads, not processes: each process would load all of CUDA again."""
    order = np.random.default_rng().permutation(len(dataset)) if shuffle else np.arange(len(dataset))
    groups = [order[i:i + size] for i in range(0, len(order), size)]
    if shuffle and len(groups[-1]) < size:
        groups.pop()

    def load(group):
        rows = [dataset[i] for i in group]
        return np.stack([r[0] for r in rows]), np.stack([r[1] for r in rows])
    with ThreadPoolExecutor(threads) as pool:
        yield from _ahead(pool, load, groups, 2 * threads)


class Wider:
    def __init__(self, split, train, limit=None, turn=0.25, hard=None, share=0.5):
        name = 'val' if split == 'val' else 'train'
        z = np.load(CACHE / f'{name}.npz')
        self.index, self.train, self.turn = z['index'], train, turn
        self.pixels = np.memmap(CACHE / f'{name}.gray', np.uint8, 'r')
        self.boxes = np.split(z['boxes'], np.cumsum(self.index[:, 3])[:-1])
        self.pick = np.arange(len(self.index))
        if name == 'train':
            order = np.random.default_rng(2026).permutation(len(self.index))
            self.pick = np.sort(order[:DEV] if split == 'dev' else order[DEV:])
        self.pick = self.pick[:limit]
        self.spots = None
        if hard is not None:                          # mine.py: places the detector took for a face, seen again
            z = np.load(hard)
            m = np.isin(z['image'], self.pick)
            self.where, self.spots = z['image'][m], z['spot'][m]
            # faces the marking missed: ignored, not background
            for i, (x, y, s) in zip(z['missed_image'], z['missed'][:, :3]):
                self.boxes[i] = np.concatenate([self.boxes[i], [[x - s / 2, y - s / 2, s, s, 1]]]).astype(np.float32)
            self.plain, self.extra = len(self.pick), int(len(self.pick) * share)

    def __len__(self):
        return len(self.pick) if self.spots is None else self.plain + self.extra

    def __getitem__(self, i):
        spot = None
        if self.spots is not None and i >= self.plain:
            k = np.random.default_rng().integers(len(self.spots))
            i, spot = self.where[k], self.spots[k]
        else:
            i = self.pick[i]
        at, h, w, _ = self.index[i]
        img, boxes = self.pixels[at:at + h * w].reshape(h, w), self.boxes[i]
        frame, boxes = self.crop(img, boxes, spot) if self.train else self.fit(img, boxes)
        size = np.sqrt(np.maximum(boxes[:, 2] - boxes[:, 0], 0) * np.maximum(boxes[:, 3] - boxes[:, 1], 0))
        boxes[size < MIN_FACE, 4] = 1
        boxes = boxes[np.lexsort((-size, boxes[:, 4]))][:MAX_BOXES]      # real ones first, big ones first
        out = np.zeros((MAX_BOXES, 5), np.float32)
        out[:, 4] = -1                                # -1: empty row
        out[:len(boxes)] = boxes
        return frame, out

    @staticmethod
    def view(img, boxes, x, y, scale, fw, fh, fill):
        """The fw x fh frame whose corner is image point (x, y), at `scale` frame pixels per image pixel."""
        h, w = img.shape
        x0, y0, x1, y1 = max(x, 0.0), max(y, 0.0), min(x + fw / scale, w), min(y + fh / scale, h)
        frame = np.full((fh, fw), fill, np.uint8)
        if x1 - x0 > 1 and y1 - y0 > 1:
            left, top = round((x0 - x) * scale), round((y0 - y) * scale)
            right, bottom = min(round((x1 - x) * scale), fw), min(round((y1 - y) * scale), fh)
            cx, cy = int(x0), int(y0)
            part = Image.fromarray(np.asarray(img[cy:int(np.ceil(y1)), cx:int(np.ceil(x1))]))
            frame[top:bottom, left:right] = np.asarray(part.resize(
                (right - left, bottom - top), Image.Resampling.BILINEAR, (x0 - cx, y0 - cy, x1 - cx, y1 - cy)))
        b = np.concatenate([boxes[:, :2], boxes[:, :2] + boxes[:, 2:4]], 1)
        b = (b - [x, y, x, y]) * scale
        centre = (b[:, :2] + b[:, 2:]) / 2
        inside = ((centre > 0) & (centre < [fw, fh])).all(1)
        touching = (b[:, 2] > 0) & (b[:, 3] > 0) & (b[:, 0] < fw) & (b[:, 1] < fh)
        flag = np.where(inside, boxes[:, 4], 1)
        b = np.clip(b, 0, [fw, fh, fw, fh])
        return frame, np.concatenate([b, flag[:, None]], 1).astype(np.float32)[touching]

    def fit(self, img, boxes):
        h, w = img.shape
        scale = min(W / w, H / h)
        return self.view(img, boxes, (w - W / scale) / 2, (h - H / scale) / 2, scale, W, H, 110)

    def crop(self, img, boxes, spot=None):
        rng = np.random.default_rng()
        h, w = img.shape
        turn = rng.random() < self.turn               # the camera held upright: the picture lies on its side
        fw, fh = (H, W) if turn else (W, H)
        good = boxes[(boxes[:, 4] == 0) & (np.minimum(boxes[:, 2], boxes[:, 3]) >= 8)]
        whole = min(fw / w, fh / h)
        if spot is not None:                          # x, y, size in the image, size in the frame it was found in
            scale = spot[3] / spot[2] * np.exp(rng.uniform(-0.35, 0.35))
            x = spot[0] - rng.uniform(0.1, 0.9) * fw / scale
            y = spot[1] - rng.uniform(0.1, 0.9) * fh / scale
        elif len(good) and rng.random() < 0.8:
            f = good[rng.integers(len(good))]
            size = np.sqrt(f[2] * f[3])
            scale = np.clip(np.exp(rng.uniform(np.log(16), np.log(220))) / size, whole * 0.7, max(2.0, whole))
            x = f[0] + f[2] / 2 - rng.uniform(0.1, 0.9) * fw / scale
            y = f[1] + f[3] / 2 - rng.uniform(0.1, 0.9) * fh / scale
        else:
            scale = whole * np.exp(rng.uniform(np.log(0.8), np.log(3.0)))
            x, y = rng.uniform(0, 1) * (w - fw / scale), rng.uniform(0, 1) * (h - fh / scale)
        frame, b = self.view(img, boxes, x, y, scale, fw, fh, int(rng.integers(0, 256)))
        if turn:
            if rng.random() < 0.5:                    # counter-clockwise: (x, y) -> (y, fw - x)
                frame, b = np.rot90(frame), np.stack([b[:, 1], fw - b[:, 2], b[:, 3], fw - b[:, 0], b[:, 4]], 1)
            else:                                     # clockwise: (x, y) -> (fh - y, x)
                frame, b = np.rot90(frame, -1), np.stack([fh - b[:, 3], b[:, 0], fh - b[:, 1], b[:, 2], b[:, 4]], 1)
        if rng.random() < 0.5:
            frame, b = frame[:, ::-1], np.stack([W - b[:, 2], b[:, 1], W - b[:, 0], b[:, 3], b[:, 4]], 1)
        return np.ascontiguousarray(frame), b


if __name__ == '__main__':
    for name in ('val', 'train'):
        make_cache(name)
