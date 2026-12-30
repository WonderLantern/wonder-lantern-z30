# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Unified Noto Sans CJK UI font replacing stock CJK fonts 0-3.

Replaces stock Simplified/Traditional UI fonts 0, 1, 2, 3 (779.7 KiB) with a
single unified format-6 hif font built from Noto Sans CJK SC Regular + Noto
Sans Mono CJK SC Regular (SIL OFL 1.1). Only the 2 spaces and 6 Nikon PUA UI
icons (U+E78D..U+E791, U+E793) are copied from stock font 2 at build time.

- Direct builds (common=False) include all stock menu characters across fonts
  0..3, printable ASCII, and every Chinese UI label (~1,350 glyphs, ~450 KiB).
- Card resident builds (common=True) include the full deduplicated GB2312
  level-1 + Big5 level-1 common character set (6,867 glyphs, ~2.32 MiB), which
  fits inside the reclaimed language ROM pool with zero tail growth.

Stock fonts 0..3 (0x107646D1..0x108275B2) are reclaimed into Plan.pools.
"""
import struct

from ...platform.fonts import (
    FONT_COUNT, FONT_SIZES, FONT_TABLE, FONT_TABLE_LITERAL,
    HANS_FONT, HANT_FONT, UNIFIED_CJK_FONTS, build_font, coverage, extra_glyphs, font_blob,
)


def label_chars(font, extra=()):
    """Printable ASCII plus every character the Chinese labels use in `font`.

    extra: (Hans, Hant) label pairs only some builds carry (see feature_labels).
    """
    from .text import TRANSLATIONS
    column = 0 if font == HANS_FONT else 1
    pairs = list(TRANSLATIONS.values()) + list(extra)
    return set(map(chr, range(0x20, 0x7F))) | {c for pair in pairs for c in pair[column]}


def unified_chars(extra=()):
    """Minimal unified character set for direct builds: all stock CJK + ASCII + labels."""
    stock = {chr(cp) for cp in (coverage(HANT_FONT, False) | coverage(HANS_FONT, False))}
    return stock | label_chars(HANS_FONT, extra) | label_chars(HANT_FONT, extra)


def add(plan, functions, common=False):
    if 'cjk_font_table' in functions:
        return functions['cjk_font_table']
    if getattr(plan, 'card', False):
        # Boot code hands these tables to the font engine before the card
        # loader runs, so card builds use the copies the resident firmware has.
        functions['cjk_font_table'] = plan.resident['cjk_font_table']
        return functions['cjk_font_table']

    pointers = list(plan.image.words(FONT_TABLE, FONT_COUNT))
    sizes = list(plan.image.words(FONT_SIZES, FONT_COUNT))
    for dup, canonical in getattr(plan, 'font_aliases', {}).items():
        pointers[dup], sizes[dup] = pointers[canonical], sizes[canonical]

    # Stock fonts 0..3 are contiguous (0x107646D1..0x108275B2, 779.7 KiB).
    # Reclaim them after reading font 2's template header/icons from plan.image.
    template = font_blob(plan.image, HANS_FONT)
    stock_cjk_start = pointers[UNIFIED_CJK_FONTS[0]]
    stock_cjk_end = pointers[UNIFIED_CJK_FONTS[-1]] + sizes[UNIFIED_CJK_FONTS[-1]]
    if not plan.card and plan.tail_base == plan.stock_end and stock_cjk_start < stock_cjk_end:
        plan.reclaim(stock_cjk_start, stock_cjk_end, 'stock-cjk-fonts-0-3')

    all_glyphs = extra_glyphs('unified')
    wanted = None if common else unified_chars(getattr(plan, 'feature_labels', ()))
    chosen = {char: record for char, record in all_glyphs.items()
              if wanted is None or char in wanted}
    glyphs = {ord(char): bytes.fromhex(record) for char, record in chosen.items()}

    blob = build_font(template, glyphs)
    unified_addr = plan.alloc(blob)
    for font in UNIFIED_CJK_FONTS:
        pointers[font], sizes[font] = unified_addr, len(blob)

    table = plan.alloc(struct.pack(f'<{FONT_COUNT}I', *pointers))
    size_table = plan.alloc(struct.pack(f'<{FONT_COUNT}I', *sizes))
    plan.edit(FONT_TABLE_LITERAL, struct.pack('<2I', table, size_table), 'cjk-font-tables',
              expected=struct.pack('<2I', FONT_TABLE, FONT_SIZES))
    functions['cjk_font_table'] = table
    plan.features['cjk_fonts'] = dict(
        font_table=hex(table),
        size_table=hex(size_table),
        unified_font=hex(unified_addr),
        unified_size=len(blob),
        glyph_count=len(chosen),
        replaced_fonts=list(UNIFIED_CJK_FONTS),
        source='Noto Sans CJK SC Regular / Noto Sans Mono CJK SC Regular (SIL OFL 1.1)',
    )
    return table
