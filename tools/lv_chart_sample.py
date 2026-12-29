# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Sample the colour-chart patches in a photo or live-view frame of tools/make_lut_chart.py.

Finds the four corner markers (white squares with a black centre), maps the chart's
normalised patch centres into the image with a homography, and takes the median of the
inner part of each patch. Prints or saves a JSON list of {name, srgb (chart value), rgb
(measured, 0..255)}.

  python tools/lv_chart_sample.py build/lv-grab/chart-off/mean.png --out build/lv-grab/chart-off/patches.json
  python tools/lv_chart_sample.py IMAGE --debug build/lv-grab/debug.png   # draw markers and sample boxes

--chart names the chart JSON (default build/lut-chart/lut-chart-2560x1440.json; the
patch layout is the same for every chart size).
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CHART = ROOT / 'build' / 'lut-chart' / 'lut-chart-2560x1440.json'


def _components(mask):
    """Connected components of a boolean mask: list of (count, cy, cx, y0, y1, x0, x1)."""
    h, w = mask.shape
    labels = np.zeros((h, w), np.int32)
    out, current = [], 0
    for y, x in zip(*np.nonzero(mask)):
        if labels[y, x]:
            continue
        current += 1
        stack, pixels = [(y, x)], []
        labels[y, x] = current
        while stack:
            cy, cx = stack.pop()
            pixels.append((cy, cx))
            for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not labels[ny, nx]:
                    labels[ny, nx] = current
                    stack.append((ny, nx))
        p = np.array(pixels)
        out.append((len(p), p[:, 0].mean(), p[:, 1].mean(), p[:, 0].min(), p[:, 0].max(), p[:, 1].min(), p[:, 1].max()))
    return out


def find_markers(img):
    """Centres (x, y) of the four corner markers: top-left, top-right, bottom-right, bottom-left.

    A marker is a dark blob enclosed by a bright ring. Candidates are small, roughly
    square dark components; a marker's ring (just outside the blob) must be clearly
    brighter than both the blob and the chart background further out. Everything is
    relative, so dim or bright frames work alike.
    """
    grey = img.mean(axis=2)
    h, w = grey.shape
    dark = grey < 0.25 * np.percentile(grey, 99.5)

    def box_mean(y0, y1, x0, x1):
        box = grey[max(0, y0):max(0, y1), max(0, x0):max(0, x1)]
        return box.mean() if box.size else np.nan

    candidates = []
    min_count = max(4, int(0.00008 * h * w))
    for count, cy, cx, y0, y1, x0, x1 in _components(dark):
        bh, bw = y1 - y0 + 1, x1 - x0 + 1
        if count < min_count or count > 0.002 * h * w or not 0.5 < bh / bw < 2 or count < 0.5 * bh * bw:
            continue
        r = max(bh, bw)
        centre = box_mean(y0, y1 + 1, x0, x1 + 1)
        # the four sides of the ring, each one blob-size wide, and the background beyond
        sides = [box_mean(y0 - r, y0, x0, x1 + 1), box_mean(y1 + 1, y1 + 1 + r, x0, x1 + 1),
                 box_mean(y0, y1 + 1, x0 - r, x0), box_mean(y0, y1 + 1, x1 + 1, x1 + 1 + r)]
        outer = [box_mean(y0 - 3 * r, y0 - 2 * r, x0, x1 + 1), box_mean(y1 + 1 + 2 * r, y1 + 1 + 3 * r, x0, x1 + 1),
                 box_mean(y0, y1 + 1, x0 - 3 * r, x0 - 2 * r), box_mean(y0, y1 + 1, x1 + 1 + 2 * r, x1 + 1 + 3 * r)]
        outer = [v for v in outer if np.isfinite(v)]
        if (all(np.isfinite(v) and v > 2 * centre + 10 for v in sides) and outer
                and min(sides) > 1.15 * np.median(outer)):
            candidates.append((cx, cy))
    if len(candidates) < 4:
        raise SystemExit(f'Found {len(candidates)} marker candidates, need 4')
    pts = np.array(candidates)
    corners = [np.array(c) for c in ((0, 0), (w, 0), (w, h), (0, h))]
    return [tuple(pts[np.argmin(np.hypot(*(pts - c).T))]) for c in corners]


def homography(src, dst):
    a = []
    for (x, y), (u, v) in zip(src, dst):
        a.append([x, y, 1, 0, 0, 0, -u * x, -u * y, -u])
        a.append([0, 0, 0, x, y, 1, -v * x, -v * y, -v])
    _, _, vt = np.linalg.svd(np.array(a, float))
    return vt[-1].reshape(3, 3) / vt[-1, -1]


def project(hm, x, y):
    u, v, s = hm @ np.array([x, y, 1.0])
    return u / s, v / s


def sample(img, chart, inner=0.5, debug=None):
    markers = find_markers(img)
    hm = homography([(0, 0), (1, 0), (1, 1), (0, 1)], markers)
    out = []
    draw = ImageDraw.Draw(debug) if debug is not None else None
    for p in chart['patches']:
        (cx, cy), (sw, sh) = p['centre'], p['size']
        corners = [project(hm, cx + dx * sw * inner / 2, cy + dy * sh * inner / 2)
                   for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        x0, x1 = int(np.ceil(min(xs))), int(np.floor(max(xs)))
        y0, y1 = int(np.ceil(min(ys))), int(np.floor(max(ys)))
        region = img[y0:y1 + 1, x0:x1 + 1].reshape(-1, 3)
        if len(region) == 0:
            raise SystemExit(f'Patch {p["name"]} samples no pixels')
        out.append(dict(name=p['name'], srgb=p['srgb'], rgb=[float(v) for v in np.median(region, axis=0)],
                        pixels=len(region)))
        if draw:
            draw.rectangle((x0, y0, x1, y1), outline=(255, 0, 255))
    if draw:
        for x, y in markers:
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), outline=(0, 255, 0), width=2)
    return out, markers


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0],
                                formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    p.add_argument('image', type=Path)
    p.add_argument('--chart', type=Path, default=DEFAULT_CHART)
    p.add_argument('--out', type=Path)
    p.add_argument('--debug', type=Path)
    a = p.parse_args()
    pil = Image.open(a.image).convert('RGB')
    debug = pil.copy() if a.debug else None
    patches, markers = sample(np.asarray(pil, np.float64), json.loads(a.chart.read_text()), debug=debug)
    if debug is not None:
        debug.save(a.debug)
    text = json.dumps(dict(image=str(a.image), markers=[[round(x, 1), round(y, 1)] for x, y in markers],
                           patches=patches), indent=1)
    if a.out:
        a.out.write_text(text)
        print(f'{len(patches)} patches -> {a.out}')
    else:
        sys.stdout.write(text + '\n')


if __name__ == '__main__':
    main()
