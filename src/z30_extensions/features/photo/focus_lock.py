# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Focus limit per lens, in metres, and the focus distance on the photo live view
(2026-11-28, docs/lens-focus-lock.md; the C payload modules/focus_lock/focus_lock.c).

Menu: Focus & display -> Focus limit: OFF / ON / Near = now / Far = now
(photo/focus_lock_ui.py). ON shows, while the focus ring turns, a distance scale low on
the photo live view as EXPEED 7 bodies do (near-end flower ... infinity, a marker at the
focus position with "0.45m" / "2.3m" / "15m" above it, the allowed range bright; red when
the distance is outside it), and keeps AF inside the range set for the attached lens (by
its serial number, in A:\\WL-FOCUS.CFG), stopping short of a limit (the position there is
interpolated from the lens's own distance / position reports, v60).

What it installs (the payload runs in place from the EG; its state is a pool block in
cell 0xC1832D3C, zero at boot; until v82 it was 0xC1832D34, the menu framework's own block anchor):
  * the lens drive command 0x48 builder 0x100F7CC4 (research/lensdrv_hook.py's site):
    its first 12 bytes jump to a stub that calls fl_drive(params, 0x48), which may
    lower or raise the absolute drive target params[0], then replays them;
  * the stock image draw call 0x103BC4D0 (as battery-percent and the ready banner):
    after the stock draw, fl_draw();
  * the menu page (fl_menu / fl_state).
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from ..research.lensdrv_hook import SITES, stock as drive_stock, BUFFER
from .focus_lock_payload import CODE, SHA256, SIZE
from ...platform.z30_120 import BASE
from ..card import ready_banner

STATE_CELL = 0xC1832D3C   # v83: +0x18 of the page-0 record; D34 / D38 (+0x10 / +0x14) are the menu framework's block and lock
DRAW_SITE = 0x103BC4D0
DRAW_EXPECTED = bytes.fromhex('bbf0e4fb' '17b0' '00bd')   # bl IMAGE; add sp,#0x5c; pop {pc}
IMAGE = 0x10477C9C
DRIVE, DRAW, MENU, STATE, TEXT, LEVEL = 0, 4, 8, 12, 16, 20
MS_CLOCK = 0xC18EB098     # stock millisecond clock (focus_lock.c)
UI_SERVICE_PHASE = 0xC181F6FC
LOAD_AFTER_MS = 3000


def prepare(plan):
    """Place the payload (before the menu framework, whose page calls it); returns its entry table."""
    code = bytes(CODE)
    if len(code) != SIZE or len(code) % 4:
        raise ValueError('Focus limit payload is truncated')
    plan.alloc(bytes(-plan.address % 8))
    entries = plan.alloc(code)
    plan.focus_lock_entries = entries
    plan.level_clear = entries + 24
    if not getattr(plan, 'card', False):
        # v97 (review of PR 50: no blocking SD access in the renderer hook): flash builds read
        # WL-FOCUS.CFG from the stock IMU task, once, LOAD_AFTER_MS after boot, through
        # fl_state (state(1)); fl_draw only uses a loaded state. Card builds keep the card
        # loader's on-load call. Every IMU stub of the build calls it (plan.imu_extras).
        loader = plan.alloc(bytes(64))
        plan.put(loader, assemble(f'''
            push {{r4, lr}};
            {c('r0', MS_CLOCK)} ldr r0, [r0]; {c('r1', LOAD_AFTER_MS)} cmp r0, r1; blo done;
            {c('r0', UI_SERVICE_PHASE)} ldrb r0, [r0]; cbz r0, done;
            ldr.w r3, ={(entries + STATE) | 1}; blx r3;
            done: pop {{r4, pc}};
        ''', loader, 64))
        plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [loader]
        plan.focus_lock_loader = loader
    return entries


def add(plan, readout=True):
    """readout: the distance on the live view (shared via ready_banner's overlay hooks in card builds)."""
    entries = getattr(plan, 'focus_lock_entries', None) or prepare(plan)
    if plan.image.words(STATE_CELL, 1) != (0,):
        raise ValueError('Focus limit state cell is not zero in stock data')
    overlay = getattr(plan, 'overlay_available', False)
    if readout and not overlay and ready_banner.draw_hooked(plan):
        raise ValueError('focus-lock and battery-percent / the ready banner use the same draw call')
    site = SITES[0x48]
    if plan.image.read(site, 12) != drive_stock(0x48, site):
        raise ValueError('Unexpected stock bytes at the lens drive command 0x48 builder')
    drive = plan.alloc(bytes(64))
    plan.put(drive, assemble(f'''
        push {{r0, r1, r2, r3, r12, lr}};
        movs r1, #0x48;
        ldr.w r3, ={(entries + DRIVE) | 1}; blx r3;
        pop {{r0, r1, r2, r3, r12, lr}};
        push.w {{r4, r5, r6, r7, r8, lr}};
        mov r4, r0;
        movs r0, #0x48;
        ldr.w r12, ={BUFFER | 1}; blx r12;
        ldr.w pc, ={(site + 12) | 1};
    ''', drive, 64))
    plan.edit(site, jump(site, drive, 12), 'Focus limit: lens drive command 0x48', drive_stock(0x48, site))
    draw = None
    if readout:
        draw = add_readout(plan, entries)
    if getattr(plan, 'card', False):
        # Card builds have no IMU-task loader: the card loader's on-load call reads WL-FOCUS.CFG
        # (whether or not the live-view readout is installed, since fl_draw/fl_drive never load).
        start = plan.alloc(bytes(24))
        plan.put(start, assemble(f'''push {{r4, lr}}; ldr.w r3, ={(entries + STATE) | 1}; blx r3;
            movs r0, #1; pop {{r4, pc}};''', start, 24))
        plan.on_load(start)
    elif not readout:
        raise ValueError('focus-lock without the readout needs a card build (its on-load call reads the settings)')
    plan.features['focus_lock'] = dict(
        payload_sha256=SHA256, payload_bytes=SIZE, source='modules/focus_lock/focus_lock.c',
        entries=hex(entries), state_cell=hex(STATE_CELL), drive_site=hex(site), drive_stub=hex(drive),
        draw_site=hex(DRAW_SITE) if draw else None, draw_stub=hex(draw) if draw else None,
        level_type=bool(draw and getattr(plan, 'level_get', None)),
        readout=bool(draw), settings_file='WL-FOCUS.CFG',
        settings_load=(hex(plan.focus_lock_loader) + ' (IMU task, 3 s after boot)') if getattr(plan, 'focus_lock_loader', None) else 'card loader on-load call',
        lens_data=dict(distance='0xC2502438 u16, metres = 0.01 * 10 ** (v / 10240)', serial='0xC2502558',
                       position='0xC237F588 s16 (drive units, larger = nearer)', scale='0xC237C814 (0 near, 100 inf)'),
        camera_verified=False)


def add_readout(plan, entries):
    if plan.image.read(DRAW_SITE, len(DRAW_EXPECTED)) != DRAW_EXPECTED:
        raise ValueError('Unexpected stock bytes at the image draw call')
    from .focus_lock_glyphs import place
    atlas = place(plan)                          # the stock-font characters and the two icons
    level_get = getattr(plan, 'level_get', None)
    # v98: with the level type page, fl_level(descriptor, row) runs before the stock image; on the
    # stock virtual horizon with Type A chosen it draws Type A and the stock image is skipped
    choice = (f'''ldr.w r3, ={level_get | 1}; blx r3; cbz r0, nochoice; ldr r0, [r0];
        nochoice: mov r1, r0;''') if level_get else 'movs r1, #0;'
    portrait_ctrl = plan.features.get('portrait_ui_control')
    if portrait_ctrl:
        p_get = int(portrait_ctrl['functions']['portrait_get'], 16) & ~1
        # Pass the active live-view grip in bits 3..4. Preserve an enclosing
        # bypass on reentry and reuse the same state pointer on return.
        bypass_on = f"""
            push {{r0, r1}}; {n(p_get)}
            ldr r1, [sp, #4]; movs r2, #0; cbz r0, fl_byp_on;
            ldr r2, [r0, #12]; movs r3, #1; str r3, [r0, #12];
            ldr r3, [r0]; cmp r3, #1; bne fl_byp_on;
            ldr r3, [r0, #{portrait_ctrl['runtime_offset']}]; cmp r3, #2; bhi fl_byp_on;
            orr r1, r1, r3, lsl #3;
            fl_byp_on: str r0, [sp]; str r2, [sp, #4];"""
        bypass_off = 'pop {r1, r2}; cbz r1, fl_byp_off; str r2, [r1, #12]; fl_byp_off:'
    else:
        bypass_on = bypass_off = ''
    if getattr(plan, 'overlay_available', False):
        # Share 0x103BC4D0 with ready_banner / imenu_badge / photo_lut HUD:
        # fl_level runs before stock IMAGE (skipping stock level circle when Type A draws),
        # fl_draw runs in overlay_draw_extras after stock IMAGE.
        level_choice = (f'''{n(level_get)} cbz r0, nochoice; ldr r0, [r0];
            nochoice: mov r1, r0;''') if level_get else 'movs r1, #0;'
        level_hook = plan.alloc(bytes(128))
        plan.put(level_hook, assemble(f'''
            push {{r4, lr}};
            mov r4, r0;
            {level_choice}
            {bypass_on}
            mov r0, r4; {n(entries + LEVEL)}
            {bypass_off}
            pop {{r4, pc}};
        ''', level_hook, 128))
        plan.overlay_pre_image = level_hook
        draw_hook = plan.alloc(bytes(48))
        plan.put(draw_hook, assemble(f'''
            push {{r4, lr}};
            {c('r0', atlas)} {n(entries + DRAW)}
            pop {{r4, pc}};
        ''', draw_hook, 48))
        plan.overlay_draw_extras = list(getattr(plan, 'overlay_draw_extras', ())) + [draw_hook]
        return draw_hook
    draw = plan.alloc(bytes(160))
    plan.put(draw, assemble(f'''
        push {{r0, r1, r2, r3}};
        {choice}
        {bypass_on}
        ldr r0, [sp, #{8 if portrait_ctrl else 0}]; ldr.w r3, ={(entries + LEVEL) | 1}; blx r3;
        {bypass_off}
        cmp r0, #0;
        pop {{r0, r1, r2, r3}};
        bne skip;
        {n(IMAGE)}
        b drawn;
        skip: movs r0, #0;
        drawn: push {{r0, r1}};
        ldr.w r0, ={atlas}; ldr.w r3, ={(entries + DRAW) | 1}; blx r3;
        pop {{r0, r1}};
        add sp, #0x5c; pop {{pc}};
    ''', draw, 160))
    ready_banner.hook_draw_call(plan, draw, 'Focus limit: distance readout')
    return draw
