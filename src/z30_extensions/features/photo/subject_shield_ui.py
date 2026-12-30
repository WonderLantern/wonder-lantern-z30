# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Subject shield page: OFF / ON (OFF by default), a row of the Experimental category (a root
row when nothing else is in it), saved in
Z30/WL.CFG (tag WLH1). docs/subject-shield.md.

The choices open in the shared picker (menu/picker.py) and
the page registered here only carries the state.

State after the 44-byte page object: +0 row, +4 fd, +8 unused, then the reference plane and the
counters of modules/subject_shield/subject_shield.c (struct state), written by the AF task only.
"""
from ..menu.page import ListPage, Pick, Save, own_slots

PAGE_INDEX = 997   # 996 open gate
LABELS = ('OFF', 'ON')
MAGIC = 0x31484C57  # WLH1
STATE_BYTES = 72   # struct state
PAGE = ListPage('shield', PAGE_INDEX, 'Subject shield', [Pick('Subject shield', LABELS)], direct=True,
                slots=own_slots('shield'), save=Save(MAGIC, 'WL-SHLD.CFG'), state_bytes=STATE_BYTES)


def prepare(plan, f, resources, allocation_size):
    """After the choice picker, whose picker_show opens the choices."""
    page = PAGE.prepare(plan, f, resources, allocation_size)
    plan.shield_get = f['shield_get']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['subject_shield_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=LABELS[0],
        settings_file='Z30/WL.CFG (tag WLH1)', selections=dict(enumerate(LABELS)), camera_verified=False)
