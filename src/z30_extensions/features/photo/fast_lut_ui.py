# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Global Photo LUT capture method, independent of the slot and per-mode look."""

from ...assembly import constant as c, invoke as n
from ..menu.layout import RESULT
from ..menu.page import ListPage, Option, own_slots

PAGE_INDEX = 1004
TAG = int.from_bytes(b'WFL1', 'little')
PAGE = ListPage(
    'fastlut',
    PAGE_INDEX,
    'Fast LUT',
    map(Option, ('OFF', 'ON')),
    slots=own_slots('fastlut'),
    focus_current=True,
    state_bytes=8,
)


def prepare(plan, f, resources, allocation_size):
    sizes = PAGE.reserve(plan, f, extra={'fastlut_restore': 128})
    # Both the ISP and JPEG hooks read this word. Only publish a committed change.
    commit = f"""
        sub sp,#16;movs r1,#0;str r5,[sp];str r1,[sp,#4];str r1,[sp,#8];str r1,[sp,#12];
        {c('r0', TAG)}mov r1,sp;{n(f['cfg_write'])}add sp,#16;
        mov r7,r0;cmp r7,#1;bne report;str r5,[r6];dmb ish;
        report:{n(f['get'])}movs r1,#8;cmp r7,#1;it eq;moveq r1,#0;
        cmp r0,#0;it ne;strne r1,[r0,#{RESULT}];mov r0,r7;
    """
    page = PAGE.prepare(plan, f, resources, allocation_size, sizes, commit=commit)
    page['codes']['fastlut_restore'] = f"""
        push {{r4,lr}};sub sp,#16;{n(f['fastlut_get'])}movs r4,r0;beq done;
        {c('r0', TAG)}mov r1,sp;{n(f['cfg_read'])}cmp r0,#1;bne done;
        ldr r0,[sp];cmp r0,#1;it ls;strls r0,[r4];
        done:movs r0,#0;add sp,#16;pop {{r4,pc}};
    """
    return page


def finish(plan, f, extension, identifiers):
    plan.features['fast_lut_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=0, settings_file='Z30/WL.CFG', settings_tag='WFL1'
    )
