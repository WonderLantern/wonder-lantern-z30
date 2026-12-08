# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Card-side Core API v1 (v1.1 hardening) and Z30/MODS/*.PAT loader for WL.PATCH.

Exports a versioned `wl_core_api_t` table (matches sdk/include/wl_sdk.h) via the
reserved +0x64 slot of Loader v2.4's debug_ptp RAM state block (pointed to by
`info->debug_cell`), and hooks +0x60 (`ptp_ext_handler`) for Mod PTP opcodes.

On WL.PATCH load (`init`), Core API:
  1. Publishes `wl_core_api_t` into `*(u32*)info->debug_cell + 0x64` and installs
     `ptp_dispatch` into `+0x60`.
  2. Checks `A:\\Z30\\MODS\\.BOOTING` (Crash-Loop Guard): if present from a
     previous interrupted boot, sets core_status `STATUS_CRASH_SKIP` and skips `MODS.LST`.
  3. Otherwise reads `A:\\Z30\\MODS\\MODS.LST`, creates `.BOOTING`, loads each
     listed `.PAT` via resident `info->load_file()` (fault-isolated), and clears
     `.BOOTING` once the boot is stable (see Crash-Loop Guard below).

v1.1 hardening:
  - Owner binding: while a mod loads, every register_* call is tagged with its
    registry slot (1-based; 0 = Core). When load_file() does not return 1 (bad
    file, rejected in wl_entry, or wl_mod_init() == 0) all of that slot's staged
    registrations are dropped again.
  - Staged buses + seal: registrations go to staging tables only. After MODS.LST,
    `seal` publishes them to the live tables the dispatchers read (count written
    last, after a barrier) and closes registration (core_status SEALED), so a
    dispatcher on another task never sees an entry being shifted or dropped.
  - Mod registry: one MOD_REC_BYTES record per MODS.LST entry (name, load_file
    result, diag[4]) for diagnostics and the Phase 4 Mods page.
  - Crash-Loop Guard: `.BOOTING` is cleared only after BOOT_CLEAR_TICKS IMU ticks
    AND (when the overlay bus exists) BOOT_CLEAR_OVERLAY_ROUNDS overlay passes, so
    a mod that crashes once live view draws is caught too. Without live view the
    marker is cleared after BOOT_CLEAR_MAX_TICKS.
  - core_status (+0x2C, was `reserved`) carries runtime state (CRASH_SKIP, SEALED);
    core_flags carries capabilities only.

v2 (Phase 3):
  - Core owns the stock JPEG encode gateway (0x10096EE6). The built-in pre-JPEG
    features (skin soften, soft focus, photo LUT, film grain, date stamp) no longer
    install their own gate; they are static clients of the jpeg_pre bus at fixed
    priorities (JPEG_BUILTINS), and mods register between them with
    register_jpeg_pre(). Same staging / owner / seal rules as the other buses.
  - Core owns the stock pool is-empty (0x100CC6F6) and teardown (0x100CC710)
    entries: built-in listeners (photo_lut) and the lease manager are notified.
  - The new runtime pieces (JPEG dispatch, lease manager, services) are C
    (core_rt/core_rt.c), linked into the tail; only thin gates stay assembly.

v3 (Phase 4):
  - register_menu (+0x48): a mod hands Core one declarative page (ACTION / SWITCH /
    CHOICE items, sdk/include/wl_menu.h); Core draws it under Extensions > Mods and
    routes OK to the mod's get/set. Owner-bound like every other registration.
  - The Mods page (features/card/mods_ui.py) lists MODS.LST with each entry's state
    and toggles entries (commented out with '#', effective at the next boot). Its
    menu code calls the C part through MODS_OPS (filled once the runtime is linked).
"""
import struct

from ...assembly import assemble, constant as c, invoke as n, jump
from . import core_rt, debug_ptp, loader as cl

API_MAGIC = 0x50414C57      # 'WLAP'
API_VERSION = 3
API_SIZE = 76               # 19 words (matches wl_core_api_t v3)
API_V1_SIZE = 48
API_V2_SIZE = 72

FLAG_CFG = 1 << 0
FLAG_TICK_BUS = 1 << 1
FLAG_OVERLAY = 1 << 2
FLAG_PTP_EXT = 1 << 3
FLAG_JPEG_PRE = 1 << 5
FLAG_LEASE = 1 << 6
FLAG_SERVICES = 1 << 7
FLAG_DRAW = 1 << 8
FLAG_MENU = 1 << 9          # v3: register_menu (needs the Extensions > Mods page, features/card/mods_ui.py)

STATUS_CRASH_SKIP = 1 << 0
STATUS_SEALED = 1 << 1

MAX_TICK_CBS = 16
MAX_OVERLAY_CBS = 16
MAX_PTP_CBS = 8
MAX_JPEG_CBS = 16
MAX_LEASES = 16
MAX_POOL_LISTENERS = 4
JPEG_STRIDE = 16            # priority, fn, ctx, kind (0 raw built-in, 1 mod)
JPEG_KIND_RAW, JPEG_KIND_MOD = 0, 1
# Built-in pre-JPEG clients (feature report key -> priority), as the order the gate chain had.
JPEG_BUILTINS = (('skin_soften', 10), ('soft_focus', 20), ('photo_lut', 30), ('film_grain', 40),
                 ('date_stamp', 50))

# Stock Z30 C 1.20 addresses used by the v2 runtime and gates.
CACHE_CLEAN, CACHE_CLEAN_INVALIDATE = 0x10204B0C, 0x10204B7C
POOL_INACTIVE, POOL_ALLOC, POOL_FREE, POOL_AVAIL = 0x100CC4F2, 0x100CC512, 0x100CC588, 0x100CC63C
POOL_COUNT, POOL_OWNER_TAG = 0x50, 0
POOL_DRAM_LO, POOL_DRAM_HI = 0x8A600000, 0xBF300000
POOL_IS_EMPTY = 0x100CC6F6
POOL_IS_EMPTY_EXPECTED = bytes.fromhex('70b5054600f0c9f82846')
POOL_TEARDOWN = 0x100CC710
POOL_TEARDOWN_EXPECTED = bytes.fromhex('70b50124064600f0bbf8')
POOL_INNER = 0x100CC890     # the bl both stock prologues make
MAX_MODS = 32
MOD_LIST_BUF = 2048
BOOT_CLEAR_TICKS = 40       # >= ~2 s of stable 50 ms IMU ticks before clearing .BOOTING
BOOT_CLEAR_OVERLAY_ROUNDS = 30   # ... and this many overlay passes when the overlay bus exists
BOOT_CLEAR_MAX_TICKS = 100  # ... or ~5 s without any overlay pass (playback / menu boot)

TICK_STRIDE = 16            # period, counter, fn, ctx
OVERLAY_STRIDE = 16         # priority, fn, ctx, 0
PTP_STRIDE = 12             # opcode, fn, ctx

# Core control block (CTL_BYTES): current owner slot, sealed, overlay rounds and ticks since guard armed.
CTL_OWNER, CTL_SEALED, CTL_ROUNDS, CTL_TICKS = 0, 4, 8, 12
CTL_BYTES = 16

# Mod registry: u32 count, then MAX_MODS records of name[28] (NUL-terminated), result, diag[4].
MOD_REC_BYTES = 48
MOD_REC_NAME_MAX = 27
MOD_REC_RESULT = 28
MOD_REC_DIAG = 32

MOD_LIST_PATH = b'A:\\Z30\\MODS\\MODS.LST\0'
MOD_DIR_PREFIX = b'A:\\Z30\\MODS\\\0'
BOOTING_PATH = b'A:\\Z30\\MODS\\.BOOTING\0'
TEST_PAT_PATH = debug_ptp.TEST_PAT_PATH

OP_MOD_FILE = 0x9FFA        # PTP ModFileOp(op: 1=install TEST.PAT->MODS/<name>, 2=delete, 3=check, w0, w1, w2[, crc])
MOD_OP_INSTALL = 1
MOD_OP_DELETE = 2
MOD_OP_CHECK = 3            # Phase 5: OK when MODS/<name> exists with CRC-32 = 5th parameter, else GeneralError

SIZES = dict(
    register_tick=112,
    tick_dispatch=192,
    register_overlay=192,
    overlay_dispatch=80,
    ptp_register=112,
    ptp_dispatch=80,
    ptp_mod_lookup=16,
    ptp_mod_idle=8,
    ptp_mod_file=384,
    bus_drop=96,
    bus_publish=48,
    drop_owner=192,
    seal=192,
    register_jpeg=192,
    jpeg_gate=192,
    pool_empty_gate=64,
    pool_teardown_gate=64,
    load_mods=896,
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
    ptp_state = plan.alloc(bytes(4 + MAX_PTP_CBS * PTP_STRIDE))
    tick_stage = plan.alloc(bytes(4 + MAX_TICK_CBS * TICK_STRIDE))
    overlay_stage = plan.alloc(bytes(4 + MAX_OVERLAY_CBS * OVERLAY_STRIDE))
    ptp_stage = plan.alloc(bytes(4 + MAX_PTP_CBS * PTP_STRIDE))
    tick_owner = plan.alloc(bytes(4 * MAX_TICK_CBS))
    overlay_owner = plan.alloc(bytes(4 * MAX_OVERLAY_CBS))
    ptp_owner = plan.alloc(bytes(4 * MAX_PTP_CBS))
    jpeg_state = plan.alloc(bytes(4 + MAX_JPEG_CBS * JPEG_STRIDE))
    jpeg_stage = plan.alloc(bytes(4 + MAX_JPEG_CBS * JPEG_STRIDE))
    jpeg_owner = plan.alloc(bytes(4 * MAX_JPEG_CBS))
    pool_listeners = plan.alloc(bytes(4 + 4 * MAX_POOL_LISTENERS))
    ctl = plan.alloc(bytes(CTL_BYTES))
    registry = plan.alloc(bytes(4 + MAX_MODS * MOD_REC_BYTES))
    boot_guard = plan.alloc(bytes(4))
    list_path = plan.alloc(MOD_LIST_PATH)
    dir_prefix = plan.alloc(MOD_DIR_PREFIX)
    booting_path = plan.alloc(BOOTING_PATH)
    test_pat_path = plan.alloc(TEST_PAT_PATH)
    ptp_mod_rec = plan.alloc(bytes(28))
    mods_ops = plan.alloc(bytes(4 * len(MODS_OPS)))
    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}
    state = dict(
        api_table=api_table,
        tick_state=tick_state,
        overlay_state=overlay_state,
        ptp_state=ptp_state,
        tick_stage=tick_stage,
        overlay_stage=overlay_stage,
        ptp_stage=ptp_stage,
        tick_owner=tick_owner,
        overlay_owner=overlay_owner,
        ptp_owner=ptp_owner,
        jpeg_state=jpeg_state,
        jpeg_stage=jpeg_stage,
        jpeg_owner=jpeg_owner,
        pool_listeners=pool_listeners,
        listeners=[],
        ctl=ctl,
        registry=registry,
        boot_guard=boot_guard,
        list_path=list_path,
        dir_prefix=dir_prefix,
        booting_path=booting_path,
        test_pat_path=test_pat_path,
        ptp_mod_rec=ptp_mod_rec,
        mods_ops=mods_ops,
        menu_page=False,    # set by features/card/mods_ui.py when the framework adds the Mods page
        functions=f,
    )
    plan.core_api = state
    plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [f['tick_dispatch']]
    plan.overlay_draw_extras = list(getattr(plan, 'overlay_draw_extras', ())) + [f['overlay_dispatch']]
    return state


def owns_gates(plan):
    """True when Core owns the JPEG encode gate and the pool gates in this build."""
    return getattr(plan, 'core_api', None) is not None


def add_pool_listener(plan, fn):
    """Built-in fn(r0 = pool_idx) called on stock pool is-empty / teardown (before leases)."""
    listeners = plan.core_api['listeners']
    if len(listeners) >= MAX_POOL_LISTENERS:
        raise ValueError('Too many Core pool listeners')
    listeners.append(fn | 1)


def _sorted_register(label, ctl, stage, owners, maximum, kind):
    """register_*(r0 = priority, r1 = fn, r2 = ctx) into a priority-sorted stage (stable for equal
    priorities), owner array shifted in step, 4th word = kind -> r0 = 1 / 0."""
    return f'''
        push {{r4-r9,lr}};
        cmp r1,#0; beq {label}_fail;
        {c('r3', ctl)} ldr r12,[r3,#{CTL_SEALED}]; cmp r12,#0; bne {label}_fail;
        {c('r4', stage)} ldr r5,[r4];
        cmp r5,#{maximum}; bhs {label}_fail;
        {c('r9', owners)}
        mov r6,r5; add r7,r4,#4;
    {label}_shift:
        cmp r6,#0; beq {label}_insert;
        sub r8,r6,#1; add r3,r7,r8,lsl #4;
        ldr r12,[r3,#0]; cmp r12,r0; bls {label}_insert;
        ldr r12,[r3,#0];  str r12,[r3,#16];
        ldr r12,[r3,#4];  str r12,[r3,#20];
        ldr r12,[r3,#8];  str r12,[r3,#24];
        ldr r12,[r3,#12]; str r12,[r3,#28];
        ldr r12,[r9,r8,lsl #2]; str r12,[r9,r6,lsl #2];
        subs r6,r6,#1; b {label}_shift;
    {label}_insert:
        add r3,r7,r6,lsl #4;
        str r0,[r3,#0]; str r1,[r3,#4]; str r2,[r3,#8];
        movs r12,#{kind}; str r12,[r3,#12];
        {c('r12', ctl)} ldr r12,[r12,#{CTL_OWNER}]; str r12,[r9,r6,lsl #2];
        adds r5,r5,#1; str r5,[r4];
        movs r0,#1; pop {{r4-r9,pc}};
    {label}_fail:
        movs r0,#0; pop {{r4-r9,pc}};
    '''


def _check_stock(plan):
    from ..photo import date_stamp
    for site in date_stamp.CALL_SITES:
        if plan.image.read(site, 4) != date_stamp._thumb_bl(site, date_stamp.ENCODE_GATEWAY):
            raise ValueError(f'Unexpected stock encode call at {site:#x}')
    if plan.image.read(POOL_IS_EMPTY, len(POOL_IS_EMPTY_EXPECTED)) != POOL_IS_EMPTY_EXPECTED:
        raise ValueError(f'Unexpected stock pool is-empty entry at {POOL_IS_EMPTY:#x}')
    if plan.image.read(POOL_TEARDOWN, len(POOL_TEARDOWN_EXPECTED)) != POOL_TEARDOWN_EXPECTED:
        raise ValueError(f'Unexpected stock pool teardown entry at {POOL_TEARDOWN:#x}')


# Words of the MODS_OPS table (mods_ui.py calls through it): C runtime exports.
MODS_OPS = ('core_mods_open', 'core_mods_list_action', 'core_mods_detail_action', 'core_mods_text')


def _runtime_defines(has_overlay, has_menu=False):
    from ..photo import date_stamp
    from .ready_banner import (IMAGE, MS_CLOCK, OSD_TARGET, OVERLAY_BUSY, RECT, TARGET, UI_SERVICE_PHASE,
                               VG_BLEND, VG_BLEND_SRC, VG_GETI, VG_SETI, VIEW_KIND)
    defines = {f'RT_SITE{i}': site + 5 for i, site in enumerate(date_stamp.CALL_SITES)}
    defines.update(
        RT_CACHE_CLEAN=CACHE_CLEAN, RT_CACHE_CLEAN_INVALIDATE=CACHE_CLEAN_INVALIDATE,
        RT_POOL_INACTIVE=POOL_INACTIVE, RT_POOL_ALLOC=POOL_ALLOC, RT_POOL_FREE=POOL_FREE,
        RT_POOL_AVAIL=POOL_AVAIL, RT_POOL_COUNT=POOL_COUNT, RT_POOL_OWNER_TAG=POOL_OWNER_TAG,
        RT_POOL_DRAM_LO=POOL_DRAM_LO, RT_POOL_DRAM_HI=POOL_DRAM_HI, RT_MAX_LEASES=MAX_LEASES,
        RT_MS_CLOCK=MS_CLOCK, RT_UI_PHASE=UI_SERVICE_PHASE, RT_VIEW_KIND=VIEW_KIND,
        RT_TARGET=TARGET, RT_OSD_TARGET=OSD_TARGET, RT_BUSY0=OVERLAY_BUSY[0], RT_BUSY1=OVERLAY_BUSY[1],
        RT_SET_PATH=cl.SET_PATH, RT_OPEN=cl.OPEN, RT_READ=cl.READ, RT_CLOSE=cl.CLOSE,
        RT_FD_CLOSE=cl.FD_CLOSE, RT_FD_WRITE=cl.FD_WRITE, RT_CREATE=cl.CREATE, RT_SUCCESS=cl.SUCCESS,
        RT_HAS_MENU=int(bool(has_menu)), RT_MAX_MODS=MAX_MODS, RT_MOD_LIST_BUF=MOD_LIST_BUF,
        RT_HAS_DRAW=int(bool(has_overlay)), RT_SCREEN_H=480, RT_VG_RECT=RECT, RT_VG_IMAGE=IMAGE,
        RT_VG_GETI=VG_GETI, RT_VG_SETI=VG_SETI, RT_VG_BLEND=VG_BLEND, RT_VG_BLEND_SRC=VG_BLEND_SRC,
    )
    return defines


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
    ctl = state['ctl']
    registry = state['registry']
    jpeg_state = state['jpeg_state']
    stages = (
        (state['tick_stage'], state['tick_owner'], tick_state, TICK_STRIDE),
        (state['overlay_stage'], state['overlay_owner'], overlay_state, OVERLAY_STRIDE),
        (state['ptp_stage'], state['ptp_owner'], ptp_state, PTP_STRIDE),
        (state['jpeg_stage'], state['jpeg_owner'], jpeg_state, JPEG_STRIDE),
    )
    _check_stock(plan)

    # Ensure the IMU tick bus is driven even in minimal presets without gyro-evr/af-tracker.
    if 'imu_hook' not in plan.features:
        from ..modules import imu_hook
        imu_hook.add(plan)

    menu_fns = (plan.features.get('menu_framework') or {}).get('functions', {})
    cfg_read = int(menu_fns['cfg_read'], 16) if 'cfg_read' in menu_fns else 0
    cfg_write = int(menu_fns['cfg_write'], 16) if 'cfg_write' in menu_fns else 0
    has_overlay = 'ready_banner' in plan.features
    has_menu = bool(state.get('menu_page'))

    flags = FLAG_TICK_BUS | FLAG_PTP_EXT | FLAG_JPEG_PRE | FLAG_LEASE | FLAG_SERVICES
    if cfg_read and cfg_write:
        flags |= FLAG_CFG
    if has_overlay:
        flags |= FLAG_OVERLAY | FLAG_DRAW
    if has_menu:
        flags |= FLAG_MENU

    # Built-in pre-JPEG clients: static stage entries owned by Core (owner 0), sorted by priority.
    builtins = []
    for key, priority in JPEG_BUILTINS:
        report = plan.features.get(key)
        if report and 'hook' in report and 'gate_entry' not in report:
            builtins.append((priority, int(report['hook'], 16) | 1, key))
    if len(builtins) > MAX_JPEG_CBS:
        raise ValueError('Too many pre-JPEG clients')
    plan.put(state['jpeg_stage'], struct.pack('<I', len(builtins)) + b''.join(
        struct.pack('<4I', priority, hook, 0, JPEG_KIND_RAW) for priority, hook, _ in builtins))
    listeners = state['listeners']
    plan.put(state['pool_listeners'], struct.pack(f'<{1 + len(listeners)}I', len(listeners), *listeners))

    # C runtime (JPEG dispatch, leases, services), linked at its tail address.
    rt_base, rt_bytes, rt = core_rt.add(plan, _runtime_defines(has_overlay, has_menu), dict(
        core_ctl=ctl, core_jpeg_live=jpeg_state, core_pool_listeners=state['pool_listeners'],
        core_registry=registry, core_api_table=api_table))
    if has_menu:
        plan.put(state['mods_ops'], struct.pack(f'<{len(MODS_OPS)}I', *(rt[name] for name in MODS_OPS)))

    plan.put(api_table, struct.pack(
        '<19I',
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
        0,                              # core_status (STATUS_*), set at runtime
        f['register_jpeg'] | 1,         # ---- v2 ----
        rt['core_get_service'],
        rt['core_lease_create'],
        rt['core_lease_acquire'],
        rt['core_lease_release'],
        rt['core_lease_free'],
        rt['core_menu_register'] if has_menu else 0,    # ---- v3 ----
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

    # 0x9FFA ModFileOp(op: 1=install TEST.PAT -> MODS/<name>, 2=delete MODS/<name>,
    # 3=check MODS/<name> against the CRC-32 in a 5th parameter; w0, w1, w2 = the 8.3 name).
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
        cmp r5,#{MOD_OP_CHECK}; beq mf_check;
        b mf_bad;
    mf_check:
        ldr r0,[r4]; cmp r0,#32; blo mf_bad;
        add r0,sp,#20; ldr r1,[r4,#28]; {c('r12', rt['core_mod_check'])} blx r12;
        cmp r0,#1; beq mf_ok;
        movw r1,#{debug_ptp.GENERAL_ERROR}; b mf_resp;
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

    # Registration writes the STAGING tables only (tagged with ctl.owner) and fails once sealed.
    # r0 = period_ms, r1 = fn, r2 = ctx -> r0 = 1 on success, 0 on failure.
    codes['register_tick'] = f'''
        push {{r4,r5,lr}};
        cmp r1,#0; beq rt_fail;
        {c('r3', ctl)} ldr r12,[r3,#{CTL_SEALED}]; cmp r12,#0; bne rt_fail;
        ldr r5,[r3,#{CTL_OWNER}];
        {c('r3', state['tick_stage'])} ldr r12,[r3];
        cmp r12,#{MAX_TICK_CBS}; bhs rt_fail;
        adds r0,r0,#25; movs r4,#50; udiv r0,r0,r4;
        cmp r0,#0; it eq; moveq r0,#1;
        add r4,r3,#4; add r4,r4,r12,lsl #4;
        str r0,[r4,#0]; movs r0,#0; str r0,[r4,#4];
        str r1,[r4,#8]; str r2,[r4,#12];
        {c('r4', state['tick_owner'])} str r5,[r4,r12,lsl #2];
        adds r12,r12,#1; str r12,[r3];
        movs r0,#1; pop {{r4,r5,pc}};
    rt_fail:
        movs r0,#0; pop {{r4,r5,pc}};
    '''

    # Called on every 50 ms IMU tick via plan.imu_extras.
    # Crash-Loop Guard: boot_guard counts down the minimum stable ticks; at 1 it waits for
    # enough overlay passes (if the overlay bus exists) or BOOT_CLEAR_MAX_TICKS, then deletes .BOOTING.
    if has_overlay:
        guard_wait = (f'ldr r2,[r5,#{CTL_ROUNDS}]; cmp r2,#{BOOT_CLEAR_OVERLAY_ROUNDS}; bhs td_clear;'
                      f'movw r2,#{BOOT_CLEAR_MAX_TICKS}; cmp r1,r2; blo td_cbs;')
    else:
        guard_wait = ''
    codes['tick_dispatch'] = f'''
        push {{r4-r6,lr}};
        {c('r4', boot_guard)} ldr r0,[r4]; cmp r0,#0; beq td_cbs;
        {c('r5', ctl)} ldr r1,[r5,#{CTL_TICKS}]; adds r1,r1,#1; str r1,[r5,#{CTL_TICKS}];
        cmp r0,#1; beq td_check;
        subs r0,r0,#1; str r0,[r4]; b td_cbs;
    td_check:
        {guard_wait}
    td_clear:
        movs r0,#0; str r0,[r4];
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

    # r0 = priority, r1 = fn, r2 = ctx -> r0 = 1 on success, 0 on failure (stage sorted ascending by priority,
    # stable for equal priorities; the owner array is shifted in step).
    codes['register_overlay'] = f'''
        push {{r4-r9,lr}};
        cmp r1,#0; beq ro_fail;
        {c('r3', ctl)} ldr r12,[r3,#{CTL_SEALED}]; cmp r12,#0; bne ro_fail;
        {c('r4', state['overlay_stage'])} ldr r5,[r4];
        cmp r5,#{MAX_OVERLAY_CBS}; bhs ro_fail;
        {c('r9', state['overlay_owner'])}
        mov r6,r5; add r7,r4,#4;
    ro_shift:
        cmp r6,#0; beq ro_insert;
        sub r8,r6,#1; add r3,r7,r8,lsl #4;
        ldr r12,[r3,#0]; cmp r12,r0; bls ro_insert;
        ldr r12,[r3,#0];  str r12,[r3,#16];
        ldr r12,[r3,#4];  str r12,[r3,#20];
        ldr r12,[r3,#8];  str r12,[r3,#24];
        ldr r12,[r3,#12]; str r12,[r3,#28];
        ldr r12,[r9,r8,lsl #2]; str r12,[r9,r6,lsl #2];
        subs r6,r6,#1; b ro_shift;
    ro_insert:
        add r3,r7,r6,lsl #4;
        str r0,[r3,#0]; str r1,[r3,#4]; str r2,[r3,#8];
        movs r12,#0; str r12,[r3,#12];
        {c('r12', ctl)} ldr r12,[r12,#{CTL_OWNER}]; str r12,[r9,r6,lsl #2];
        adds r5,r5,#1; str r5,[r4];
        movs r0,#1; pop {{r4-r9,pc}};
    ro_fail:
        movs r0,#0; pop {{r4-r9,pc}};
    '''

    codes['register_jpeg'] = _sorted_register('rj', ctl, state['jpeg_stage'], state['jpeg_owner'],
                                              MAX_JPEG_CBS, JPEG_KIND_MOD)

    # Core-owned gate at the stock JPEG encode gateway: capture-context sites go through the bus.
    from ..photo import date_stamp
    sites = ''.join(c('r1', site + 5) + 'cmp r5,r1;beq jg_hit;' for site in date_stamp.CALL_SITES)
    codes['jpeg_gate'] = (
        f'push {{r0-r3,r5,lr}};mov r5,lr;{sites}b jg_out;'
        f'jg_hit:ldr r0,[sp];mov r1,r4;mov r2,r5;{n(rt["core_jpeg_dispatch"])}'
        f'jg_out:pop {{r0-r3,r5,lr}};push.w {{r4-r8,lr}};movs r6,#1;mov r5,r0;movs r1,#0;'
        f'.balign 4;ldr.w pc,[pc,#0];.word {date_stamp.RESUME | 1};')
    # Core-owned stock pool gates: notify listeners + leases, then the displaced stock prologue.
    codes['pool_empty_gate'] = (
        f'push {{r0-r3,r4,lr}};{n(rt["core_pool_event"])}pop {{r0-r3,r4,lr}};'
        f'push {{r4,r5,r6,lr}};mov r5,r0;{n(POOL_INNER)}mov r0,r5;'
        f'.balign 4;ldr.w pc,[pc,#0];.word {(POOL_IS_EMPTY + len(POOL_IS_EMPTY_EXPECTED)) | 1};')
    codes['pool_teardown_gate'] = (
        f'push {{r0-r3,r4,lr}};{n(rt["core_pool_event"])}pop {{r0-r3,r4,lr}};'
        f'push {{r4,r5,r6,lr}};movs r4,#1;mov r6,r0;{n(POOL_INNER)}'
        f'.balign 4;ldr.w pc,[pc,#0];.word {(POOL_TEARDOWN + len(POOL_TEARDOWN_EXPECTED)) | 1};')

    # Called on every overlay draw pass via plan.overlay_draw_extras (also counts passes for the guard).
    codes['overlay_dispatch'] = f'''
        push {{r4-r6,lr}};
        {c('r4', ctl)} ldr r0,[r4,#{CTL_ROUNDS}]; adds r0,r0,#1; str r0,[r4,#{CTL_ROUNDS}];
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
        push {{r4,r5,lr}};
        cmp r1,#0; beq pr_fail;
        {c('r3', ctl)} ldr r12,[r3,#{CTL_SEALED}]; cmp r12,#0; bne pr_fail;
        ldr r5,[r3,#{CTL_OWNER}];
        {c('r3', state['ptp_stage'])} ldr r12,[r3];
        cmp r12,#{MAX_PTP_CBS}; bhs pr_fail;
        add r4,r12,r12,lsl #1; add r4,r3,r4,lsl #2; adds r4,r4,#4;
        str r0,[r4,#0]; str r1,[r4,#4]; str r2,[r4,#8];
        {c('r4', state['ptp_owner'])} str r5,[r4,r12,lsl #2];
        adds r12,r12,#1; str r12,[r3];
        movs r0,#1; pop {{r4,r5,pc}};
    pr_fail:
        movs r0,#0; pop {{r4,r5,pc}};
    '''

    # bus_drop(r0 = stage, r1 = owner array, r2 = stride, r3 = owner): compacts the stage, keeping order.
    codes['bus_drop'] = '''
        push {r4-r11,lr};
        ldr r4,[r0]; movs r5,#0; movs r6,#0; add r7,r0,#4;
    bd_loop:
        cmp r5,r4; bhs bd_done;
        ldr r8,[r1,r5,lsl #2]; cmp r8,r3; beq bd_skip;
        cmp r5,r6; beq bd_keep;
        str r8,[r1,r6,lsl #2];
        mla r9,r5,r2,r7; mla r10,r6,r2,r7; mov r11,r2;
    bd_copy:
        ldr r12,[r9],#4; str r12,[r10],#4; subs r11,r11,#4; bne bd_copy;
    bd_keep:
        adds r6,r6,#1;
    bd_skip:
        adds r5,r5,#1; b bd_loop;
    bd_done:
        str r6,[r0]; pop {r4-r11,pc};
    '''

    # bus_publish(r0 = stage, r1 = live, r2 = stride): entries first, then the count after a barrier.
    codes['bus_publish'] = '''
        push {r4,lr};
        ldr r3,[r0]; mul r4,r3,r2;
        add r0,r0,#4; add r12,r1,#4;
        cmp r4,#0; beq bp_pub;
    bp_copy:
        ldr lr,[r0],#4; str lr,[r12],#4; subs r4,r4,#4; bne bp_copy;
    bp_pub:
        dmb ish; str r3,[r1]; dmb ish;
        pop {r4,pc};
    '''

    # drop_owner(r0 = owner): rolls back every staged registration of a mod whose load failed.
    codes['drop_owner'] = 'push {r4,lr}; mov r4,r0;' + ''.join(
        f"{c('r0', stage)} {c('r1', owners)} movs r2,#{stride}; mov r3,r4; {call('bus_drop')}"
        for stage, owners, _, stride in stages) + f'mov r0,r4; {n(rt["core_lease_drop_owner"])} pop {{r4,pc}};'

    # seal(): publish all staged buses, close registration, set core_status SEALED.
    codes['seal'] = 'push {r4,lr};' + ''.join(
        f"{c('r0', stage)} {c('r1', live)} movs r2,#{stride}; {call('bus_publish')}"
        for stage, _, live, stride in stages) + f'''
        {c('r4', ctl)} movs r0,#0; str r0,[r4,#{CTL_OWNER}]; movs r0,#1; str r0,[r4,#{CTL_SEALED}];
        {c('r4', api_table)} ldr r0,[r4,#0x2C]; orr r0,r0,#{STATUS_SEALED}; str r0,[r4,#0x2C];
        dmb ish; pop {{r4,pc}};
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
        ldr r0,[r10,#0x2C]; orr r0,r0,#{STATUS_CRASH_SKIP}; str r0,[r10,#0x2C];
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
        {c('r0', ctl)} movs r1,#0; str r1,[r0,#{CTL_ROUNDS}]; str r1,[r0,#{CTL_TICKS}];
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
        {c('r6', registry)} ldr r0,[r6]; cmp r0,#{MAX_MODS}; bhs lm_free;
        movs r1,#{MOD_REC_BYTES}; mul r1,r0,r1; add r8,r6,r1; adds r8,r8,#4;
        adds r0,r0,#1; {c('r1', ctl)} str r0,[r1,#{CTL_OWNER}];
        movs r0,#0; movs r1,#{MOD_REC_BYTES // 4}; mov r2,r8;
    lm_rec_zero:
        str r0,[r2],#4; subs r1,r1,#1; bne lm_rec_zero;
        add r0,sp,#{68 + len(MOD_DIR_PREFIX) - 1}; mov r1,r8; movs r2,#{MOD_REC_NAME_MAX};
    lm_rec_name:
        ldrb r3,[r0],#1; cmp r3,#0; beq lm_load; strb r3,[r1],#1; subs r2,r2,#1; bne lm_rec_name;
    lm_load:
        add r0,sp,#68; add r1,sp,#52; ldr r12,[r4,#44]; blx r12;
        str r0,[r8,#{MOD_REC_RESULT}];
        ldr r1,[sp,#52]; str r1,[r8,#{MOD_REC_DIAG}]; ldr r1,[sp,#56]; str r1,[r8,#{MOD_REC_DIAG + 4}];
        ldr r1,[sp,#60]; str r1,[r8,#{MOD_REC_DIAG + 8}]; ldr r1,[sp,#64]; str r1,[r8,#{MOD_REC_DIAG + 12}];
        ldr r1,[r6]; adds r1,r1,#1; str r1,[r6];
        cmp r0,#1; bne lm_drop;
        ldr r0,[r10,#0x24]; adds r0,r0,#1; str r0,[r10,#0x24]; b lm_skip_line;
    lm_drop:
        ldr r0,[r6]; {call('drop_owner')}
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
        {call('seal')}
    ci_done:
        movs r0,#1; pop {{r4-r6,pc}};
    '''

    for name, src in codes.items():
        plan.put(f[name], assemble(src, f[name], SIZES[name]))

    address, expected, _ = date_stamp.GATE
    plan.edit(address, jump(address, f['jpeg_gate'], len(expected)),
              'Core: pre-JPEG bus gate at the stock JPEG encode gateway', expected)
    plan.edit(POOL_IS_EMPTY, jump(POOL_IS_EMPTY, f['pool_empty_gate'], len(POOL_IS_EMPTY_EXPECTED)),
              'Core: pool lease release when stock checks pool emptiness', POOL_IS_EMPTY_EXPECTED)
    plan.edit(POOL_TEARDOWN, jump(POOL_TEARDOWN, f['pool_teardown_gate'], len(POOL_TEARDOWN_EXPECTED)),
              'Core: pool lease release before mode-switch teardown', POOL_TEARDOWN_EXPECTED)

    plan.on_load(f['init'] | 1)
    plan.features['core_api'] = dict(
        api_version=API_VERSION,
        api_table=hex(api_table),
        tick_state=hex(tick_state),
        overlay_state=hex(overlay_state),
        ptp_state=hex(ptp_state),
        stages={name: hex(stage) for name, (stage, _, _, _) in zip(('tick', 'overlay', 'ptp', 'jpeg'), stages)},
        jpeg_state=hex(jpeg_state),
        jpeg_builtins=[dict(feature=key, priority=priority, hook=hex(hook)) for priority, hook, key in builtins],
        pool_listeners=[hex(fn) for fn in listeners],
        runtime=dict(base=hex(rt_base), bytes=rt_bytes, functions={k: hex(v) for k, v in rt.items()},
                     max_leases=MAX_LEASES, menu=has_menu, services=['wl.camera', 'wl.file'] + (['wl.draw'] if has_overlay else [])),
        ctl=hex(ctl),
        registry=hex(registry),
        registry_record=dict(bytes=MOD_REC_BYTES, name=0, result=MOD_REC_RESULT, diag=MOD_REC_DIAG),
        boot_guard=hex(boot_guard),
        boot_clear=dict(ticks=BOOT_CLEAR_TICKS, overlay_rounds=BOOT_CLEAR_OVERLAY_ROUNDS if has_overlay else 0,
                        max_ticks=BOOT_CLEAR_MAX_TICKS if has_overlay else BOOT_CLEAR_TICKS),
        flags=flags,
        max_mods=MAX_MODS,
        mod_list=MOD_LIST_PATH[:-1].decode(),
        booting_guard=BOOTING_PATH[:-1].decode(),
        functions={k: hex(v | 1) for k, v in f.items()},
    )
    return state
