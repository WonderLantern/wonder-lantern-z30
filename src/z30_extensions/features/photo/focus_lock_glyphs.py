# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Build-time images of the focus distance readout (features/photo/focus_lock.py, v61).

The digits, '.' and 'm' come from the camera's own UI font (font 2, the one the stock
menus and info screens use), filled with the stock-font scanline filler (photo/font_raster.py; v61..v96 it was the
ready banner's, card/ready_banner_image.py); the near-end flower and infinity, which the font has not,
are drawn as outlines of the same weight. White on transparent with a soft dark edge so
they read over a bright scene, as 32-bit R, G, B, A pixels (VG_sABGR_8888); buffers are
16n x 8n as the GPU wants. Order: 0..9, '.', 'm', infinity, flower (focus_lock.c G_*).
"""
import math
import struct

from . import font_raster as art
from ...platform.fonts import HANS_FONT

TEXT_PX = 24                     # em size, as the stock live-view info text
HEIGHT = 24                      # buffer height (8n): the em box from the stock ascent
EM, ASCENT = art.EM_SIZE, art.ASCENT
S = art.SAMPLES
CHARS = '0123456789.m'
WHITE = (255, 255, 255)
EDGE = (0, 0, 0, 120)            # the soft dark edge (1 px around the coverage)


def _pixels(edges, width, height):
    cover = art._fill(edges, width, height)
    full = S * S
    alpha = [c / full for c in cover]
    out = bytearray(width * height * 4)
    for y in range(height):
        for x in range(width):
            a = alpha[y * width + x]
            # dark edge: the strongest coverage of the 8 neighbours
            e = 0.0
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    xx, yy = x + dx, y + dy
                    if (dx or dy) and 0 <= xx < width and 0 <= yy < height:
                        e = max(e, alpha[yy * width + xx])
            ea = EDGE[3] / 255 * e * (1 - a)
            oa = a + ea
            if oa <= 0:
                continue
            rgb = [round((WHITE[k] * a + EDGE[k] * ea) / oa) for k in range(3)]
            out[(y * width + x) * 4:(y * width + x) * 4 + 4] = bytes((*rgb, round(oa * 255)))
    return bytes(out)


def _char(image, ch):
    glyph, advance = art._glyph(image, HANS_FONT, ch)
    scale = TEXT_PX / EM * S
    pen = 1 * S
    polys = [[(pen + x * scale, (ASCENT - y) * scale - 1 * S) for x, y in art._flatten(c)] for c in glyph.contours]
    w = int(advance * TEXT_PX / EM + 2.999)
    if ch == '.':                                # the font's half-width cell leaves a gap: the ink only
        xs = [x for poly in polys for x, _ in poly]
        shift = min(xs) - 1 * S
        polys = [[(x - shift, y) for x, y in poly] for poly in polys]
        w = int((max(xs) - shift) / S + 2.999)
    return w, art._edges(polys)


def _ring(cx, cy, rx, ry, t, steps=40):
    """An elliptic ring (outer counter-clockwise, inner clockwise) in sample units."""
    outer = [(cx + (rx + t / 2) * math.cos(2 * math.pi * k / steps), cy + (ry + t / 2) * math.sin(2 * math.pi * k / steps))
             for k in range(steps)]
    inner = [(cx + (rx - t / 2) * math.cos(-2 * math.pi * k / steps), cy + (ry - t / 2) * math.sin(-2 * math.pi * k / steps))
             for k in range(steps)]
    return [outer, inner]


def _infinity():
    w, t = 24, 2.2 * S
    polys = _ring(7 * S, 12 * S, 5.2 * S, 4.2 * S, t) + _ring(17 * S, 12 * S, 5.2 * S, 4.2 * S, t)
    return w, art._edges(polys)


def _flower():
    """The macro (near-end) mark: a tulip head on a stem with two leaves."""
    w = 20
    s = S
    head = [(4 * s, 4 * s), (7 * s, 8 * s), (10 * s, 3 * s), (13 * s, 8 * s), (16 * s, 4 * s),
            (16 * s, 10 * s), (14.5 * s, 13 * s), (10 * s, 14.5 * s), (5.5 * s, 13 * s), (4 * s, 10 * s)]
    stem = [(9.2 * s, 14 * s), (10.8 * s, 14 * s), (10.8 * s, 22 * s), (9.2 * s, 22 * s)]
    left = [(9.5 * s, 21 * s), (4 * s, 15.5 * s), (5.5 * s, 15.5 * s), (9.5 * s, 18.5 * s)]
    right = [(10.5 * s, 21 * s), (16 * s, 15.5 * s), (14.5 * s, 15.5 * s), (10.5 * s, 18.5 * s)]
    return w, art._edges([head, stem, left[::-1], right])


def _mask(edges, width, height):
    cover = art._fill(edges, width, height)
    return [c * 2 >= S * S for c in cover]


def _runs(mask, width, height):
    out = []
    for y in range(height):
        x = 0
        while x < width:
            if mask[y * width + x]:
                x0 = x
                while x < width and mask[y * width + x]:
                    x += 1
                out.append((x0, y, x - x0))
            else:
                x += 1
    # the same run in consecutive rows: one rectangle (x, y, w, h)
    rects = []
    for x0, y, n in out:
        for r in rects:
            if r[0] == x0 and r[2] == n and r[1] + r[3] == y:
                r[3] += 1
                break
        else:
            rects.append([x0, y, n, 1])
    return [tuple(r) for r in rects]


def glyphs(image):
    """v66: [(drawn width, dark rects, white rects)] in focus_lock.c order; rects (x, y, w, h)."""
    out = []
    for item in list(CHARS) + ['inf', 'flower']:
        w, edges = _infinity() if item == 'inf' else _flower() if item == 'flower' else _char(image, item)
        bw = w + 2
        m = _mask(edges, bw, HEIGHT)
        edge = [not m[y * bw + x] and any(0 <= x + dx < bw and 0 <= y + dy < HEIGHT and m[(y + dy) * bw + x + dx]
                                          for dx in (-1, 0, 1) for dy in (-1, 0, 1))
                for y in range(HEIGHT) for x in range(bw)]
        out.append((w, _runs(edge, bw, HEIGHT), _runs(m, bw, HEIGHT)))
    return out


def place(plan):
    """The run tables and the table the payload reads: {u32 runs, u16 white, dark, drawn w, 0}."""
    table = []
    for w, dark, white in glyphs(plan.image):
        runs = b''.join(struct.pack('<BBBB', x, y, n, h) for x, y, n, h in dark + white)
        plan.alloc(bytes(-plan.address % 4))
        table.append(struct.pack('<IHHHH', plan.alloc(runs), len(white), len(dark), w, 0))
    plan.alloc(bytes(-plan.address % 4))
    return plan.alloc(b''.join(table))
