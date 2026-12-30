# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Find what a detector takes for faces on its training images, to train on it again.

  python research/detect/face/mine.py --detector d192 --teacher teacher192 --out research/detect/face/data/cache/hard-d192.npz

Every image is seen whole and as four overlapping quarters. A place counts when the detector gives it
more than --above and it touches no marked or ignored face; each place counts once. WIDER FACE misses
some faces: where the teacher gives more than --sure it is kept apart, and training ignores it. Below
that the teacher is mostly wrong itself (looked at samples). Saves image numbers and (centre x, centre y,
size, size in the frame, score, the teacher's score).
"""
import argparse
from pathlib import Path

import numpy as np
import torch

import net as fn
from data import MAX_BOXES, H, W, Wider, _ahead
from train import load

HERE = Path(__file__).resolve().parent


def views(data, i):
    at, h, w, _ = data.index[i]
    img, boxes = data.pixels[at:at + h * w].reshape(h, w), data.boxes[i]
    whole = min(W / w, H / h)
    out = [((w - W / whole) / 2, (h - H / whole) / 2, whole)]
    s = whole * 1.8
    out += [(x, y, s) for x in (0, w - W / s) for y in (0, h - H / s)]
    rows = []
    for x, y, scale in out:
        frame, b = data.view(img, boxes, x, y, scale, W, H, 110)
        size = np.sqrt((b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1]))
        b[size < 14, 4] = 1
        b = b[np.lexsort((-size, b[:, 4]))][:MAX_BOXES]
        t = np.zeros((MAX_BOXES, 5), np.float32)
        t[:, 4] = -1
        t[:len(b)] = b
        rows.append((frame, t, (i, x, y, scale)))
    return rows


def touches(box, others):
    """Which OTHERS (corner boxes) overlap a tenth of the smaller of the two."""
    w = np.clip(np.minimum(others[:, 2], box[2]) - np.maximum(others[:, 0], box[0]), 0, None)
    h = np.clip(np.minimum(others[:, 3], box[3]) - np.maximum(others[:, 1], box[1]), 0, None)
    area = np.minimum((others[:, 2] - others[:, 0]) * (others[:, 3] - others[:, 1]), (box[2] - box[0]) * (box[3] - box[1]))
    return w * h > 0.1 * np.maximum(area, 1e-6)


def once(found):
    """(score, centre x, centre y, size, ...) of one image, best first, each place only once."""
    kept = []
    for p in sorted(found, reverse=True):
        if all(max(abs(p[1] - q[1]), abs(p[2] - q[2])) > 0.6 * max(p[3], q[3]) for q in kept):
            kept.append(p)
    return kept


def main():
    from concurrent.futures import ThreadPoolExecutor
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--detector', required=True)
    p.add_argument('--teacher', required=True)
    p.add_argument('--above', type=float, default=0.4, help='ordinary background already gets 0.25 to 0.4')
    p.add_argument('--sure', type=float, default=0.6)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--limit', type=int)
    a = p.parse_args()
    device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
    student, teacher = load(HERE / 'runs' / a.detector / 'qat.pt', device), load(HERE / 'runs' / a.teacher / 'best.pt', device)
    data = Wider('train', True, a.limit)
    places, group = {}, []

    def look(group):
        frames = torch.from_numpy(np.stack([g[0] for g in group])).to(device).float()
        with torch.no_grad():
            found = fn.detect(student(fn.to_input(frames, student)), student.size, floor=a.above)
            sure = fn.detect(teacher(fn.to_input(frames, teacher)), teacher.size, floor=0.1)
        for n, (f, s) in enumerate(zip(found, sure)):
            i, x, y, scale = group[n][2]
            place = lambda b: ((b[0] + b[2]) / 2 / scale + x, (b[1] + b[3]) / 2 / scale + y, ((b[2] - b[0]) * (b[3] - b[1])) ** 0.5 / scale)
            marked = group[n][1][group[n][1][:, 4] >= 0]
            for b in np.concatenate([f, s[s[:, 4] > a.above]]).tolist():
                if not touches(b, marked).any():
                    near = s[touches(b, s), 4]
                    places.setdefault(i, []).append((b[4], *place(b), scale, float(near.max()) if len(near) else 0.0))

    with ThreadPoolExecutor(8) as pool:
        for rows in _ahead(pool, lambda i: views(data, i), data.pick, 64):
            group += rows
            if len(group) >= 160:
                look(group)
                group = []
    if group:
        look(group)
    spots, faces = [], []
    for i, ps in places.items():
        kept = once(ps)
        for p in kept:                                # the teacher's best score in any view of the place
            sure = max(q[5] for q in ps if max(abs(p[1] - q[1]), abs(p[2] - q[2])) <= 0.6 * max(p[3], q[3]))
            (faces if sure > a.sure else spots).append((i, *p[1:4], p[3] * p[4], p[0], sure))
    spots, faces = (np.array(x, np.float64).reshape(-1, 7) for x in (spots, faces))
    np.savez(a.out, image=spots[:, 0].astype(np.int64), spot=spots[:, 1:].astype(np.float32),
             missed_image=faces[:, 0].astype(np.int64), missed=faces[:, 1:].astype(np.float32))
    print(f'{len(data.pick)} images: {len(spots)} false places in {len(set(spots[:, 0]))} images; '
          f'{len(faces)} faces without a mark in {len(set(faces[:, 0]))} images')


if __name__ == '__main__':
    main()
