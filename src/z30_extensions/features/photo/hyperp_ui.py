# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Hyper P: On / Off, a row of the Photo category, saved in Z30/WL.CFG (tag WHP1).
Row 0 (On) is what a fresh state holds, so a camera without the saved row has Hyper P on.

The dial hooks (photo/hyperp.py) read this page's state through hyperp_choice: On makes the
command dials pin aperture (front) or shutter (rear) while the mode dial stays on P; Off
leaves the stock P program shift alone. The hook runs from the dial dispatchers, so the
page uses choice='late' -- the same boot guard the ISO double press added in v104, because
creating the menu block from a task that runs early in the boot can hang on slow cards.
"""

from ..menu.page import ListPage, Option, Save, own_slots

PAGE_INDEX = 1004  # 1002 tone mode, 1003 mode-look memory
ON, OFF = 0, 1
LABELS = ('On', 'Off')
DEFAULT = ON
MAGIC = 0x31504857  # WHP1
PAGE = ListPage(
    'hyperp',
    PAGE_INDEX,
    'Hyper P',
    map(Option, LABELS),
    choice='late',
    slots=own_slots('hyperp'),
    save=Save(MAGIC, 'WL-HYPERP.CFG'),
)


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size)
    plan.hyperp_get = f['hyperp_get']
    plan.hyperp_choice = f['hyperp_choice']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['hyperp_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers),
        default='On',
        settings_file='Z30/WL.CFG (tag WHP1)',
        selections={'0': 'On', '1': 'Off'},
    )
