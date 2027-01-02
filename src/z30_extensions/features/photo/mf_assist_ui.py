# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Non-CPU photo MF. Reuse the native focus-point style, never issue a lens or release command."""

from ...assembly import assemble, constant as c, invoke as n, jump
from ..menu.page import ListPage, Option, Save, own_slots
from . import mf_rangefinder as mf

PAGE_INDEX = 1006
MAGIC = 0x31464D57  # WMF1
PAGE = ListPage(
    'mfassist',
    PAGE_INDEX,
    ('Non-CPU focus aid', ('无 CPU 镜头合焦提示', '無 CPU 鏡頭合焦提示')),
    map(Option, ('OFF', 'ON')),
    slots=own_slots('mfassist'),
    save=Save(MAGIC, 'WL-MFAID.CFG'),
    focus_current=True,
)
SITE = 0x1039CB18
STOCK = bytes.fromhex('807abde8f05f00f0fabc')


def prepare(plan, f, resources, allocation_size):
    page = PAGE.prepare(plan, f, resources, allocation_size, rollback=True)
    plan.mf_assist_get = f['mfassist_get']
    return page


def finish(plan, f, extension, identifiers):
    plan.features['mf_assist_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default='OFF', settings_file='Z30/WL.CFG (WMF1)'
    )


def colour_code(get, read):
    # MF07 stock tail: original style in r0, restore the caller's r4-r12 and lr.
    # mf_read rejects stale, mismatched, weak and single-cycle samples.
    return f"""
        mov r4,r0;ldrb r5,[r4,#10];cmp r5,#1;beq normal;cmp r5,#4;bne done;
        normal:ldrb r1,[r4,#11];cmp r1,#1;bne done;
        {c('r1', 0xC181A27C)}ldrb r2,[r1,#9];ldrb r3,[r1,#2];cmp r3,#7;bhi done;
        cmp r2,#26;blo done;cmp r2,#27;bhi done;ldr r2,[r1,#0x54];cmp r2,#0;bne done;
        {n(get)}cbz r0,done;ldr r0,[r0];cmp r0,#1;bne done;
        sub sp,#{mf.SAMPLE_BYTES};mov r0,sp;{n(read)}add sp,#{mf.SAMPLE_BYTES};
        cmp r0,#{mf.CONFIRMED};bne done;movs r1,#2;strb r1,[r4,#10];
        done:mov r0,r5;pop.w {{r4-r12,lr}};{c('r3', 0x1039D517)}bx r3;
    """


def install(plan):
    read = mf.add(plan)
    stub = plan.alloc(bytes(176))
    plan.put(stub, assemble(colour_code(plan.mf_assist_get, read), stub, 176))
    plan.edit(SITE, jump(SITE, stub, len(STOCK)), 'MF assist: stock focus point', STOCK)
    plan.features['mf_assist'] = dict(site=hex(SITE), stub=hex(stub), camera_verified=False)
