# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Type A virtual horizon (v98, 2026-12-04, docs/level-type-a-research.md).

Menu: Focus & display -> Level type: Stock / Type A (photo/level_ui.py). Type A replaces the
stock level of the photo live view (the DISP level page and liveview-dual's full-info page)
with the EXPEED 7 bodies' look: a long roll line across the screen, pitch marks that move
with the pitch, guide marks and a centre reference, green when level. The drawing is
focus-lock's payload (modules/focus_lock/focus_lock.c fl_level), called by its image-draw
stub (photo/focus_lock.py) before every stock image; so this feature needs focus-lock with
its live-view readout.

This module adds the IMU-task tick that creates the menu block (which restores the saved
row) LOAD_AFTER_MS after boot, so the draw stub, which never touches the card, sees the row
without the menu having been opened.
"""
import struct

from ...assembly import assemble, constant as c, invoke as n, jump

MS_CLOCK = 0xC18EB098
# v99b (camera: the stock level still showed with Type A): the stock level painter 0x104F138A
# (called from the GUI timer dispatcher 0x102BD3FA) makes the circle image (0x104F1312 ->
# 0x104F077C, resources 0x157E..0x1581) and then the roll / pitch lines (0x104F0F34, 0x104F0DDE;
# called from here only). With Type A chosen the two line calls are skipped; the circle image
# still comes (focus-lock's draw stub replaces it with Type A).
LINES_SITE = 0x104F13B6
LINES_EXPECTED = bytes.fromhex('062c0cd023463246414648460097')   # cmp r4,#6; beq; movs; str r7,[sp]
LINES_WINDOW = 12
LINES_DONE = 0x104F13D4
ROLL_LINES, PITCH_LINES = 0x104F0F34, 0x104F0DDE
UI_SERVICE_PHASE = 0xC181F6FC
LOAD_AFTER_MS = 3000                         # v104: back to 3000 like every other first use of the menu block:
# its creation restores every feature (photo LUT included) from the card, which hung the boot at 500 ms
RETRY_UNTIL_MS = 8000                        # re-read the saved row while it reads Stock (card not ready yet)
LAST_TRY = 12                                # state word: the 1 s window of the last re-read
# v105 (#89, camera 2026-12-18, tools/type_a_compose_timing.py --inject): Type A only moves when
# the stock UI redraws, which follows property-change events at an irregular 6-8/s (gaps up to
# 300 ms). The display task (worker 0x10283DE5, through two dispatch slots, every frame) posts
# the same non-blocking GUI event the stock property listener 0x104579A0 posts:
# 0x10462894(0x1046283C(), 4), mask 4 = bit 2 = event type 5 in 0x102F2AD2. The redraw stays in
# the GUI task. Measured: a steady 10/s (gaps 100 ms, p90 103 ms), the same for 20/s and 30/s
# (the 100 ms poll below). Only while Type A drew within REFRESH_HOLD_MS, so the
# level must be on screen; every REFRESH_MS (3 frames at 59.94 Hz).
WORKER, WORKER_SLOTS = 0x10283DE5, (0x1069DC50, 0x1069DC98)
GUI_FLAG, SET_FLAG, PROPERTY_EVENT = 0x1046283C, 0x10462894, 4
REFRESH_MS, REFRESH_HOLD_MS = 40, 500
# v106 (camera: Type A looks slow). Two stock limits, both found statically:
# - The level's widget group (0x1036F052) repaints only when an angle rounded to a whole degree
#   (3 halfwords at ANGLES) differs from the previous refresh's copy (ANGLES_BEFORE), so a slow
#   turn moved the line in 1 degree steps (~7 px at its ends). Before each post the worker stores
#   the complement of the first one in the copy, as the stock does itself at 0x10369BBE.
# - 0x10453CCE waits for the last composition before the next redraw, but polls every 100 ms: an
#   event waiting right after a composition always lost 100 ms. Poll every 10 ms; the constant
#   also divides the timeout, so that stays 10 s.
ANGLES, ANGLES_BEFORE = 0xC1828BB4, 0xC1828BDC
DRAW_POLL_SITE, DRAW_POLL_EXPECTED = 0x10453CD8, bytes.fromhex('6426')   # movs r6, #100
DRAW_POLL_MS = 10
LAST_DRAW, LAST_POST = 16, 20                # state words (menu block RAM): ms of the last Type A draw / post
ANGLE_EVENT = 0x102F8060
ANGLE_STOCK = bytes.fromhex('bde8104018f0d0bd')
ANGLE_WINDOW_MS = 180
HIST_SAMPLE = 0x103724C2
HIST_STOCK = bytes.fromhex('012020747c48f3f0afff')
HIST_INTERVAL_MS = 160
LAST_HIST, HIST_PAGE = 24, 28  # relative to cdisp_level_get() = Custom DISP + 16


def _angle_event(plan, get):
    # Event 8 tail-calls the same UI update that just painted Type A on
    # event 5. Keep stock updates when our periodic refresh isn't active.
    entry = plan.alloc(bytes(112))
    plan.put(entry, assemble(f'''
        {n(get)}cbz r0,stock;ldr r1,[r0];tst r1,#1;beq stock;
        {c('r2', MS_CLOCK)}ldr r2,[r2];
        ldr r1,[r0,#{LAST_DRAW}];cbz r1,stock;subs r1,r2,r1;cmp r1,#{ANGLE_WINDOW_MS};bhs stock;
        ldr r1,[r0,#{LAST_POST}];cbz r1,stock;subs r1,r2,r1;cmp r1,#{ANGLE_WINDOW_MS};bhs stock;
        pop {{r4,pc}};
        stock:pop.w {{r4,lr}};ldr.w pc,=0x10310c09;
    ''', entry, 112))
    plan.edit(ANGLE_EVENT, jump(ANGLE_EVENT, entry), 'Type A: skip duplicate angle updates', ANGLE_STOCK)


def _histogram(plan, get):
    from ..liveview.custom_disp_ui import SNAPSHOT, DISP_OFFSET
    # The stock eligibility checks have run. Reuse only an already-visible
    # histogram with valid scale, on the same Type A photo page. A failed
    # acquisition leaves the next call free to retry.
    if plan.image.words(0x103726B8, 1) != (0xC2018EF0,):
        raise ValueError('Unexpected histogram acquisition buffer')
    entry = plan.alloc(bytes(192))
    plan.put(entry, assemble(f'''
        push {{r5-r7,lr}};movs r5,#0;
        {n(get)}cmp r0,#0;beq read;ldr r1,[r0];cmp r1,#5;bne read;
        {c('r2', SNAPSHOT)}ldrb r1,[r2,#0x44];cmp r1,#0;bne read;
        ldrb.w r7,[r2,#{DISP_OFFSET}];cmp r7,#3;bhi read;
        mov r5,r0;{c('r2', MS_CLOCK)}ldr r6,[r2];
        ldr r1,[r5,#{LAST_HIST}];cbz r1,read;subs r1,r6,r1;cmp r1,#{HIST_INTERVAL_MS};bhs read;
        ldr r1,[r5,#{HIST_PAGE}];cmp r1,r7;bne read;
        ldrb r1,[r4,#0x10];cmp r1,#1;bne read;ldr r1,[r4,#0x34];cbz r1,read;
        pop {{r5-r7,lr}};ldr.w pc,=0x1037250f;
        read:movs r0,#1;strb r0,[r4,#0x10];{c('r0', 0xC2018EF0)}{n(0x1046642A)}
        cbz r5,done;cmp r0,#0;it eq;moveq r6,#0;str r7,[r5,#{HIST_PAGE}];str r6,[r5,#{LAST_HIST}];
        done:pop {{r5-r7,lr}};ldr.w pc,=0x103724cd;
    ''', entry, 192))
    plan.edit(HIST_SAMPLE, jump(HIST_SAMPLE, entry, len(HIST_STOCK)),
              'Type A: reuse recent stock histogram data on the same photo page', HIST_STOCK)


def add(plan):
    get, choice = getattr(plan, 'level_get', None), getattr(plan, 'level_choice', None)
    if not get or not choice:
        raise ValueError('level-type-a needs its menu page (the menu framework)')
    if not getattr(plan, 'focus_lock_entries', None):
        raise ValueError('level-type-a draws through focus-lock: add focus-lock')
    restore = getattr(plan, 'level_restore')
    _angle_event(plan, get)
    if getattr(plan, 'cdisp_get', None):
        _histogram(plan, get)
    if getattr(plan, 'card', False):
        # Card builds have no IMU-task tick: the card loader's on-load call runs in the IMU task
        # once the card is mounted, so level_choice() ensures the menu block and restores LVL1.
        tick = plan.alloc(bytes(32))
        plan.put(tick, assemble(f'''
            push {{r4, lr}};
            {n(choice)}
            movs r0, #1;
            pop {{r4, pc}};
        ''', tick, 32))
        plan.on_load(tick)
    else:
        tick = plan.alloc(bytes(112))
        plan.put(tick, assemble(f'''
            push {{r4, r5, r6, lr}};
            {c('r0', MS_CLOCK)} ldr r6, [r0]; {c('r1', LOAD_AFTER_MS)} cmp r6, r1; blo done;
            {c('r0', UI_SERVICE_PHASE)} ldrb r0, [r0]; cbz r0, done;
            {n(get)} cbnz r0, have;
            {n(choice)} b done;
            have: mov r5, r0;
            {c('r1', RETRY_UNTIL_MS)} cmp r6, r1; bhs done;
            ldr r0, [r5]; cbnz r0, done;
            lsrs r6, r6, #10; ldr r0, [r5, #{LAST_TRY}]; cmp r0, r6; beq done; str r6, [r5, #{LAST_TRY}];
            {n(restore)}
            done: pop {{r4, r5, r6, pc}};
        ''', tick, 112))
        plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [tick]
    if plan.image.read(LINES_SITE, len(LINES_EXPECTED)) != LINES_EXPECTED:
        raise ValueError('Unexpected stock bytes at the level painter')
    # r0-r3 and ip only: r4-r11 belong to the painter after LINES_DONE.
    lines = plan.alloc(bytes(112))
    plan.put(lines, assemble(f'''
        ldr.w r3, ={get | 1}; blx r3; cbz r0, stock; ldr r1, [r0]; cbz r1, stock;
        movs r0, #0; {n(plan.focus_lock_entries + 20)} cbz r0, stock;
        ldr.w r3, ={get | 1}; blx r3; cbz r0, done;
        {c('r1', MS_CLOCK)} ldr r1, [r1]; str r1, [r0, #{LAST_DRAW}]; b done;
        stock: cmp r4, #6; beq done;
        mov r3, r4; mov r2, r6; mov r1, r8; mov r0, sb; str r7, [sp];
        ldr.w ip, ={ROLL_LINES | 1}; blx ip;
        mov r3, r4; mov r2, r6; mov r1, r8; mov r0, sb;
        ldr.w ip, ={PITCH_LINES | 1}; blx ip;
        done: ldr.w pc, ={LINES_DONE | 1};
    ''', lines, 112))
    plan.edit(LINES_SITE, jump(LINES_SITE, lines, LINES_WINDOW), 'Type A level: no stock level lines',
              LINES_EXPECTED[:LINES_WINDOW])
    worker = plan.alloc(bytes(96))
    plan.put(worker, assemble(f'''
        push {{r0, r1, r2, r3, r4, r5, r6, lr}};
        {n(get)} cbz r0, out; mov r4, r0;
        {c('r0', MS_CLOCK)} ldr r5, [r0];
        ldr r0, [r4, #{LAST_DRAW}]; subs r0, r5, r0; cmp r0, #{REFRESH_HOLD_MS}; bhs out;
        ldr r0, [r4, #{LAST_POST}]; subs r0, r5, r0; cmp r0, #{REFRESH_MS}; blo out;
        str r5, [r4, #{LAST_POST}];
        {c('r0', ANGLES)} ldrh r1, [r0]; mvns r1, r1; strh r1, [r0, #{ANGLES_BEFORE - ANGLES}];
        {n(GUI_FLAG)} movs r1, #{PROPERTY_EVENT}; {n(SET_FLAG)}
        out: pop {{r0, r1, r2, r3, r4, r5, r6, lr}};
        ldr.w pc, ={WORKER};
    ''', worker, 96))
    plan.edit(DRAW_POLL_SITE, bytes((DRAW_POLL_MS, DRAW_POLL_EXPECTED[1])),
              'Type A level: poll the last composition every 10 ms', DRAW_POLL_EXPECTED)
    for slot in WORKER_SLOTS:
        plan.edit(slot, struct.pack('<I', worker | 1), 'Type A level: steady UI refresh',
                  struct.pack('<I', WORKER))
    plan.features['level_type_a'] = dict(
        tick=hex(tick), lines_site=hex(LINES_SITE), lines_stub=hex(lines), draw='modules/focus_lock/focus_lock.c fl_level (focus-lock image-draw stub)',
        stock_level='image entry 0x10477C9C, 228 x 228 at (246, 126)..(474, 354)',
        accelerometer='[0xC1807DDC + 4] + 0x22, s16 x / y / z LE, 16384 = 1 g (camera LV000104)',
        settings_file='Z30/WL.CFG (tag LVL1)', default='Stock', camera_verified=False,
        level_get=hex(get), refresh=dict(stub=hex(worker), state_words=(LAST_DRAW, LAST_POST), slots=[hex(a) for a in WORKER_SLOTS],
                     period_ms=REFRESH_MS, hold_ms=REFRESH_HOLD_MS, draw_poll_ms=DRAW_POLL_MS, measured='10/s steady before v106 (probe)'))
    return tick
