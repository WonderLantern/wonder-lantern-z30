# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Double-tap OK to P: Off / On, a row of the Photo category, saved in Z30/WL.CFG
(tag OKT1). Row 0 (Off) is what a fresh state holds, so the gesture stays off until the user
turns it on; it acts while Hyper P is armed (see docs/ok-double-tap.md).

The gesture (photo/ok_double_tap.py) runs in the shooting task and keeps its phase and times
after the persisted words of this page's state block (+0 row, +4 fd, +8 enabled). It uses
choice='ensure' like the ISO double press: the gesture carries its own boot guard, so the
page does not need the later one Hyper P's dial hooks do.
"""

from ..menu.page import ListPage, Option, Save, own_slots

PAGE_INDEX = 1005  # 1004 Hyper P
OFF, ON = 0, 1
LABELS = ('Off', 'On')
DEFAULT = OFF
MAGIC = 0x31544B4F  # OKT1
# Runtime words after the persisted ones: gesture phase, first-press time, release time.
PHASE, PRESS_MS, RELEASE_MS = 16, 20, 24
PAGE = ListPage(
    'okdt',
    PAGE_INDEX,
    'OK x2: P',
    map(Option, LABELS),
    choice='ensure',
    slots=own_slots('okdt'),
    save=Save(MAGIC, 'WL-OKTAP.CFG'),
    state_bytes=32,
)


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size, store=f'movs r1,#0;str r1,[r6,#{PHASE}];')
    plan.okdt_get = f['okdt_get']
    plan.okdt_choice = f['okdt_choice']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['ok_double_tap_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers),
        default='Off',
        settings_file='Z30/WL.CFG (tag OKT1)',
        selections={'0': 'Off', '1': 'On'},
    )
