# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fixed-size UI screenshot for the developer remote TEST.PAT only."""

import struct

from ...assembly import assemble, constant as c, invoke as n
from ..card import debug_ptp as px, loader

OP = 0x9FFD
UI_CANVAS_PTR_ADDR = 0xC18200BC
SIZE = 720 * 480 * 4
DDR_LO = 0xC0000000
DDR_HI = 0xE0000000


def add(plan, remote):
    """Chain after RemoteInput and reuse its WL.DEV guard and idle callback."""
    guard = int(remote['check_dev'], 16)
    idle = int(remote['idle'], 16)
    handler = plan.alloc(bytes(48))
    install = plan.alloc(bytes(64))
    frame = plan.alloc(bytes(384))
    record = plan.alloc(struct.pack('<7I', OP, 1, 0, 0, frame | 1, idle, idle))
    previous = int(remote['handler'], 16)
    plan.put(
        handler,
        assemble(
            f"""
        movw r1,#{OP}; cmp r0,r1; bne chain;
        {c('r0', record)} bx lr;
    chain:
        {c('r1', previous)} bx r1;
    """,
            handler,
            48,
        ),
    )
    plan.put(
        install,
        assemble(
            f"""
        {c('r0', px.DEBUG_STATE_CELL)} ldr r1,[r0]; cbz r1,fail;
        ldr r2,[r1,#{px.S_EXT_HANDLER}]; {c('r3', previous)} cmp r2,r3; bne fail;
        {c('r3', handler | 1)} str r3,[r1,#{px.S_EXT_HANDLER}];
        movs r0,#1; bx lr;
    fail:
        movs r0,#0; bx lr;
    """,
            install,
            64,
        ),
    )
    plan.put(
        frame,
        assemble(
            f"""
        push {{r4-r8,lr}}; sub sp,#8; mov r4,r1;
        {n(guard)} cmp r0,#1; bne fail;
        {c('r6', SIZE)} {n(px.DATA_CAPACITY)} cmp r0,r6; blo fail;
        {n(px.DATA_BUFFER)} movs r7,r0; beq fail;
        {c('r8', UI_CANVAS_PTR_ADDR)} ldr r5,[r8];
        tst r5,#3; bne fail;
        {c('r0', DDR_LO)} cmp r5,r0; blo fail;
        {c('r0', DDR_HI - SIZE)} cmp r5,r0; bhi fail;
        mov r0,r7; mov r1,r5; mov r2,r6; {n(loader.MEMCPY, thumb=False)}
        ldr r0,[r8]; cmp r0,r5; bne fail;
        mov r0,r7; mov r1,r6; {n(px.CACHE_CLEAN)}
        mov r0,r4; mov r1,r7; mov r2,r6; mvn r3,#0; {n(px.SEND_DATA)}
        movw r1,#{px.OK}; cmp r0,#0; bne respond;
        movw r1,#{px.INCOMPLETE}; b respond;
    fail:
        movw r1,#{px.GENERAL_ERROR};
    respond:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(px.RESPOND)}
        movs r0,#0; add sp,#8; pop {{r4-r8,pc}};
    """,
            frame,
            384,
        ),
    )
    plan.on_load(install)
