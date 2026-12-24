# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Focus limit (2026-11-28): a row of the focus category,
OFF / ON / Near / Far / Reset this lens / Reset all lenses (features/photo/focus_lock.py,
docs/lens-focus-lock.md).

The page keeps no state of its own: every row calls the payload's fl_menu(row), which
updates and saves A:\\WL-FOCUS.CFG (per lens, by its serial number); the labels ask
fl_state() for the ON / OFF mark. Near / Far take the distance the lens reports now: at
the near end (the camera's scale 0) Near clears the near limit, at infinity (scale 100)
Far clears the far limit. A lens that reports no distance (third-party) shows the error.
v94 (the user): the attached lens is shown (fl_text(6): "SN 1234567 50mm" / "No lens"),
the Near / Far rows show the lens's limits in metres ("0.45m", "-1" = not set,
fl_text(2 / 3); v95: in the row's right column, the labels stay "Near = now" / "Far = now"),
and two rows reset the attached lens's limits / every lens's.
2026-12-08 (the user): nothing is written to the title bar (dynamic title text breaks the
stock back-button drawing): the title is the fixed "Focus limit" and the lens is the right
column of "Reset this lens".
"""
from ...assembly import invoke as n
from ..menu.page import ListPage, Option, Row
from ..menu.slots import BLOCKS

PAGE_INDEX = 979   # 978 Enhanced AF-C
LABELS = ('OFF', 'ON', 'Near = now', 'Far = now', 'Reset this lens', 'Reset all lenses')
DYNAMIC = (2, 3)   # rows whose right column is fl_text(row): the limit, v95
INFO = 6           # fl_text(6): the lens
INFO_ROW = 4       # its right column: "Reset this lens" (the title bar stays the fixed title)
_BASE = BLOCKS['flock'][0]
PAGE = ListPage('flock', PAGE_INDEX, 'Focus limit', [*map(Option, LABELS[:2]), *map(Row, LABELS[2:])],
                slots=(_BASE + 1, _BASE + 2))


def prepare(plan, f, resources, allocation_size, entries):
    """entries: the payload's entry table (focus_lock.add): +8 fl_menu, +12 fl_state, +16 fl_text."""
    menu, state, text = (n((entries + offset) | 1) for offset in (8, 12, 16))
    rows = {row: dict(value=f'mov r0,r5;{text}', ascii=True) for row in DYNAMIC}
    rows[INFO_ROW] = dict(value=f'movs r0,#{INFO};{text}', ascii=True)
    return PAGE.prepare(plan, f, resources, allocation_size, rows=rows,
                        load=f'{state}mov r4,r0;cmp r4,#1;it hi;movhi r4,#1;', commit=f'mov r0,r5;{menu}')


def finish(plan, f, extension, identifiers):
    plan.features['focus_lock_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), rows=list(LABELS),
        settings_file='WL-FOCUS.CFG (the payload writes it)')
