# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Astro Red Night Mode hook on disp_set_output_rgb_gamma (0x1028A05C), GR0 Y2R keepalive tick, and boot restore.

  - Mode 1 (1..3): pure red on all LCD screens (LiveView, Menus, Playback) via RGB gamma LUT.
  - Mode 2 (4..5): pure red on the hardware LCD GR0 (OSD) plane via GRY2R (0x20146840..48),
    making Menus, i-menu, LiveView HUD icons/text/AF boxes, and Playback EXIF/histogram
    pure red while keeping LiveView video & Playback photos 100% normal color!
    rednight_tick on plan.imu_extras re-applies GRY2R if DISP resets on standby wake.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from .red_night_ui import (
    DISP_SET_RGB_GAMMA,
    DISP_SET_RGB_GAMMA_RESUME,
    GR_Y2R_DIM,
    GR_Y2R_RED,
    LCD_GR_TRG,
    LCD_GR_Y2R0,
    LCD_MGR,
    LCD_OUT_TRG,
    LCD_TBLCTL,
    STATE_APPLIED_LVL,
    STATE_HOOKS,
)

DISP_SET_RGB_GAMMA_EXPECTED = bytes.fromhex('2de9ff4f' '424a' '0d46')

WRAPPER_BYTES = 288
TICK_BYTES = 112
BOOT_BYTES = 112


def wrapper_source(rednight_get, rednight_effective, stock_gamma, scales_addr):
    return f'''
        push {{r0, r1, r2, r3, r4, r5, r6, r7, lr}};
        {c('r4', LCD_MGR)} ldr r4, [r4, #0x1c];
        cmp r0, r4; bne pass;
        cmp r2, #0; beq pass;
        cmp r3, #0; beq pass;
        {n(rednight_get)} cmp r0, #0; beq pass;
        mov r4, r0;
        ldr r0, [r4, #0];
        {n(rednight_effective)}
        mov r5, r0;
        str r5, [r4, #{STATE_APPLIED_LVL}];
        cmp r5, #1; blo pass;
        ldr r0, [r4, #{STATE_HOOKS}]; adds r0, #1; str r0, [r4, #{STATE_HOOKS}];
        {c('r0', scales_addr)} ldr r5, [r0, r5, lsl #2];
        sub sp, #144;
        ldr r6, [sp, #144 + 8];
        add r1, sp, #8;
        add r2, sp, #76;
        movs r3, #0; movs r7, #0;
        loop:
        ldrh r0, [r6, r3, lsl #1]; mul r0, r0, r5; lsrs r0, r0, #8; strh r0, [r1, r3, lsl #1];
        strh r7, [r2, r3, lsl #1];
        adds r3, #1; cmp r3, #33; blo loop;
        str r2, [sp, #0];
        ldr r0, [sp, #144 + 0];
        ldr r1, [sp, #144 + 4];
        mov r3, r2;
        add r2, sp, #8;
        {n(stock_gamma)}
        add sp, #144;
        str r0, [sp, #0];
        pop {{r0, r1, r2, r3, r4, r5, r6, r7, pc}};
        pass:
        pop {{r0, r1, r2, r3, r4, r5, r6, r7, lr}};
        ldr.w pc, ={stock_gamma | 1};
    '''


def tick_source(rednight_get, rednight_apply_osd):
    """Periodic tick (plan.imu_extras): in Mode 2 (mode 4..5), re-apply GR0 Y2R if DISP reset it."""
    return f'''
        push {{r4, lr}};
        {n(rednight_get)} cmp r0, #0; beq done;
        ldr r4, [r0, #0];
        cmp r4, #4; blo done;
        cmp r4, #5; bhi done;
        {c('r1', LCD_GR_TRG)} ldr r2, [r1]; tst r2, #1; beq done;
        movs r2, #{GR_Y2R_RED}; cmp r4, #5; it eq; moveq r2, #{GR_Y2R_DIM};
        {c('r1', LCD_GR_Y2R0)} ldr r3, [r1]; cmp r3, r2; beq done;
        mov r0, r4; {n(rednight_apply_osd)}
        done: pop {{r4, pc}};
    '''


def boot_restore_source(ensure, rednight_get, rednight_apply):
    """An OFF setting needs no display writes and is a successful card init.
    Preserve failures from menu allocation, state lookup and an actual apply.
    """
    return f'''
        push {{r4, lr}};
        {n(ensure)} cmp r0, #0; beq done;
        {n(rednight_get)} cmp r0, #0; beq done;
        ldr r0, [r0]; cbnz r0, apply;
        movs r0, #1; b done;
        apply: {n(rednight_apply)}
        done: pop {{r4, pc}};
    '''


def add(plan):
    get = getattr(plan, 'rednight_get', None)
    apply_fn = getattr(plan, 'rednight_apply', None)
    apply_osd_fn = getattr(plan, 'rednight_apply_osd', None)
    effective_fn = getattr(plan, 'rednight_effective', None)
    stock_gamma = getattr(plan, 'rednight_stock_gamma', None)
    ensure = getattr(plan, 'rednight_ensure', None)
    scales_addr = getattr(plan, 'rednight_scales', None)
    if not get or not apply_fn or not apply_osd_fn or not effective_fn or not stock_gamma or not scales_addr:
        raise ValueError('red-night needs its menu page (the menu framework)')
    if plan.image.read(DISP_SET_RGB_GAMMA, len(DISP_SET_RGB_GAMMA_EXPECTED)) != DISP_SET_RGB_GAMMA_EXPECTED:
        raise ValueError('Unexpected stock disp_set_output_rgb_gamma prologue at 0x1028A05C')
    wrapper = plan.alloc(bytes(WRAPPER_BYTES))
    plan.put(wrapper, assemble(wrapper_source(get, effective_fn, stock_gamma, scales_addr), wrapper, WRAPPER_BYTES))
    plan.edit(
        DISP_SET_RGB_GAMMA,
        jump(DISP_SET_RGB_GAMMA, wrapper, len(DISP_SET_RGB_GAMMA_EXPECTED)),
        'Red night mode: intercept LCD RGB output gamma in disp_set_output_rgb_gamma',
        DISP_SET_RGB_GAMMA_EXPECTED,
    )
    tick = plan.alloc(bytes(TICK_BYTES))
    plan.put(tick, assemble(tick_source(get, apply_osd_fn), tick, TICK_BYTES))
    plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [tick]
    boot = 0
    if plan.card and ensure:
        boot = plan.alloc(bytes(BOOT_BYTES))
        plan.put(boot, assemble(boot_restore_source(ensure, get, apply_fn), boot, BOOT_BYTES))
        plan.on_load(boot)
    plan.features['red_night'] = dict(
        hook=hex(DISP_SET_RGB_GAMMA),
        wrapper=hex(wrapper | 1),
        resume=hex(DISP_SET_RGB_GAMMA_RESUME | 1),
        tick=hex(tick | 1),
        boot_restore=hex(boot | 1) if boot else None,
        lcd_mgr=hex(LCD_MGR),
        lcd_out_trg=hex(LCD_OUT_TRG),
        lcd_tblctl=hex(LCD_TBLCTL),
        settings_file='Z30/WL.CFG (tag RNM1)',
        camera_verified=True,
    )
    return wrapper
