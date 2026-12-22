# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Photo live-view indicator for the offline JPEG pre-capture controller."""
from functools import lru_cache

from ...assembly import assemble, constant as c, invoke as call
from ..card import ready_banner as osd, ready_banner_image as art

X, Y, W, H = 48, 232, 48, 32     # same row as photo/color_badge.py, right of it
WHITE, AMBER, DARK = (255, 255, 255, 255), (255, 199, 38, 255), (12, 14, 15, 255)


@lru_cache(maxsize=2)
def pixels(working):
    """Stack of frames with either a clock or a filled capture dot."""
    buf = [0.] * (W * H * 4)

    def paint(polygons, color):
        art._over(buf, art._cover(art._edges(polygons), W, H), color)

    def box(x, y, w, h, radius, color):
        paint([art.rounded_rect(x, y, x+w, y+h, radius)], color)

    ink = AMBER if working else WHITE
    for x, y in ((4, 2), (9, 6)):
        box(x, y, 31, 21, 4, DARK)
        box(x+1, y+1, 29, 19, 3, ink)
        box(x+3, y+3, 25, 15, 1, DARK)
    box(14, 10, 30, 21, 4, DARK)
    box(15, 11, 28, 19, 3, ink)
    if working:
        box(23, 14.5, 12, 12, 6, DARK)
    else:
        box(17, 13, 24, 15, 1, DARK)
        box(22.5, 14, 13, 13, 6.5, WHITE)
        box(24.5, 16, 9, 9, 4.5, DARK)
        paint(art.stroke([(29, 17.5), (29, 20.5), (32, 22)], 1.6), WHITE)
    out = bytearray()
    for i in range(0, len(buf), 4):
        alpha = buf[i+3]
        out.extend(min(255, round(ch/(alpha or 1))) for ch in buf[i:i+3])
        out.append(round(255*alpha))
    return bytes(out)


def add(plan, state, icon, previous, *, images=None, name='precapture_osd'):
    """Register before ready_banner.add. The renderer alone owns previous[2].
    icon(state) returns 0 for nothing, else the number of the image (one or two W x H RGBA images,
    by default pre-capture's ready and working icons)."""
    templates = []
    for rgba in images or (pixels(False), pixels(True)):
        plan.alloc(bytes((-plan.address) % osd.PIXEL_ALIGN))
        image = plan.alloc(rgba)
        if image % osd.PIXEL_ALIGN:
            raise ValueError('Unaligned live-view icon')
        templates.append(plan.alloc(osd.descriptor(image, W, H, X, Y)))

    # Never call OpenVG from capture or file tasks. Erase only a previously
    # painted box, and only on the next eligible photo draw. Unchanged icons
    # repaint at most once per 100 ms during bursts of stock image draws.
    draw = plan.alloc(bytes(448))
    plan.put(draw, assemble(f'''
        push {{r4-r8,lr}};sub sp,#0x60;
        {c('r4', previous)}
        {c('r0', osd.TARGET)}ldrb r0,[r0];cmp r0,#{osd.OSD_TARGET};bne out;
        {c('r0', osd.VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne away;
        {c('r0', osd.UI_SERVICE_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi away;
        {c('r0', osd.OVERLAY_BUSY[0])}ldr r0,[r0];cmp r0,#0;bne away;
        {c('r0', osd.OVERLAY_BUSY[1])}ldr r0,[r0];cmp r0,#0;bne away;
        {c('r0', state)}{call(icon)}mov r5,r0;ldr r6,[r4];
        {c('r0', osd.MS_CLOCK)}ldr r7,[r0];
        cmp r5,r6;bne changed;
        cmp r5,#0;beq out;
        ldr r0,[r4,#4];subs r0,r7,r0;cmp r0,#100;blo out;
        b paint;
      changed:
        cmp r6,#0;beq paint;
        movw r0,#{osd.VG_BLEND};{call(osd.VG_GETI)}mov r8,r0;
        movw r0,#{osd.VG_BLEND};movw r1,#{osd.VG_BLEND_SRC};{call(osd.VG_SETI)}
        movs r0,#{X};str r0,[sp];movw r0,#{480-Y-H};str r0,[sp,#4];
        movs r0,#{W};str r0,[sp,#8];movs r0,#{H};str r0,[sp,#12];
        movs r0,#0;str r0,[sp,#16];str r0,[sp,#20];str r0,[sp,#24];
        mov r0,sp;{call(osd.RECT)}
        movw r0,#{osd.VG_BLEND};mov r1,r8;{call(osd.VG_SETI)}
        cmp r5,#0;beq remember;
      paint:
        cmp r5,#2;beq working;{c('r1', templates[0])}b issue;
      working:
        {c('r1', templates[-1])}
      issue:
        mov r0,sp;movs r2,#0x5c;{call(0x10199BDC, thumb=False)}
        mov r0,sp;{call(osd.IMAGE)}
      remember:
        str r5,[r4];str r7,[r4,#4];b out;
      away:
        ldr r0,[r4];cmp r0,#0;beq out;
        movs r0,#3;str r0,[r4];
      out:
        add sp,#0x60;pop {{r4-r8,pc}};
    ''', draw, 448))
    plan.overlay_draw_extras = [*getattr(plan, 'overlay_draw_extras', ()), draw]
    plan.features[name] = dict(draw=draw, templates=templates, box=[X, Y, W, H])
