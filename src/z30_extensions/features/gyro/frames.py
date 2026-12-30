# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Gyro e-VR: AF and subject frames follow the extra crop (2026-11-27).

Standard / Enhanced shrink the e-VR sampling quad about its centre (zoom 0.93 /
0.916), so the live view is magnified by 1 / zoom while stock still draws the AF
frames, the subject (people / animal) boxes and the tracking box for the stock
crop: the further a box is from the centre, the further it is off its subject
(user report).

Stock hands every frame of an output (AF side 0x1039D0DA..0x1039D18A: 1 LCD,
2 EVF, 4 HDMI) to the frame module 0x10543CF0(obj, output, size, style, image
rect): the image rect (AF display block +8 for the LCD and HDMI, +0x14 for the
EVF; x0, y0, x1, y1 int16 screen pixels, the live-view viewport the aspect mask
code reads too) is where the frames' sensor coordinates are mapped to. While the
built-in stabilizer zooms, this hook hands the frame module that rectangle
enlarged by 1 / zoom about its centre, so every frame lands where its subject is
shown. The gyro module (modules/gyro_evr, product build) publishes in its
64-byte context +48 the zoom it applies to the live view (Q16; 0 when idle or
OFF, 65536 in Native crop) and at +52 a RAM buffer for the three rects; the hook
writes the enlarged rect there and points the frame module's stack argument at
it. Nothing changes in photo mode (AF display +0x3FD != 0), without the
stabilizer (AUTO_CELL not a block), or at zoom >= 1.

The hook takes the first 8 bytes of 0x10543CF0 (push.w {r4-r11,lr}; sub sp,#0x24;
mov sb,r2; nothing branches into them) and runs them after its own work.
"""
from ...assembly import assemble, constant as c, jump
from . import builtin as evr_builtin

SITE = 0x10543CF0
STOCK = bytes.fromhex('2de9f04f89b09146')
RETURN = SITE + len(STOCK)
AF_DISPLAY = 0xC237C7B4
PHOTO_KEY = AF_DISPLAY + 0x3FD      # non-zero: photo, 0: movie (tracking3d.DETECT_SELECT)
ZOOM_OFFSET, RECTS_OFFSET = 48, 52  # in the module context (gyro_evr.c struct context)
ONE = 0x10000
HOOK_BYTES = 192


def source(ctx_offset):
    # push {r0-r7,lr}: 36 bytes, so the caller's stack argument (the image rect) is at [sp,#36]
    return f'''push {{r0-r7,lr}};
        {c('r4', evr_builtin.AUTO_CELL)} ldr r4,[r4];
        mov.w r5,#{ONE}; cmp r4,r5; blo done;
        {c('r5', ctx_offset)} add r4,r4,r5;
        ldr r5,[r4,#{ZOOM_OFFSET}]; cmp r5,#0; beq done;
        mov.w r6,#{ONE}; cmp r5,r6; bhs done;
        ldr r6,[r4,#{RECTS_OFFSET}]; cmp r6,#0; beq done;
        {c('r7', PHOTO_KEY)} ldrb r7,[r7]; cmp r7,#0; bne done;
        cmp r1,#1; beq slot; cmp r1,#2; beq slot; cmp r1,#4; bne done;
        slot: lsrs r7,r1,#1; add.w r6,r6,r7,lsl #3;
        ldr r7,[sp,#36]; cmp r7,#0; beq done;
        ldrsh.w r0,[r7]; ldrsh.w r2,[r7,#4]; subs r3,r2,r0; cmp r3,#8; blt done;
        add r2,r2,r0; lsls r3,r3,#16; udiv r3,r3,r5;
        subs r0,r2,r3; asrs r0,r0,#1; add r2,r0,r3;
        strh r0,[r6]; strh r2,[r6,#4];
        ldrsh.w r0,[r7,#2]; ldrsh.w r2,[r7,#6]; subs r3,r2,r0; cmp r3,#8; blt done;
        add r2,r2,r0; lsls r3,r3,#16; udiv r3,r3,r5;
        subs r0,r2,r3; asrs r0,r0,#1; add r2,r0,r3;
        strh r0,[r6,#2]; strh r2,[r6,#6];
        str r6,[sp,#36];
        done: pop {{r0-r7,lr}};
        push.w {{r4-r11,lr}}; sub sp,#0x24; mov r9,r2;
        ldr.w pc,={RETURN | 1};
    '''


def add(plan, code_size):
    if plan.image.read(SITE, len(STOCK)) != STOCK:
        raise ValueError('Unexpected stock bytes at the frame module entry')
    ctx_offset = evr_builtin.layout(code_size)['ctx']
    hook = plan.alloc(bytes(HOOK_BYTES))
    plan.put(hook, assemble(source(ctx_offset), hook, HOOK_BYTES))
    plan.edit(SITE, jump(SITE, hook, len(STOCK)), 'gyro-evr: frames follow the extra crop', expected=STOCK)
    plan.features['gyro_evr_frames'] = dict(
        site=hex(SITE), hook=hex(hook), context_zoom=f'module block + {ctx_offset:#x} + {ZOOM_OFFSET}',
        rule='movie, stabilizer zoom < 1: frame module image rect enlarged by 1 / zoom about its centre')
    return hook
