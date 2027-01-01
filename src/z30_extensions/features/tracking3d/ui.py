# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""3D tracking switch (Disable / Enable), saved to WL-3DTRK.CFG; read by tracking.py.

The Enable row names the prerequisite: the start box and the tracking need AF-C with
auto-area AF (tracking.py, revision 8 and later)."""
from ...assembly import invoke as n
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


def enable_photo_tracking(plan):
    """Run after an explicit, saved Enable only. The photo AF-C handler
    sets 0x56c. Set just the base area, leaving 0x58c (subject) alone.
    """
    if (plan.image.words(0x114558c8 + 6 * 16, 2) != (0x256, 0x1049e485)
            or plan.image.words(0x11457328 + 6 * 16, 2) != (0x256, 0x1049e5e5)):
        raise ValueError('Unexpected photo AF-C / auto-area controls')
    return f"""
        movw r0,#0x56c;{n(0x10465984)}cmp r0,#2;beq area;{n(0x1049e484)}
        area:movw r0,#0x56d;{n(0x10465984)}cmp r0,#6;beq applied;
        movw r0,#0x56d;movs r1,#6;{n(0x10465990)}applied:"""


def prepare(plan, f, resources, allocation_size):
    sizes = PAGE.reserve(plan, f, dict(trk3d_boxes=tb.SIZE, trk3d_render=tb.HOOK_SIZE))
    page = PAGE.prepare(plan, f, resources, allocation_size, sizes, rollback=True,
                        saved=f"cmp r5,#{ENABLE};bne applied;{enable_photo_tracking(plan)}")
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
