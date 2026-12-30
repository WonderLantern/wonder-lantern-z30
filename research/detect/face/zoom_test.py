# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Does the stock detector find more small faces when it gets a second look at an enlarged part?

  python research/detect/face/zoom_test.py make SET SET_ZOOMED [--zoom 1.6]    four overlapping corners of its window
  python research/detect/face/inject_test.py run SET_ZOOMED OUT.npz --hold 2   on the camera
  python research/detect/face/zoom_test.py score SET PLAIN.npz OUT.npz [--zoom 1.6]

The enlarged parts are made from the same 384 x 256 frame, as the camera could do it: no new detail.
"""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image

import inject_test as it
import screen_test as st

X, Y, WW, WH = 32, 14, 320, 228          # the stock detector's window in the frame


def corners(zoom):
    w, h = WW / zoom, WH / zoom
    return [(x, y) for y in (Y, Y + WH - h) for x in (X, X + WW - w)]


def make(folder, out, zoom):
    pictures = np.load(folder / 'pictures.npy', mmap_mode='r')
    out.mkdir(parents=True, exist_ok=False)
    tiles = np.full((len(pictures) * 4, 256, 384), st.GREY, np.uint8)
    for n, p in enumerate(pictures):
        img = Image.fromarray(np.asarray(p))
        for k, (x, y) in enumerate(corners(zoom)):
            tiles[4 * n + k, Y:Y + WH, X:X + WW] = np.asarray(
                img.resize((WW, WH), Image.Resampling.BILINEAR, (x, y, x + WW / zoom, y + WH / zoom)))
    np.save(out / 'pictures.npy', tiles)
    print(f'{out}: {len(tiles)} parts')


def last(path):
    return [it.parse(frames[-1].tobytes()) for frames in np.load(path)['raw']]


def merge(plain, zoomed, largest, level):
    """The plain detections, plus those of the enlarged parts that are near none of them."""
    out = [(x, y, s, 2000.0) for x, y, s, _ in plain]
    for x, y, s, score in sorted(zoomed, key=lambda d: -d[3]):
        if s < largest and score >= level and all(np.hypot(x - a, y - b) > 0.5 * max(s, c) for a, b, c, _ in out):
            out.append((x, y, s, score))
    return out


def score(folder, plain, zoomed, zoom):
    pictures, truth = np.load(folder / 'pictures.npy', mmap_mode='r'), json.loads((folder / 'truth.json').read_text())
    parts = last(zoomed)
    good = lambda r: r['state'] == 2 and not r['damaged'] and (r['w'], r['h']) == (WW, WH)
    print(f'{len(parts)} parts, {sum(map(good, parts))} sound')
    _, truths, areas, stock, kept = it.prepare(pictures, truth, [[r] for r in last(plain)])
    rows, found = {}, []
    for n in kept:
        ds = []
        for k, (x0, y0) in enumerate(corners(zoom)):
            r = parts[4 * n + k] if 4 * n + k < len(parts) else None
            if r is None or not good(r):
                continue
            for x, y, s, c in r['items']:
                # a box cut by an inner edge of the part belongs to its neighbour
                ds.append(((x - X) / zoom + x0, (y - Y) / zoom + y0, s / zoom, c))
        found.append(ds)
    use = [i for i, n in enumerate(kept) if 4 * n + 3 < len(parts)]
    truths, stock, found = ([a[i] for i in use] for a in (truths, stock, found))
    rows['stock alone'] = stock
    rows['enlarged alone'] = [merge([], f, 999, 0) for f in found]
    for largest in (40, 999):
        for level in (0, 900, 1000):
            rows[f'+ enlarged <{largest} px, score {level}+'] = [merge(s, f, largest, level) for s, f in zip(stock, found)]
    print(f"{len(use)} pictures\n{'':36}{'false':>6}{'found':>16}{'20-40':>10}{'40-80':>8}{'80+':>8}")
    for name, dets in rows.items():
        f, got, of, by = st.numbers(st.tally(dets, truths)[0], -np.inf)
        print(f'{name:36}{f:6}{got:6}/{of} {got / max(of, 1):6.1%}' + ''.join(f'{a / max(b, 1):8.0%}' for a, b in by))
    return truths, stock, found


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('what', choices=('make', 'score'))
    p.add_argument('paths', nargs='+', type=Path)
    p.add_argument('--zoom', type=float, default=1.6)
    a = p.parse_args()
    (make if a.what == 'make' else score)(*a.paths, a.zoom)


if __name__ == '__main__':
    main()
