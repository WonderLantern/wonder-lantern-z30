# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Opt-in MF indicator for a Z30 C1.20 card. No lens or shutter control.

Worker-owned words: +0 threshold, +4 tick, +8 previous D, +12 last change,
+16 consecutive near readings, +20 published value, +24 worker heartbeat,
+36 last GUI request.
Renderer owns +28 last paint and +32 last icon plus one (0 hidden). Published word is either
0 (hidden), 1 (invalid), or absolute D + 2 with sign/confirmed in bits 30/31.
"""

import struct
from ...assembly import assemble, constant as c, invoke as n
from ..card import loader as fs, ready_banner as osd


# C1.20 landscape boxes at 11FA9602 / 11FA95A2 / 11FA9662 (PNG 11AC..11B1).
# Clear the stock slot plus the filter fringe, never the whole aligned tile.
# The neighbouring icon ends at x=78 and the bottom row begins at y=428.
FRINGE = 2
LEFT, TOP, SLOT_W, SLOT_H = 80, 398, 46, 26
WIDTH, HEIGHT = 64, 32
X, Y = LEFT - (WIDTH - SLOT_W) // 2, TOP - (HEIGHT - SLOT_H) // 2
FRONT, BACK, FOCUSED, UNKNOWN = range(4)
DEFAULT = 17000
# Group 16 (battery) is visible on ordinary shooting pages. The stock UI
# compares byte 2 at 1036AF9C, and inverts all seven old bytes at 10369966.
# Change just that cached byte for a pending icon, never live battery data.
GROUP_BYTE, GROUP_BEFORE = 0xC182283E, 0xC1822845
REFRESH_MS = 50
REFRESH_SIZE = 320
LIMIT = 999999
INTERVAL, TIMEOUT = 35, 250
MODE, DISTANCE = 0xC237C7F9, 0xC2502438
MEAS = 0xC21A23C0
A, B = 0xC21B7354, 0xC21B7674
OPTIONS = [('MFOFF', 0), ('MF10', 10000), ('MF20', 20000), ('MF30', 30000)]


def config(plan, state):
    # Presence markers avoid reading SD data from the render or display task.
    parts = []
    for i, (name, value) in enumerate(OPTIONS):
        path = plan.alloc(('A:\\Z30\\' + name + '.CFG\0').encode('ascii'))
        parts.append(f"""
            mov r0,sp;movs r1,#48;{n(fs.MEMSET)}
            mvn r0,#0;str r0,[sp,#8];mov r0,sp;{c('r1', path)}{n(fs.SET_PATH)}
            mov r0,sp;movs r1,#0;movs r2,#0;{n(fs.OPEN)}
            {c('r1', fs.SUCCESS)}cmp r0,r1;bne absent{i};
            mov r0,sp;{n(fs.CLOSE)}movw r4,#{value};b done;
            absent{i}:ldr r0,[sp,#8];cmp r0,#0;blt next{i};{n(fs.FD_CLOSE)}
            next{i}:
        """)
    init = plan.alloc(bytes(512))
    plan.put(
        init,
        assemble(
            f"""
        push {{r4,lr}};sub sp,#48;movw r4,#{DEFAULT};
        {''.join(parts)}
        done:{c('r0', state)}str r4,[r0];movs r0,#1;add sp,#48;pop {{r4,pc}};
    """,
            init,
            512,
        ),
    )
    plan.on_load(init)


def tick_code(state):
    # No indirect sensor pointers. MFL1 logs show chosen=0 and a matching
    # A0/B0 on all 519 usable manual-lens rows. Reject torn/ambiguous samples.
    return f"""
        push {{r4-r7,lr}};
        {c('r4', state)}ldr r7,[r4];cmp r7,#0;beq out;
        {c('r0', osd.MS_CLOCK)}ldr r5,[r0];ldr r0,[r4,#4];
        subs r1,r5,r0;cmp r1,#{INTERVAL};blo out;str r5,[r4,#4];
        cmp r1,#{TIMEOUT};bhs reset;
        b check;
        reset:movs r0,#0;str r0,[r4,#16];
        check:{c('r0', MODE)}ldrb r0,[r0];cmp r0,#0;bne hidden;
        {c('r0', DISTANCE)}ldrh r0,[r0];cmp r0,#0;bne hidden;
        {c('r0', osd.VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne hidden;
        {c('r0', osd.UI_SERVICE_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi hidden;
        {c('r0', osd.OVERLAY_BUSY[0])}ldr r0,[r0];cmp r0,#0;bne hidden;
        {c('r0', osd.OVERLAY_BUSY[1])}ldr r0,[r0];cmp r0,#0;bne hidden;
        {c('r0', MEAS)}ldrh r1,[r0,#96];cmp r1,#0;bne invalid;
        ldr r6,[r0,#84];ldr r1,[r0,#100];cmp r1,#1;bhi invalid;
        beq bank_a;{c('r2', B)}b bank_ok;
        bank_a:{c('r2', A)}
        bank_ok:ldr r3,[r2,#8];cmp r3,#3;bhs invalid;
        ldr r3,[r2,#4];cmp r3,r6;bne invalid;
        ldr r3,[r0,#100];cmp r3,r1;bne invalid;
        ldrh r3,[r0,#96];cmp r3,#0;bne invalid;
        ldr r3,[r0,#84];cmp r3,r6;bne invalid;
        mov r2,r6;cmp r6,#0;bge positive;rsbs r2,r6,#0;
        positive:{c('r0', LIMIT)}cmp r2,r0;bhi invalid;
        ldr r0,[r4,#8];cmp r0,r6;bne fresh;
        ldr r0,[r4,#12];subs r0,r5,r0;cmp r0,#{TIMEOUT};bhs stale;
        b encode;
        fresh:str r6,[r4,#8];str r5,[r4,#12];
        movs r1,#0;cmp r2,r7;bhi save;
        ldr r1,[r4,#16];cmp r1,#3;bhs save;adds r1,#1;
        save:str r1,[r4,#16];
        encode:add r0,r2,#2;cmp r6,#0;bge sign_done;orr r0,r0,#0x40000000;
        sign_done:ldr r1,[r4,#16];cmp r1,#3;blo publish;orr r0,r0,#0x80000000;
        b publish;
        stale:movs r0,#1;movs r1,#0;str r1,[r4,#16];b publish;
        hidden:movs r0,#0;b clear;
        invalid:movs r0,#1;
        clear:movs r1,#0;str r1,[r4,#16];mvn r1,#0x80000000;str r1,[r4,#8];
        publish:str r0,[r4,#20];dmb ish;str r5,[r4,#24];
        out:pop {{r4-r7,pc}};
    """


def prepare(plan):
    state = plan.alloc(struct.pack('<10I', 0, 0, 0x7FFFFFFF, 0, 0, 0, 0, 0, 0, 0))
    config(plan, state)
    tick = plan.alloc(bytes(544))
    plan.put(tick, assemble(tick_code(state), tick, 544))
    from . import mf_trap

    mf_trap.prepare(plan)
    # Fill after the portrait menu has supplied its state getter.
    plan.mf_refresh = plan.alloc(bytes(REFRESH_SIZE))
    plan.mf_tick = tick
    plan.features['mf_assist'] = dict(
        state=hex(state),
        tick=hex(tick),
        default=DEFAULT,
        refresh=hex(plan.mf_refresh),
        period_ms=REFRESH_MS,
        confirmed_changes=3,
        camera_verified=False,
    )


def install_refresh(plan, state, guard):
    from . import level

    for addr, expected in (
        (0x1036AF8A, '2de9f047534e4ff000095549dff84c815348b2788b789a4225d1'),
        (0x10369966, '55490020554a0b5cdb431354401c0728f9db'),
        (0x1036B0DC, '3c2882c1'),
        (0x1036B0EC, '432882c1'),
    ):
        raw = bytes.fromhex(expected)
        if plan.image.read(addr, len(raw)) != raw:
            raise ValueError('Unexpected C1.20 live-view comparison for MF refresh')
    # Signal the stock GUI task only when the desired icon differs from the
    # last draw. Retry a missed event at a bounded rate. No GUI lock here.
    code = f"""
        push {{r4-r6,lr}};{c('r4', state)}
        ldr r6,[r4,#20];cmp r6,#0;beq away;
        {n(plan.trap_visible)}cmp r0,#0;beq away;
        {guard}
        {c('r0', osd.MS_CLOCK)}ldr r5,[r0];ldr r0,[r4,#36];
        subs r2,r5,r0;cmp r2,#{REFRESH_MS};blo away;
        cmp r6,#1;beq unknown;
        movs r1,#{FOCUSED + 1};tst r6,#0x80000000;bne compare;
        movs r1,#{FRONT + 1};tst r6,#0x40000000;beq compare;
        movs r1,#{BACK + 1};b compare;
        unknown:movs r1,#{UNKNOWN + 1};tst r5,#256;beq compare;movs r1,#0;
        compare:ldr r0,[r4,#32];cmp r0,r1;beq away;str r5,[r4,#36];
        {c('r0', GROUP_BYTE)}ldrb r1,[r0];ldrb r2,[r0,#{GROUP_BEFORE - GROUP_BYTE}];
        cmp r1,r2;bne post;mvns r1,r1;strb r1,[r0,#{GROUP_BEFORE - GROUP_BYTE}];dmb ish;
        post:{n(level.GUI_FLAG)}movs r1,#{level.PROPERTY_EVENT};{n(level.SET_FLAG)}
        movs r0,#1;b done;
        away:movs r0,#0;
        done:pop {{r4-r6,pc}};
    """
    plan.put(plan.mf_refresh, assemble(code, plan.mf_refresh, REFRESH_SIZE))


def indicator(index):
    """White inward pointers and a green confirmation dot with dark keylines."""
    out = bytearray()
    for y in range(HEIGHT):
        for x in range(WIDTH):
            dx, dy = x + 0.5 - WIDTH / 2, abs(y + 0.5 - HEIGHT / 2)
            if index == FOCUSED:
                distance = (dx * dx + dy * dy) ** 0.5 - 9
                color = (48, 255, 154)
            else:
                # The left pointer faces right (focus in front), and vice versa.
                u = -abs(dx) if index == UNKNOWN else dx if index == FRONT else -dx
                distance = max(-21 - u, (u + 13 + dy) / 1.4142)
                color = (255, 255, 255)
            ink = max(0, min(1, 0.5 - distance))
            # Type A restores only unchanged pixels. Semi-transparent borders
            # blend with its moving horizon and leave unmatched edge pixels.
            alpha = int(distance < 2)
            out.extend(round(v * ink) for v in color)
            out.append(round(255 * alpha))
    return out


def add_overlay(plan):
    info = plan.features['mf_assist']
    state = int(info['state'], 16)
    plan.alloc(bytes(-plan.address % osd.PIXEL_ALIGN))
    atlas = plan.address
    for idx in range(4):
        plan.alloc(indicator(idx))
    desc = plan.alloc(osd.descriptor(atlas, WIDTH, HEIGHT, X, Y))
    portrait = plan.features.get('portrait_ui_control')
    guard = ''
    if portrait:
        from ..portrait.layout import live_overlay_guard

        info['portrait_get'] = portrait['functions']['portrait_get']
        guard = live_overlay_guard(portrait, 'away')
    install_refresh(plan, state, guard)
    draw = plan.alloc(bytes(768))
    # Recheck distance and mode before drawing OR clearing the shared stock slot.
    # Type A can change pixels under an unchanged icon. Retire its previous
    # footprint on every repaint, including repeated draws of the same tile.
    # Copy the descriptor on every image call, as the vendor can modify it.
    plan.put(
        draw,
        assemble(
            f"""
        push {{r4-r10,lr}};sub sp,#112;
        {c('r0', osd.TARGET)}ldrb r0,[r0];cmp r0,#2;bne out;
        {c('r4', state)}ldr r0,[r4,#20];ldr r1,[r4,#32];orrs r0,r1;beq out;
        {c('r0', osd.VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne away;
        {c('r0', osd.UI_SERVICE_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi away;
        {c('r0', osd.OVERLAY_BUSY[0])}ldr r0,[r0];cmp r0,#0;bne away;
        {c('r0', osd.OVERLAY_BUSY[1])}ldr r0,[r0];cmp r0,#0;bne away;
        {guard}
        {c('r0', osd.MS_CLOCK)}ldr r5,[r0];ldr r0,[r4,#28];subs r0,r5,r0;
        cmp r0,#32;blo out;str r5,[r4,#28];
        {c('r0', DISTANCE)}ldrh r0,[r0];cmp r0,#0;bne away;
        {c('r0', MODE)}ldrb r0,[r0];cmp r0,#0;bne away;
        {n(plan.trap_visible)}cmp r0,#0;beq erase;
        ldr r0,[r4,#24];dmb ish;ldr r6,[r4,#20];cmp r6,#0;beq erase;
        subs r0,r5,r0;cmp r0,#{TIMEOUT};blo active;movs r6,#1;
        active:cmp r6,#1;beq unknown;
        movs r8,#{FOCUSED + 1};tst r6,#0x80000000;bne selected;
        movs r8,#{FRONT + 1};tst r6,#0x40000000;beq selected;
        movs r8,#{BACK + 1};b selected;
        unknown:movs r8,#{UNKNOWN + 1};tst r5,#256;beq selected;
        erase:movs r8,#0;
        selected:ldr r0,[r4,#32];cmp r0,#0;beq paint;
        movw r0,#{osd.VG_BLEND};{n(osd.VG_GETI)}mov r6,r0;
        movw r0,#{osd.VG_BLEND};movw r1,#{osd.VG_BLEND_SRC};{n(osd.VG_SETI)}
        movw r0,#{LEFT - FRINGE};str r0,[sp];movw r0,#{480 - TOP - SLOT_H - FRINGE};str r0,[sp,#4];
        movs r0,#{SLOT_W + 2 * FRINGE};str r0,[sp,#8];movs r0,#{SLOT_H + 2 * FRINGE};str r0,[sp,#12];
        movs r0,#0;str r0,[sp,#16];str r0,[sp,#20];str r0,[sp,#24];
        mov r0,sp;{n(osd.RECT)}movw r0,#{osd.VG_BLEND};mov r1,r6;{n(osd.VG_SETI)}
        paint:str r8,[r4,#32];cmp r8,#0;beq out;
        mov r0,sp;{c('r1', desc)}movs r2,#92;{n(0x10199BDC, thumb=False)}
        subs r8,#1;{c('r7', atlas)}add r0,r7,r8,lsl #13;str r0,[sp,#8];
        mov r0,sp;{n(osd.IMAGE)}b out;
        away:movs r0,#0;str r0,[r4,#32];
        out:add sp,#112;pop {{r4-r10,pc}};
    """,
            draw,
            768,
        ),
    )
    plan.overlay_draw_extras = [*getattr(plan, 'overlay_draw_extras', ()), draw]
    info.update(draw=hex(draw), atlas=hex(atlas), descriptor=hex(desc))
