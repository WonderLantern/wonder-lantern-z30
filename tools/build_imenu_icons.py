# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Draw the i-menu item icons for imenu-page2's extension items.

The stock i-menu / f1 item icons (image table 0x10E41BFC) are 8-bit grey PNGs
used as masks: white symbol on black, 72 x 36 (or 36 x 36), recoloured by the
firmware (black on the yellow focus). These are drawn the same way, in the
condensed bold lettering of the stock "QUAL" / "SIZE" icons where they are text.
Writes src/z30_extensions/platform/imenu_icon_<item>.png; builds only read those
files (Pillow is needed here, not for builds).

Usage: build_imenu_icons.py [--preview build/imenu-icons.png]
"""
import argparse
import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'src/z30_extensions/platform'
W, H, S = 72, 36, 8
ITEMS = ('aspect', 'grain', 'plut', 'stamp', 'soft', 'skin', 'np3')
# Photo aspect, one per profile (aspect/ui.py NAMES): the frame in that ratio and its label.
# Film grain: its styles (host/film_grain.py STYLES; the strength is not shown). Photo LUT:
# OFF and its slots; Cloud Color (np3) has the same values with its own symbol.
GRAINS = ('OFF', 'FUJI', 'HP5')
LUTS = ('OFF', *(str(k) for k in range(1, 17)))
SOFTS = ('OFF', 'W1', 'W2', 'W3', 'B1', 'B2', 'B3')
SKINS = ('OFF', 'L', 'M', 'H')
# Date stamp, one per format (date_stamp_ui FORMAT_LABELS; hm = hour:minute).
STAMPS = ('OFF', 'YMD', 'YMDhm', 'MDY', 'DMY', 'Dhm', 'Y-M-D')
# Date stamp styles (host/date_stamp.py COLORS, then the same with GLOW_FLAG): a dot plain, a
# sun with rays glowing.
STAMP_COLORS = ('ORG', 'RED', 'YEL', 'WHT')
ASPECTS = (('OFF', 3 / 2), ('4:3', 4 / 3), ('5:4', 5 / 4), ('2:1', 2), ('2.35', 2.35), ('2.39', 2.39), ('XPAN', 65 / 24))
CW, CH = 88, 32
TEXT = dict(grain='GRAIN', plut='LUT', stamp='DATE', soft='SOFT', skin='SKIN', np3='CLOUD')


def font(size):
    for name in ('bahnschrift.ttf', 'C:/Windows/Fonts/bahnschrift.ttf', 'DejaVuSansCondensed-Bold.ttf',
                 '/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf', 'arialbd.ttf'):
        try:
            f = ImageFont.truetype(name, size)
        except OSError:
            continue
        try:
            f.set_variation_by_axes([700, 75])     # Bahnschrift: bold, condensed
        except Exception:
            pass
        return f
    raise SystemExit('No condensed bold font found')


def draw(item):
    big = Image.new('L', (W * S, H * S), 0)
    d = ImageDraw.Draw(big)
    if item == 'aspect':
        # A 3:2 frame with a dashed 1:1 crop inside it.
        x0, y0, x1, y1 = 14 * S, 4 * S, 58 * S, 32 * S
        d.rectangle((x0, y0, x1, y1), outline=255, width=3 * S)
        cx0, cx1 = 25 * S, 47 * S
        for x in (cx0, cx1):
            y = y0 + 3 * S
            while y < y1 - 3 * S:
                d.rectangle((x - S, y, x + S, min(y + 4 * S, y1 - 3 * S)), fill=255)
                y += 7 * S
    else:
        text = TEXT[item]
        size = 34 * S
        f = font(size)
        while d.textlength(text, font=f) > (W - 6) * S:
            size -= S
            f = font(size)
        box = d.textbbox((0, 0), text, font=f)
        d.text(((W * S - (box[2] - box[0])) // 2 - box[0], (H * S - (box[3] - box[1])) // 2 - box[1]),
               text, font=f, fill=255)
    return big.resize((W, H), Image.LANCZOS)


def calendar(d, x0, y0, size):
    """A small calendar: frame, a filled header band and two binder rings."""
    s = size
    d.rectangle((x0, y0 + s * 3 // 16, x0 + s - 1, y0 + s - 1), outline=255, width=max(2, s // 10))
    d.rectangle((x0, y0 + s * 3 // 16, x0 + s - 1, y0 + s * 7 // 16), fill=255)
    for rx in (x0 + s * 5 // 16, x0 + s * 11 // 16):
        d.rectangle((rx - s // 16, y0, rx + s // 16, y0 + s * 5 // 16), fill=255)
    for gx in range(3):
        for gy in range(2):
            cx, cy = x0 + s * (4 + 4 * gx) // 16, y0 + s * (10 + 3 * gy) // 16
            d.rectangle((cx - s // 24, cy - s // 24, cx + s // 24, cy + s // 24), fill=255)


def stamp_symbol(d):
    calendar(d, 1 * S, 1 * S, 30 * S)


def dot_symbol(d):
    d.ellipse((7 * S, 8 * S, 23 * S, 24 * S), fill=255)


def glow_symbol(d):
    import math
    cx, cy = 15 * S, 16 * S
    d.ellipse((cx - 6 * S, cy - 6 * S, cx + 6 * S, cy + 6 * S), fill=255)
    for k in range(8):
        a = k * math.pi / 4
        d.line((cx + math.cos(a) * 9 * S, cy + math.sin(a) * 9 * S,
                cx + math.cos(a) * 14 * S, cy + math.sin(a) * 14 * S), fill=255, width=3 * S)


def draw_aspect(label, ratio):
    big = Image.new('L', (CW * S, CH * S), 0)
    d = ImageDraw.Draw(big)
    bw, bh = 30 * S, 24 * S
    w, h = (bw, round(bw / ratio)) if bw / ratio <= bh else (round(bh * ratio), bh)
    x0, y0 = 1 * S + (bw - w) // 2, (CH * S - h) // 2
    d.rectangle((x0, y0, x0 + w - 1, y0 + h - 1), outline=255, width=3 * S)
    size = 30 * S
    f = font(size)
    box = d.textbbox((0, 0), label, font=f)
    while box[3] - box[1] > 24 * S or box[2] - box[0] > (CW - 36) * S:
        size -= S
        f = font(size)
        box = d.textbbox((0, 0), label, font=f)
    d.text((35 * S - box[0], (CH * S - (box[3] - box[1])) // 2 - box[1]), label, font=f, fill=255)
    return big.resize((CW, CH), Image.LANCZOS)


def draw_labelled(symbol, label):
    big = Image.new('L', (CW * S, CH * S), 0)
    d = ImageDraw.Draw(big)
    symbol(d)
    size = 30 * S
    f = font(size)
    box = d.textbbox((0, 0), label, font=f)
    while box[3] - box[1] > 24 * S or box[2] - box[0] > (CW - 35) * S:
        size -= S
        f = font(size)
        box = d.textbbox((0, 0), label, font=f)
    d.text((34 * S - box[0], (CH * S - (box[3] - box[1])) // 2 - box[1]), label, font=f, fill=255)
    return big.resize((CW, CH), Image.LANCZOS)


def grain_symbol(d):
    """A film frame (sprocket holes top and bottom) with grain dots."""
    x0, y0, x1, y1 = 1 * S, 3 * S, 30 * S, 29 * S
    d.rectangle((x0, y0, x1, y1), outline=255, width=2 * S)
    for x in range(x0 + 3 * S, x1 - 2 * S, 6 * S):
        for y in (y0 + 2 * S, y1 - 4 * S):
            d.rectangle((x, y, x + 2 * S, y + 2 * S), fill=255)
    for gx, gy in ((7, 12), (14, 15), (21, 11), (10, 19), (18, 20), (24, 17), (12, 9)):
        d.ellipse(((gx - 1) * S, (gy - 1) * S, (gx + 1) * S, (gy + 1) * S), fill=255)


def lut_symbol(d):
    """Three overlapping frames: a colour look."""
    for k in range(3):
        o = k * 5 * S
        d.rectangle((1 * S + o, 4 * S + o, 19 * S + o, 18 * S + o), outline=255, width=2 * S)


def cloud_symbol(d):
    """A cloud outline: Cloud Color (the union of its puffs, then the same shrunk in black)."""
    for inset, fill in ((0, 255), (5 * S // 2, 0)):
        for cx, cy, radius in ((8, 19, 7), (16, 13, 9), (24, 19, 7)):
            q = radius * S - inset
            d.ellipse((cx * S - q, cy * S - q, cx * S + q, cy * S + q), fill=fill)
        d.rectangle((8 * S, 16 * S, 24 * S, 26 * S - inset), fill=fill)


def draw_dial_plut(label):
    """64x32 Fn+dial horizontal strip tile matching Nikon's Picture Control tiles (64x32 MASK)."""
    dw, dh = 64, 32
    big = Image.new('L', (dw * S, dh * S), 0)
    d = ImageDraw.Draw(big)
    for k in range(3):
        o = k * 4 * S
        d.rectangle((1 * S + o, 4 * S + o, 17 * S + o, 18 * S + o), outline=255, width=2 * S)
    size = 28 * S
    f = font(size)
    box = d.textbbox((0, 0), label, font=f)
    while box[3] - box[1] > 24 * S or box[2] - box[0] > (dw - 31) * S:
        size -= S
        f = font(size)
        box = d.textbbox((0, 0), label, font=f)
    tx = 29 * S + ((dw - 30) * S - (box[2] - box[0])) // 2 - box[0]
    ty = (dh * S - (box[3] - box[1])) // 2 - box[1]
    d.text((tx, ty), label, font=f, fill=255)
    return big.resize((dw, dh), Image.LANCZOS)


def soft_symbol(d):
    """Concentric glowing halo circles representing soft focus mist."""
    cx, cy = 16 * S, 16 * S
    d.ellipse((cx - 12 * S, cy - 12 * S, cx + 12 * S, cy + 12 * S), outline=110, width=2 * S)
    d.ellipse((cx - 8 * S, cy - 8 * S, cx + 8 * S, cy + 8 * S), outline=190, width=2 * S)
    d.ellipse((cx - 4 * S, cy - 4 * S, cx + 4 * S, cy + 4 * S), fill=255)


def skin_symbol(d):
    """Portrait head-and-shoulders silhouette with a small sparkle."""
    d.ellipse((9 * S, 3 * S, 21 * S, 15 * S), outline=255, width=2 * S)
    d.arc((4 * S, 16 * S, 26 * S, 34 * S), start=180, end=360, fill=255, width=2 * S)
    # Sparkle at top-right
    sx, sy = 25 * S, 7 * S
    d.line((sx - 3 * S, sy, sx + 3 * S, sy), fill=255, width=2 * S)
    d.line((sx, sy - 3 * S, sx, sy + 3 * S), fill=255, width=2 * S)


def draw_badge(label):
    """Centered bold text badge for double-row strip level / strength icons."""
    big = Image.new('L', (CW * S, CH * S), 0)
    d = ImageDraw.Draw(big)
    size = 30 * S
    f = font(size)
    box = d.textbbox((0, 0), label, font=f)
    while box[3] - box[1] > 24 * S or box[2] - box[0] > (CW - 8) * S:
        size -= S
        f = font(size)
        box = d.textbbox((0, 0), label, font=f)
    d.text(((CW * S - (box[2] - box[0])) // 2 - box[0], (CH * S - (box[3] - box[1])) // 2 - box[1]),
           label, font=f, fill=255)
    return big.resize((CW, CH), Image.LANCZOS)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--preview', type=Path)
    a = p.parse_args()
    icons = {item: draw(item) for item in ITEMS}
    icons.update({f'aspect_{n}': draw_aspect(label, ratio) for n, (label, ratio) in enumerate(ASPECTS)})
    icons.update({f'grain_{n}': draw_labelled(grain_symbol, label) for n, label in enumerate(GRAINS)})
    icons.update({f'plut_{n}': draw_labelled(lut_symbol, label) for n, label in enumerate(LUTS)})
    icons.update({f'np3_{n}': draw_labelled(cloud_symbol, label) for n, label in enumerate(LUTS)})
    icons.update({f'soft_{n}': draw_labelled(soft_symbol, label) for n, label in enumerate(SOFTS)})
    icons.update({f'skin_{n}': draw_labelled(skin_symbol, label) for n, label in enumerate(SKINS)})
    icons.update({f'stamp_{n}': draw_labelled(stamp_symbol, label) for n, label in enumerate(STAMPS)})
    icons.update({f'stamp_st_{n}': draw_labelled(symbol, label) for n, (symbol, label) in
                  enumerate((s, c) for s in (dot_symbol, glow_symbol) for c in STAMP_COLORS)})
    icons.update({f'grain_lv_{n}': draw_badge(str(n + 1)) for n in range(6)})
    icons.update({f'soft_st_{n}': draw_labelled(soft_symbol, label) for n, label in enumerate(('OFF', 'W', 'B'))})
    icons.update({f'soft_lv_{n}': draw_badge(label) for n, label in enumerate(('L', 'M', 'S'))})
    icons.update({f'plut_str_{n}': draw_badge(label) for n, label in enumerate(('100%', '75%', '50%', '25%'))})
    dial_plut = {n: draw_dial_plut('OFF' if n == 0 else f'{n:02d}') for n in range(17)}
    for item, image in icons.items():
        out = io.BytesIO()
        image.save(out, 'PNG', optimize=True)
        (OUT / f'imenu_icon_{item}.png').write_bytes(out.getvalue())
        print(f'imenu_icon_{item}.png {len(out.getvalue())} bytes')
    for n, image in dial_plut.items():
        out = io.BytesIO()
        image.save(out, 'PNG', optimize=True)
        (OUT / f'dial_icon_plut_{n}.png').write_bytes(out.getvalue())
        print(f'dial_icon_plut_{n}.png {len(out.getvalue())} bytes')
    if a.preview:
        sheet = Image.new('L', (sum(i.width + 8 for i in icons.values()), H), 40)
        x = 0
        for image in icons.values():
            sheet.paste(image, (x, 0))
            x += image.width + 8
        a.preview.parent.mkdir(parents=True, exist_ok=True)
        sheet.resize((sheet.width * 3, sheet.height * 3), Image.NEAREST).save(a.preview)


if __name__ == '__main__':
    main()
