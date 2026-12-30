# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Generate unified Noto Sans CJK glyphs replacing stock CJK fonts 0-3 (z30_120_extra_glyphs.json).

  python tools/build_cjk_glyphs.py --firmware Z_30_0120.bin --write
  python tools/build_cjk_glyphs.py --firmware Z_30_0120.bin --check

Replaces all stock Chinese UI glyphs (fonts 0..3) with one unified Noto Sans
CJK SC Regular + Noto Sans Mono CJK SC Regular set (SIL OFL 1.1, in --noto-dir)
covering:
- every stock menu character across fonts 0..3 (except the 2 spaces and 6 Nikon
  PUA UI icons copied from stock font 2 at build time),
- every printable ASCII character,
- every character in Simplified and Traditional UI labels (text.TRANSLATIONS),
- GB2312 level 1 (3755) + Big5 level 1 (5401) deduplicated into one set.

Placement is least-squares fitted against stock font 2 bounds. Needs fontTools;
builds only read the generated JSON.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from z30_extensions.container import extract_eg
from z30_extensions.features.menu.text import TRANSLATIONS
from z30_extensions.platform.font_source import FULL_WIDTH, HALF_WIDTH, OutlineSource, fit_placement
from z30_extensions.platform.fonts import (
    EXTRA_GLYPHS, HANS_FONT, STOCK_PRESERVED_CHARS, UNIFIED_CJK_FONTS,
    character_map, decode_glyph, encode_glyph, glyph_addresses,
)
from z30_extensions.platform.z30_120 import StockImage

ASCII = ''.join(map(chr, range(0x20, 0x7F)))
HAN_SOURCE = 'NotoSansCJKsc-Regular.otf'
LATIN_SOURCE = 'NotoSansMonoCJKsc-Regular.otf'
OUTPUT = ROOT / 'src/z30_extensions/platform' / EXTRA_GLYPHS


def gb2312_level1():
    """The 3755 level-1 hanzi: rows 0xB0..0xD7, row 0xD7 ends at 0xF9."""
    return {bytes((lead, trail)).decode('gb2312') for lead in range(0xB0, 0xD8)
            for trail in range(0xA1, 0xFA if lead == 0xD7 else 0xFF)}


def gb2312_level2():
    """The 3008 level-2 hanzi: rows 0xD8..0xF7."""
    return {bytes((lead, trail)).decode('gb2312') for lead in range(0xD8, 0xF8)
            for trail in range(0xA1, 0xFF)}


def big5_level1():
    """The 5401 frequently used hanzi of Big5: 0xA440..0xC67E."""
    chars = set()
    for lead in range(0xA4, 0xC7):
        for trail in list(range(0x40, 0x7F)) + list(range(0xA1, 0xFF)):
            if (lead, trail) > (0xC6, 0x7E):
                break
            chars.add(bytes((lead, trail)).decode('big5'))
    return chars


def stock_glyphs(image, font):
    records = glyph_addresses(image, font)
    return {chr(cp): decode_glyph(image.read(records[glyph + cp - first], 4096))[0]
            for first, glyph, run in character_map(image, font) for cp in range(first, first + run)}


def generate(firmware, noto):
    image = StockImage(extract_eg(Path(firmware).read_bytes()))
    han = OutlineSource(noto / HAN_SOURCE)
    latin = OutlineSource(noto / LATIN_SOURCE)
    stock_hans = stock_glyphs(image, HANS_FONT)
    han_place = fit_placement(han, {c: g for c, g in stock_hans.items()
                                    if '\u4e00' <= c <= '\u9fff' and g.flags == FULL_WIDTH})
    latin_place = fit_placement(latin, {c: g for c, g in stock_hans.items()
                                        if c in ASCII and g.flags == HALF_WIDTH})

    stock_chars = {chr(cp) for font in UNIFIED_CJK_FONTS
                   for first, _, run in character_map(image, font)
                   for cp in range(first, first + run)}
    label_chars = set(ASCII) | {c for pair in TRANSLATIONS.values() for text in pair for c in text}
    wanted = (stock_chars | label_chars | gb2312_level1() | gb2312_level2() | big5_level1()) - set(STOCK_PRESERVED_CHARS)

    unified = {}
    for char in sorted(wanted):
        if char.isascii():
            glyph = latin.glyph(char, latin_place, HALF_WIDTH)
        else:
            glyph = han.glyph(char, han_place, FULL_WIDTH)
        unified[char] = encode_glyph(glyph).hex()

    return {
        'source': 'Noto Sans CJK SC Regular and Noto Sans Mono CJK SC Regular (SIL OFL 1.1), '
                  'unified SC/TC outlines replacing Z30 C 1.20 stock CJK UI fonts 0-3; see THIRD_PARTY_NOTICES.md',
        'fonts': {'unified': unified},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--firmware', required=True)
    parser.add_argument('--noto-dir', type=Path, default=ROOT / 'build/fonts/noto-cjk')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--write', action='store_true')
    action.add_argument('--check', action='store_true')
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    data = generate(args.firmware, args.noto_dir)
    text = json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + '\n'
    if args.write:
        OUTPUT.write_text(text, encoding='utf-8', newline='\n')
        for font, glyphs in data['fonts'].items():
            print(f'font {font}: {len(glyphs)} glyphs written')
    elif OUTPUT.read_text(encoding='utf-8') != text:
        sys.exit(f'{OUTPUT.name} differs from the generated glyphs')
    else:
        print(f'{OUTPUT.name} matches')


if __name__ == '__main__':
    main()
