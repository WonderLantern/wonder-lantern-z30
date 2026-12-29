# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Remember image-effect settings per exposure mode dial position (docs/mode-look-memory.md).

The compact snapshot of one mode is one uint32_t (25 bits):
  bit 0      valid
  bits 1..5  Photo LUT slot (0 OFF, 1..16)
  bits 6..7  Photo LUT strength code (0 100 %, 1 75 %, 2 50 %, 3 25 %)
  bits 8..12 Cloud Color NP3 slot (0 OFF, 1..16)
  bits 13..16 Film grain style (0 OFF, 1 FUJI400, 2 HP5)
  bits 17..19 Film grain strength code (0..5)
  bit 20     Film grain Write to NEF (0/1)
  bits 21..22 Soft focus style (0 OFF, 1 White Mist, 2 Black Mist)
  bits 23..24 Soft focus level (0 Low, 1 Mid, 2 Strong)

Eleven dial modes (0 P, 1 S, 2 A, 3 M, 4 AUTO, 5 SCENE, 6 U1 legacy, 7 U1, 8 U2,
9 U3, 10 U2 legacy) plus the enable flag fill three WL.CFG records:
  WML0 [enabled, slot[0], slot[1], slot[2]]
  WML1 [slot[3], slot[4], slot[5], slot[6]]
  WML2 [slot[7], slot[8], slot[9], slot[10]]

The mode is read with stock PROP_GET 0x1901 (0x10465984) from the stock IMU task,
a task context (not an interrupt): the tick is in plan.imu_extras. Guards match
photo_lut and cloud_np3 (MS_CLOCK >= 2000 ms, live-view VG_UI_PHASE in {1, 2},
idle VG_VIEW_KIND == 0, AF_WORKING == 0, and Photo LUT ST_BUSY == 0). Only dirty
WML records are written via cfg_write, and any CAS failure retries on the next
idle tick. Missing effect features are skipped at build time, so any subset of
the four effects degrades cleanly.
"""

from ...assembly import assemble, constant as c, invoke as n
from ...host.config import MAX_RECORDS
from .color_mode import ACTIVE as COLOR_ACTIVE, PREVIOUS as COLOR_PREVIOUS
from .photo_lut import (
    AF_WORKING,
    BOOT_NUDGE_AFTER_MS,
    MS_CLOCK,
    ST_BUSY,
    VG_UI_PHASE,
    VG_VIEW_KIND,
)

MODE_KEY = 0x1901
PROP_GET = 0x10465984
MODE_COUNT = 11
AUTO_MODE = 4
MODE_NAMES = ('P', 'S', 'A', 'M', 'AUTO', 'SCENE', 'U1_legacy', 'U1', 'U2', 'U3', 'U2_legacy')
# U1 legacy (6) and U2 legacy (10) are the two low dial codes stock maps through 0x105A6BCE.
TAG_WML0 = int.from_bytes(b'WML0', 'little')
TAG_WML1 = int.from_bytes(b'WML1', 'little')
TAG_WML2 = int.from_bytes(b'WML2', 'little')
TAGS = (TAG_WML0, TAG_WML1, TAG_WML2)

ENABLED = 0
SLOTS = 4
LAST_MODE = 48
FD_OFFSET = 52
DIRTY_MASK = 56
UI_SAVING = 60
STATE_BYTES = 64
INITIAL_LAST_MODE = 0xFF
VALID = 1
SLOT_MASK = 0x01FFFFFF
CODE_BYTES = 2048


def _pack_asm(plut, np3, grain, soft):
    out = ['mlm_pack:mov r2,r0;movs r3,#0;']
    if plut is not None:
        out += [
            c('r1', plut) + 'add r1,r2,r1;',
            'ldr r0,[r1,#0];and r0,r0,#31;lsls r0,r0,#1;orrs r3,r3,r0;',
            'ldr r0,[r1,#64];and r0,r0,#3;lsls r0,r0,#6;orrs r3,r3,r0;',
        ]
    if np3 is not None:
        # Photo LUT and Cloud Color are exclusive (color_mode.py: LUT wins ties).
        if plut is not None:
            out += ['tst r3,#62;bne mlm_pk_np3_done;']
        out += [
            c('r1', np3) + 'add r1,r2,r1;',
            'ldr r0,[r1,#0];and r0,r0,#31;lsls r0,r0,#8;orrs r3,r3,r0;',
            'mlm_pk_np3_done:',
        ]
    if grain is not None:
        style, strength, nef = grain
        out += [
            c('r1', style) + 'add r1,r2,r1;',
            'ldr r0,[r1,#0];and r0,r0,#15;lsls r0,r0,#13;orrs r3,r3,r0;',
            c('r1', strength) + 'add r1,r2,r1;',
            'ldr r0,[r1,#0];and r0,r0,#7;lsls r0,r0,#17;orrs r3,r3,r0;',
            c('r1', nef) + 'add r1,r2,r1;',
            'ldr r0,[r1,#0];and r0,r0,#1;lsls r0,r0,#20;orrs r3,r3,r0;',
        ]
    if soft is not None:
        style, level = soft
        out += [
            c('r1', style) + 'add r1,r2,r1;',
            'ldr r0,[r1,#0];and r0,r0,#3;lsls r0,r0,#21;orrs r3,r3,r0;',
            c('r1', level) + 'add r1,r2,r1;',
            'ldr r0,[r1,#0];and r0,r0,#3;lsls r0,r0,#23;orrs r3,r3,r0;',
        ]
    out += ['mov r0,r3;bx lr;']
    return ''.join(out)


def _apply_asm(plut, np3, grain, soft):
    """Unpack a saved word into the installed effect states; returns changed pointer bits.

    r0 = menu state base, r1 = packed word; result bits: 1 LUT slot, 2 LUT strength,
    4 Cloud Color slot. Enforces LUT-over-Cloud exclusivity and keeps color_mode
    ACTIVE / PREVIOUS synchronized when Cloud Color is installed.
    """

    def clamp(shift, width, maximum, label):
        return f'ubfx r1,r5,#{shift},#{width};cmp r1,#{maximum};bls mlm_ap_{label}_ok;movs r1,#0;mlm_ap_{label}_ok:'

    def compare(offset, label, bit):
        return (
            f'ldr r0,[r7,#{offset}];cmp r0,r1;beq mlm_ap_{label}_same;'
            f'orr r6,r6,#{bit};mlm_ap_{label}_same:str r1,[r7,#{offset}];'
        )

    out = ['mlm_apply:push {r4-r8,lr};mov r4,r0;mov r5,r1;movs r6,#0;movs r8,#0;']
    if plut is not None:
        out += [
            c('r7', plut) + 'add r7,r4,r7;',
            clamp(1, 5, 16, 'plut') + 'mov r8,r1;' + compare(0, 'plut', 1),
            clamp(6, 2, 3, 'pstr') + compare(64, 'pstr', 2),
        ]
    if np3 is not None:
        excl = 'cmp r8,#0;it ne;movne r1,#0;' if plut is not None else ''
        out += [
            c('r7', np3) + 'add r7,r4,r7;',
            clamp(8, 5, 16, 'np3') + excl + compare(0, 'np3', 4),
            # Sync color_mode ACTIVE / PREVIOUS: 0 stock, 1..16 LUT, 17..32 Cloud Color.
            'mov r2,r8;cmp r1,#0;it ne;addne r2,r1,#16;',
            f'ldr r0,[r7,#{COLOR_ACTIVE}];cmp r0,r2;beq mlm_ap_act_same;',
            f'str r0,[r7,#{COLOR_PREVIOUS}];str r2,[r7,#{COLOR_ACTIVE}];dmb ish;',
            'mlm_ap_act_same:',
        ]
    if grain is not None:
        style, strength, nef = grain
        out += [
            c('r7', style) + 'add r7,r4,r7;',
            clamp(13, 4, 2, 'gs') + 'str r1,[r7,#0];',
            c('r7', strength) + 'add r7,r4,r7;',
            clamp(17, 3, 5, 'gl') + 'str r1,[r7,#0];',
            c('r7', nef) + 'add r7,r4,r7;',
            'ubfx r1,r5,#20,#1;str r1,[r7,#0];',
        ]
    if soft is not None:
        style, level = soft
        out += [
            c('r7', style) + 'add r7,r4,r7;',
            clamp(21, 2, 2, 'ss') + 'str r1,[r7,#0];',
            c('r7', level) + 'add r7,r4,r7;',
            clamp(23, 2, 2, 'sl') + 'str r1,[r7,#0];',
        ]
    out += ['mov r0,r6;pop {r4-r8,pc};']
    return ''.join(out)


def _preview_asm(plut, np3, plut_preview, np3_preview):
    """Trigger Photo LUT / Cloud Color live-view preview for changed pointer fields.

    r0 = menu state base, r1 = changed bits (1 LUT slot, 2 strength, 4 NP3 slot).
    Passes flags=0 (task context) and orders a cleared (slot==0) preview ahead of
    an active (slot!=0) one so turning Cloud Color OFF does not clobber a newly
    restored Photo LUT preview. If a nonzero slot fails to apply (deleted/invalid
    YF4), clears its RAM slot, color_mode ACTIVE, and flushes stale MIPU state
    with preview(0).
    """
    has_plut = plut is not None and plut_preview
    has_np3 = np3 is not None and np3_preview

    def call_plut(label):
        clear_active = (
            f'{c("r2", np3)}add r2,r4,r2;movs r1,#0;str r1,[r2,#{COLOR_ACTIVE}];dmb ish;' if np3 is not None else ''
        )
        return (
            c('r0', plut)
            + 'add r0,r4,r0;mov r1,r6;movs r2,#0;'
            + n(plut_preview)
            + f'cmp r6,#0;beq mlm_pf_{label}_ok;cmp r0,#0;bne mlm_pf_{label}_ok;'
            + c('r0', plut)
            + 'add r0,r4,r0;movs r1,#0;str r1,[r0,#0];dmb ish;'
            + clear_active
            + 'movs r1,#0;movs r2,#0;'
            + n(plut_preview)
            + f'mlm_pf_{label}_ok:'
        )

    def call_np3(label):
        return (
            c('r0', np3)
            + 'add r0,r4,r0;mov r1,r7;movs r2,#0;'
            + n(np3_preview)
            + f'cmp r7,#0;beq mlm_nf_{label}_ok;cmp r0,#0;bne mlm_nf_{label}_ok;'
            + c('r0', np3)
            + f'add r0,r4,r0;movs r1,#0;str r1,[r0,#0];str r1,[r0,#{COLOR_ACTIVE}];dmb ish;'
            + 'movs r1,#0;movs r2,#0;'
            + n(np3_preview)
            + f'mlm_nf_{label}_ok:'
        )

    out = ['mlm_preview:push {r4-r8,lr};mov r4,r0;mov r5,r1;']
    if has_plut and has_np3:
        out += [
            c('r6', plut) + 'add r6,r4,r6;ldr r6,[r6];',
            c('r7', np3) + 'add r7,r4,r7;ldr r7,[r7];',
            # If NP3 is being turned OFF (r7==0) while Photo LUT is ON (r6!=0),
            # clear NP3 first so its Picture Control restore runs before LUT apply.
            'cmp r7,#0;bne mlm_prev_plut_first;cmp r6,#0;beq mlm_prev_plut_first;',
            'tst r5,#4;beq mlm_prev_plut_only;',
            call_np3('a'),
            'mlm_prev_plut_only:tst r5,#3;beq mlm_prev_done;',
            call_plut('a') + 'b mlm_prev_done;',
            'mlm_prev_plut_first:tst r5,#3;beq mlm_prev_np3;',
            call_plut('b'),
            'mlm_prev_np3:tst r5,#4;beq mlm_prev_done;',
            call_np3('b'),
        ]
    elif has_plut:
        out += [
            'tst r5,#3;beq mlm_prev_done;',
            c('r6', plut) + 'add r6,r4,r6;ldr r6,[r6];',
            call_plut('only'),
        ]
    elif has_np3:
        out += [
            'tst r5,#4;beq mlm_prev_done;',
            c('r7', np3) + 'add r7,r4,r7;ldr r7,[r7];',
            call_np3('only'),
        ]
    out += ['mlm_prev_done:pop {r4-r8,pc};']
    return ''.join(out)


def _store_asm():
    """Pack and store slot[mode]; mark its single WML* record dirty only when changed."""
    return (
        'mlm_store:push {r4-r6,lr};mov r4,r0;mov r5,r1;mov r6,r2;'
        'mov r0,r5;bl mlm_pack;orr r0,r0,#' + str(VALID) + ';'
        f'add r1,r4,#{SLOTS};ldr r2,[r1,r6,lsl #2];cmp r2,r0;beq mlm_st_done;'
        'str r0,[r1,r6,lsl #2];'
        'movs r2,#1;cmp r6,#3;blo mlm_st_mark;'
        'movs r2,#2;cmp r6,#7;blo mlm_st_mark;'
        'movs r2,#4;'
        f'mlm_st_mark:ldr r0,[r4,#{DIRTY_MASK}];orr r0,r0,r2;str r0,[r4,#{DIRTY_MASK}];'
        'mlm_st_done:pop {r4-r6,pc};'
    )


def _persist_asm(cfg_write):
    """Write only dirty WML0/WML1/WML2 records; leave failed bits set for retry."""
    call = lambda tag, ptr: c('r0', tag) + ptr + n(cfg_write)
    return (
        f'mlm_write_cfg:push {{r4-r6,lr}};mov r4,r0;ldr r5,[r4,#{DIRTY_MASK}];cmp r5,#0;beq mlm_wc_done;'
        'tst r5,#1;beq mlm_wc1;'
        + call(TAG_WML0, 'mov r1,r4;')
        + f'cmp r0,#1;bne mlm_wc1;bic r5,r5,#1;str r5,[r4,#{DIRTY_MASK}];'
        + 'mlm_wc1:tst r5,#2;beq mlm_wc2;'
        + call(TAG_WML1, 'add r1,r4,#16;')
        + f'cmp r0,#1;bne mlm_wc2;bic r5,r5,#2;str r5,[r4,#{DIRTY_MASK}];'
        + 'mlm_wc2:tst r5,#4;beq mlm_wc_done;'
        + call(TAG_WML2, 'add r1,r4,#32;')
        + f'cmp r0,#1;bne mlm_wc_done;bic r5,r5,#4;str r5,[r4,#{DIRTY_MASK}];'
        + 'mlm_wc_done:mov r0,r5;pop {r4-r6,pc};'
    )


def _tick_asm(state_offset, get, prop_get, plut, np3, grain, soft, plut_preview, np3_preview, cfg_write):
    busy_guard = f'{c("r0", plut + ST_BUSY)}add r0,r7,r0;ldr r0,[r0];cmp r0,#0;bne mlm_out;' if plut is not None else ''
    return (
        'modelook_tick:push {r3-r11,lr};'
        f'{n(get)}cmp r0,#0;beq mlm_out;mov r7,r0;'
        + c('r0', state_offset)
        + 'add r4,r7,r0;'
        + f'ldr r0,[r4,#{UI_SAVING}];cmp r0,#0;bne mlm_out;'
        + f'ldr r0,[r4,#{ENABLED}];cmp r0,#1;beq mlm_on;'
        + f'movs r0,#{INITIAL_LAST_MODE};str r0,[r4,#{LAST_MODE}];'
        + f'movs r0,#0;str r0,[r4,#{DIRTY_MASK}];b mlm_out;'
        + 'mlm_on:'
        # Boot settle, live-view idle, AF idle, and capture-busy guards.
        + c('r0', MS_CLOCK)
        + 'ldr r0,[r0];'
        + c('r1', BOOT_NUDGE_AFTER_MS)
        + 'cmp r0,r1;blo mlm_out;'
        + c('r0', VG_UI_PHASE)
        + 'ldrb r0,[r0];cmp r0,#1;beq mlm_ph_ok;cmp r0,#2;bne mlm_out;'
        + 'mlm_ph_ok:'
        + c('r0', VG_VIEW_KIND)
        + 'ldrb r0,[r0];cmp r0,#0;bne mlm_out;'
        + c('r0', AF_WORKING)
        + 'ldr r0,[r0];cmp r0,#0;bne mlm_out;'
        + busy_guard
        + c('r0', MODE_KEY)
        + f'{n(prop_get)}cmp r0,#{MODE_COUNT};bhs mlm_out;mov r5,r0;'
        + f'ldr r6,[r4,#{LAST_MODE}];'
        + f'cmp r5,#{AUTO_MODE};beq mlm_auto;'
        + f'cmp r6,#{INITIAL_LAST_MODE};beq mlm_first;'
        + f'cmp r6,#{AUTO_MODE};beq mlm_from_auto;'
        + 'cmp r6,r5;beq mlm_same;'
        # Supported -> supported switch: snapshot old mode, update last_mode, restore or seed new mode.
        + 'mov r0,r4;mov r1,r7;mov r2,r6;bl mlm_store;'
        + f'str r5,[r4,#{LAST_MODE}];'
        + f'add r1,r4,#{SLOTS};ldr r0,[r1,r5,lsl #2];tst r0,#1;beq mlm_switch_seed;'
        + 'mov r1,r0;mov r0,r7;bl mlm_apply;mov r1,r0;mov r0,r7;bl mlm_preview;b mlm_persist;'
        + 'mlm_switch_seed:mov r0,r4;mov r1,r7;mov r2,r5;bl mlm_store;b mlm_persist;'
        # Unchanged supported mode: update RAM snapshot and flush its dirty record only on change.
        + 'mlm_same:mov r0,r4;mov r1,r7;mov r2,r5;bl mlm_store;b mlm_persist;'
        # Entering or staying in AUTO: never store AUTO or let AUTO changes overwrite the prior mode.
        + f'mlm_auto:cmp r6,#{AUTO_MODE};beq mlm_persist;'
        + f'movs r0,#{AUTO_MODE};str r0,[r4,#{LAST_MODE}];'
        + f'cmp r6,#{INITIAL_LAST_MODE};beq mlm_out;'
        + 'b mlm_persist;'
        # Leaving AUTO: never store AUTO, restore the target mode if valid or seed it otherwise.
        + f'mlm_from_auto:str r5,[r4,#{LAST_MODE}];'
        + f'add r1,r4,#{SLOTS};ldr r0,[r1,r5,lsl #2];tst r0,#1;beq mlm_switch_seed;'
        + 'mov r1,r0;mov r0,r7;bl mlm_apply;mov r1,r0;mov r0,r7;bl mlm_preview;b mlm_persist;'
        # First tick after boot settle: adopt the current dial position; preview only changed engines.
        + f'mlm_first:str r5,[r4,#{LAST_MODE}];'
        + f'add r1,r4,#{SLOTS};ldr r0,[r1,r5,lsl #2];tst r0,#1;beq mlm_first_seed;'
        + 'mov r1,r0;mov r0,r7;bl mlm_apply;mov r1,r0;mov r0,r7;bl mlm_preview;b mlm_persist;'
        + 'mlm_first_seed:mov r0,r4;mov r1,r7;mov r2,r5;bl mlm_store;'
        + 'mlm_persist:mov r0,r4;bl mlm_write_cfg;'
        + 'mlm_out:pop {r3-r11,pc};'
        + _store_asm()
        + _pack_asm(plut, np3, grain, soft)
        + _apply_asm(plut, np3, grain, soft)
        + _preview_asm(plut, np3, plut_preview, np3_preview)
        + _persist_asm(cfg_write)
    )


def add(plan):
    """Install the per-mode look-memory tick (runs in the stock IMU task)."""
    control = plan.features.get('mode_look_memory_control')
    if not control:
        raise ValueError('mode-look-memory needs its menu page (the menu framework)')
    if len(TAGS) > MAX_RECORDS:
        raise ValueError('mode-look-memory records exceed WL.CFG capacity')
    base_get = int(plan.features['menu_framework']['functions']['get'], 16) & ~1
    cfg_write = int(plan.features['menu_framework']['functions']['cfg_write'], 16) & ~1
    plut = np3 = grain = soft = None
    plut_preview = np3_preview = 0
    plut_state = plan.features.get('photo_lut_control')
    if plut_state:
        from .photo_lut import ST_SLOT, ST_STRENGTH

        if ST_SLOT != 0:
            raise ValueError('Unexpected Photo LUT slot layout')
        plut = int(plut_state['state_offset']) + ST_SLOT
        if int(plut_state['state_offset']) + ST_STRENGTH != plut + 64:
            raise ValueError('Unexpected Photo LUT strength layout')
        info = plan.features.get('photo_lut')
        if info and info.get('preview'):
            plut_preview = int(info['preview'], 16) & ~1
    np3_state = plan.features.get('cloud_np3_control')
    if np3_state:
        np3 = int(np3_state['state_offset'])
        info = plan.features.get('cloud_np3')
        if info and info.get('core'):
            np3_preview = (int(info['core'], 16) & ~1) + 4
    grain_state = plan.features.get('film_grain_control')
    if grain_state:
        grain = (int(grain_state['state_offset']), int(grain_state['strength_offset']), int(grain_state['nef_offset']))
    soft_state = plan.features.get('soft_focus_control')
    if soft_state:
        soft = (int(soft_state['state_offset']), int(soft_state['level_offset']))
    state_offset = int(control['state_offset'])
    source = _tick_asm(state_offset, base_get, PROP_GET, plut, np3, grain, soft, plut_preview, np3_preview, cfg_write)
    code = plan.alloc(bytes(CODE_BYTES))
    raw = assemble(source, code, CODE_BYTES)
    plan.put(code, raw)
    plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [code]
    plan.features['mode_look_memory'] = dict(
        tick=hex(code | 1),
        hook=hex(code | 1),
        state_offset=state_offset,
        mode_key=hex(MODE_KEY),
        mode_count=MODE_COUNT,
        tags=[hex(tag) for tag in TAGS],
        tags_ascii=['WML0', 'WML1', 'WML2'],
        last_mode_offset=LAST_MODE,
        dirty_mask_offset=DIRTY_MASK,
        ui_saving_offset=UI_SAVING,
        slot_offsets=list(range(SLOTS, SLOTS + 4 * MODE_COUNT, 4)),
        modes=list(MODE_NAMES),
        state_bytes=STATE_BYTES,
        effects=dict(
            photo_lut=plut is not None,
            cloud_np3=np3 is not None,
            film_grain=grain is not None,
            soft_focus=soft is not None,
        ),
        preview=dict(
            photo_lut=hex(plut_preview | 1) if plut_preview else None,
            cloud_np3=hex(np3_preview | 1) if np3_preview else None,
        ),
        scheduler='stock IMU task (boot/UI/AF/busy guarded, dirty-record SD persistence)',
        settings_file='Z30/WL.CFG (tags WML0/WML1/WML2)',
        camera_verified=False,
    )
    return code
