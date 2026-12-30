# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Host reference for the film-style date stamp: font, layout and pixel contract.

The digits imitate a film data back: slanted seven-segment LCD shapes whose
light is exposed onto the film through its base. Each glyph is baked at build
time into two maps on its design grid: a softened core (the exposed digit, hot
in the middle) and, on a coarser grid, the halation around it. At capture the
ARM core samples both maps bilinearly for every pixel of the stamp box, adds
the halation as light (strong in shadows, nearly invisible on bright areas)
and lays the core over it with palette colors indexed by the core value.

The ARM core in features.date_stamp must match stamp_frame() byte for byte;
tools/verify_date_stamp.py checks that in Unicorn.
"""
import functools
import math

from .lut import rgb_to_ycbcr_int

# Saved in WL.CFG (formerly WL-STAMP.CFG): new formats only ever append, so old records keep their meaning.
MODE_OFF, MODE_DATE, MODE_DATE_TIME, MODE_MDY, MODE_DMY, MODE_DAY_TIME, MODE_ISO_DATE = range(7)
# Data-back colors: the body of the digit, its overexposed center, and its halation.
# The first is the amber of an LED exposed through the film base. Cb-first
# interleaving is the same pending assumption as z30_extensions.host.lut.
PALETTE_RGB = (
    ((255, 116, 28), (255, 214, 150), (255, 84, 28)),     # orange
    ((236, 40, 30), (255, 150, 120), (210, 16, 10)),      # red
    ((250, 196, 40), (255, 242, 190), (255, 120, 20)),    # yellow
    ((236, 236, 230), (255, 255, 255), (255, 214, 170)),  # white
)
COLORS_RGB = tuple(body for body, _, _ in PALETTE_RGB)


def _ycbcr(rgb):
    """The one place stamp colors become plane bytes; swap Cb and Cr here if the camera disagrees."""
    return rgb_to_ycbcr_int(*(max(0, min(255, round(v))) for v in rgb))


COLORS = tuple(_ycbcr(rgb) for rgb in COLORS_RGB)
# The saved style word: color index in the low bits, this flag for the glow. Records
# from before the glow existed hold a bare color, so they restore with it off.
GLOW_FLAG = 4
STYLE_MAX = 2 * GLOW_FLAG - 1
if len(COLORS) != GLOW_FLAG:
    raise ValueError('Date stamp colors must fill the bits below the glow flag')

# Format tokens: the date field offsets, then literals. The year draws its apostrophe.
YEAR, MONTH, DAY, HOUR, MINUTE, TOKEN_SPACE, TOKEN_COLON, TOKEN_END = 0, 2, 3, 4, 5, 6, 7, 8
FULL_YEAR, TOKEN_DASH = 9, 10
FORMATS = {
    MODE_DATE: (YEAR, TOKEN_SPACE, MONTH, TOKEN_SPACE, DAY),
    MODE_DATE_TIME: (YEAR, TOKEN_SPACE, MONTH, TOKEN_SPACE, DAY, TOKEN_SPACE, HOUR, TOKEN_COLON, MINUTE),
    MODE_MDY: (MONTH, TOKEN_SPACE, DAY, TOKEN_SPACE, YEAR),
    MODE_DMY: (DAY, TOKEN_SPACE, MONTH, TOKEN_SPACE, YEAR),
    MODE_DAY_TIME: (DAY, TOKEN_SPACE, HOUR, TOKEN_COLON, MINUTE),
    MODE_ISO_DATE: (FULL_YEAR, TOKEN_DASH, MONTH, TOKEN_DASH, DAY),
}
FORMAT_BYTES = 12

SPACE, APOSTROPHE, COLON, DASH = 10, 11, 12, 13
GLYPH_HEIGHT = 42
DIGIT_WIDTH, STROKE, TIP_GAP, SLANT = 21, 6, 1.0, 0.14   # grid units; SLANT is shift per row
# Pixels = grid * scale // SCALE_DIVISOR, scale being the image width: glyphs reach about
# 3% of a 3:2 frame's height. Narrow thumbnails keep MIN_SCALE so the digits stay legible.
SCALE_DIVISOR = 2088
MIN_SCALE = 696
MARGIN_X_DIVISOR = 28
MARGIN_Y_DIVISOR = 20
# Stock capture orientation (info +0x2615) as the EXIF writer maps it: 1 is EXIF 8,
# shown turned 90 degrees counter-clockwise; 2 is EXIF 6, shown turned clockwise.
ORIENT_LANDSCAPE, ORIENT_CCW, ORIENT_CW = 0, 1, 2

DIGIT_ADVANCE, MARK_ADVANCE = 31, 12
ADVANCES = (DIGIT_ADVANCE,) * 10 + (MARK_ADVANCE,) * 3 + (DIGIT_ADVANCE,)
TRAILING_GAP = DIGIT_ADVANCE - math.ceil(DIGIT_WIDTH + GLYPH_HEIGHT * SLANT)
# Map geometry in grid units. The core map is one cell per grid unit around the ink;
# the halo map is HALO_CELL units per cell and reaches HALO_PAD units past the cell.
CORE_PAD, HALO_PAD, HALO_CELL = 3, 14, 2
CORE_W, CORE_H = DIGIT_ADVANCE + 2 * CORE_PAD, GLYPH_HEIGHT + 2 * CORE_PAD
HALO_W, HALO_H = (DIGIT_ADVANCE + 2 * HALO_PAD) // HALO_CELL, (GLYPH_HEIGHT + 2 * HALO_PAD) // HALO_CELL
CORE_BYTES, HALO_BYTES = CORE_W * CORE_H, HALO_W * HALO_H
GLYPH_BYTES = (CORE_BYTES + HALO_BYTES + 3) & ~3
# Halation spread (grid units) and weights, and the softening of the digit edge.
CORE_SOFT = 1.0
HALO_SPREAD = ((1.6, 0.6), (5.0, 0.3))
HALO_TAPER = 4.0


def _segment_shapes():
    """Membership tests in unslanted grid space: segments a-g, apostrophe, colon dots."""
    half, left, right = STROKE / 2, STROKE / 2, DIGIT_WIDTH - STROKE / 2
    top, middle, bottom = STROKE / 2, GLYPH_HEIGHT / 2, GLYPH_HEIGHT - STROKE / 2
    def across(yc):
        return lambda x, y: abs(y - yc) <= half and min(x - left, right - x) - TIP_GAP >= abs(y - yc)
    def down(xc, y1, y2):
        return lambda x, y: abs(x - xc) <= half and min(y - y1, y2 - y) - TIP_GAP >= abs(x - xc)
    def dot(yc):
        return lambda x, y: abs(x - half) + abs(y - yc) <= STROKE * 0.75
    return (across(top), down(right, top, middle), down(right, middle, bottom), across(bottom),
            down(left, middle, bottom), down(left, top, middle), across(middle),
            lambda x, y: y >= 0 and abs(x - half) <= half * 0.9 and GLYPH_HEIGHT * 0.26 - y >= abs(x - half) * 1.5,
            dot(middle - GLYPH_HEIGHT * 0.19), dot(middle + GLYPH_HEIGHT * 0.19))


SEGMENTS = (0x3F, 0x06, 0x5B, 0x4F, 0x66, 0x6D, 0x7D, 0x07, 0x7F, 0x6F)
GLYPH_MASKS = SEGMENTS + (0, 1 << 7, (1 << 8) | (1 << 9), 1 << 6)  # dash: middle segment
SUPERSAMPLE = 6


@functools.lru_cache(maxsize=None)
def _segment_coverage(bit, pad, width, height):
    """Ink fraction of one shape per grid cell from (-pad, -pad), sampled SUPERSAMPLE^2 times."""
    inside = _segment_shapes()[bit]
    step = 1 / SUPERSAMPLE
    cells = []
    for row in range(height):
        line = []
        for column in range(width):
            hits = 0
            for sy in range(SUPERSAMPLE):
                y = row - pad + (sy + 0.5) * step
                shift = (GLYPH_HEIGHT - y) * SLANT
                for sx in range(SUPERSAMPLE):
                    hits += inside(column - pad + (sx + 0.5) * step - shift, y)
            line.append(hits / SUPERSAMPLE ** 2)
        cells.append(tuple(line))
    return tuple(cells)


def _coverage(mask, pad, width, height):
    """Ink fraction of a glyph's cells; its shapes never overlap, so coverages add."""
    cells = [[0.0] * width for _ in range(height)]
    for bit in range(len(_segment_shapes())):
        if mask >> bit & 1:
            for r, line in enumerate(_segment_coverage(bit, pad, width, height)):
                for c, value in enumerate(line):
                    cells[r][c] += value
    return cells


def _blur(cells, sigma):
    """Separable Gaussian with zero outside the map."""
    reach = max(1, math.ceil(3 * sigma))
    kernel = [math.exp(-k * k / (2 * sigma * sigma)) for k in range(-reach, reach + 1)]
    total = sum(kernel)
    kernel = [k / total for k in kernel]
    height, width = len(cells), len(cells[0])
    def run(line):
        return [sum(kernel[k + reach] * line[i + k] for k in range(-reach, reach + 1) if 0 <= i + k < len(line))
                for i in range(len(line))]
    rows = [run(line) for line in cells]
    columns = [run([rows[r][c] for r in range(height)]) for c in range(width)]
    return [[columns[c][r] for c in range(width)] for r in range(height)]


def _quantize(value):
    return max(0, min(255, round(255 * value)))


def _glyph_maps(mask):
    """(core, halo) byte maps of one glyph; the halo fades to zero before its border."""
    core = _blur(_coverage(mask, CORE_PAD, CORE_W, CORE_H), CORE_SOFT)
    fine = _coverage(mask, HALO_PAD, HALO_W * HALO_CELL, HALO_H * HALO_CELL)
    light = [[0.0] * len(fine[0]) for _ in fine]
    for sigma, weight in HALO_SPREAD:
        blurred = _blur(fine, sigma)
        for r, line in enumerate(blurred):
            for c, value in enumerate(line):
                light[r][c] += weight * value
    def taper(position, extent):
        edge = min(position, extent - position)
        return max(0.0, min(1.0, (edge - 3) / HALO_TAPER))
    halo = []
    for r in range(HALO_H):
        for c in range(HALO_W):
            cell = sum(light[HALO_CELL * r + i][HALO_CELL * c + j]
                       for i in range(HALO_CELL) for j in range(HALO_CELL)) / HALO_CELL ** 2
            centre_x, centre_y = (c + 0.5) * HALO_CELL, (r + 0.5) * HALO_CELL
            halo.append(_quantize(cell * taper(centre_x, HALO_W * HALO_CELL)
                                  * taper(centre_y, HALO_H * HALO_CELL)))
    # Bilinear sampling treats the last row and column as outside, so every border cell is zero.
    core = [[0 if r in (0, CORE_H - 1) or c in (0, CORE_W - 1) else _quantize(v) for c, v in enumerate(line)]
            for r, line in enumerate(core)]
    halo = [0 if r in (0, HALO_H - 1) or c in (0, HALO_W - 1) else halo[r * HALO_W + c]
            for r in range(HALO_H) for c in range(HALO_W)]
    return bytes(v for line in core for v in line), bytes(halo)


def _smoothstep(edge0, edge1, x):
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3 - 2 * t)


# Palettes indexed by a sampled map value (0..255). Opacity of the core and how much
# halation light and color a value adds are shared; the core's color is per stamp color.
LIGHT_MAX = 80
CORE_ALPHA = bytes(round(255 * _smoothstep(0.05, 0.55, i / 255)) for i in range(256))
HALO_LIGHT = bytes(min(255, round(LIGHT_MAX * (i / 255) ** 0.85)) for i in range(256))
HOT_LOW, HOT_MAX = 0.82, 0.5


def _core_ramp(body, hot):
    """Y, Cb, Cr per core value: the body color warming to the hot center in the middle of a stroke."""
    ramp = []
    for i in range(256):
        heat = HOT_MAX * _smoothstep(HOT_LOW, 1.0, i / 255)
        ramp.append(_ycbcr([b + (h - b) * heat for b, h in zip(body, hot)]))
    return ramp


CORE_RAMPS = tuple(_core_ramp(body, hot) for body, hot, _ in PALETTE_RGB)
HALO_COLORS = tuple(_ycbcr(halo)[1:] for _, _, halo in PALETTE_RGB)
Y_WHITE = 235
# Grid row of the already-stamped probe: through segments b and f, one of which every digit has.
PROBE_ROW = 11


@functools.lru_cache(maxsize=None)
def cached_table():
    """font_table(), built once per process."""
    return font_table()


def font_table():
    """The read-only table the ARM core indexes; see the TABLE_* offsets."""
    glyphs = b''
    for mask in GLYPH_MASKS:
        core, halo = _glyph_maps(mask)
        glyphs += (core + halo).ljust(GLYPH_BYTES, b'\0')
    formats = b''.join(bytes(FORMATS[mode] + (TOKEN_END,)).ljust(FORMAT_BYTES, b'\0')
                       for mode in sorted(FORMATS))
    ramps = b''.join(bytes(v for i in range(256) for v in ramp[i]) + bytes(HALO_COLORS[n]) + b'\0\0'
                     for n, ramp in enumerate(CORE_RAMPS))
    return glyphs + bytes(ADVANCES) + bytes(-len(ADVANCES) % 4) + formats + CORE_ALPHA + HALO_LIGHT + ramps


def valid_date(date):
    year, month, day, hour, minute = date[:5]
    return (2000 <= year <= 2099 and 1 <= month <= 12 and 1 <= day <= 31
            and hour <= 23 and minute <= 59)


def stamp_text(date, mode):
    """Glyph codes of one format, e.g. "'YY MM DD HH:MM" or "DD MM 'YY"."""
    year, month, day, hour, minute = date[:5]
    fields = {MONTH: month, DAY: day, HOUR: hour, MINUTE: minute}
    text = []
    for token in FORMATS[mode]:
        if token == YEAR:
            text += [APOSTROPHE, (year - 2000) // 10, (year - 2000) % 10]
        elif token == FULL_YEAR:
            text += [year // 1000, year // 100 % 10, year // 10 % 10, year % 10]
        elif token == TOKEN_DASH:
            text.append(DASH)
        elif token == TOKEN_SPACE:
            text.append(SPACE)
        elif token == TOKEN_COLON:
            text.append(COLON)
        else:
            text += [fields[token] // 10, fields[token] % 10]
    return text


def _pad(glow):
    return HALO_PAD if glow else CORE_PAD


def layout(width, height, text, glow=False, orientation=ORIENT_LANDSCAPE):
    """Placement (x0, y0, scale, box_width, box_height) in stored pixels, or None if it cannot fit.

    The box covers the text's grid plus the pad its maps reach (the halation's
    with the glow). A portrait shot turns the box a quarter and moves it to the
    stored corner that is lower right once the viewer applies the EXIF rotation.
    Each stored edge keeps its landscape margin, so the inset is the same.
    """
    scale = max(width, MIN_SCALE)
    pad = _pad(glow)
    grid_width = sum(ADVANCES[glyph] for glyph in text) - TRAILING_GAP + 2 * pad
    text_width = grid_width * scale // SCALE_DIVISOR
    text_height = (GLYPH_HEIGHT + 2 * pad) * scale // SCALE_DIVISOR
    box_width, box_height = (text_height, text_width) if orientation else (text_width, text_height)
    margin_x, margin_y = width // MARGIN_X_DIVISOR, height // MARGIN_Y_DIVISOR
    x0 = margin_x if orientation == ORIENT_CCW else width - margin_x - box_width
    y0 = margin_y if orientation == ORIENT_CW else height - margin_y - box_height
    if x0 < 0 or y0 < 0 or x0 + box_width > width or y0 + box_height > height:
        return None
    return x0 & ~1, y0 & ~1, scale, box_width, box_height


def _sample(table, base, width, height, origin, cell_shift, gx, gy):
    """Bilinear value of a byte map; gx, gy are 16.16 grid units relative to the glyph.

    The map's cell i is centred at origin + (i + 0.5) << cell_shift. Outside the
    map (or its last row and column, which are always zero) reads as zero.
    """
    tx = ((gx + (origin << 16)) >> cell_shift) - 0x8000
    ty = ((gy + (origin << 16)) >> cell_shift) - 0x8000
    ix, iy = tx >> 16, ty >> 16
    if ix < 0 or iy < 0 or ix >= width - 1 or iy >= height - 1:
        return 0
    fx, fy = (tx >> 8) & 0xFF, (ty >> 8) & 0xFF
    at = base + iy * width + ix
    a, b = table[at], table[at + 1]
    c, d = table[at + width], table[at + width + 1]
    top = a + (((b - a) * fx) >> 8)
    bottom = c + (((d - c) * fx) >> 8)
    return top + (((bottom - top) * fy) >> 8)


TABLE_ADVANCES = GLYPH_BYTES * len(GLYPH_MASKS)
TABLE_FORMATS = TABLE_ADVANCES + ((len(ADVANCES) + 3) & ~3)
TABLE_ALPHA = TABLE_FORMATS + FORMAT_BYTES * len(FORMATS)
TABLE_LIGHT = TABLE_ALPHA + 256
TABLE_RAMPS = TABLE_LIGHT + 256
RAMP_BYTES = 3 * 256 + 4     # Y/Cb/Cr per core value, then the halation's Cb/Cr and a pad


def stamp_frame(y_plane, c_plane, width, height, stride_y, stride_c, image_format, date, mode, style=0,
                orientation=ORIENT_LANDSCAPE, table=None):
    """Draw in place with the ARM core's exact arithmetic; returns False if skipped.

    style is the saved word: a color index, plus GLOW_FLAG for the halation.
    orientation is the stock capture value; anything but the two portrait codes
    draws as landscape, as the stock EXIF writer does.
    """
    if mode not in FORMATS or image_format not in (1, 2) or not 0 <= style <= STYLE_MAX:
        return False
    if not width or not height or stride_y < width or stride_c < width or not valid_date(date):
        return False
    table = table if table is not None else cached_table()
    color, glow = style % GLOW_FLAG, bool(style & GLOW_FLAG)
    orientation = orientation if orientation in (ORIENT_CCW, ORIENT_CW) else ORIENT_LANDSCAPE
    text = stamp_text(date, mode)
    placed = layout(width, height, text, glow, orientation)
    if placed is None:
        return False
    x0, y0, scale, box_width, box_height = placed
    text_width, text_height = (box_height, box_width) if orientation else (box_width, box_height)
    pad = _pad(glow)
    step = (SCALE_DIVISOR << 16) // scale
    cursors = []
    cursor = 0
    for glyph in text:
        cursors.append(cursor)
        cursor += ADVANCES[glyph]
    ramp = TABLE_RAMPS + color * RAMP_BYTES
    halo_cb, halo_cr = table[ramp + 768], table[ramp + 769]
    alpha_full = 255

    def coverage(rows):
        """(x, y, core, halo) of every pixel the maps reach in the upright rows given."""
        for v in rows:
            gy = v * step + (step >> 1) - (pad << 16)
            k = 0
            for u in range(text_width):
                gx = u * step + (step >> 1) - (pad << 16)
                while k + 1 < len(text) and gx >= cursors[k + 1] << 16:
                    k += 1
                core = halo = 0
                for n in (k - 1, k, k + 1):
                    if 0 <= n < len(text):
                        base = text[n] * GLYPH_BYTES
                        local = gx - (cursors[n] << 16)
                        core += _sample(table, base, CORE_W, CORE_H, CORE_PAD, 0, local, gy)
                        if glow:
                            halo += _sample(table, base + CORE_BYTES, HALO_W, HALO_H, HALO_PAD, 1, local, gy)
                if not core and not halo:
                    continue
                if orientation == ORIENT_CW:
                    x, y = x0 + v, y0 + text_width - 1 - u
                elif orientation == ORIENT_CCW:
                    x, y = x0 + text_height - 1 - v, y0 + u
                else:
                    x, y = x0 + u, y0 + v
                yield x, y, min(core, 255), min(halo, 255)

    def chroma_pair(x, y):
        """Offset of the Cb/Cr pair this pixel writes, or None: even columns, and even rows of 4:2:0."""
        if x & 1 or (image_format == 2 and y & 1):
            return None
        return (y >> 1 if image_format == 2 else y) * stride_c + x

    # Blending is not a projection, so planes that already carry this stamp are left alone:
    # one row through the upper verticals, which every digit has, is probed first. Where the
    # core is opaque it was written exactly, so a stamped frame matches at every such pixel.
    seen = 0
    for x, y, core, _ in coverage([(pad + PROBE_ROW) * scale // SCALE_DIVISOR]):
        if table[TABLE_ALPHA + core] != alpha_full:
            continue
        pair, entry = chroma_pair(x, y), ramp + 3 * core
        if y_plane[y * stride_y + x] != table[entry] or (
                pair is not None and c_plane[pair:pair + 2] != table[entry + 1:entry + 3]):
            break
        seen += 1
    else:
        if seen:
            return True
    for x, y, core, halo in coverage(range(text_height)):
        at = y * stride_y + x
        luma = y_plane[at]
        tint = 0
        if halo and luma < Y_WHITE:
            # Light added in proportion to the headroom; its share of the result sets the tint.
            added = ((Y_WHITE - luma) * table[TABLE_LIGHT + halo]) >> 8
            luma += added
            tint = min(255, (added << 8) // (luma + 1))
        alpha = table[TABLE_ALPHA + core]
        entry = ramp + 3 * core
        if alpha == alpha_full:
            luma = table[entry]
        elif alpha:
            luma += ((table[entry] - luma) * alpha) >> 8
        y_plane[at] = luma
        pair = chroma_pair(x, y)
        if pair is None:
            continue
        cb, cr = c_plane[pair], c_plane[pair + 1]
        if tint:
            cb += ((halo_cb - cb) * tint) >> 8
            cr += ((halo_cr - cr) * tint) >> 8
        if alpha == alpha_full:
            cb, cr = table[entry + 1], table[entry + 2]
        elif alpha:
            cb += ((table[entry + 1] - cb) * alpha) >> 8
            cr += ((table[entry + 2] - cr) * alpha) >> 8
        c_plane[pair], c_plane[pair + 1] = cb, cr
    return True
