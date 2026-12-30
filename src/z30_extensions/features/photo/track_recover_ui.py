# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Track recovery page: OFF / ON (OFF by default), a row of the Experimental category (a root
row when nothing else is in it), saved in
Z30/WL.CFG (tag WLR1). docs/track-recover.md.

The choices open in the shared picker (menu/picker.py) and
the page registered here only carries the state.

State after the 44-byte page object: +0 row, +4 fd, +8 unused, then the last accepted place and the
counters of modules/track_recover/track_recover.c (struct state), written by the tracker's worker only.
"""
from ..menu.page import ListPage, Pick, Save, own_slots

PAGE_INDEX = 998   # 997 subject shield
LABELS = ('OFF', 'ON')
MAGIC = 0x31524C57  # WLR1
STATE_BYTES = 68   # struct state
PAGE = ListPage('trkrec', PAGE_INDEX, 'Track recovery', [Pick('Track recovery', LABELS)], direct=True,
                slots=own_slots('trkrec'), save=Save(MAGIC, 'WL-TRKR.CFG'), state_bytes=STATE_BYTES)


def prepare(plan, f, resources, allocation_size):
    """After the choice picker, whose picker_show opens the choices."""
    page = PAGE.prepare(plan, f, resources, allocation_size)
    plan.trkrec_get = f['trkrec_get']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['track_recover_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=LABELS[0],
        settings_file='Z30/WL.CFG (tag WLR1)', selections=dict(enumerate(LABELS)), camera_verified=False)
