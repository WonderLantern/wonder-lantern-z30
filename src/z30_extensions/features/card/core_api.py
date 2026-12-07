# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Card-side Core API v1 and Z30/MODS/*.PAT loader for WL.PATCH.

Exports a versioned `wl_core_api_t` table (matches sdk/include/wl_sdk.h) via the
reserved +0x64 slot of Loader v2.4's debug_ptp RAM state block (pointed to by
`info->debug_cell`), so independently compiled C Mods discover the Core API
without any hardcoded RAM addresses.

On WL.PATCH load (`init`), Core API:
  1. Publishes `wl_core_api_t` into `*(u32*)info->debug_cell + 0x64`.
  2. Reads `A:\\Z30\\MODS\\MODS.LST` (one filename per line, `#`/`;` comments).
  3. Loads each listed `.PAT` via resident `info->load_file()` (fault-isolated).
"""
import struct

from ...assembly import assemble, constant as c, invoke as n
from . import debug_ptp, loader as cl

API_MAGIC = 0x50414C57      # 'WLAP'
API_VERSION = 1
API_SIZE = 48               # 12 words (matches wl_core_api_t)

FLAG_CFG = 1 << 0
FLAG_TICK_BUS = 1 << 1
FLAG_OVERLAY = 1 << 2
FLAG_PTP_EXT = 1 << 3

MAX_TICK_CBS = 16
MAX_OVERLAY_CBS = 16
MAX_MODS = 32
MOD_LIST_BUF = 2048

MOD_LIST_PATH = b'A:\\Z30\\MODS\\MODS.LST\0'
MOD_DIR_PREFIX = b'A:\\Z30\\MODS\\\0'

SIZES = dict(
    register_tick=96,
    tick_dispatch=96,
    register_overlay=160,
    overlay_dispatch=64,
    load_mods=512,
    init=128,
)


def prepare(plan):
    """Reserve Core API v1 tables and dispatch stubs early so imu_hook and
    ready_banner can chain tick_dispatch and overlay_dispatch cleanly."""
    if not getattr(plan, 'card', False):
        raise ValueError('Core API exists only in SD card builds')
    api_table = plan.alloc(bytes(API_SIZE))
    tick_state = plan.alloc(bytes(4 + MAX_TICK_CBS * 16))
    overlay_state = plan.alloc(bytes(4 + MAX_OVERLAY_CBS * 16))
    list_path = plan.alloc(MOD_LIST_PATH)
    dir_prefix = plan.alloc(MOD_DIR_PREFIX)
    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}
    state = dict(
        api_table=api_table,
        tick_state=tick_state,
        overlay_state=overlay_state,
        list_path=list_path,
        dir_prefix=dir_prefix,
        functions=f,
    )
    plan.core_api = state
    plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [f['tick_dispatch']]
    plan.overlay_draw_extras = list(getattr(plan, 'overlay_draw_extras', ())) + [f['overlay_dispatch']]
    return state


def finish(plan):
    """Assemble Core API v1 functions, link WL.CFG if menu_framework is present,
    install imu_hook if no feature took it yet, and register init on_load."""
    state = getattr(plan, 'core_api', None)
    if state is None:
        state = prepare(plan)
    f = state['functions']
    api_table = state['api_table']
    tick_state = state['tick_state']
    overlay_state = state['overlay_state']

    # Ensure the IMU tick bus is driven even in minimal presets without gyro-evr/af-tracker.
    if 'imu_hook' not in plan.features:
        from ..modules import imu_hook
        imu_hook.add(plan)

    menu_fns = (plan.features.get('menu_framework') or {}).get('functions', {})
    cfg_read = int(menu_fns['cfg_read'], 16) if 'cfg_read' in menu_fns else 0
    cfg_write = int(menu_fns['cfg_write'], 16) if 'cfg_write' in menu_fns else 0
    has_overlay = 'ready_banner' in plan.features

    flags = FLAG_TICK_BUS
    if cfg_read and cfg_write:
        flags |= FLAG_CFG
    if has_overlay:
        flags |= FLAG_OVERLAY

    plan.put(api_table, struct.pack(
        '<12I',
        API_MAGIC,
        API_VERSION,
        API_SIZE,
        0,                              # loader_info (filled at runtime in init)
        cfg_read,
        cfg_write,
        f['register_tick'] | 1,
        f['register_overlay'] | 1,
        0,                              # ptp_register (reserved for Phase 2)
        0,                              # mod_count
        flags,
        0,                              # reserved
    ))

    call = lambda name: n(f[name])
    codes = {}

    # r0 = period_ms, r1 = fn, r2 = ctx -> r0 = 1 on success, 0 on failure.
    codes['register_tick'] = f'''
        push {{r4,lr}};
        cmp r1,#0; beq rt_fail;
        {c('r3', tick_state)} ldr r12,[r3];
        cmp r12,#{MAX_TICK_CBS}; bhs rt_fail;
        adds r0,r0,#25; movs r4,#50; udiv r0,r0,r4;
        cmp r0,#0; it eq; moveq r0,#1;
        add r4,r3,#4; add r4,r4,r12,lsl #4;
        str r0,[r4,#0]; movs r0,#0; str r0,[r4,#4];
        str r1,[r4,#8]; str r2,[r4,#12];
        dmb ish; adds r12,r12,#1; str r12,[r3];
        movs r0,#1; pop {{r4,pc}};
    rt_fail:
        movs r0,#0; pop {{r4,pc}};
    '''

    # Called on every 50 ms IMU tick via plan.imu_extras.
    codes['tick_dispatch'] = f'''
        push {{r4-r6,lr}};
        {c('r4', tick_state)} ldr r5,[r4]; cmp r5,#0; beq td_done;
        add r6,r4,#4;
    td_loop:
        ldr r0,[r6,#4]; adds r0,r0,#1;
        ldr r1,[r6,#0]; cmp r0,r1; blo td_store;
        movs r0,#0; str r0,[r6,#4];
        ldr r0,[r6,#12]; ldr r1,[r6,#8]; blx r1; b td_next;
    td_store:
        str r0,[r6,#4];
    td_next:
        add r6,r6,#16; subs r5,r5,#1; bne td_loop;
    td_done:
        pop {{r4-r6,pc}};
    '''

    # r0 = priority, r1 = fn, r2 = ctx -> r0 = 1 on success, 0 on failure (sorted ascending by priority).
    codes['register_overlay'] = f'''
        push {{r4-r8,lr}};
        cmp r1,#0; beq ro_fail;
        {c('r4', overlay_state)} ldr r5,[r4];
        cmp r5,#{MAX_OVERLAY_CBS}; bhs ro_fail;
        mov r6,r5; add r7,r4,#4;
    ro_shift:
        cmp r6,#0; beq ro_insert;
        sub r8,r6,#1; add r3,r7,r8,lsl #4;
        ldr r12,[r3,#0]; cmp r12,r0; bls ro_insert;
        ldr r12,[r3,#0];  str r12,[r3,#16];
        ldr r12,[r3,#4];  str r12,[r3,#20];
        ldr r12,[r3,#8];  str r12,[r3,#24];
        ldr r12,[r3,#12]; str r12,[r3,#28];
        subs r6,r6,#1; b ro_shift;
    ro_insert:
        add r3,r7,r6,lsl #4;
        str r0,[r3,#0]; str r1,[r3,#4]; str r2,[r3,#8];
        movs r12,#0; str r12,[r3,#12];
        dmb ish; adds r5,r5,#1; str r5,[r4];
        movs r0,#1; pop {{r4-r8,pc}};
    ro_fail:
        movs r0,#0; pop {{r4-r8,pc}};
    '''

    # Called on every overlay draw pass via plan.overlay_draw_extras.
    codes['overlay_dispatch'] = f'''
        push {{r4-r6,lr}};
        {c('r4', overlay_state)} ldr r5,[r4]; cmp r5,#0; beq od_done;
        add r6,r4,#4;
    od_loop:
        ldr r0,[r6,#8]; ldr r1,[r6,#4]; blx r1;
        add r6,r6,#16; subs r5,r5,#1; bne od_loop;
    od_done:
        pop {{r4-r6,pc}};
    '''

    # r0 = info. Opens A:\Z30\MODS\MODS.LST, loads each listed .PAT via info->load_file().
    # Frame: sp+0..47 file obj, sp+48..51 nread, sp+52..67 diag[4], sp+68..131 path_buf[64].
    codes['load_mods'] = f'''
        push {{r4-r10,lr}}; sub sp,#136;
        mov r4,r0; movs r5,#0;
        mov r0,sp; movs r1,#48; {n(cl.MEMSET)} mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; {c('r1', state['list_path'])} {n(cl.SET_PATH)}
        mov r0,sp; movs r1,#0; movs r2,#0; {n(cl.OPEN)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; beq lm_opened;
        ldr r0,[sp,#8]; cmp r0,#0; blt lm_ret; {n(cl.FD_CLOSE)} b lm_ret;
    lm_opened:
        movw r0,#{MOD_LIST_BUF}; movs r1,#0; ldr r12,[r4,#16]; blx r12;
        mov r5,r0; cmp r5,#0; beq lm_close_only;
        movs r6,#0;
    lm_read:
        movw r2,#{MOD_LIST_BUF - 1}; subs r2,r2,r6; beq lm_rdone;
        movs r0,#0; str r0,[sp,#48];
        mov r0,sp; add r1,r5,r6; add r3,sp,#48; {n(cl.READ)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne lm_rdone;
        ldr r0,[sp,#48]; cmp r0,#0; beq lm_rdone;
        add r6,r6,r0; b lm_read;
    lm_rdone:
        movs r0,#0; strb r0,[r5,r6];
        mov r0,sp; {n(cl.CLOSE)}
        mov r7,r5; {c('r10', api_table)}
    lm_ws:
        ldrb r0,[r7]; cmp r0,#0; beq lm_free;
        cmp r0,#32; beq lm_ws_next; cmp r0,#9; beq lm_ws_next;
        cmp r0,#13; beq lm_ws_next; cmp r0,#10; beq lm_ws_next;
        cmp r0,#35; beq lm_skip_line; cmp r0,#59; beq lm_skip_line;
        add r8,sp,#68; {c('r1', state['dir_prefix'])}
    lm_cp_pre:
        ldrb r0,[r1],#1; cmp r0,#0; beq lm_tok;
        strb r0,[r8],#1; b lm_cp_pre;
    lm_tok:
        movs r9,#0;
    lm_tok_loop:
        ldrb r0,[r7]; cmp r0,#0; beq lm_tok_end;
        cmp r0,#13; beq lm_tok_end; cmp r0,#10; beq lm_tok_end;
        cmp r0,#32; beq lm_tok_end; cmp r0,#9; beq lm_tok_end;
        cmp r0,#35; beq lm_tok_end; cmp r0,#59; beq lm_tok_end;
        cmp r9,#47; bhs lm_tok_adv;
        strb r0,[r8],#1; adds r9,r9,#1;
    lm_tok_adv:
        adds r7,r7,#1; b lm_tok_loop;
    lm_tok_end:
        movs r0,#0; strb r0,[r8];
        cmp r9,#0; beq lm_skip_line;
        ldr r0,[r10,#0x24]; cmp r0,#{MAX_MODS}; bhs lm_free;
        add r0,sp,#68; add r1,sp,#52; ldr r12,[r4,#44]; blx r12;
        cmp r0,#1; bne lm_skip_line;
        ldr r0,[r10,#0x24]; adds r0,r0,#1; str r0,[r10,#0x24];
    lm_skip_line:
        ldrb r0,[r7]; cmp r0,#0; beq lm_free;
        adds r7,r7,#1; cmp r0,#10; bne lm_skip_line; b lm_ws;
    lm_ws_next:
        adds r7,r7,#1; b lm_ws;
    lm_close_only:
        mov r0,sp; {n(cl.CLOSE)} b lm_ret;
    lm_free:
        mov r0,r5; ldr r12,[r4,#20]; blx r12;
    lm_ret:
        add sp,#136; pop {{r4-r10,pc}};
    '''

    # on_load(r0=info, r1=tail_base, r2=tail_size) -> r0 = 1.
    codes['init'] = f'''
        push {{r4-r6,lr}};
        mov r4,r0;
        {c('r5', api_table)} str r4,[r5,#12];
        ldr r6,[r4,#52]; cmp r6,#0; beq ci_done;
        ldr r0,[r6]; cmp r0,#0; bne ci_have;
        movs r0,#{debug_ptp.STATE_BYTES}; movs r1,#0; ldr r12,[r4,#16]; blx r12;
        cmp r0,#0; beq ci_done;
        push {{r0}}; movs r1,#{debug_ptp.STATE_BYTES}; {n(cl.MEMSET)} pop {{r0}};
        str r0,[r6];
    ci_have:
        str r5,[r0,#0x64];
        dmb ish;
        mov r0,r4; {call('load_mods')}
    ci_done:
        movs r0,#1; pop {{r4-r6,pc}};
    '''

    for name, src in codes.items():
        plan.put(f[name], assemble(src, f[name], SIZES[name]))

    plan.on_load(f['init'] | 1)
    plan.features['core_api'] = dict(
        api_version=API_VERSION,
        api_table=hex(api_table),
        tick_state=hex(tick_state),
        overlay_state=hex(overlay_state),
        flags=flags,
        mod_list=MOD_LIST_PATH[:-1].decode(),
        functions={k: hex(v | 1) for k, v in f.items()},
    )
    return state
