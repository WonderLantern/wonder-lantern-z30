# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Network priority: a menu choice, Default / High / Aggressive (v96, 2026-11-29).

v58 (experimental build, not in full): the RTOS task table (EG 0x1206AC78, copied to RAM
0xC18E8FE4 at boot; 0x1C-byte entries {u32 core, u32 priority, u32 stack, u32 0, char
name[12]}, lower number = more urgent; docs/firmware-research-2026-11-28.md) was patched
to move the Wi-Fi / PTP-IP tasks from 32..36 to 26..30.

v96 (the user: an option, Default / High (the v58 values) / Aggressive (a little higher)):
the tasks are created at boot, so the table cannot be changed later; the payload
modules/net_priority (net_priority_payload.py) finds them by name at run time through
T-Kernel's debugger support (td_ref_dsname) and sets their base priority with tk_chg_pri.
The menu page (connect/net_priority_ui.py, a root row) saves the row to
WL-NETPR.CFG; a tick on the stock IMU task (features/modules/imu_hook.py, every_tick)
reads it once per 2.048 s window (v97, review of PR 50: once, whatever the IMU period; the
window number is kept in the page state) after the first 10 s of uptime, and applies it:
  * Default: nothing while it has never been changed (stock); back to the stock
    priorities once when it is chosen after another level;
  * High / Aggressive: applied every window (tasks created or reset later are caught).
Levels: High 26 / 28 / 30, Aggressive 25 / 27 / 29 (all below the live view, AF,
subject detection and recording tasks, <= 24).
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from .net_priority_payload import CODE, SHA256, SIZE
from . import net_priority_ui as ui

TABLE = 0x1206AC78
ENTRY = 0x1C
MS_CLOCK = 0xC18EB098
UI_SERVICE_PHASE = 0xC181F6FC
START_MS = 10000
WINDOW_SHIFT = 11                            # one apply per 2.048 s window
# name: (stock, High, Aggressive); the payload's table (net_priority.c) must match
LEVELS = {
    'PTPSIC': (32, 26, 25), 'PTPPOS': (32, 26, 25), 'PTPPIP': (32, 26, 25), 'PTPCMAIN': (32, 26, 25),
    'WDCWIFI': (32, 26, 25), 'PCW_SEND': (30, 26, 25),
    'PTPCBRG': (34, 28, 27), 'PTPCMSG': (34, 28, 27), 'NETAMAIN': (34, 28, 27), 'LSWIFI': (34, 28, 27),
    'LSPTP': (34, 28, 27), 'LSMAIN': (34, 28, 27), 'PCW_MAIN': (34, 28, 27), 'PCW_EVT': (34, 28, 27),
    'PTPCCYC': (36, 30, 29),
}
CHANGES = {k: (v[0], v[1]) for k, v in LEVELS.items()}   # v58 names (tests)
COUNT = 287


def entries(image):
    out = {}
    for i in range(COUNT):
        a = TABLE + ENTRY * i
        core, prio, stack, zero = struct.unpack('<4I', image.read(a, 16))
        name = image.read(a + 16, 12).split(b'\0')[0].decode('ascii', 'replace')
        out[name] = (a, prio)
    return out


def tick_source(choice, get, payload):
    """The IMU-task tick: after START_MS, at most once per window (state word LAST_WINDOW),
    Default never applied -> mark only; another level -> apply (High / Aggressive every window)."""
    return f'''
        push {{r4, r5, r6, lr}};
        {c('r0', UI_SERVICE_PHASE)} ldrb r0, [r0]; cmp r0, #1; beq np_ph_ok; cmp r0, #2; bne done;
        np_ph_ok:
        {c('r0', MS_CLOCK)} ldr r6, [r0];
        {c('r1', START_MS)} cmp r6, r1; blo done;
        lsrs r6, r6, #{WINDOW_SHIFT};
        {n(get)} cmp r0, #0; beq done; mov r5, r0;
        ldr r0, [r5, #{ui.LAST_WINDOW}]; cmp r0, r6; beq done;
        str r6, [r5, #{ui.LAST_WINDOW}];
        {n(choice)} mov r4, r0;
        ldr r6, [r5, #{ui.APPLIED}];
        cmp r4, #0; bne apply;
        cmp r6, #0; beq mark; cmp r6, #1; beq done;
        apply: mov r0, r4; {n(payload)}
        mark: adds r0, r4, #1; str r0, [r5, #{ui.APPLIED}];
        done: pop {{r4, r5, r6, pc}};
    '''


def add(plan):
    choice, get = getattr(plan, 'netpr_choice', None), getattr(plan, 'netpr_get', None)
    if not choice or not get:
        raise ValueError('net-priority needs its menu page (the menu framework)')
    table = entries(plan.image)
    for name, levels in LEVELS.items():
        if table[name][1] != levels[0]:
            raise ValueError(f'{name}: priority {table[name][1]}, expected {levels[0]}')
    code = bytes(CODE)
    if len(code) != SIZE or len(code) % 4:
        raise ValueError('Network priority payload is truncated')
    plan.alloc(bytes(-plan.address % 8))
    payload = plan.alloc(code)
    tick = plan.alloc(bytes(160))
    plan.put(tick, assemble(tick_source(choice, get, payload), tick, 160))
    if getattr(plan, 'card', False):
        # Card builds: ensure & restore settings at card load time (IMU task), and let tick
        # apply np_apply() after START_MS (10 s) so we never run 512x td_ref_dsname during cold boot.
        start = plan.alloc(bytes(32))
        plan.put(start, assemble(f'''
            push {{r4, lr}};
            {n(choice)}
            movs r0, #1; pop {{r4, pc}};
        ''', start, 32))
        plan.on_load(start)
    if getattr(plan, 'card', False) and getattr(plan, 'overlay_available', False):
        plan.overlay_draw_extras = list(getattr(plan, 'overlay_draw_extras', ())) + [tick]
    else:
        # every IMU-task stub built after this (gyro-evr, af-tracker, imu-embedding, or the plain
        # one build.py adds at the end) calls it
        plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [tick]
    plan.features['net_priority'] = dict(
        payload_sha256=SHA256, payload_bytes=SIZE, source='modules/net_priority/net_priority.c',
        payload=hex(payload), tick=hex(tick), levels={k: list(v) for k, v in LEVELS.items()},
        apply='tk_chg_pri on the tasks found by td_ref_dsname; IMU task, once per 2 s window after 10 s of uptime',
        default='Default: stock, nothing changed', settings_file='Z30/WL.CFG (tag NEP1)', camera_verified=False)
    return tick
