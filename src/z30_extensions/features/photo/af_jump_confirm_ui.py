# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""AF jump confirm page: OFF / ON / Compare (OFF by default), a row of the Photo category (a root
row when nothing else is in it), saved in Z30/WL.CFG (tag WLJ1). docs/af-jump-confirm.md.

Compare acts on every other jump, so that one recording holds both sides.

The choices open in the shared picker (menu/picker.py) and the page registered here only carries
the state: after the 44-byte page object +0 row, +4 fd, +8 unused, then the rest of struct state of
modules/af_jump_confirm/af_jump_confirm.c, written by the AF task only.
"""
from ..menu.page import ListPage, Pick, Save, own_slots

PAGE_INDEX = 999   # 998 track recovery
LABELS = ('OFF', 'ON', 'Compare')
MAGIC = 0x314A4C57  # WLJ1
EDGE = 76          # physical half-press change pending for the AF task
STATE_BYTES = 80   # struct state
PAGE = ListPage('jumpcf', PAGE_INDEX, 'AF jump confirm', [Pick('AF jump confirm', LABELS)], direct=True,
                slots=own_slots('jumpcf'), save=Save(MAGIC, 'WL-JUMP.CFG'), state_bytes=STATE_BYTES)


def prepare(plan, f, resources, allocation_size):
    """After the choice picker, whose picker_show opens the choices."""
    page = PAGE.prepare(plan, f, resources, allocation_size)
    plan.jumpcf_get = f['jumpcf_get']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['af_jump_confirm_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=LABELS[0],
        settings_file='Z30/WL.CFG (tag WLJ1)', selections=dict(enumerate(LABELS)), camera_verified=True)
