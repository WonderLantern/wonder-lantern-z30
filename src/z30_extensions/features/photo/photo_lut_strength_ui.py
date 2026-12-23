# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Photo LUT strength page (100% / 75% / 50% / 25%): a row of the Image effects category,
right under Photo LUT (2026-12-08; it was the last row of the LUT list before).

No state of its own: the strength is the Photo LUT state's STRENGTH word, saved with the LUT
in WL.CFG (WCL1) via plut_save. Choosing a strength refreshes the live-view preview the UI-task
way (plut_apply_preview flags 1: no card I/O, no sleep, no PROP_SET).
"""
from ...assembly import constant as c, invoke as n
from ..menu.page import ListPage, Option, own_slots
from . import photo_lut_ui as pl

PAGE_INDEX = 988   # 985 Image effects category, 986 / 987 mod list and detail
LEVELS = ('100%', '75%', '50%', '25%')     # state STRENGTH 0..3 (photo_lut.ST_STRENGTH)
PAGE = ListPage('plutst', PAGE_INDEX, 'LUT strength', map(Option, LEVELS), slots=own_slots('plut_st'),
                state='plut_get', field=pl.STRENGTH, focus_current=True,
                state_bytes=8)     # only the settings fd word the framework clears in every page


def prepare(plan, f, resources, allocation_size):
    plut_get = n(f['plut_get'])
    return PAGE.prepare(
        plan, f, resources, allocation_size, rollback=True, write=n(f['plut_save']),
        # Neither opens nor changes anything without a LUT.
        before_open=f'mov r4,r0;{plut_get}cmp r0,#0;beq done;ldr r0,[r0];cmp r0,#0;beq done;mov r0,r4;',
        guard='ldr r0,[r6];cmp r0,#0;beq done;',
        # Refresh the preview in its UI-task form.
        saved=f"""{c('r3', f['plut_core_cell'])}ldr r3,[r3];cmp r3,#0;beq no_preview;adds r3,#17;
            mov r0,r6;ldr r1,[r6];movs r2,#1;blx r3;no_preview:""")


def finish(plan, f, extension, identifiers):
    plan.features['photo_lut_strength_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), levels=list(LEVELS),
        state='photo_lut_control state + STRENGTH', settings_file='Z30/WL.CFG', settings_tag='WCL1')
