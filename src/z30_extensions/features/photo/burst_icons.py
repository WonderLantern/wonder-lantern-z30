# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Release icons. Rasterize the same outlines directly at both Nikon mask sizes."""

import struct
import zlib


def png(width, height, pixels):
    def chunk(tag, data):
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data))

    header = struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0)
    lines = b''.join(b'\0' + pixels[i : i + width] for i in range(0, len(pixels), width))
    return b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', header) + chunk(b'IDAT', zlib.compress(lines)) + chunk(b'IEND', b'')


def mask(name, width=64):
    # Stroke centre lines in a 64x32 grid. Keep the digit openings clear
    # at native size and allow a pixel between successive frame outlines.
    if name not in ('C20', 'C30') or width not in (64, 72):
        raise ValueError((name, width))
    paths = [
        (2, [(9, 10), (9, 29), (56, 29), (56, 10), (9, 10)]),
        (2, [(12, 6), (60, 6), (60, 25)]),
        (2.7, [(23, 16), (21, 14), (17, 14), (15, 16), (15, 23), (17, 25), (21, 25), (23, 23)]),
        (2.7, [(42, 16), (44, 14), (48, 14), (50, 16), (50, 23), (48, 25), (44, 25), (42, 23), (42, 16)]),
    ]
    if name == 'C20':
        paths.append((2.7, [(28, 16), (30, 14), (35, 14), (37, 16), (37, 18), (28, 24), (28, 25), (37, 25)]))
    else:
        paths.extend(
            [
                (2, [(16, 2), (63, 2), (63, 21)]),
                (
                    2.7,
                    [
                        (28, 15),
                        (30, 14),
                        (35, 14),
                        (37, 16),
                        (37, 18),
                        (35, 19.5),
                        (32, 19.5),
                        (35, 19.5),
                        (37, 21),
                        (37, 23),
                        (35, 25),
                        (30, 25),
                        (28, 24),
                    ],
                ),
            ]
        )
    scale = 4
    size = width * scale
    raster = bytearray(size * size // 2)
    for stroke, points in paths:
        radius = stroke * size / 128
        pts = [((x - 3) * size / 64, y * size / 64) for x, y in points]
        for (a, b), (c, d) in zip(pts, pts[1:]):
            dx, dy = c - a, d - b
            for y in range(max(0, int(min(b, d) - radius)), min(size // 2, int(max(b, d) + radius) + 1)):
                for x in range(max(0, int(min(a, c) - radius)), min(size, int(max(a, c) + radius) + 1)):
                    i, j = x + 0.5 - a, y + 0.5 - b
                    t = max(0, min(1, (i * dx + j * dy) / (dx * dx + dy * dy)))
                    if (i - dx * t) ** 2 + (j - dy * t) ** 2 <= radius**2:
                        raster[y * size + x] = 255
    return bytes(
        sum(sum(raster[j * size + x : j * size + x + scale]) for j in range(y, y + scale)) // scale**2
        for y in range(0, size // 2, scale)
        for x in range(0, size, scale)
    )


def icon(name, width):
    if width == 68:
        # Finder widget 0x34 paints the dark outline first, 2 px outside
        # the 64 x 32 foreground. Keep the holes in the glyphs transparent.
        src = mask(name)
        border = bytearray(68 * 36)
        for i, value in enumerate(src):
            if not value:
                continue
            y, x = divmod(i, 64)
            for v in range(y, y + 5):
                for u in range(x, x + 5):
                    j = v * 68 + u
                    border[j] = max(border[j], value)
        for i, value in enumerate(src):
            y, x = divmod(i, 64)
            border[(y + 2) * 68 + x + 2] -= value
        return png(68, 36, bytes(border))
    return png(width, width // 2, mask(name, width))
