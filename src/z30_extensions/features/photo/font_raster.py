# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""The camera's own UI font outlines filled at build time (pure Python, no imaging library).

Until the 48 x 48 ready mark (a0232c2) these lived in card/ready_banner_image.py, which drew
its text with them; focus-lock's distance readout (photo/focus_lock_glyphs.py) still draws the
stock font's digits, so they moved here unchanged (v97): a nonzero-winding scanline filler at
SAMPLES x SAMPLES samples per pixel over the quadratic TrueType contours of the stock CJK fonts
(plus the glyphs cjk_fonts adds).
"""
from ...platform.fonts import character_map, decode_glyph, default_advances, extra_glyphs, glyph_addresses

EM_SIZE = 2048                   # font units per em (platform/fonts.py)
SAMPLES = 4
ASCENT = 1760                    # stock CJK fonts' baseline from the top, in font units


def _glyph(image, font, ch, cache={}):
    key = (id(image), font)
    if key not in cache:
        cmap = {}
        for first, glyph, run in character_map(image, font):
            for i in range(max(run, 1) if run else 1):
                cmap[first + i] = glyph + i
        cache[key] = (cmap, glyph_addresses(image, font), default_advances(image, font))
    cmap, addresses, advances = cache[key]
    extra = extra_glyphs(font)
    if ch in extra:
        glyph = decode_glyph(bytes.fromhex(extra[ch]))[0]
    else:
        gid = cmap.get(ord(ch))
        if gid is None or gid not in addresses:
            raise ValueError(f'Font {font} cannot draw {ch!r}')
        glyph = decode_glyph(image.read(addresses[gid], 0x1000))[0]
    kind = (glyph.flags >> 7) & 3
    advance = glyph.advance if kind == 3 else advances[kind]
    return glyph, advance


def _flatten(contour, steps=6):
    """TrueType contour [(x, y, on), ...] -> closed polygon (on-curve points and curve samples)."""
    pts = [(x, y, bool(on)) for x, y, on in contour]
    n = len(pts)
    if n < 2:
        return []
    seq = []
    for i, p in enumerate(pts):          # two off-curve points imply the on-curve midpoint
        q = pts[(i + 1) % n]
        seq.append(p)
        if not p[2] and not q[2]:
            seq.append(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2, True))
    k = next(i for i, p in enumerate(seq) if p[2])
    seq = seq[k:] + seq[:k]
    m, out, cur, i = len(seq), [seq[0][:2]], seq[0], 1
    while i < m + 1:
        p = seq[i % m]
        if p[2]:
            out.append(p[:2])
            cur, i = p, i + 1
            continue
        e = seq[(i + 1) % m]
        for s in range(1, steps + 1):
            t = s / steps
            u = 1 - t
            out.append((u * u * cur[0] + 2 * u * t * p[0] + t * t * e[0],
                        u * u * cur[1] + 2 * u * t * p[1] + t * t * e[1]))
        cur, i = e, i + 2
    return out[:-1]


def _edges(polygons):
    edges = []
    for poly in polygons:
        for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
            if y0 != y1:
                edges.append((x0, y0, x1, y1, 1 if y1 > y0 else -1))
    return edges


def _fill(edges, width, height):
    """Coverage 0..SAMPLES*SAMPLES per pixel (row-major) for `edges` in sample units."""
    sw = width * SAMPLES
    cover = [0] * (width * height)
    for sy in range(height * SAMPLES):
        yc = sy + 0.5
        crossings = []
        for x0, y0, x1, y1, d in edges:
            if (y0 <= yc < y1) or (y1 <= yc < y0):
                crossings.append((x0 + (yc - y0) * (x1 - x0) / (y1 - y0), d))
        if not crossings:
            continue
        crossings.sort()
        winding, row = 0, (sy // SAMPLES) * width
        for (xa, d), (xb, _) in zip(crossings, crossings[1:] + [(sw, 0)]):
            winding += d
            if winding:
                a, b = max(0, int(xa + 0.5)), min(sw, int(xb + 0.5))
                for sx in range(a, b):
                    cover[row + sx // SAMPLES] += 1
    return cover
