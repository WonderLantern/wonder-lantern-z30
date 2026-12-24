# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""3D tracking switch (Disable / Enable), saved to WL-3DTRK.CFG; read by tracking.py.

The Enable row names the prerequisite: the start box and the tracking need AF-C with
auto-area AF (tracking.py, revision 8 and later)."""
from ..menu.page import ListPage, Option, Save, own_slots
from . import boxes as tb
from .tracking import EXTRA_BYTES

PAGE_INDEX = 968   # 965 portrait, 966 NEF compression, 967 gyro e-VR
OFF, ENABLE = 0, 1
LABELS = ('Disable', 'Enable (AF-C, auto-area)')
MAGIC = 0x31544C57  # WLT1
PAGE = ListPage('trk3d', PAGE_INDEX, '3D tracking', map(Option, LABELS), choice='late',
                slots=own_slots('trk3d'), save=Save(MAGIC, 'WL-3DTRK.CFG'),
                state_bytes=16 + tb.STATE_BYTES + EXTRA_BYTES)


def prepare(plan, f, resources, allocation_size):
    sizes = PAGE.reserve(plan, f, dict(trk3d_boxes=tb.SIZE, trk3d_render=tb.HOOK_SIZE))
    page = PAGE.prepare(plan, f, resources, allocation_size, sizes)
    codes = page['codes']
    # subject boxes in the stock UI renderer, after its canvas clear (screen 1 only)
    from ...assembly import jump
    codes['trk3d_boxes'] = tb.source(f)
    codes['trk3d_render'] = tb.hook(f)
    plan.edit(tb.RENDER_SITE, jump(tb.RENDER_SITE, f['trk3d_render'], tb.RENDER_SIZE),
              '3D tracking: subject boxes in the UI renderer after the canvas clear', bytes.fromhex(tb.RENDER_EXPECTED))
    plan.trk3d_choice = f['trk3d_choice']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['tracking3d_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=OFF, settings_file='WL-3DTRK.CFG',
        selections={'0': 'disable (stock)', '1': 'enable'},
        boxes=hex(f['trk3d_boxes'] | 1), boxes_hook='UI renderer after the canvas clear (0x104785d8)',
        restore_policy='Restored on first use from any task (trk3d_choice runs ensure); OFF without state')
