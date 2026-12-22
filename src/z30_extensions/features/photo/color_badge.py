# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Photo live-view icon of the colour engine in use: a cloud while Cloud Color is on, stacked
frames while a Photo LUT is on (the i-menu symbols), nothing while both are off.

Drawn after the stock images from the shared 0x103BC4D0 hook (card builds), at the left edge in
the one gap no recorded stock live-view element uses (y 224..273, between the vibration-reduction
icon and the element at (2, 273)). The pre-capture icon sits right of it. A changed icon is erased
on the next eligible photo draw, as research/precapture_osd.py does.
"""
from functools import lru_cache

from ...assembly import assemble, constant as c, invoke as call
from ..card import icon_clip, ready_banner as osd, ready_banner_image as art

X, Y, W, H = 0, 232, 48, 32
NONE, LUT, CLOUD, STALE = 0, 1, 2, 3     # STALE: painted, then another page was shown
WHITE, DARK = (255, 255, 255, 255), (12, 14, 15, 255)
DRAW_BYTES = 448


@lru_cache(maxsize=2)
def pixels(cloud):
    """W x H RGBA. Alpha is 0 or 255 only: the icon is painted again after every stock image,
    and soft edges would grow darker each time."""
    buf = [0.] * (W * H * 4)

    def paint(polygons, colour):
        art._over(buf, art._cover(art._edges(polygons), W, H), colour)

    if cloud:
        # Puffs and base, grown for the dark edge and shrunk for the hollow inside.
        for grow, colour in ((1.5, DARK), (0, WHITE), (-3, DARK)):
            shapes = [art.rounded_rect(x - r - grow, y - r - grow, x + r + grow, y + r + grow, r + grow)
                      for x, y, r in ((13, 20, 8), (23, 13.5, 10.5), (34, 19, 9))]
            shapes.append(art.rounded_rect(13, 17, 34, 28 + grow, 0.01))
            for shape in shapes:
                paint([shape], colour)
    else:
        for x, y in ((3, 2), (10, 7), (17, 12)):
            for inset, colour in ((0, DARK), (1, WHITE), (4, DARK)):
                paint([art.rounded_rect(x + inset, y + inset, x + 28 - inset, y + 18 - inset, 1)], colour)
    out = bytearray()
    for i in range(0, len(buf), 4):
        alpha = buf[i + 3]
        if alpha < 0.5:
            out.extend(bytes(4))
        else:
            out.extend(min(255, round(ch / alpha)) for ch in buf[i:i + 3])
            out.append(255)
    return bytes(out)


def draw_asm(state, templates, plut_get, np3_get, clip_draw):
    """state: the painted icon (u32). templates: icon_clip templates of the LUT and the Cloud icon."""
    cloud = (f'{call(np3_get)}cmp r0,#0;beq known;ldr r0,[r0];cmp r0,#0;it ne;movne r5,#{CLOUD};'
             if np3_get else '')
    return f'''
        push {{r4-r6,lr}};sub sp,#0x60;
        {c('r4', state)}
        {c('r0', osd.TARGET)}ldrb r0,[r0];cmp r0,#{osd.OSD_TARGET};bne out;
        {c('r0', osd.VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne away;
        {c('r0', osd.UI_SERVICE_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi away;
        {c('r0', osd.OVERLAY_BUSY[0])}ldr r0,[r0];cmp r0,#0;bne away;
        {c('r0', osd.OVERLAY_BUSY[1])}ldr r0,[r0];cmp r0,#0;bne away;
        movs r5,#{NONE};
        {call(plut_get)}cmp r0,#0;beq cloud;ldr r0,[r0];cmp r0,#0;beq cloud;movs r5,#{LUT};b known;
        cloud:{cloud}
        known:ldr r0,[r4];cmp r0,r5;beq same;cmp r0,#{NONE};beq paint;
        movw r0,#{osd.VG_BLEND};{call(osd.VG_GETI)}mov r6,r0;
        movw r0,#{osd.VG_BLEND};movw r1,#{osd.VG_BLEND_SRC};{call(osd.VG_SETI)}
        movs r0,#{X};str r0,[sp];movw r0,#{480 - Y - H};str r0,[sp,#4];
        movs r0,#{W};str r0,[sp,#8];movs r0,#{H};str r0,[sp,#12];
        movs r0,#0;str r0,[sp,#16];str r0,[sp,#20];str r0,[sp,#24];
        mov r0,sp;{call(osd.RECT)}
        movw r0,#{osd.VG_BLEND};mov r1,r6;{call(osd.VG_SETI)}
        same:cmp r5,#{NONE};beq remember;
        paint:cmp r5,#{CLOUD};beq is_cloud;{c('r1', templates[0])}b issue;
        is_cloud:{c('r1', templates[1])}
        issue:mov r6,r1;mov r0,sp;movs r2,#0x5c;{call(0x10199BDC, thumb=False)}
        mov r0,sp;add r1,r6,#{icon_clip.TABLE};{call(clip_draw)}
        remember:str r5,[r4];b out;
        away:ldr r0,[r4];cmp r0,#{NONE};beq out;movs r0,#{STALE};str r0,[r4];
        out:add sp,#0x60;pop {{r4-r6,pc}};
    '''


def add(plan):
    """After photo_lut.add, before ready_banner.add. Needs a card build: the state is in its RAM tail."""
    if not getattr(plan, 'card', False) or not getattr(plan, 'overlay_available', False):
        return
    lut = plan.features['photo_lut_control']['functions']
    np3 = plan.features.get('cloud_np3_control')
    templates = [icon_clip.template(plan, pixels(cloud), W, H, X, Y) for cloud in (False, True)]
    clip_draw = icon_clip.function(plan)
    state = plan.alloc(bytes(4))
    draw = plan.alloc(bytes(DRAW_BYTES))
    plan.put(draw, assemble(draw_asm(
        state, templates, int(lut['plut_get'], 16) & ~1,
        int(np3['functions']['np3_get'], 16) & ~1 if np3 else 0, clip_draw), draw, DRAW_BYTES))
    plan.overlay_draw_extras = [*getattr(plan, 'overlay_draw_extras', ()), draw]
    plan.features['color_badge'] = dict(draw=hex(draw | 1), state=hex(state), box=[X, Y, W, H],
                                        icons=['Photo LUT', 'Cloud Color'], camera_verified=True)
