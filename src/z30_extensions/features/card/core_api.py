# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Card-side Core API v5 glue for WL.PATCH.

Allocates the bus/registry tables, links the C runtime (core_rt/core_rt.c) into the
tail, publishes wl_core_api_t (matches sdk/include/wl_sdk.h), and installs the thin
stock prologue gates (JPEG encode gateway and image-pool is-empty / teardown).
"""
import struct

from ...assembly import assemble, constant as c, invoke as n, jump
from ...platform import profile as camera_profile
from . import core_rt, debug_ptp, loader as cl

API_MAGIC, API_VERSION, API_SIZE = 0x50414C57, 8, 84        # 'WLAP', v8 (21 words: v7 + service_add)
API_V1_SIZE, API_V2_SIZE = 48, 72

FLAG_CFG, FLAG_TICK_BUS, FLAG_OVERLAY, FLAG_PTP_EXT = 1 << 0, 1 << 1, 1 << 2, 1 << 3
FLAG_JPEG_PRE, FLAG_LEASE, FLAG_SERVICES, FLAG_DRAW, FLAG_MENU = 1 << 5, 1 << 6, 1 << 7, 1 << 8, 1 << 9
STATUS_CRASH_SKIP, STATUS_SEALED = 1 << 0, 1 << 1

MAX_TICK_CBS, MAX_OVERLAY_CBS, MAX_PTP_CBS, MAX_JPEG_CBS, MAX_HOOK_CBS = 16, 16, 8, 16, 32
MAX_SERVICES = 16                       # v8 mod services (looked up in the stage, never published)
HOOK_SLOTS, HOOK_REPLAY, HOOK_TRAMP_BYTES, HOOK_AFTER = 16, 64, 48, 0x100
HOOK_SLOT_BYTES = 24 + HOOK_REPLAY      # site, length, continue | 1, stock[12], replay + jump to the after-trampoline
MAX_LEASES, MAX_POOL_LISTENERS, MAX_MODS, MOD_LIST_BUF = 16, 4, 32, 2048
TICK_STRIDE, OVERLAY_STRIDE, PTP_STRIDE, JPEG_STRIDE = 16, 16, 12, 16
JPEG_KIND_RAW, JPEG_KIND_MOD = 0, 1
JPEG_BUILTINS = (('skin_soften', 10), ('soft_focus', 20), ('photo_lut', 30), ('film_grain', 40),
                 ('date_stamp', 50))
BUSES = (('tick', MAX_TICK_CBS, TICK_STRIDE), ('overlay', MAX_OVERLAY_CBS, OVERLAY_STRIDE),
         ('ptp', MAX_PTP_CBS, PTP_STRIDE), ('jpeg', MAX_JPEG_CBS, JPEG_STRIDE), ('hook', MAX_HOOK_CBS, 16),
         ('service', MAX_SERVICES, 16))

# Stock addresses come from the build's CameraProfile (plan.profile, platform/profile.py).
# The Z30 C 1.20 values under their old names, for Z30-only tools and tests:
_Z30 = camera_profile.get()
CACHE_CLEAN, CACHE_CLEAN_INVALIDATE = _Z30.natives['cache_clean'], _Z30.natives['cache_clean_invalidate']
POOL_IS_EMPTY, POOL_IS_EMPTY_EXPECTED = _Z30.anchor('pool_is_empty').address, _Z30.anchor('pool_is_empty').stock
POOL_TEARDOWN, POOL_TEARDOWN_EXPECTED = _Z30.anchor('pool_teardown').address, _Z30.anchor('pool_teardown').stock

BOOT_CLEAR_TICKS, BOOT_CLEAR_OVERLAY_ROUNDS, BOOT_CLEAR_MAX_TICKS = 40, 30, 100
CTL_OWNER, CTL_SEALED, CTL_ROUNDS, CTL_TICKS, CTL_BYTES = 0, 4, 8, 12, 16
MOD_REC_BYTES, MOD_REC_NAME_MAX, MOD_REC_RESULT, MOD_REC_DIAG = 48, 27, 28, 32
MOD_LIST_PATH, MOD_DIR_PREFIX = b'A:\\Z30\\MODS\\MODS.LST\0', b'A:\\Z30\\MODS\\\0'
BOOTING_PATH, TEST_PAT_PATH = b'A:\\Z30\\MODS\\.BOOTING\0', debug_ptp.TEST_PAT_PATH
OP_MOD_FILE, MOD_OP_INSTALL, MOD_OP_DELETE, MOD_OP_CHECK = 0x9FFA, 1, 2, 3

MODS_OPS = ('core_mods_open', 'core_mods_list_action', 'core_mods_detail_action', 'core_mods_text',
            'core_mods_step', 'core_mods_count')
RT_FUNCTIONS = ('register_tick', 'register_overlay', 'register_jpeg', 'ptp_register', 'drop_owner',
                'seal', 'ptp_dispatch', 'ptp_mod_lookup', 'ptp_mod_file', 'ptp_mod_idle',
                'load_mods', 'init')
SIZES = dict(tick_dispatch=8, overlay_dispatch=8, jpeg_gate=192, pool_empty_gate=128, pool_teardown_gate=64)


def shared_hook(plan, site, expected, hook, priority, name, after=False):
    """A WL.PATCH built-in on a shared hook site (Core API v7): HOOK is a Thumb function that
    expects the hooked code's r0-r11 (it may call stock code; what it leaves in registers is
    dropped). AFTER: run after the displaced stock instructions. Mods can join the same site
    with WL_HOOK / wl_hook_add."""
    plan.shared_hooks = list(getattr(plan, 'shared_hooks', ())) + [(site, bytes(expected), hook, priority, name, after)]


def _adapter(hook):
    """fn(regs, ctx) -> HOOK with the hooked code's r0-r11 (8-byte aligned stack)."""
    return f'push {{r4-r11,lr}};sub sp,#12;ldm r0,{{r0-r11}};{n(hook)}add sp,#12;pop {{r4-r11,pc}};'


def _install_hooks(plan, state, rt):
    """Slot trampolines, and WL.PATCH's own shared hooks as static chain clients."""
    from ... import thumb_reloc
    tramps = state['hook_tramps']
    call = lambda code: f'push.w {{r0-r12,lr}};mov r0,sp;{c("r1", code)}{n(rt["core_hook_dispatch"])}pop.w {{r0-r12,lr}};'
    for slot in range(HOOK_SLOTS):
        at = state['hook_slots'] + slot * HOOK_SLOT_BYTES
        before, after = tramps[2 * slot], tramps[2 * slot + 1]
        plan.put(before, assemble(call(slot) + f'.balign 4;ldr.w pc,[pc,#0];.word {(at + 24) | 1};',
                                  before, HOOK_TRAMP_BYTES))
        # Continue at the slot's stored address without touching a register.
        plan.put(after, assemble(call(slot | HOOK_AFTER) + f'push {{r0,r1}};{c("r0", at + 8)}ldr r0,[r0];'
                                 'str r0,[sp,#4];pop {r0,pc};', after, HOOK_TRAMP_BYTES))
    plan.put(state['hook_tramp'], struct.pack(f'<{2 * HOOK_SLOTS}I', *(t | 1 for t in tramps)))
    sites, entries = {}, []
    for site, expected, hook, priority, name, after in sorted(getattr(plan, 'shared_hooks', ()), key=lambda h: h[3]):
        if site not in sites:
            if len(sites) == HOOK_SLOTS:
                raise ValueError('Too many shared hook sites')
            slot = sites[site] = len(sites)
            if plan.image.read(site, len(expected)) != expected:
                raise ValueError(f'{name}: unexpected stock bytes at {site:#x}')
            at = state['hook_slots'] + slot * HOOK_SLOT_BYTES
            replay = thumb_reloc.replay(site, expected, back=False)
            replay += f'ldr.w pc,[pc,#0];.word {tramps[2 * slot + 1] | 1};'
            plan.put(at, struct.pack('<3I12s', site, len(expected), (site + len(expected)) | 1, expected)
                     + assemble(replay, at + 24, HOOK_REPLAY))
            plan.edit(site, jump(site, tramps[2 * slot], len(expected)), f'Shared hook ({name})', expected)
        adapter = plan.alloc(bytes(32))
        plan.put(adapter, assemble(_adapter(hook), adapter, 32))
        entries.append((priority, adapter | 1, 0, sites[site] | (HOOK_AFTER if after else 0)))
    if len(entries) > MAX_HOOK_CBS:
        raise ValueError('Too many shared hook clients')
    plan.put(state['hook_stage'], struct.pack('<I', len(entries)) + b''.join(struct.pack('<4I', *e) for e in entries))
    state['hooks_report'] = [dict(site=hex(site), slot=slot) for site, slot in sites.items()]


def prepare(plan):
    """Reserve Core API tables and dispatch trampolines before imu_hook / ready_banner."""
    if not getattr(plan, 'card', False):
        raise ValueError('Core API exists only in SD card builds')
    state = dict(
        api_table=plan.alloc(bytes(API_SIZE)),
        pool_listeners=plan.alloc(bytes(4 + 4 * MAX_POOL_LISTENERS)),
        listeners=[],
        ctl=plan.alloc(bytes(CTL_BYTES)),
        registry=plan.alloc(bytes(4 + MAX_MODS * MOD_REC_BYTES)),
        boot_guard=plan.alloc(bytes(4)),
        mods_ops=plan.alloc(bytes(4 * len(MODS_OPS))),
        stock_table=plan.alloc(stock_table(plan.profile)),
        menu_page=False,
        hook_slots=plan.alloc(bytes(HOOK_SLOTS * HOOK_SLOT_BYTES)),
        hook_tramp=plan.alloc(bytes(8 * HOOK_SLOTS)),
    )
    for name, maximum, stride in BUSES:
        state[f'{name}_state'] = plan.alloc(bytes(4 + maximum * stride))
        state[f'{name}_stage'] = plan.alloc(bytes(4 + maximum * stride))
        state[f'{name}_owner'] = plan.alloc(bytes(4 * maximum))
    plan.alloc(bytes((-plan.address) % 4))
    f = state['functions'] = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}
    state['hook_tramps'] = [plan.alloc(bytes(HOOK_TRAMP_BYTES)) for _ in range(2 * HOOK_SLOTS)]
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


STOCK_ENTRY = struct.Struct('<3I16s')     # wl_stock_entry_t


def fnv1a_32(name):
    return cl.fnv1a_32(name)


def stock_table(profile):
    """The "wl.stock" table: u32 count, then one wl_stock_entry_t per profile export."""
    rows, seen = [], {}
    for name in sorted(profile.exports):
        address, stock = profile.export(name)
        h = fnv1a_32(name)
        if h in seen:
            raise ValueError(f'Exports {seen[h]!r} and {name!r} share the hash {h:#010x}')
        seen[h] = name
        rows.append(STOCK_ENTRY.pack(h, address, len(stock), stock))
    return struct.pack('<I', len(rows)) + b''.join(rows)


def stock_report(profile):
    """name -> [address, stock length] of every export (the card build's Core report)."""
    return {name: [hex(profile.export(name)[0]), len(profile.export(name)[1])] for name in sorted(profile.exports)}


def _check_stock(plan):
    from ..photo import date_stamp
    p = plan.profile
    gateway = p.anchor('jpeg_encode').address
    for site in p.data['jpeg_encode_calls']:
        if plan.image.read(site, 4) != date_stamp._thumb_bl(site, gateway):
            raise ValueError(f'Unexpected stock encode call at {site:#x}')
    for name in ('pool_is_empty', 'pool_teardown', 'jpeg_encode'):
        anchor = p.anchor(name)
        if plan.image.read(anchor.address, len(anchor.stock)) != anchor.stock:
            raise ValueError(f'Unexpected stock {name} entry at {anchor.address:#x}')


def _runtime_defines(profile, has_overlay, has_menu=False):
    nat, d, a = profile.natives, profile.data, cl.addresses(profile)
    defines = {f'RT_SITE{i}': site + 5 for i, site in enumerate(d['jpeg_encode_calls'])}
    defines.update(
        RT_CACHE_CLEAN=nat['cache_clean'], RT_CACHE_CLEAN_INVALIDATE=nat['cache_clean_invalidate'],
        RT_POOL_INACTIVE=nat['image_pool_inactive'], RT_POOL_ALLOC=nat['image_pool_alloc'],
        RT_POOL_FREE=nat['image_pool_free'], RT_POOL_AVAIL=nat['image_pool_avail'],
        RT_POOL_COUNT=d['image_pool_count'], RT_POOL_OWNER_TAG=d['image_pool_owner_tag'],
        RT_POOL_DRAM_LO=d['image_pool_dram'][0], RT_POOL_DRAM_HI=d['image_pool_dram'][1], RT_MAX_LEASES=MAX_LEASES,
        RT_MS_CLOCK=d['ms_clock'], RT_UI_PHASE=d['ui_service_phase'], RT_VIEW_KIND=d['view_kind'],
        RT_TARGET=d['draw_target'], RT_OSD_TARGET=d['osd_target'],
        RT_BUSY0=d['overlay_busy'][0], RT_BUSY1=d['overlay_busy'][1],
        RT_CODE_LO=a.CODE_LO, RT_CODE_HI=a.CODE_HI, RT_CODE_ALIAS=a.ALIAS, RT_RAM_LO=a.RAM_LO, RT_RAM_HI=a.RAM_HI,
        RT_SET_PATH=a.SET_PATH, RT_OPEN=a.OPEN, RT_READ=a.READ, RT_CLOSE=a.CLOSE,
        RT_FD_CLOSE=a.FD_CLOSE, RT_FD_WRITE=a.FD_WRITE, RT_CREATE=a.CREATE, RT_SUCCESS=a.SUCCESS,
        RT_SETTING_READ=nat['setting_read'], RT_LANG_KEY=d['language_key'],
        RT_LANG_HANS=d['language_hans'], RT_LANG_HANT=d['language_hant'],
        RT_HAS_MENU=int(bool(has_menu)), RT_MAX_MODS=MAX_MODS, RT_MOD_LIST_BUF=MOD_LIST_BUF, RT_MOD_BODY_MAX=cl.MAX_BODY,
        RT_MAX_TICK_CBS=MAX_TICK_CBS, RT_MAX_OVERLAY_CBS=MAX_OVERLAY_CBS,
        RT_MAX_PTP_CBS=MAX_PTP_CBS, RT_MAX_JPEG_CBS=MAX_JPEG_CBS, RT_MAX_HOOK_CBS=MAX_HOOK_CBS, RT_MAX_SERVICES=MAX_SERVICES,
        RT_HOOK_SLOTS=HOOK_SLOTS, RT_HOOK_REPLAY=HOOK_REPLAY,
        RT_BOOT_CLEAR_TICKS=BOOT_CLEAR_TICKS, RT_BOOT_CLEAR_OVERLAY_ROUNDS=BOOT_CLEAR_OVERLAY_ROUNDS,
        RT_BOOT_CLEAR_MAX_TICKS=BOOT_CLEAR_MAX_TICKS, RT_DEBUG_STATE_BYTES=debug_ptp.STATE_BYTES,
        RT_FILE_DELETE=nat['file_delete'], RT_FILE_RENAME=nat['file_rename'],
        RT_PTP_RESPOND=nat['ptp_respond'], RT_PTP_OK=debug_ptp.OK,
        RT_PTP_GENERAL_ERROR=debug_ptp.GENERAL_ERROR, RT_PTP_INVALID_PARAM=debug_ptp.INVALID_PARAMETER,
        RT_OP_MOD_FILE=OP_MOD_FILE, RT_LOADER_DONE=cl.DONE,
        RT_HAS_DRAW=int(bool(has_overlay)), RT_SCREEN_H=480, RT_VG_RECT=nat['vg_rect'], RT_VG_IMAGE=nat['vg_image'],
        RT_VG_GETI=nat['vg_geti'], RT_VG_SETI=nat['vg_seti'], RT_VG_BLEND=d['vg_blend'],
        RT_VG_BLEND_SRC=d['vg_blend_src'],
    )
    return defines


def finish(plan):
    """Link the C runtime, populate wl_core_api_t, install the stock gates and on_load."""
    state = getattr(plan, 'core_api', None) or prepare(plan)
    f = state['functions']
    _check_stock(plan)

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

    symbols = dict(
        core_ctl=state['ctl'], core_boot_guard=state['boot_guard'], core_api_table=state['api_table'],
        core_registry=state['registry'], core_pool_listeners=state['pool_listeners'],
        core_stock_table=state['stock_table'], core_hook_slots=state['hook_slots'],
        core_hook_tramp=state['hook_tramp'],
    )
    for name, _, _ in BUSES:
        symbols[f'core_{name}_live'] = state[f'{name}_state']
        symbols[f'core_{name}_stage'] = state[f'{name}_stage']
        symbols[f'core_{name}_owner'] = state[f'{name}_owner']

    rt_base, rt_bytes, rt = core_rt.add(plan, _runtime_defines(plan.profile, has_overlay, has_menu), symbols)
    if has_menu:
        plan.put(state['mods_ops'], struct.pack(f'<{len(MODS_OPS)}I', *(rt[name] for name in MODS_OPS)))

    _install_hooks(plan, state, rt)

    plan.put(state['api_table'], struct.pack(
        '<21I',
        API_MAGIC, API_VERSION, API_SIZE, 0, cfg_read, cfg_write,
        rt['core_register_tick'], rt['core_register_overlay'], rt['core_ptp_register'],
        0, flags, 0, rt['core_register_jpeg'], rt['core_get_service'],
        rt['core_lease_create'], rt['core_lease_acquire'], rt['core_lease_release'],
        rt['core_lease_free'], rt['core_menu_register'] if has_menu else 0, rt['core_hook_add'],
        rt['core_service_add'],
    ))

    p = plan.profile
    gateway, empty, teardown = p.anchor('jpeg_encode'), p.anchor('pool_is_empty'), p.anchor('pool_teardown')
    inner = p.natives['image_pool_inner']
    unlock = p.natives['image_pool_unlock']
    check_locked = p.natives['image_pool_check_locked']
    sites = ''.join(c('r1', site + 5) + 'cmp r5,r1;beq jg_hit;' for site in p.data['jpeg_encode_calls'])
    codes = dict(
        tick_dispatch=f"ldr.w pc,[pc,#0]; .word {rt['core_tick_dispatch']};",
        overlay_dispatch=f"ldr.w pc,[pc,#0]; .word {rt['core_overlay_dispatch']};",
        jpeg_gate=(
            f'push {{r0-r3,r5,lr}};mov r5,lr;{sites}b jg_out;'
            f'jg_hit:ldr r0,[sp];mov r1,r4;mov r2,r5;{n(rt["core_jpeg_dispatch"])}'
            f'jg_out:pop {{r0-r3,r5,lr}};push.w {{r4-r8,lr}};movs r6,#1;mov r5,r0;movs r1,#0;'
            f'.balign 4;ldr.w pc,[pc,#0];.word {(gateway.address + len(gateway.stock)) | 1};'),
        pool_empty_gate=(
            f'mov r4,r0;mov r0,r5;{n(unlock)}'
            f'cmp r4,#0;bne pe_done;'
            f'mov r0,r5;{n(rt["core_pool_event"])}'
            f'mov r0,r5;{n(inner)}mov r0,r5;{n(check_locked)}mov r4,r0;mov r0,r5;{n(unlock)}'
            f'pe_done:.balign 4;ldr.w pc,[pc,#0];.word {(empty.address + len(empty.stock)) | 1};'),
        pool_teardown_gate=(
            f'push {{r0-r3,r4,lr}};{n(rt["core_pool_event"])}pop {{r0-r3,r4,lr}};'
            f'push {{r4,r5,r6,lr}};movs r4,#1;mov r6,r0;{n(inner)}'
            f'.balign 4;ldr.w pc,[pc,#0];.word {(teardown.address + len(teardown.stock)) | 1};'),
    )
    for name, src in codes.items():
        plan.put(f[name], assemble(src, f[name], SIZES[name]))

    plan.edit(gateway.address, jump(gateway.address, f['jpeg_gate'], len(gateway.stock)),
              'Core: pre-JPEG bus gate at the stock JPEG encode gateway', gateway.stock)
    plan.edit(empty.address, jump(empty.address, f['pool_empty_gate'], len(empty.stock)),
              'Core: pool lease release when stock checks pool emptiness', empty.stock)
    plan.edit(teardown.address, jump(teardown.address, f['pool_teardown_gate'], len(teardown.stock)),
              'Core: pool lease release before mode-switch teardown', teardown.stock)

    plan.on_load(rt['core_init'])
    plan.features['core_api'] = dict(
        api_version=API_VERSION,
        api_table=hex(state['api_table']),
        tick_state=hex(state['tick_state']),
        overlay_state=hex(state['overlay_state']),
        ptp_state=hex(state['ptp_state']),
        stages={name: hex(state[f'{name}_stage']) for name, _, _ in BUSES},
        jpeg_state=hex(state['jpeg_state']),
        hook_state=hex(state['hook_state']),
        jpeg_builtins=[dict(feature=key, priority=priority, hook=hex(hook)) for priority, hook, key in builtins],
        hooks=state['hooks_report'],
        pool_listeners=[hex(fn) for fn in listeners],
        runtime=dict(base=hex(rt_base), bytes=rt_bytes, functions={k: hex(v) for k, v in rt.items()},
                     max_leases=MAX_LEASES, menu=has_menu,
                     services=['wl.camera', 'wl.file'] + (['wl.draw'] if has_overlay else []) + ['wl.stock']),
        stock=stock_report(plan.profile),
        ctl=hex(state['ctl']),
        registry=hex(state['registry']),
        registry_record=dict(bytes=MOD_REC_BYTES, name=0, result=MOD_REC_RESULT, diag=MOD_REC_DIAG),
        boot_guard=hex(state['boot_guard']),
        boot_clear=dict(ticks=BOOT_CLEAR_TICKS, overlay_rounds=BOOT_CLEAR_OVERLAY_ROUNDS if has_overlay else 0,
                        max_ticks=BOOT_CLEAR_MAX_TICKS if has_overlay else BOOT_CLEAR_TICKS),
        flags=flags,
        max_mods=MAX_MODS,
        mod_list=MOD_LIST_PATH[:-1].decode(),
        booting_guard=BOOTING_PATH[:-1].decode(),
        functions={**{k: hex(v | 1) for k, v in f.items()},
                   **{k: hex(rt[f'core_{k}']) for k in RT_FUNCTIONS}},
    )
    return state
