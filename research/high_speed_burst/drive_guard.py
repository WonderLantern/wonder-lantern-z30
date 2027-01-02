# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Limit the stock release group to its first image while C30 owns H+.

The C30 sensor loop still reads the real shutter. Only the stock event-4
comparison for a held shutter may shorten the current group. The next
release calculates its own limit again. No DPC or button writes.
"""

from dataclasses import replace

from link_v89 import card, check
from z30_extensions.assembly import jump
from z30_extensions.features.photo.burst_guard import BEFORE, SITE, guard, STATS, SIZE  # noqa: F401


def attach(pkg):
    offset = len(pkg.tail)
    check(offset in (0x14004, 0x1416C) and pkg.link_base == card.LINK_BASE, 'Unexpected guard location')
    check(not any(e.address < SITE + 8 and e.address + len(e.expected) > SITE for e in pkg.edits), 'Guard overlap')
    a, b, d = (guard(x, offset) for x in (pkg.link_base, *card.CHECK_BASES))
    fix = card.find_relocs(a, b, card.CHECK_BASES[0] - pkg.link_base)
    check(card.relocate(a, fix, card.CHECK_BASES[1] - pkg.link_base) == d, 'Bad drive guard relocation')
    edit = card.CardEdit(SITE, BEFORE, jump(SITE, pkg.link_base + offset), [(4, card.ABS32)], 'C30 H+ group')
    return replace(
        pkg, tail=pkg.tail + a, edits=[*pkg.edits, edit], relocs=pkg.relocs + [(offset + p, k) for p, k in fix]
    )
