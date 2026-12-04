# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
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
from ...assembly import assemble, constant as c, invoke as n

MS_CLOCK = 0xC18EB098
LOAD_AFTER_MS = 3000


def add(plan):
    if getattr(plan, 'card', False):
        raise ValueError('level-type-a ticks on the IMU hook, which the card loader owns: build a flashed EG')
    get, choice = getattr(plan, 'level_get', None), getattr(plan, 'level_choice', None)
    if not get or not choice:
        raise ValueError('level-type-a needs its menu page (the menu framework)')
    if not getattr(plan, 'focus_lock_entries', None):
        raise ValueError('level-type-a draws through focus-lock: add focus-lock')
    tick = plan.alloc(bytes(48))
    plan.put(tick, assemble(f'''
        push {{r4, lr}};
        {c('r0', MS_CLOCK)} ldr r0, [r0]; {c('r1', LOAD_AFTER_MS)} cmp r0, r1; blo done;
        {n(get)} cbnz r0, done;
        {n(choice)}
        done: pop {{r4, pc}};
    ''', tick, 48))
    plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [tick]
    plan.features['level_type_a'] = dict(
        tick=hex(tick), draw='modules/focus_lock/focus_lock.c fl_level (focus-lock image-draw stub)',
        stock_level='image entry 0x10477C9C, 228 x 228 at (246, 126)..(474, 354)',
        accelerometer='[0xC1807DDC + 4] + 0x22, s16 x / y / z LE, 16384 = 1 g (camera LV000104)',
        settings_file='Z30/WL.CFG (tag LVL1)', default='Stock', camera_verified=False)
    return tick
