# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Draw a live-view icon through a scissor in its own outline.

Camera, 2026-12-22: after one start the canvas had 29 stray pixels (244, 244, 244, 244) inside the
two icon boxes, all where the icons are transparent; the icon pixels in RAM were right. How they
got there is not known. They stayed because painting a transparent pixel over them changes nothing.
With the scissor an icon draw can only write between the first and last opaque pixel of each row.

With portrait-ui on and the camera upright, the image entry moves and turns the icon (portrait_locate),
but not the scissor, so a template has the outline three times: landscape, then the two grips.
"""
import struct

from ...assembly import assemble, constant as c, invoke as call
from . import ready_banner as osd

VG_SCISSOR_RECTS, VG_SCISSORING, VG_MAX_SCISSOR_RECTS = 0x1106, 0x1131, 0x1160
VG_SETIV, VG_VECTOR_SIZE, VG_GETIV = 0x1050A442, 0x1050A496, 0x1050A4D0
MAX_RECTS = 32                    # the least OpenVG allows; one per row of a 32-row icon
TABLE = 0x5C                      # template: image descriptor, integers per outline, three outlines
SWITCH, BYPASS, MODE = 0, 12, 16  # portrait-ui state words (R_BYPASS, R_MODE); mode 1 / 2: upright live view


def outline(rgba, width, height, x, y):
    """Rectangles (x, y up, w, h), one per run of rows with the same first and last opaque pixel."""
    rects = []
    for row in range(height):
        alpha = rgba[row * width * 4 + 3:(row + 1) * width * 4:4]
        used = [i for i, a in enumerate(alpha) if a]
        if not used:
            continue
        left, w, bottom = x + used[0], used[-1] + 1 - used[0], 480 - y - row - 1
        if rects and rects[-1][0] == left and rects[-1][2] == w and rects[-1][1] == bottom + 1:
            rects[-1][1:] = [bottom, w, rects[-1][3] + 1]
        else:
            rects.append([left, bottom, w, 1])
    if not 0 < len(rects) <= MAX_RECTS:
        raise ValueError(f'Icon outline needs {len(rects)} rectangles')
    return rects


def turned(rects, x, y, width, height, grip):
    """A landscape outline where portrait-ui draws the icon: grip 1 (image at 270 degrees) or 2 (90)."""
    from ..portrait.layout import locate
    status, px, py, _, _ = locate(x, y, width, height)
    if status not in (1, 2):
        raise ValueError('portrait-ui does not move this icon')
    out = []
    for left, bottom, w, h in rects:
        u, v = left - x + px, 480 - bottom - h - y + py          # on the upright 480 x 720 screen, y down
        out.append([v, u, h, w] if grip == 2 else [720 - v - h, 480 - u - w, h, w])
    return out


def template(plan, rgba, width, height, x, y):
    """Pixels, descriptor and outline of one icon. Returns the descriptor's address."""
    plan.alloc(bytes(-plan.address % osd.PIXEL_ALIGN))
    image = plan.alloc(rgba)
    if image % osd.PIXEL_ALIGN:
        raise ValueError('Unaligned live-view icon')
    rects = outline(rgba, width, height, x, y)
    return plan.alloc(osd.descriptor(image, width, height, x, y) + table(rects, x, y, width, height))


def table(rects, x, y, width, height):
    outlines = [rects, *(turned(rects, x, y, width, height, grip) for grip in (1, 2))]
    return struct.pack(f'<{1 + 12 * len(rects)}i', 4 * len(rects), *(n for o in outlines for r in o for n in r))


def draw_asm(portrait_get=0):
    """r0: image descriptor (writable copy). r1: table(). portrait_get: portrait-ui's state, or 0 without it."""
    mode = f'''{call(portrait_get)}cmp r0,#0;beq upright_known;
        ldr r1,[r0,#{SWITCH}];cmp r1,#1;bne upright_known;ldr r1,[r0,#{BYPASS}];cmp r1,#0;bne upright_known;
        ldr r8,[r0,#{MODE}];cmp r8,#2;bhi plain;upright_known:''' if portrait_get else ''
    return f'''
        push {{r4-r8,lr}};sub sp,#{MAX_RECTS * 4};mov r4,r0;mov r5,r1;movs r0,#0;mov r8,r0;
        {mode}
        ldr r1,[r5];add r0,r5,#4;mul r8,r8,r1;add r8,r0,r8,lsl #2;
        movw r0,#{VG_MAX_SCISSOR_RECTS};{call(osd.VG_GETI)}ldr r1,[r5];cmp r1,r0,lsl #2;bgt plain;
        movw r0,#{VG_SCISSOR_RECTS};{call(VG_VECTOR_SIZE)}mov r6,r0;cmp r6,#{MAX_RECTS};bhi plain;
        movw r0,#{VG_SCISSORING};{call(osd.VG_GETI)}mov r7,r0;
        cmp r6,#0;beq set;
        movw r0,#{VG_SCISSOR_RECTS};mov r1,r6;mov r2,sp;{call(VG_GETIV)}
        set:movw r0,#{VG_SCISSOR_RECTS};ldr r1,[r5];mov r2,r8;{call(VG_SETIV)}
        movw r0,#{VG_SCISSORING};movs r1,#1;{call(osd.VG_SETI)}
        mov r0,r4;{call(osd.IMAGE)}
        movw r0,#{VG_SCISSOR_RECTS};mov r1,r6;mov r2,sp;{call(VG_SETIV)}
        movw r0,#{VG_SCISSORING};mov r1,r7;{call(osd.VG_SETI)}b out;
        plain:mov r0,r4;{call(osd.IMAGE)}
        out:add sp,#{MAX_RECTS * 4};pop {{r4-r8,pc}};
    '''


def function(plan):
    """The draw function, one per plan."""
    if not getattr(plan, 'icon_clip_draw', 0):
        plan.alloc(bytes(-plan.address % 4))
        portrait = plan.features.get('portrait_ui_control')
        get = int(portrait['functions']['portrait_get'], 16) & ~1 if portrait else 0
        code = assemble(draw_asm(get), plan.address, 384)
        plan.icon_clip_draw = plan.alloc(code + bytes(-len(code) % 4))
    return plan.icon_clip_draw
