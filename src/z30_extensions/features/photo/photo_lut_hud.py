# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Build-time 8x16 1-bit ASCII bitmap font for the Photo LUT live-view HUD toast.

Rasterizes printable ASCII 0x20..0x7E from the camera's own UI font (HANS_FONT via
photo/font_raster.py) into 95 x 16 = 1520 bytes (bit 7 = leftmost pixel).
The HUD renders directly onto DISP1 overlay VRAM (avoiding any conflict with the
0x103BC4D0 draw hook used by focus-lock / ready-banner / battery-percent).
"""
from . import font_raster as art
from ...platform.fonts import HANS_FONT

FIRST_CHAR = 0x20
CHAR_COUNT = 95       # 0x20..0x7E
GLYPH_W = 12          # native 12x24 1-bit glyphs (2 bytes/row -> 48 bytes/char, 4560 bytes total)
GLYPH_H = 24
GLYPH_BYTES = GLYPH_H * 2
GLYPH_STEP = 13       # 12 px glyph + 1 px spacing -> crisp, smooth, zero 2x blockiness

# Centered OpenVG RGBA8888 pill near top of 720x480 live view (drawn via ready_banner's
# flicker-free 0x103BC4D0 OpenVG hook: 384 % 16 == 0, 32 % 8 == 0, 256-byte aligned).
HUD_X = 168
HUD_Y = 58
HUD_W = 384
HUD_H = 32
HUD_TEXT_X = 12       # left padding inside pill
HUD_TEXT_Y = 4        # vertical centering: (32 - 24) // 2
HUD_MAX_CHARS = (HUD_W - 2 * HUD_TEXT_X) // GLYPH_STEP  # 27 chars
HUD_PIXEL_BYTES = HUD_W * HUD_H * 4                     # 49152 bytes (RGBA8888)
HUD_PIXEL_ALIGN = 256
HUD_TIMEOUT_MS = 3000

# Nikon Picture-Control-style LUT picker of the i menu (OK on the Photo LUT cell opens it,
# left / right and the dials choose, OK closes). It sits above the i-menu title
# (title clear 88,228..272, grid 280..424; docs/portrait-ui.md), over the live view, so
# the stock grid stays intact and the live preview shows the chosen LUT.
# Shares the same 256-byte-aligned pixel buffer as the top HUD (PICKER_PIXEL_BYTES >= HUD_PIXEL_BYTES).
PICKER_X = 72
PICKER_Y = 156
PICKER_W = 576          # 576 % 16 == 0
PICKER_H = 64           # 64 % 8 == 0
PICKER_TEXT_X = 12
PICKER_TEXT_Y = 4
PICKER_MAX_CHARS = (PICKER_W - 2 * PICKER_TEXT_X) // GLYPH_STEP  # 42 chars
PICKER_PIXEL_BYTES = PICKER_W * PICKER_H * 4                     # 147456 bytes (RGBA8888)
PICKER_TILES = 9        # 9 visible tiles x 60 px + 2 px gap = 556 px, centered at x = 10
PICKER_TILE_X0 = 10
PICKER_TILE_Y = 35
PICKER_TILE_W = 60
PICKER_TILE_H = 26
PICKER_TILE_STEP = 62

_FONT_CACHE = {}


def build_font_bitmap(image):
    """Return 95 * 48 = 4560 bytes of native 12x24 1-bit ASCII glyphs rasterized from IMAGE."""
    key = id(image)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    out = bytearray(CHAR_COUNT * GLYPH_BYTES)
    px_h = 22.0
    scale = px_h / art.EM_SIZE * art.SAMPLES
    half = (art.SAMPLES * art.SAMPLES) // 2
    for idx in range(CHAR_COUNT):
        ch = chr(FIRST_CHAR + idx)
        if ch == ' ':
            continue
        try:
            glyph, advance = art._glyph(image, HANS_FONT, ch)
        except Exception:
            continue
        if not glyph.contours:
            continue
        adv_px = max(1.0, advance * px_h / art.EM_SIZE)
        # Fit wide glyphs (M, W, @) cleanly inside the 12 px cell while centering narrow ones.
        sx = min(1.0, 11.5 / adv_px)
        pen_x = max(0.0, (GLYPH_W - adv_px * sx) * 0.5) * art.SAMPLES
        polys = [
            [(pen_x + x * scale * sx, (art.ASCENT - y) * scale)
             for x, y in art._flatten(contour)]
            for contour in glyph.contours
        ]
        cover = art._fill(art._edges(polys), GLYPH_W, GLYPH_H)
        base = idx * GLYPH_BYTES
        for y in range(GLYPH_H):
            row_bits = 0
            row_off = y * GLYPH_W
            for x in range(GLYPH_W):
                if cover[row_off + x] >= half:
                    row_bits |= 0x8000 >> x
            out[base + y * 2] = row_bits & 0xFF
            out[base + y * 2 + 1] = (row_bits >> 8) & 0xFF
    data = bytes(out)
    _FONT_CACHE[key] = data
    return data
