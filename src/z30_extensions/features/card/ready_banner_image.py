# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Build-time pixels of the live-view ready mark: a check, no plate.

One 48 x 48 image for every language: a white check with a solid dark edge, at the
size and weight of the camera's own live-view OSD icons, so it reads as part of the
OSD instead of a sticker over the picture. The three 480 x 48 text banners it
replaces were 270 KB of the card file; this is 9 KB. Everything is drawn here as
polygons and filled with a nonzero-winding scanline filler at 4x4 samples per pixel,
in pure Python, so builds need no imaging library. 32-bit pixels in memory order
R, G, B, A (OpenVG VG_sABGR_8888, not premultiplied).
"""
import math
import struct
import zlib
from functools import lru_cache

SIZE = 48
SAMPLES = 4
OUTLINE = (10, 10, 10, 225)
CHECK = (255, 255, 255, 250)

CHECK_POINTS = ((9.6, 25.6), (19.2, 34.7), (38.6, 13.9))
CHECK_W = 5.6
OUTLINE_W = CHECK_W + 3.4


def _arc(cx, cy, r, start, end, steps=8):
    return [(cx + r * math.cos(math.radians(start + (end - start) * i / steps)),
             cy + r * math.sin(math.radians(start + (end - start) * i / steps)))
            for i in range(steps + 1)]


def rounded_rect(x0, y0, x1, y1, r, steps=8):
    """Closed polygon of a rounded rectangle, clockwise on screen (y down)."""
    points = []
    points += _arc(x1 - r, y0 + r, r, -90, 0, steps)
    points += _arc(x1 - r, y1 - r, r, 0, 90, steps)
    points += _arc(x0 + r, y1 - r, r, 90, 180, steps)
    points += _arc(x0 + r, y0 + r, r, 180, 270, steps)
    return points


def _orient(polygon):
    """The same polygon wound clockwise, so overlapping strokes add up."""
    area = sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(polygon, polygon[1:] + polygon[:1]))
    return polygon if area > 0 else polygon[::-1]


def stroke(points, width):
    """Polygons of a round-capped, round-joined polyline."""
    half = width / 2
    polygons = []
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        nx, ny = -dy / length * half, dx / length * half
        polygons.append(_orient([(x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny), (x0 - nx, y0 - ny)]))
    for x, y in points:
        polygons.append(_orient([(x + half * math.cos(k * math.pi / 8), y + half * math.sin(k * math.pi / 8))
                                 for k in range(16)]))
    return polygons


def _edges(polygons):
    edges = []
    for poly in polygons:
        for (x0, y0), (x1, y1) in zip(poly, poly[1:] + poly[:1]):
            if y0 != y1:
                edges.append((x0, y0, x1, y1, 1 if y1 > y0 else -1))
    return edges


def _cover(edges, width, height):
    """Coverage 0..1 per pixel (row-major) for `edges`, 4x4 samples a pixel."""
    sample_w = width * SAMPLES
    cover = [0.0] * (width * height)
    scaled = [(x0 * SAMPLES, y0 * SAMPLES, x1 * SAMPLES, y1 * SAMPLES, direction)
              for x0, y0, x1, y1, direction in edges]
    for sy in range(height * SAMPLES):
        yc = sy + 0.5
        crossings = []
        for x0, y0, x1, y1, direction in scaled:
            if (y0 <= yc < y1) or (y1 <= yc < y0):
                crossings.append((x0 + (yc - y0) * (x1 - x0) / (y1 - y0), direction))
        if not crossings:
            continue
        crossings.sort()
        winding, row = 0, (sy // SAMPLES) * width
        for (xa, direction), (xb, _) in zip(crossings, crossings[1:] + [(sample_w, 0)]):
            winding += direction
            if winding:
                a, b = max(0, int(xa + 0.5)), min(sample_w, int(xb + 0.5))
                for sx in range(a, b):
                    cover[row + sx // SAMPLES] += 1 / (SAMPLES * SAMPLES)
    return cover


def _over(dst, cover, colour):
    """Composite `colour` over the float RGBA image `dst` with per-pixel `cover`."""
    r, g, b, a = colour
    src_a = a / 255
    for index, coverage in enumerate(cover):
        if not coverage:
            continue
        alpha = coverage * src_a
        if alpha <= 0:
            continue
        out = index * 4
        keep = 1 - alpha
        dst_a = dst[out + 3]
        for channel, value in enumerate((r, g, b)):
            dst[out + channel] = value * alpha + dst[out + channel] * dst_a * keep
        dst[out + 3] = alpha + dst_a * keep


@lru_cache(maxsize=None)
def badge():
    """(size, size, RGBA bytes) of the ready mark."""
    size = SIZE
    image = [0.0] * (size * size * 4)
    # A dark outline under the white stroke keeps the mark readable on a bright sky
    # without a plate behind it, the way the camera draws its own OSD glyphs.
    _over(image, _cover(_edges(stroke(CHECK_POINTS, OUTLINE_W)), size, size), OUTLINE)
    _over(image, _cover(_edges(stroke(CHECK_POINTS, CHECK_W)), size, size), CHECK)
    out = bytearray(size * size * 4)
    for index in range(size * size):
        alpha = image[index * 4 + 3]
        out[index * 4 + 3] = round(min(alpha, 1) * 255)
        if alpha > 0:
            for channel in range(3):
                out[index * 4 + channel] = round(min(max(image[index * 4 + channel] / alpha, 0), 255))
    return size, size, bytes(out)


def png(width, height, rgba):
    """A plain RGBA PNG (preview only)."""
    raw = b''.join(b'\0' + rgba[y * width * 4:(y + 1) * width * 4] for y in range(height))

    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))

    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))
