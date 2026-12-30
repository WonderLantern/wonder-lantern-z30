# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Eye positions for the faces of WIDER FACE's training images.

  python research/detect/face/eyes.py make             data/retinaface/train.txt -> data/cache/eyes-train.npz
  python research/detect/face/eyes.py check SHEET.png  compare them with YuNet, and draw some

The labels are the five hand-marked points of RetinaFace (labelv2.txt of InsightFace's SCRFD, as kept in
github.com/ShiqiYu/libfacedetection.train). InsightFace allows them, and models trained with them, for
non-commercial research only. WIDER FACE's validation images have none: use the dev split (data.py).
eyes: a row for each face of data/cache/train.npz, x, y of the eye further left in an upright face and of the
other one, in cached image pixels, and the label's third value (0 or 1; -1: not marked).
"""
import argparse

import numpy as np
from PIL import Image, ImageDraw

import data

LABELS, EYES = data.DATA / 'retinaface' / 'train.txt', data.CACHE / 'eyes-train.npz'
YUNET = data.DATA / 'yunet' / 'face_detection_yunet_2023mar.onnx'


def make():
    marked, name = {}, None
    for line in LABELS.read_text().splitlines():
        if line.startswith('#'):
            name = line[1:].split()[0]
            marked[name] = []
        elif line.strip():
            marked[name].append([float(v) for v in line.split()])
    out = []
    saved = np.load(data.CACHE / 'train.npz')
    for (path, boxes), many in zip(data.annotations('train'), saved['index'][:, 3], strict=True):
        assert many == len(boxes)
        rows = np.full((len(boxes), 5), -1, np.float32)
        known = np.array(marked['/'.join(path.parts[-2:])], float).reshape(-1, 19)
        with Image.open(path) as img:
            k = min(data.LONGEST / max(img.size), 1.0)
        for i, (x, y, w, h, _) in enumerate(boxes):
            if not len(known):
                break
            off = np.abs(known[:, :4] - [x, y, x + w, y + h]).max(1)
            q = known[off.argmin()]
            if off.min() <= 2 and q[4] >= 0:
                rows[i] = *(q[[4, 5, 7, 8]] * k), q[6]
        out.append(rows)
    out = np.concatenate(out)
    np.savez_compressed(EYES, eyes=out)
    print(f'{EYES.name}: {len(out)} faces, {(out[:, 4] >= 0).sum()} with eyes')


def yunet(session, img):
    """(n, 9): x1, y1, x2, y2, both eyes, score, of a grey image up to 640 x 640 pixels at its own size."""
    pic = np.zeros((640, 640), np.float32)
    pic[:img.shape[0], :img.shape[1]] = img
    names = [o.name for o in session.get_outputs()]
    got = dict(zip(names, session.run(None, {session.get_inputs()[0].name: np.repeat(pic[None, None], 3, 1)})))
    rows = []
    for s in 8, 16, 32:
        cls, obj, box, points = (got[f'{k}_{s}'][0] for k in ('cls', 'obj', 'bbox', 'kps'))
        n = 640 // s
        at = np.stack([np.tile(np.arange(n), n), np.repeat(np.arange(n), n)], 1)
        c, half = (at + box[:, :2]) * s, np.exp(box[:, 2:]) * s / 2
        rows.append(np.c_[c - half, c + half, ((np.tile(at, 2) + points[:, :4]) * s), np.sqrt(np.clip(cls * obj, 0, 1))])
    rows = np.concatenate(rows)
    rows, kept = rows[rows[:, 8] > 0.6], []
    rows = rows[np.argsort(-rows[:, 8])]
    while len(rows):
        a = rows[0]
        kept.append(a)
        inter = np.clip(np.minimum(rows[:, 2:4], a[2:4]) - np.maximum(rows[:, :2], a[:2]), 0, None).prod(1)
        rows = rows[inter / ((rows[:, 2:4] - rows[:, :2]).prod(1) + (a[2:4] - a[:2]).prod() - inter) < 0.3]
    return np.array(kept).reshape(-1, 9)


def check(sheet, images, seed=0):
    import onnxruntime
    options = onnxruntime.SessionOptions()
    options.intra_op_num_threads = 4
    session = onnxruntime.InferenceSession(str(YUNET), options, providers=['CPUExecutionProvider'])
    z = np.load(data.CACHE / 'train.npz')
    index, boxes, eyes = z['index'], z['boxes'], np.load(EYES)['eyes']
    pixels = np.memmap(data.CACHE / 'train.gray', np.uint8, 'r')
    first = np.concatenate([[0], np.cumsum(index[:, 3])])
    rng, rows, tiles = np.random.default_rng(seed), [], []
    for i in rng.permutation(len(index))[:images]:
        at, h, w, n = index[i]
        img = pixels[at:at + h * w].reshape(h, w)[:640, :640]
        b, e = boxes[first[i]:first[i + 1]], eyes[first[i]:first[i + 1]]
        size = np.sqrt(b[:, 2] * b[:, 3])
        use = (size >= 40) & (b[:, 4] == 0) & (b[:, 0] + b[:, 2] <= 640) & (b[:, 1] + b[:, 3] <= 640)
        if not use.any():
            continue
        found = yunet(session, img.astype(np.float32))
        for j in np.flatnonzero(use):
            x, y, bw, bh = b[j, :4]
            near, theirs = None, None
            if len(found):
                off = np.hypot((found[:, 0] + found[:, 2]) / 2 - x - bw / 2, (found[:, 1] + found[:, 3]) / 2 - y - bh / 2) / size[j]
                if off.min() < 0.3:
                    theirs = found[off.argmin(), 4:8]
            if e[j, 4] >= 0 and theirs is not None:
                near = float(np.hypot(*(theirs.reshape(2, 2) - e[j, :4].reshape(2, 2)).T).mean() / size[j])
            rows.append((size[j], e[j, 4], theirs is not None, np.nan if near is None else near))
            tiles.append((img, b[j], e[j], theirs, near))
    r = np.array(rows, float)
    print(f'{len(r)} faces of 40 pixels or more; marked by hand {np.mean(r[:, 1] >= 0):.0%}, found by YuNet {np.mean(r[:, 2]):.0%}')
    for name, m in ('all', r[:, 1] >= 0), ('value 0', r[:, 1] == 0), ('value 1', r[:, 1] == 1):
        d = r[m & np.isfinite(r[:, 3]), 3]
        if len(d):
            print(f'  {name}: {len(d)} in both; eyes apart by {np.median(d):.1%} of the face (median), 90 % within '
                  f'{np.percentile(d, 90):.1%}, more than 10 %: {np.mean(d > 0.1):.1%}')
    order = rng.permutation(len(tiles))
    groups = [[k for k in order if tiles[k][2][4] == 0][:20], [k for k in order if tiles[k][2][4] == 1][:20],
              [k for k in order if (tiles[k][4] or 0) > 0.1][:20], [k for k in order if tiles[k][2][4] < 0][:20]]
    page = Image.new('RGB', (10 * 130, 8 * 130))
    for row, group in enumerate(groups):
        for col, k in enumerate(group):
            img, (x, y, bw, bh, _), e, theirs, _ = tiles[k]
            side = max(bw, bh) * 1.4
            x0, y0, z = x + bw / 2 - side / 2, y + bh / 2 - side / 2, 126 / side
            tile = Image.fromarray(np.asarray(img)).transform((126, 126), Image.Transform.EXTENT, (x0, y0, x0 + side, y0 + side)).convert('RGB')
            draw = ImageDraw.Draw(tile)
            for points, colour in (theirs, (255, 60, 60)), (e[:4] if e[4] >= 0 else None, (60, 255, 60)):
                for px, py in [] if points is None else np.reshape(points, (2, 2)):
                    cx, cy, q = (px - x0) * z, (py - y0) * z, 3 if colour[1] == 255 else 5
                    draw.ellipse((cx - q, cy - q, cx + q, cy + q), outline=colour, width=1)
            page.paste(tile, (col % 10 * 130, (row * 2 + col // 10) * 130))
    page.save(sheet)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='what', required=True)
    sub.add_parser('make')
    c = sub.add_parser('check')
    c.add_argument('sheet')
    c.add_argument('--images', type=int, default=1500)
    a = p.parse_args()
    make() if a.what == 'make' else check(a.sheet, a.images)


if __name__ == '__main__':
    main()
