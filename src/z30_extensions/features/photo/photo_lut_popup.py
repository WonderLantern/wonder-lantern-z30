# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""1:1 stock-style "Processing..." dialog sprite (384x88, 16-color indexed).

One dialog for every pre-JPEG effect (skin soften, soft focus, photo LUT, film grain):
photo_lut.plut_draw_popup paints it, parallel.par_busy is how the other effects reach it.

render(image) draws it at build time like the camera's own message boxes: a square black
box with a thin grey frame, a white hourglass and white text in the camera's own UI font
(photo/font_raster.py), anti-aliased over 13 white levels. English only, so one sprite
serves every menu language. The pre-rendered sprite below (a PC font) stays as the
fallback when the firmware image is not at hand.
"""
import base64
import struct
import zlib

WIDTH, HEIGHT = 384, 88
POS_X, POS_Y = 168, 196

# 16-entry palette: each u32 is Y | (Cb << 8) | (Cr << 16) | (Alpha << 24) in BT.601 studio swing.
PALETTE = (
    0x00808010, 0xB0808010, 0xFF80808A, 0xFF808040,
    0xF2808025, 0xF5808040, 0xF880805F, 0xFA80807E,
    0xFC80809D, 0xFE8080BA, 0xFF8080D2, 0xFF8080E2,
    0xF88D6650, 0xFC975276, 0xFFA04099, 0xFFA238B1,
)

_DATA_B64 = (
    'eNrt3D9v2kAUAHDnG4R8A9pvUPINcsbmT8NiqlaspGrEylRWT2V1IzleoyrCK399a8dILJnLwgwL'
    'I4n7zvbhQ+CQBeOT3hOy7OOIfrbfPZ8tOYqSkzgURcl9kDhyynm+IHFcnJ1/uiLSxuXHs3yBSByF'
    'i/yVzP5L9KMf/ehHP/rRj370ox/96Ec/+tGPfvSjP465vwkp/avYX03o0vwpbv0pZtWf1MXqiFuj'
    'Rrby/+k11E/jwz+mPBy22d8Sm9HebPqE305KQaPGerjRX2ilMn7Xof86bnnsQXguLH7FTEp1I15X'
    'CbVt27u37cmp/fMZW+5kT3TUQUlByUIzaI8H+FkuAdfa5zfqN7ReV9Opn2zgzpcJfhi+Lm8yqPD9'
    'm374FU2t/r/WIImmif4HSIN+JcP+lb9YiOkP5IbgH5W3/L91SCo1S/5n/99iu/hv+WGsbvxmmQxg'
    'd2jxQP1J1U/82Xp7+Ip+q0tiv9Vi7cF5eLP+pOt/8f3Zrp8dW2CPKoK/3WVXs7aTqfxn1+Darp/V'
    '/zKYK32eJ4YLRz7chUz5//r+56T8eaAVC5LEse1v4CeeCuU0OBvZ8leT/N5EyB+HjHWAD8tJfk9n'
    'ficT+RO4TKcf+5sOo9PiWEua/3hsaTnpj99p0vEvCX5IfViZaKyiGnvrzzjo3Em9fr4k10/BD9UT'
    'LsaPX9zwXOzJn0GX70SK/rl/PU++fgl+aDZvIae6fBq947fobf2O6txvuGr4Oap/vQznQAf97NLL'
    'Z0bBQvSzoQADAJZdwv0m1cLPcedvMPdZTd/hH4eOoPwMK3v97Qm9V0mqx/95FpRQ4X5RuGcpkX6L'
    'r3+lzU275mmRf9A48fOT1XIBIQwAsxeHDufBjuKuY2zavwfDc6QNgznGSf3R/W/tYEejJGz8CP2D'
    'KF3w+c/xnv/I4pfz+ecTjyo+v0U/+tGPfvSjH/3oRz/60Y9+9KMf/ehHP/rf4Zf8/VnZ31+W/f1x'
    '2d/fVyT//wn/AQY7GV8='
)


TEXT = 'Processing...'
NOTICE_TEXT = 'LUT not applied'   # after a photo whose main image got no LUT
TEXT_PX = 30                 # em height in pixels (stock dialog body text size)
BOX_ALPHA = 0xE0
FRAME_Y = 0xA0               # light grey frame, like the stock back button outline
AA_LEVELS = 13               # palette 3..15: white over the box, coverage 1/13..13/13
WHITE_Y = 0xEB
BLACK_Y = 0x10


def _ycc(y, alpha):
    return y | (0x80 << 8) | (0x80 << 16) | (alpha << 24)


def stock_palette():
    pal = [0, _ycc(BLACK_Y, BOX_ALPHA), _ycc(FRAME_Y, 0xFF)]
    for k in range(1, AA_LEVELS + 1):
        t = k / AA_LEVELS
        pal.append(_ycc(round(BLACK_Y + t * (WHITE_Y - BLACK_Y)), round(BOX_ALPHA + t * (0xFF - BOX_ALPHA))))
    return tuple(pal)


def _hourglass(x0, y0):
    """Outline hourglass (glass with a hole) and the sand heap, as polygons in pixels."""
    w, h, cap = 22, 32, 3
    cx = x0 + w / 2
    top, bot = y0 + cap, y0 + h - cap
    mid = y0 + h / 2
    neck, t = 2.0, 2.2
    outer = [(x0 + 1, top), (x0 + w - 1, top), (cx + neck + t / 2, mid), (x0 + w - 1, bot),
             (x0 + 1, bot), (cx - neck - t / 2, mid)]
    inner = [(x0 + 1 + t, top), (cx - neck + 0.3, mid), (x0 + 1 + t, bot), (x0 + w - 1 - t, bot),
             (cx + neck - 0.3, mid), (x0 + w - 1 - t, top)]
    caps = [[(x0 - 1, y0), (x0 + w + 1, y0), (x0 + w + 1, top), (x0 - 1, top)],
            [(x0 - 1, bot), (x0 + w + 1, bot), (x0 + w + 1, y0 + h), (x0 - 1, y0 + h)]]
    sand = [(cx, bot - 7), (x0 + w - 3.5, bot), (x0 + 3.5, bot)]
    trickle = [(cx - 0.8, mid), (cx + 0.8, mid), (cx + 0.8, bot - 6), (cx - 0.8, bot - 6)]
    return [outer, inner] + caps + [sand, trickle]


def _warning(x0, y0):
    """Outline triangle with an exclamation mark, as polygons in pixels."""
    w, h, t = 36, 32, 3
    cx = x0 + w / 2
    outer = [(cx, y0), (x0 + w, y0 + h), (x0, y0 + h)]
    inner = [(cx, y0 + 2.4 * t), (x0 + 1.7 * t, y0 + h - t), (x0 + w - 1.7 * t, y0 + h - t)]
    bar = [(cx - 1.8, y0 + 12), (cx + 1.8, y0 + 12), (cx + 1.3, y0 + 21), (cx - 1.3, y0 + 21)]
    dot = [(cx - 1.7, y0 + 23), (cx + 1.7, y0 + 23), (cx + 1.7, y0 + 26.4), (cx - 1.7, y0 + 26.4)]
    return [outer, inner, bar, dot]


def render(image, text=TEXT, icon=_hourglass, icon_w=22):
    """(sprite bytes, palette tuple) for the dialog drawn with the camera's font from IMAGE."""
    from ...platform.fonts import HANS_FONT
    from . import font_raster as art
    S = art.SAMPLES
    scale = TEXT_PX / art.EM_SIZE
    # The stock CJK font's Latin is fixed-width; space letters by their ink (proportional,
    # like the stock English UI): ink width + SIDE on both sides, a space is SPACE em.
    side, space = 0.06 * art.EM_SIZE, 0.28 * art.EM_SIZE
    glyphs, pen = [], 0.0
    for ch in text:
        glyph, advance = art._glyph(image, HANS_FONT, ch)
        xs = [x for contour in glyph.contours for x, _y, _on in contour]
        if not xs:
            pen += space * scale
            continue
        lo, hi = min(xs), max(xs)
        glyphs.append((pen + (side - lo) * scale, glyph))
        pen += (hi - lo + 2 * side) * scale
    text_w = pen
    gap = 14
    left = (WIDTH - (icon_w + gap + text_w)) / 2
    text_x = left + icon_w + gap
    # Centre the cap height (~0.72 em) vertically in the box.
    baseline = HEIGHT / 2 + 0.36 * TEXT_PX
    polys = []
    for gx, glyph in glyphs:
        for contour in glyph.contours:
            pts = art._flatten(contour)
            if pts:
                polys.append([((text_x + gx + x * scale) * S, (baseline - y * scale) * S) for x, y in pts])
    for poly in icon(round(left), round(HEIGHT / 2 - 16)):
        polys.append([(x * S, y * S) for x, y in poly])
    cover = art._fill(art._edges(polys), WIDTH, HEIGHT)
    full = S * S
    idx = bytearray(WIDTH * HEIGHT)
    for y in range(HEIGHT):
        for x in range(WIDTH):
            # Square box with a 2 px frame and its outermost corner pixels cut (stock look).
            edge = min(x, y, WIDTH - 1 - x, HEIGHT - 1 - y)
            corner = (x in (0, WIDTH - 1)) and (y in (0, HEIGHT - 1))
            if corner:
                v = 0
            elif edge < 2:
                v = 2
            else:
                level = round(min(cover[y * WIDTH + x], full) * AA_LEVELS / full)
                v = 2 + level if level else 1
            idx[y * WIDTH + x] = v
    out = bytearray(WIDTH * HEIGHT // 2)
    for i in range(0, WIDTH * HEIGHT, 2):
        out[i // 2] = idx[i] | (idx[i + 1] << 4)
    return bytes(out), stock_palette()


def palette_bytes(palette=PALETTE):
    return struct.pack(f"<{len(palette)}I", *palette)


def sprite_bytes():
    raw = zlib.decompress(base64.b64decode(_DATA_B64))
    assert len(raw) == (WIDTH * HEIGHT) // 2
    return raw


# Rows of the box plut_draw_popup compares before it skips a repaint: (first, step, count) in
# physical rows of the landscape box (WIDTH wide) and of the portrait box (HEIGHT wide).
CHECK_LAND = (2, 8, 11)      # rows 2, 10, ..., 82 (clear of rounded corners)
CHECK_PORT = (4, 16, 24)     # rows 4, 20, ..., 372


def _index(sprite, x, y):
    i = y * WIDTH + x
    return (sprite[i // 2] >> (4 * (i & 1))) & 15


def _alpha_rows(sprite, palette, width, rows, pixel_of):
    """Alpha bytes the blit leaves on ROWS of a box WIDTH wide; pixel_of(px, py) -> sprite
    (x, y). None when a pixel pair of a row is skipped (left as the overlay had it)."""
    alpha = [struct.unpack_from('<I', palette, 4 * k)[0] >> 24 for k in range(16)]
    out = bytearray()
    for py in rows:
        for px in range(0, width, 2):
            idx = [_index(sprite, *pixel_of(x, py)) for x in (px, px + 1)]
            if idx == [0, 0]:
                return None
            out += bytes(alpha[k] for k in idx)
    return bytes(out)


def check_table(sprite, palette):
    """Expected alpha of the sampled rows: landscape, portrait 90 deg, portrait 270 deg, one
    after the other (CHECK_LAND / CHECK_PORT rows); None when a sampled row has skipped pixels
    (then plut_draw_popup always repaints)."""
    def rows(first, step, count):
        return [first + step * k for k in range(count)]
    parts = (
        _alpha_rows(sprite, palette, WIDTH, rows(*CHECK_LAND), lambda x, y: (x, y)),
        # Portrait 90 deg: physical (px, py) <- sprite (WIDTH-1-py, px); 270 deg: (py, HEIGHT-1-px).
        _alpha_rows(sprite, palette, HEIGHT, rows(*CHECK_PORT), lambda x, y: (WIDTH - 1 - y, x)),
        _alpha_rows(sprite, palette, HEIGHT, rows(*CHECK_PORT), lambda x, y: (y, HEIGHT - 1 - x)),
    )
    return None if None in parts else b''.join(parts)


def notice_sprite(image):
    """The "LUT not applied" dialog in the palette of render(), or None without the camera's font."""
    try:
        return render(image, NOTICE_TEXT, _warning, 36)[0]
    except (ValueError, KeyError, AttributeError):
        return None


def sprite_and_palette(image=None):
    """Build-time sprite and palette bytes: the camera-font dialog, else the stored sprite."""
    if image is not None:
        try:
            sprite, palette = render(image)
            return sprite, palette_bytes(palette)
        except (ValueError, KeyError, AttributeError):
            pass
    return sprite_bytes(), palette_bytes()
