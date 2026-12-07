# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Card-side Core API v1 and Z30/MODS/*.PAT loader for WL.PATCH.

Exports a versioned `wl_core_api_t` table (matches sdk/include/wl_sdk.h) via the
reserved +0x64 slot of Loader v2.4's debug_ptp RAM state block (pointed to by
`info->debug_cell`), and hooks +0x60 (`ptp_ext_handler`) for Mod PTP opcodes.

On WL.PATCH load (`init`), Core API:
  1. Publishes `wl_core_api_t` into `*(u32*)info->debug_cell + 0x64` and installs
     `ptp_dispatch` into `+0x60`.
  2. Checks `A:\\Z30\\MODS\\.BOOTING` (Crash-Loop Guard): if present from a
     previous interrupted boot, sets `FLAG_CRASH_SKIP` and skips `MODS.LST`.
  3. Otherwise reads `A:\\Z30\\MODS\\MODS.LST`, creates `.BOOTING`, loads each
     listed `.PAT` via resident `info->load_file()` (fault-isolated), and clears
     `.BOOTING` after `BOOT_CLEAR_TICKS` stable IMU ticks (~2 s).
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
FLAG_CRASH_SKIP = 1 << 4

MAX_TICK_CBS = 16
MAX_OVERLAY_CBS = 16
MAX_PTP_CBS = 8
MAX_MODS = 32
MOD_LIST_BUF = 2048
BOOT_CLEAR_TICKS = 40       # ~2 s of stable 50 ms IMU ticks before clearing .BOOTING

MOD_LIST_PATH = b'A:\\Z30\\MODS\\MODS.LST\0'
MOD_DIR_PREFIX = b'A:\\Z30\\MODS\\\0'
BOOTING_PATH = b'A:\\Z30\\MODS\\.BOOTING\0'
TEST_PAT_PATH = debug_ptp.TEST_PAT_PATH

OP_MOD_FILE = 0x9FFA        # PTP ModFileOp(op: 1=install TEST.PAT->MODS/<name>, 2=delete, w0, w1, w2)
MOD_OP_INSTALL = 1
MOD_OP_DELETE = 2

SIZES = dict(
    register_tick=96,
    tick_dispatch=144,
    register_overlay=160,
    overlay_dispatch=64,
    ptp_register=80,
    ptp_dispatch=80,
    ptp_mod_lookup=16,
    ptp_mod_idle=8,
    ptp_mod_file=320,
    load_mods=640,
    init=208,
)


def prepare(plan):
    """Reserve Core API v1 tables and dispatch stubs early so imu_hook and
    ready_banner can chain tick_dispatch and overlay_dispatch cleanly."""
    if not getattr(plan, 'card', False):
        raise ValueError('Core API exists only in SD card builds')
    api_table = plan.alloc(bytes(API_SIZE))
    tick_state = plan.alloc(bytes(4 + MAX_TICK_CBS * 16))
    overlay_state = plan.alloc(bytes(4 + MAX_OVERLAY_CBS * 16))
    ptp_state = plan.alloc(bytes(4 + MAX_PTP_CBS * 12))
    boot_guard = plan.alloc(bytes(4))
    list_path = plan.alloc(MOD_LIST_PATH)
    dir_prefix = plan.alloc(MOD_DIR_PREFIX)
    booting_path = plan.alloc(BOOTING_PATH)
    test_pat_path = plan.alloc(TEST_PAT_PATH)
    ptp_mod_rec = plan.alloc(bytes(28))
    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}
    state = dict(
        api_table=api_table,
        tick_state=tick_state,
        overlay_state=overlay_state,
        ptp_state=ptp_state,
        boot_guard=boot_guard,
        list_path=list_path,
        dir_prefix=dir_prefix,
        booting_path=booting_path,
        test_pat_path=test_pat_path,
        ptp_mod_rec=ptp_mod_rec,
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
    ptp_state = state['ptp_state']
    boot_guard = state['boot_guard']

    # Ensure the IMU tick bus is driven even in minimal presets without gyro-evr/af-tracker.
    if 'imu_hook' not in plan.features:
        from ..modules import imu_hook
        imu_hook.add(plan)

    menu_fns = (plan.features.get('menu_framework') or {}).get('functions', {})
    cfg_read = int(menu_fns['cfg_read'], 16) if 'cfg_read' in menu_fns else 0
    cfg_write = int(menu_fns['cfg_write'], 16) if 'cfg_write' in menu_fns else 0
    has_overlay = 'ready_banner' in plan.features

    flags = FLAG_TICK_BUS | FLAG_PTP_EXT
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
        f['ptp_register'] | 1,
        0,                              # mod_count
        flags,
        0,                              # reserved
    ))

    plan.put(state['ptp_mod_rec'], struct.pack(
        '<7I',
        OP_MOD_FILE, 1, 0, 0,
        f['ptp_mod_file'] | 1, f['ptp_mod_idle'] | 1, f['ptp_mod_idle'] | 1,
    ))

    call = lambda name: n(f[name])
    codes = {}

    codes['ptp_mod_idle'] = 'movs r0,#0; bx lr;'
    codes['ptp_mod_lookup'] = f"{c('r0', state['ptp_mod_rec'])} bx lr;"

    # 0x9FFA ModFileOp(op: 1=install TEST.PAT -> MODS/<name>, 2=delete MODS/<name>; w0, w1, w2).
    # Frame: sp+0..3 resp_pad, sp+4..19 name_buf[16], sp+20..67 path_buf[48].
    codes['ptp_mod_file'] = f'''
        push {{r4-r8,lr}}; sub sp,#72;
        mov r4,r1;
        ldr r0,[r4]; subs r0,#12; lsrs r0,r0,#2; cmp r0,#4; blo mf_bad;
        ldr r5,[r4,#12];
        ldr r0,[r4,#16]; str r0,[sp,#4];
        ldr r0,[r4,#20]; str r0,[sp,#8];
        ldr r0,[r4,#24]; str r0,[sp,#12];
        movs r0,#0; str r0,[sp,#16];
        add r6,sp,#20; {c('r1', state['dir_prefix'])}
    mf_pre:
        ldrb r0,[r1],#1; cmp r0,#0; beq mf_chk;
        strb r0,[r6],#1; b mf_pre;
    mf_chk:
        add r7,sp,#4; movs r8,#0;
    mf_cp:
        ldrb r0,[r7],#1; cmp r0,#0; beq mf_end;
        cmp r0,#47; beq mf_bad; cmp r0,#92; beq mf_bad; cmp r0,#58; beq mf_bad;
        strb r0,[r6],#1; adds r8,r8,#1; cmp r8,#12; blo mf_cp;
    mf_end:
        movs r0,#0; strb r0,[r6];
        cmp r8,#0; beq mf_bad;
        cmp r5,#{MOD_OP_INSTALL}; beq mf_inst;
        cmp r5,#{MOD_OP_DELETE}; beq mf_del;
        b mf_bad;
    mf_inst:
        add r0,sp,#20; {n(debug_ptp.FILE_DELETE)}
        {c('r0', state['test_pat_path'])} add r1,sp,#20; {n(debug_ptp.FILE_RENAME)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; beq mf_ok;
        movw r1,#{debug_ptp.GENERAL_ERROR}; b mf_resp;
    mf_del:
        add r0,sp,#20; {n(debug_ptp.FILE_DELETE)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; beq mf_ok;
        movw r1,#{debug_ptp.GENERAL_ERROR}; b mf_resp;
    mf_ok:
        movw r1,#{debug_ptp.OK}; b mf_resp;
    mf_bad:
        movw r1,#{debug_ptp.INVALID_PARAMETER};
    mf_resp:
        movs r0,#0; str r0,[sp]; mov r2,r0; mov r3,r0; mov r0,r4; {n(debug_ptp.RESPOND)}
        movs r0,#0; add sp,#72; pop {{r4-r8,pc}};
    '''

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
    # Also decrements boot_guard and deletes A:\Z30\MODS\.BOOTING once it reaches 0.
    codes['tick_dispatch'] = f'''
        push {{r4-r6,lr}};
        {c('r4', boot_guard)} ldr r0,[r4]; cmp r0,#0; beq td_cbs;
        subs r0,r0,#1; str r0,[r4]; cmp r0,#0; bne td_cbs;
        {c('r0', state['booting_path'])} {n(debug_ptp.FILE_DELETE)}
    td_cbs:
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

    # r0 = opcode, r1 = fn(opcode, ctx) -> record*, r2 = ctx -> r0 = 1/0.
    codes['ptp_register'] = f'''
        push {{r4,lr}};
        cmp r1,#0; beq pr_fail;
        {c('r3', ptp_state)} ldr r12,[r3];
        cmp r12,#{MAX_PTP_CBS}; bhs pr_fail;
        add r4,r12,r12,lsl #1; add r4,r3,r4,lsl #2; adds r4,r4,#4;
        str r0,[r4,#0]; str r1,[r4,#4]; str r2,[r4,#8];
        dmb ish; adds r12,r12,#1; str r12,[r3];
        movs r0,#1; pop {{r4,pc}};
    pr_fail:
        movs r0,#0; pop {{r4,pc}};
    '''

    # Called by resident debug_ptp (+0x60 ptp_ext_handler): r0 = opcode -> r0 = record* or 0.
    codes['ptp_dispatch'] = f'''
        push {{r4-r6,lr}};
        mov r4,r0;
        {c('r5', ptp_state)} ldr r6,[r5]; cmp r6,#0; beq pd_none;
        adds r5,r5,#4;
    pd_loop:
        ldr r1,[r5,#0]; cmp r1,r4; bne pd_next;
        mov r0,r4; ldr r1,[r5,#8]; ldr r2,[r5,#4]; blx r2;
        cmp r0,#0; bne pd_ret;
    pd_next:
        adds r5,r5,#12; subs r6,r6,#1; bne pd_loop;
    pd_none:
        movs r0,#0;
    pd_ret:
        pop {{r4-r6,pc}};
    '''

    # r0 = info. Checks Crash-Loop Guard (.BOOTING), opens A:\Z30\MODS\MODS.LST,
    # creates .BOOTING, and loads each listed .PAT via info->load_file().
    # Frame: sp+0..47 file obj, sp+48..51 nread, sp+52..67 diag[4], sp+68..131 path_buf[64].
    codes['load_mods'] = f'''
        push {{r4-r10,lr}}; sub sp,#136;
        mov r4,r0; movs r5,#0; {c('r10', api_table)}
        mov r0,sp; movs r1,#48; {n(cl.MEMSET)} mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; {c('r1', state['booting_path'])} {n(cl.SET_PATH)}
        mov r0,sp; movs r1,#0; movs r2,#0; {n(cl.OPEN)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; beq lm_crash_skip;
        ldr r0,[sp,#8]; cmp r0,#0; blt lm_open_list; {n(cl.FD_CLOSE)}
    lm_open_list:
        mov r0,sp; movs r1,#48; {n(cl.MEMSET)} mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; {c('r1', state['list_path'])} {n(cl.SET_PATH)}
        mov r0,sp; movs r1,#0; movs r2,#0; {n(cl.OPEN)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; beq lm_opened;
        ldr r0,[sp,#8]; cmp r0,#0; blt lm_ret; {n(cl.FD_CLOSE)} b lm_ret;
    lm_crash_skip:
        mov r0,sp; {n(cl.CLOSE)}
        ldr r0,[r10,#0x28]; orr r0,r0,#{FLAG_CRASH_SKIP}; str r0,[r10,#0x28];
        b lm_ret;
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
        mov r0,sp; movs r1,#48; {n(cl.MEMSET)} mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; {c('r1', state['booting_path'])} {n(cl.SET_PATH)}
        mov r0,sp; {c('r1', cl.CREATE)} movs r2,#0; {n(cl.OPEN)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne lm_bg_fail;
        mov r0,sp; {n(cl.CLOSE)}
        {c('r0', boot_guard)} movs r1,#{BOOT_CLEAR_TICKS}; str r1,[r0]; b lm_parse;
    lm_bg_fail:
        ldr r0,[sp,#8]; cmp r0,#0; blt lm_parse; {n(cl.FD_CLOSE)}
    lm_parse:
        mov r7,r5;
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
        {c('r1', f['ptp_dispatch'] | 1)} str r1,[r0,#0x60];
        str r5,[r0,#0x64];
        dmb ish;
        movw r0,#{OP_MOD_FILE}; {c('r1', f['ptp_mod_lookup'] | 1)} movs r2,#0; {call('ptp_register')}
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
        ptp_state=hex(ptp_state),
        boot_guard=hex(boot_guard),
        flags=flags,
        mod_list=MOD_LIST_PATH[:-1].decode(),
        booting_guard=BOOTING_PATH[:-1].decode(),
        functions={k: hex(v | 1) for k, v in f.items()},
    )
    return state
