# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""MF07 live view guide for Z30 C1.20."""

import struct
from z30_extensions.assembly import assemble, constant as c, invoke as n
from z30_extensions.features.card import ready_banner as osd
from z30_extensions.features.photo import level

CACHE = 0xC182283E
GREEN = (56, 255, 132, 255)
WHITE = (255, 255, 255, 255)
BG = (14, 18, 24, 255)


def icon(i, x, y):
    dx, dy = x - 15, abs(y - 7)
    if i == 1:
        return WHITE if abs(dx) <= 4 and dy <= 1 else BG
    if i <= 3:
        r = dx * dx + dy * dy
        return GREEN if i == 3 and r <= 25 else WHITE if 12 <= r <= 25 else BG
    count = (i - 4) % 3 + 1
    a = dx if (i - 4) % 6 < 3 else -dx
    if dy <= 5 and any(abs(a + dy - 3 - 9 * j + 4 * (count - 1)) <= 1 for j in range(count)):
        return WHITE if i < 10 else (255, 186, 52, 255)
    return BG


def bar(i, x, y):
    if 4 <= x < 124 and x % 10 != 3 and 2 <= y <= 5:
        return (85, 216, 255, 255) if x < 4 + 10 * i else (70, 78, 86, 255)
    return BG


def refresh(state):
    return f"""
    {c('r3', state)}ldr r0,[r3,#52];ldr r1,[r3,#56];cmp r0,r1;beq skip;
    {c('r0', osd.VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne skip;
    {c('r0', osd.UI_SERVICE_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi skip;
    {c('r0', osd.OVERLAY_BUSY[0])}ldr r0,[r0];cmp r0,#0;bne skip;
    {c('r0', osd.OVERLAY_BUSY[1])}ldr r0,[r0];cmp r0,#0;bne skip;
    {c('r0', osd.MS_CLOCK)}ldr r0,[r0];ldr r1,[r3,#60];subs r1,r0,r1;cmp r1,#50;blo skip;
    str r0,[r3,#60];{c('r0', CACHE)}ldrb r1,[r0];ldrb r2,[r0,#7];cmp r1,r2;bne post;
    mvns r1,r1;strb r1,[r0,#7];dmb ish;
    post:{n(level.GUI_FLAG)}movs r1,#4;{n(level.SET_FLAG)}
    skip:
    """


def install(plan, state):
    for address, raw in [
        (0x1036AF8A, '2de9f047534e4ff000095549dff84c815348b2788b789a4225d1'),
        (0x10369966, '55490020554a0b5cdb431354401c0728f9db'),
        (0x1036B0DC, '3c2882c1'),
        (0x1036B0EC, '432882c1'),
    ]:
        if plan.image.read(address, len(raw) // 2) != bytes.fromhex(raw):
            raise ValueError('Unexpected GUI refresh code')

    def tile(fn, w, h, y, indices, index):
        plan.alloc(bytes(-plan.address % osd.PIXEL_ALIGN))
        atlas = plan.address
        for i in indices:
            plan.alloc(bytes(v for row in range(h) for x in range(w) for v in fn(i, x, row)))
        desc = plan.alloc(osd.descriptor(atlas, w, h, 360 - w // 2, y))
        return f"""
        mov r0,sp;{c('r1', desc)}movs r2,#92;{n(0x10199BDC, thumb=False)}
        {index}{c('r1', atlas)}add r0,r1,r0,lsl #{(w * h * 4).bit_length() - 1};str r0,[sp,#8];
        mov r0,sp;{n(osd.IMAGE)}
        """

    arrows = tile(icon, 32, 16, 278, range(1, 16), 'uxtb r0,r5;subs r0,#1;')
    meter = tile(bar, 128, 8, 294, range(13), 'ubfx r0,r5,#8,#4;')
    boxes = [(344, 278, 32, 16), (296, 294, 128, 8)]
    rects = plan.alloc(b''.join(struct.pack('<4I', x, 480 - y - h, w, h) for x, y, w, h in boxes))
    draw = plan.alloc(bytes(1024))
    plan.put(
        draw,
        assemble(
            f"""
        push {{r4-r10,lr}};sub sp,#96;
        {c('r0', osd.TARGET)}ldrb r0,[r0];cmp r0,#2;bne out;
        {c('r4', state)}ldr r5,[r4,#52];ldr r6,[r4,#56];orrs r0,r5,r6;beq out;
        {c('r0', osd.VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne away;
        {c('r0', osd.UI_SERVICE_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi away;
        {c('r0', osd.OVERLAY_BUSY[0])}ldr r0,[r0];cmp r0,#0;bne away;
        {c('r0', osd.OVERLAY_BUSY[1])}ldr r0,[r0];cmp r0,#0;bne away;
        {c('r0', osd.MS_CLOCK)}ldr r7,[r0];ldr r0,[r4,#64];subs r0,r7,r0;cmp r0,#30;blo out;
        str r7,[r4,#64];dmb ish;ldr r0,[r4,#8];subs r0,r7,r0;cmp r0,#120;bhi hide;
        {c('r0', 0xC237C7F9)}ldrb r0,[r0];cmp r0,#0;bne hide;
        {c('r0', 0xC2502438)}ldrh r0,[r0];cmp r0,#0;beq check;
        hide:movs r5,#0;
        check:cmp r6,#0;beq paint;cmp r5,#0;bne paint;
        {c('r7', rects)}movs r8,#2;
        movw r0,#{osd.VG_BLEND};{n(osd.VG_GETI)}mov r9,r0;
        movw r0,#{osd.VG_BLEND};movw r1,#{osd.VG_BLEND_SRC};{n(osd.VG_SETI)}
        again:ldmia r7!,{{r0-r3}};stm sp,{{r0-r3}};movs r0,#0;str r0,[sp,#16];str r0,[sp,#20];str r0,[sp,#24];
        mov r0,sp;{n(osd.RECT)}subs r8,#1;bne again;
        movw r0,#{osd.VG_BLEND};mov r1,r9;{n(osd.VG_SETI)}
        paint:str r5,[r4,#56];cmp r5,#0;beq out;
        {arrows}{meter}
        ldr r0,[r4,#28];adds r0,#1;str r0,[r4,#28];b out;
        away:movs r0,#0;str r0,[r4,#56];
        out:add sp,#96;pop {{r4-r10,pc}};
    """,
            draw,
            1024,
        ),
    )
    plan.overlay_draw_extras = [draw]
    return draw
