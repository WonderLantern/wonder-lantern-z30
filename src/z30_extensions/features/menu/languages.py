# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Prune unused UI languages and duplicate fonts to reclaim ~3.66 MiB of ROM space.

Stock Z30 C 1.20 carries 36 UI language slots (4.55 MiB) and 25 hif fonts
(2.57 MiB):
- 5 language slots (25, 28..31) are byte-for-byte duplicate copies of Japanese.
- 2 slots (32 Bulgarian, 33 Serbian) are absent from the stock language list.
- 3 fonts (5, 8, 12) are byte-for-byte duplicates of fonts 4, 7, 11.

Keeping the 10 core languages (zh-Hans, zh-Hant, en, ja, de, fr, es, it, ko, ru)
and deduplicating the 3 duplicate fonts reclaims 3,837,437 bytes (3.66 MiB) of
contiguous stock ROM space for Plan.alloc(). Deleted languages are:
1. Removed from every sales region's Setup -> Language menu list (0x10134670).
2. Redirected to English (slot 1) in all three string pointer tables
   (0x112F41E0, 0x112F4270, 0x112F4300) and the lang_id -> slot map (0x1073DF50),
   with RTL flags cleared (0x10E6483C), so any NVRAM fallback stays safe.
"""
import struct

from ...platform.fonts import FONT_COUNT, FONT_SIZES, FONT_TABLE

STRING_OFFSET_TABLE = 0x112F41E0
STRING_DATA_TABLE = 0x112F4270
STRING_EXTRA_TABLE = 0x112F4300
RTL_FLAGS = 0x10E6483C
LANG_ID_MAP_LITERAL = 0x104530D0
LANG_ID_MAP = 0x1073DF50
STRING_INIT_LITERALS = (
    (0x104530FC, STRING_DATA_TABLE),
    (0x10453104, STRING_OFFSET_TABLE),
    (0x10453108, STRING_EXTRA_TABLE),
    (0x1045310C, RTL_FLAGS),
)

SLOT_COUNT = 36
FALLBACK_SLOT = 1  # English

# 10 retained languages: ja, en, de, fr, es, it, zh-Hans, zh-Hant, ko, ru.
KEPT_SLOTS = (0, 1, 2, 3, 4, 5, 8, 9, 10, 11)
KEPT_LANG_IDS = (3, 4, 5, 7, 9, 16, 26, 27, 29, 30)

# Byte-for-byte identical font blobs: (duplicate_index, canonical_index).
DUPLICATE_FONTS = ((5, 4), (8, 7), (12, 11))

# Region-unlock patch in 0x10134670:
# 0x10134680: beq 0x101346a0 (0ed0) -> b 0x101346a0 (0ee0), routing every sales
# region (0..12, default, and service mode) to the unified 10-language list at
# 0x115DAE1C with count 10 at 0x101346A0 (2420 -> 0a20).
REGION_UNLOCK_SITE = 0x10134680
REGION_UNLOCK_EXPECTED = bytes.fromhex('0ed0')
REGION_UNLOCK_REPLACEMENT = bytes.fromhex('0ee0')
REGION_LIST_ADDR = 0x115DAE1C
REGION_LIST_COUNT = 36
REGION_COUNT_SITE = 0x101346A0
REGION_COUNT_EXPECTED = bytes.fromhex('2420')  # movs r0, #36
REGION_COUNT_REPLACEMENT = bytes.fromhex('0a20')  # movs r0, #10


def add(plan):
    """Prune the 26 non-retained languages and 3 duplicate fonts, registering pools."""
    if 'languages_pruned' in plan.features:
        return plan.features['languages_pruned']
    if plan.card:
        raise ValueError('Language pruning applies to flashed EG builds, not SD card patches')

    for literal_addr, expected_value in STRING_INIT_LITERALS:
        if plan.image.words(literal_addr, 1)[0] != expected_value:
            raise ValueError(f'Unexpected string table literal at {literal_addr:#x}')
    if plan.image.words(LANG_ID_MAP_LITERAL, 1)[0] != LANG_ID_MAP:
        raise ValueError('Unexpected lang_id -> slot map literal')

    kept_slots = set(KEPT_SLOTS)
    kept_lang_ids = set(KEPT_LANG_IDS)

    # 1. Read stock string-table pointers before redirecting.
    offset_ptrs = list(plan.image.words(STRING_OFFSET_TABLE, SLOT_COUNT))
    data_ptrs = list(plan.image.words(STRING_DATA_TABLE, SLOT_COUNT))
    extra_ptrs = list(plan.image.words(STRING_EXTRA_TABLE, SLOT_COUNT))

    # Redirect all 26 removed slots to English (slot 1) across all 3 pointer tables.
    for name, table_addr, ptrs in (
        ('lang-offset-ptrs', STRING_OFFSET_TABLE, offset_ptrs),
        ('lang-data-ptrs', STRING_DATA_TABLE, data_ptrs),
        ('lang-extra-ptrs', STRING_EXTRA_TABLE, extra_ptrs),
    ):
        updated = [ptrs[i] if i in kept_slots else ptrs[FALLBACK_SLOT] for i in range(SLOT_COUNT)]
        plan.edit(table_addr, struct.pack(f'<{SLOT_COUNT}I', *updated), name,
                  expected=struct.pack(f'<{SLOT_COUNT}I', *ptrs))

    # Clear RTL flags for removed Arabic (34) / Persian (35) slots.
    rtl = bytearray(plan.image.read(RTL_FLAGS, SLOT_COUNT))
    if rtl[34] != 1 or rtl[35] != 1:
        raise ValueError('Unexpected stock RTL flag table')
    new_rtl = bytearray(rtl)
    for slot in range(SLOT_COUNT):
        if slot not in kept_slots:
            new_rtl[slot] = 0
    plan.edit(RTL_FLAGS, bytes(new_rtl), 'lang-rtl-flags', expected=bytes(rtl))

    # Redirect removed lang_ids in the 36-entry (lang_id, slot) map to English.
    raw_map = plan.image.words(LANG_ID_MAP, SLOT_COUNT * 2)
    new_map = []
    for i in range(0, SLOT_COUNT * 2, 2):
        lid, slot = raw_map[i], raw_map[i + 1]
        new_map.extend((lid, slot if lid in kept_lang_ids else FALLBACK_SLOT))
    plan.edit(LANG_ID_MAP, struct.pack(f'<{SLOT_COUNT * 2}I', *new_map), 'lang-id-map',
              expected=struct.pack(f'<{SLOT_COUNT * 2}I', *raw_map))

    # 2. Deduplicate byte-for-byte identical stock fonts (5->4, 8->7, 12->11).
    font_ptrs = list(plan.image.words(FONT_TABLE, FONT_COUNT))
    font_sizes = list(plan.image.words(FONT_SIZES, FONT_COUNT))
    font_pools = []
    for dup, canonical in DUPLICATE_FONTS:
        dup_bytes = plan.image.read(font_ptrs[dup], font_sizes[dup])
        canonical_bytes = plan.image.read(font_ptrs[canonical], font_sizes[canonical])
        if dup_bytes[:4] != b'hif\x01' or dup_bytes != canonical_bytes:
            raise ValueError(f'Stock font {dup} does not match font {canonical}')
        plan.edit(FONT_TABLE + dup * 4, struct.pack('<I', font_ptrs[canonical]),
                  f'dedup-font-{dup}-to-{canonical}',
                  expected=struct.pack('<I', font_ptrs[dup]))
        plan.font_aliases[dup] = canonical
        font_pools.append((f'font-{dup}-dup', font_ptrs[dup], font_ptrs[dup] + font_sizes[dup]))

    # 3. Register reclaimed ROM pools, largest first so allocations stay contiguous.
    reclaim_specs = [
        ('lang-slots-12-35', offset_ptrs[12], STRING_OFFSET_TABLE),
        ('lang-slots-6-7', offset_ptrs[6], offset_ptrs[8]),
        *sorted(font_pools, key=lambda item: item[2] - item[1], reverse=True),
    ]
    for name, start, end in reclaim_specs:
        plan.reclaim(start, end, name)

    # 4. Unlock all 10 retained languages across every sales region in 0x10134670.
    stock_ids = plan.image.words(REGION_LIST_ADDR, REGION_LIST_COUNT)
    kept = [lid for lid in stock_ids if lid in kept_lang_ids]
    if len(kept) != len(KEPT_LANG_IDS):
        raise ValueError('Unexpected stock service language list')
    padded = kept + [0] * (REGION_LIST_COUNT - len(kept))
    plan.edit(REGION_LIST_ADDR, struct.pack(f'<{REGION_LIST_COUNT}I', *padded), 'lang-region-all-list',
              expected=struct.pack(f'<{REGION_LIST_COUNT}I', *stock_ids))
    plan.edit(REGION_COUNT_SITE, REGION_COUNT_REPLACEMENT, 'lang-region-all-count',
              expected=REGION_COUNT_EXPECTED)
    plan.edit(REGION_UNLOCK_SITE, REGION_UNLOCK_REPLACEMENT, 'lang-region-unlock-all',
              expected=REGION_UNLOCK_EXPECTED)

    summary = {
        'kept_slots': list(KEPT_SLOTS),
        'kept_lang_ids': list(KEPT_LANG_IDS),
        'removed_slots': [i for i in range(SLOT_COUNT) if i not in kept_slots],
        'deduplicated_fonts': {str(d): c for d, c in DUPLICATE_FONTS},
        'reclaimed_bytes': sum(end - start for _name, start, end in reclaim_specs),
        'region_unlocked': True,
    }
    plan.features['languages_pruned'] = summary
    return summary
