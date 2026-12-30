# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Make an on-screen colour chart for checking the live-view LUT preview against the photo.

Show the PNG full screen on a computer monitor and photograph or capture it with the
camera. The chart has 72 patches: 12 grey steps, the 24 common sRGB ColorChecker
approximations, and 12 hues at three levels (vivid, pastel, dark). Four corner markers
(white square, black centre) let a later script find the chart and sample each patch.

Next to the PNG goes a JSON with each patch's sRGB value and its centre/size in
normalised chart coordinates (0..1 between the marker centres), so the diagnostic
can sample live-view frames and JPEGs the same way.

Usage: make_lut_chart.py [--width 1920] [--height 1080] [--out build/lut-chart]
"""
import argparse
import colorsys
import json
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]

COLS, ROWS = 9, 8
BACKGROUND = (128, 128, 128)   # neutral surround; no patch shares this value

# Commonly cited sRGB approximations of the 24 ColorChecker Classic patches.
COLORCHECKER = (
    ('dark_skin', (115, 82, 68)), ('light_skin', (194, 150, 130)), ('blue_sky', (98, 122, 157)),
    ('foliage', (87, 108, 67)), ('blue_flower', (133, 128, 177)), ('bluish_green', (103, 189, 170)),
    ('orange', (214, 126, 44)), ('purplish_blue', (80, 91, 166)), ('moderate_red', (193, 90, 99)),
    ('purple', (94, 60, 108)), ('yellow_green', (157, 188, 64)), ('orange_yellow', (224, 163, 46)),
    ('blue', (56, 61, 150)), ('green', (70, 148, 73)), ('red', (175, 54, 60)),
    ('yellow', (231, 199, 31)), ('magenta', (187, 86, 149)), ('cyan', (8, 133, 161)),
    ('white', (243, 243, 242)), ('neutral_8', (200, 200, 200)), ('neutral_65', (160, 160, 160)),
    ('neutral_5', (122, 122, 121)), ('neutral_35', (85, 85, 85)), ('black', (52, 52, 52)),
)


def patches():
    out = []
    for i in range(12):                     # grey steps, even in sRGB code value
        v = round(255 * i / 11)
        out.append((f'grey_{i:02d}', (v, v, v)))
    out.extend(COLORCHECKER)
    for level, s, v in (('vivid', 0.9, 0.9), ('pastel', 0.4, 0.85), ('dark', 0.7, 0.35)):
        for k in range(12):
            r, g, b = colorsys.hsv_to_rgb(k / 12, s, v)
            out.append((f'{level}_h{k * 30:03d}', (round(r * 255), round(g * 255), round(b * 255))))
    assert len(out) == COLS * ROWS
    return out


def make(width, height):
    img = np.empty((height, width, 3), np.uint8)
    img[:] = BACKGROUND
    m = round(min(width, height) * 0.06)    # marker size
    pad = m // 2
    # Marker centres define the chart frame.
    centres = [(pad + m / 2, pad + m / 2), (width - pad - m / 2, pad + m / 2),
               (width - pad - m / 2, height - pad - m / 2), (pad + m / 2, height - pad - m / 2)]
    for cx, cy in centres:
        x0, y0 = round(cx - m / 2), round(cy - m / 2)
        img[y0:y0 + m, x0:x0 + m] = 255
        q = m // 4
        img[y0 + q:y0 + m - q, x0 + q:x0 + m - q] = 0
    fx0, fy0 = centres[0]
    fx1, fy1 = centres[2]
    # Patch grid inside the markers, leaving a margin so markers never touch patches.
    gx0, gx1 = fx0 + m, fx1 - m
    gy0, gy1 = fy0 + m * 0.2, fy1 - m * 0.2
    cw, ch = (gx1 - gx0) / COLS, (gy1 - gy0) / ROWS
    fill = 0.84                             # patch size as a share of its cell
    layout = []
    for idx, (name, rgb) in enumerate(patches()):
        r, c = divmod(idx, COLS)
        cx, cy = gx0 + (c + 0.5) * cw, gy0 + (r + 0.5) * ch
        w, h = cw * fill, ch * fill
        img[round(cy - h / 2):round(cy + h / 2), round(cx - w / 2):round(cx + w / 2)] = rgb
        layout.append(dict(name=name, srgb=list(rgb),
                           centre=[(cx - fx0) / (fx1 - fx0), (cy - fy0) / (fy1 - fy0)],
                           size=[w / (fx1 - fx0), h / (fy1 - fy0)]))
    meta = dict(width=width, height=height, background=list(BACKGROUND),
                markers_px=[list(p) for p in centres], marker_size_px=m,
                frame='normalised: (0,0) top-left marker centre, (1,1) bottom-right marker centre',
                patches=layout)
    return Image.fromarray(img), meta


def main():
    p = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    p.add_argument('--width', type=int, default=1920)
    p.add_argument('--height', type=int, default=1080)
    p.add_argument('--out', type=Path, default=ROOT / 'build' / 'lut-chart')
    a = p.parse_args()
    img, meta = make(a.width, a.height)
    a.out.mkdir(parents=True, exist_ok=True)
    stem = f'lut-chart-{a.width}x{a.height}'
    img.save(a.out / f'{stem}.png')
    (a.out / f'{stem}.json').write_text(json.dumps(meta, indent=1))
    print(a.out / f'{stem}.png')


if __name__ == '__main__':
    main()
