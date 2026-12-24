# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Auto ISO by a double press of the ISO button (v100, 2026-12-05): Enable / Disable,
a row of the Photo category, saved in Z30/WL.CFG (tag WID1). Row 0 (Enable) is what a
fresh state holds, so a camera without the saved row has the gesture on.

The gesture (photo/iso_double_click.py) runs in the shooting task and keeps its phase and
times after the persisted words of this page's state block (+0 row, +4 fd, +8 enabled).
"""
from ..menu.page import ListPage, Option, Save
from ..menu.slots import BLOCKS

PAGE_INDEX = 982   # 978 Enhanced AF-C, 979 focus limit, 980 network priority, 981 level type
ENABLE, DISABLE = 0, 1
LABELS = ('Enable', 'Disable')
DEFAULT = ENABLE
MAGIC = 0x31444957  # WID1
# Runtime words after the persisted ones: gesture phase, first-press time, release time.
PHASE, PRESS_MS, RELEASE_MS = 16, 20, 24
PAGE = ListPage('isodbl', PAGE_INDEX, 'ISO x2: Auto', map(Option, LABELS), choice='ensure',
                slots=(BLOCKS['isodbl_root'][0], BLOCKS['isodbl_value'][0]),
                save=Save(MAGIC, 'WL-ISODBL.CFG'), state_bytes=32)


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size, store=f'movs r1,#0;str r1,[r6,#{PHASE}];')
    plan.isodbl_get = f['isodbl_get']
    plan.isodbl_choice = f['isodbl_choice']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['iso_double_click_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default='Enable',
        settings_file='Z30/WL.CFG (tag WID1)', selections={'0': 'Enable', '1': 'Disable'})
