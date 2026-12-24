# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Level type (v98, 2026-12-04): Stock / Type A, the virtual horizon of the photo live view
(docs/level-type-a-research.md). Saved in Z30/WL.CFG (tag LVL1); the focus-limit payload's
fl_level draws Type A (photo/focus_lock.py's draw stub reads the row with level_get, never
touching the card). A tick on the IMU task (photo/level.py) creates the menu block, which
restores the row, 3 s after boot.

The stored value is the row (a fresh state, 0, is Stock). A row of the Focus & display
category.
"""
from ..menu.page import ListPage, Option, Save
from ..menu.slots import BLOCKS

PAGE_INDEX = 981   # 978 Enhanced AF-C, 979 focus limit, 980 network priority
LABELS = ('Stock', 'Type A')
DEFAULT = 0
MAGIC = 0x314C564C  # LVL1
PAGE = ListPage('level', PAGE_INDEX, 'Level type', map(Option, LABELS), choice='ensure',
                slots=(BLOCKS['level_root'][0], BLOCKS['level_value'][0]),
                save=Save(MAGIC, 'WL-LEVEL.CFG'), state_bytes=24)   # +16 / +20: photo/level.py refresh


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size)
    plan.level_choice = f['level_choice']
    plan.level_get = f['level_get']
    plan.level_restore = f['level_restore']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['level_type_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default='Stock',
        settings_file='Z30/WL.CFG (tag LVL1)', selections={'0': 'Stock', '1': 'Type A (EXPEED 7)'})
