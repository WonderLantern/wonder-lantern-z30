# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""UI, playback and LCD graphics snapshots for the developer remote TEST.PAT only."""

import struct

from ...assembly import assemble, constant as c, invoke as n
from ..card import debug_ptp as px, loader

OP = 0x9FFD
PLAYBACK = 2
PLANE_SIZE = 720 * 480
LCD_VIDEO = 0x20144200
# Z30 C1.20 display pool (z30-qemu/z30-display-map.h).
DISPLAY_LO = 0xE5600000
DISPLAY_HI = 0xFF8EB400
UI_CANVAS_PTR_ADDR = 0xC18200BC
SIZE = 720 * 480 * 4
DDR_LO = 0xC0000000
DDR_HI = 0xE0000000


# Optional selectors on UIFrame. The original no-argument and playback
# requests stay unchanged. No host-supplied pointer or register offset.
GR0 = 3
GR1 = 4
GRAPHICS = 5
GR_MAGIC = 0x3152475A  # ZGR1
LCD_GR0 = 0x20146000
LCD_GR1 = 0x20147000
FRAME_CODE_SIZE = 1280


def _graphics_code():
    """Snapshot tightly packed C1.20 graphics regions without modifying LCD state.

    Header: magic, two masks, priority (four little-endian words). Each set
    bit in plane/region order adds size, position, YYUV422 bytes then A8.
    Use only the observed graphics RAM pool and bound the whole reply by SIZE.
    """
    # r4 command, r5 region register base, r6 outgoing length, r7 buffer,
    # r8 plane base, r9 remaining mask, r10 pixel count, r11 region offset.
    return f"""
    graphics:
        {c('r1', GR_MAGIC)} str r1,[r7];
        movs r1,#0; str r1,[r7,#4]; str r1,[r7,#8];
        {c('r1', 0x20145480)} ldr r2,[r1]; str r2,[r7,#12];
        movs r6,#16;
        {c('r8', LCD_GR0)} cmp r0,#{GR1}; bne gr_plane;
        {c('r8', LCD_GR1)}
    gr_plane:
        ldr r9,[r8,#0x5c0]; cmp r9,#0; beq gr_next;
        cmp r9,#1024; bhs fail;
        ldr r1,[r8,#0x200]; {c('r2', 0x30016)} cmp r1,r2; bne fail;
        ldr r1,[r8,#0x204]; {c('r2', (480 << 16) | 720)} cmp r1,r2; bne fail;
        {c('r1', LCD_GR0)} sub r1,r8,r1; add r1,r7,r1,lsr #10; str r9,[r1,#4];
        str r9,[sp]; movs r11,#0;
    gr_region:
        tst r9,#1; beq gr_skip;
        add r5,r8,r11;
        ldr r0,[r5,#0x400]; ldr r1,[r5,#0x580];
        uxth r2,r0; lsr r3,r0,#16;
        cmp r2,#0; beq fail; tst r2,#3; bne fail;
        cmp r3,#0; beq fail;
        mul r10,r2,r3;
        ldr r12,[r5,#0x540]; cmp r12,r2; bne fail;
        ldr r12,[r5,#0x500]; cmp r12,r2,lsl #1; bne fail;
        uxth r12,r1; add r2,r2,r12; cmp r2,#720; bhi fail;
        add r3,r3,r1,lsr #16; cmp r3,#480; bhi fail;
        add r2,r6,#8; add r2,r2,r10; add r2,r2,r10,lsl #1;
        {c('r3', SIZE)} cmp r2,r3; bhi fail;
        add r2,r7,r6; str r0,[r2]; str r1,[r2,#4]; adds r6,#8;
        cmp r11,#0; bne gr_first_tile; ldr r1,[r5,#0x440]; b gr_first_ready;
    gr_first_tile:
        ldr r1,[r5,#0x47c];
    gr_first_ready:
        ldr r3,[r5,#0x4c0];
        orr r0,r1,r3; tst r0,#3; bne fail;
        {c('r0', 0xD0000000)} cmp r1,r0; blo fail; cmp r3,r0; blo fail;
        {c('r0', 0xD4DCB400)} sub r0,r0,r10; cmp r3,r0; bhi fail;
        sub r0,r0,r10; cmp r1,r0; bhi fail;
        str r3,[sp,#4]; str r1,[sp,#8];
        str r2,[sp,#12];
        add r0,r7,r6; lsl r2,r10,#1; {n(loader.MEMCPY, thumb=False)}
        add r6,r6,r10,lsl #1;
        add r0,r7,r6; ldr r1,[sp,#4]; mov r2,r10; {n(loader.MEMCPY, thumb=False)}
        add r6,r6,r10;
        ldr r2,[sp,#12];
        ldr r0,[r2]; ldr r1,[r5,#0x400]; cmp r0,r1; bne fail;
        ldr r0,[r2,#4]; ldr r1,[r5,#0x580]; cmp r0,r1; bne fail;
        ldr r0,[sp,#4]; ldr r1,[r5,#0x4c0]; cmp r0,r1; bne fail;
        cmp r11,#0; bne gr_second_tile; ldr r1,[r5,#0x440]; b gr_second_ready;
    gr_second_tile:
        ldr r1,[r5,#0x47c];
    gr_second_ready:
        ldr r0,[sp,#8]; cmp r0,r1; bne fail;
    gr_skip:
        add r11,r11,#4; lsrs r9,r9,#1; bne gr_region;
        ldr r0,[sp]; ldr r1,[r8,#0x5c0]; cmp r0,r1; bne fail;
    gr_next:
        ldr r0,[r4,#12]; cmp r0,#{GRAPHICS}; bne send;
        {c('r0', LCD_GR1)} cmp r0,r8; beq send;
        mov r8,r0; b gr_plane;
    """


def add(plan, remote):
    """Chain after RemoteInput and reuse its WL.DEV guard and idle callback."""
    guard = int(remote['check_dev'], 16)
    idle = int(remote['idle'], 16)
    handler = plan.alloc(bytes(48))
    install = plan.alloc(bytes(64))
    frame = plan.alloc(bytes(FRAME_CODE_SIZE))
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
    # No argument keeps the original RGBA contract. Only copy the contiguous
    # Y + interleaved CbCr layout observed in the stock four-image index.
    # Recheck the active bank and both pointers after the copy. During a
    # transition return the ordinary UI instead of a partial image.
    plan.put(
        frame,
        assemble(
            f"""
        push {{r4-r11,lr}}; sub sp,#20; mov r4,r1;
        {n(guard)} cmp r0,#1; bne fail;
        {c('r6', SIZE)} {n(px.DATA_CAPACITY)} cmp r0,r6; blo fail;
        {n(px.DATA_BUFFER)} movs r7,r0; beq fail;
        ldr r0,[r4]; cmp r0,#12; beq normal;
        cmp r0,#16; bne fail;
        ldr r0,[r4,#12]; cmp r0,#{PLAYBACK}; beq playback;
        cmp r0,#{GR0}; blo fail; cmp r0,#{GRAPHICS}; bhi fail;
        {_graphics_code()}
    playback:
        {c('r8', LCD_VIDEO)}
        ldr r0,[r8]; {c('r1', 0x300100)} cmp r0,r1; bne normal;
        ldr r0,[r8,#4]; {c('r1', (480 << 16) | 720)} cmp r0,r1; bne normal;
        ldr r0,[r8,#64]; cmp r0,#720; bne normal;
        ldr r0,[r8,#80]; cmp r0,#720; bne normal;
        ldr r0,[r8,#96]; ubfx r0,r0,#8,#2; cmp r0,#3; beq normal;
        str r0,[sp]; add r1,r8,r0,lsl #2;
        ldr r5,[r1,#16]; tst r5,#3; bne normal;
        {c('r0', DISPLAY_LO)} cmp r5,r0; blo normal;
        {c('r0', DISPLAY_HI - 2 * PLANE_SIZE)} cmp r5,r0; bhi normal;
        {c('r0', PLANE_SIZE)} add r0,r0,r5;
        ldr r2,[r1,#32]; cmp r0,r2; bne normal; str r0,[sp,#4];
        {c('r2', 2 * PLANE_SIZE)} mov r0,r7; mov r1,r5; {n(loader.MEMCPY, thumb=False)}
        ldr r0,[r8,#96]; ubfx r0,r0,#8,#2; ldr r1,[sp]; cmp r0,r1; bne normal;
        add r1,r8,r0,lsl #2;
        ldr r0,[r1,#16]; cmp r0,r5; bne normal;
        ldr r0,[r1,#32]; ldr r2,[sp,#4]; cmp r0,r2; bne normal;
        {c('r6', 2 * PLANE_SIZE)} b send;
    normal:
        {c('r8', UI_CANVAS_PTR_ADDR)} ldr r5,[r8];
        tst r5,#3; bne fail;
        {c('r0', DDR_LO)} cmp r5,r0; blo fail;
        {c('r0', DDR_HI - SIZE)} cmp r5,r0; bhi fail;
        mov r0,r7; mov r1,r5; mov r2,r6; {n(loader.MEMCPY, thumb=False)}
        ldr r0,[r8]; cmp r0,r5; bne fail;
    send:
        mov r0,r7; mov r1,r6; {n(px.CACHE_CLEAN)}
        mov r0,r4; mov r1,r7; mov r2,r6; mvn r3,#0; {n(px.SEND_DATA)}
        movw r1,#{px.OK}; cmp r0,#0; bne respond;
        movw r1,#{px.INCOMPLETE}; b respond;
    fail:
        movw r1,#{px.GENERAL_ERROR};
    respond:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(px.RESPOND)}
        movs r0,#0; add sp,#20; pop {{r4-r11,pc}};
    """,
            frame,
            FRAME_CODE_SIZE,
        ),
    )
    plan.on_load(install)
