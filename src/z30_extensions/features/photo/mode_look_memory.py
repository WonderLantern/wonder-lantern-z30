# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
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

The IMU hook only starts the worker once when enabled. The worker reads the dial
and services previews and changed records away from the IMU sampling loop.
"""

from ...assembly import assemble, constant as c, invoke as n
from ...host.config import MAX_RECORDS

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
LOCK, DIRTY = 56, 60
TASK, CONFIG, STARTED = 64, 96, 124
STATE_BYTES = 128
FD_OFFSET = 52
LAST_MODE = 48
INITIAL_LAST_MODE = 0xFF
VALID = 1
SLOT_MASK = 0x01FFFFFF
CODE_BYTES = 2048
CAP = 0xC18A6FE8
BOOT_MS = 2000


def try_lock(base, fail):
    return f"""
        add r3,{base},#{LOCK};ldrex r0,[r3];cmp r0,#0;beq lock_free;
        clrex;b {fail};
        lock_free:movs r0,#1;strex r1,r0,[r3];cmp r1,#0;bne {fail};dmb ish;
    """


def unlock(base):
    return f'dmb ish;movs r1,#0;str r1,[{base},#{LOCK}];'


def _scheduler(get, state_offset, tick):
    from .parallel import TASK_BUILD, TASK_START
    from .photo_lut import MS_CLOCK, RTOS_SLEEP

    return f"""
        push {{r4-r6,lr}};{n(get)}cmp r0,#0;beq done;
        {c('r4', state_offset)}add r4,r0,r4;
        ldr r0,[r4,#{STARTED}];cmp r0,#0;bne done;
        ldr r0,[r4];cmp r0,#1;bne done;
        {c('r0', MS_CLOCK)}ldr r0,[r0];cmp r0,#{BOOT_MS};blo done;
        {try_lock('r4', 'done')}
        ldr r0,[r4,#{STARTED}];cmp r0,#0;bne release;
        ldr r0,[r4];cmp r0,#1;bne release;
        movs r0,#1;str r0,[r4,#{STARTED}];
        add r5,r4,#{TASK};add r6,r4,#{CONFIG};
        str r0,[r6];movs r0,#50;str r0,[r6,#4];movw r0,#16384;str r0,[r6,#8];
        {c('r0', int.from_bytes(b'WL-M', 'little'))}str r0,[r6,#16];movw r0,#0x4d4c;str r0,[r6,#20];
        mov r0,r5;adr.w r1,worker;adds r1,#1;mov r2,r6;{n(TASK_BUILD)}
        cmp r0,#0;bne failed;ldr r0,[r5];cmp r0,#0;ble failed;
        mov r0,r5;{n(TASK_START)}cmp r0,#0;bne failed;
        movs r0,#2;b status;
        failed:movs r0,#3;
        status:str r0,[r4,#{STARTED}];
        release:{unlock('r4')}
        done:pop {{r4-r6,pc}};
        worker:movs r0,#100;{n(RTOS_SLEEP)}{n(tick)}b worker;
    """


def _pack_asm(plut, np3, grain, soft):
    out = ['mlm_pack:mov r2,r0;movs r3,#0;']
    if plut is not None:
        out += [
            c('r1', plut) + 'add r1,r2,r1;',
            'ldr r0,[r1,#0];and r0,r0,#31;lsls r0,r0,#1;orrs r3,r3,r0;',
            'ldr r0,[r1,#64];and r0,r0,#3;lsls r0,r0,#6;orrs r3,r3,r0;',
        ]
    if np3 is not None:
        out += [c('r1', np3) + 'add r1,r2,r1;', 'ldr r0,[r1,#0];and r0,r0,#31;lsls r0,r0,#8;orrs r3,r3,r0;']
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
    if plut is not None and np3 is not None:
        out += ['tst r3,#62;it ne;bicne r3,r3,#0x1f00;']  # as in color_mode.restore, LUT wins a tie
    out += ['mov r0,r3;bx lr;']
    return ''.join(out)


def _apply_asm(plut, np3, grain, soft):
    """Unpack a saved word into the installed effect states; returns changed pointer bits.

    r0 = menu state base, r1 = packed word; result bits: 1 LUT slot, 2 LUT strength,
    4 Cloud Color slot. Grain and soft focus have no live-view preview.
    """

    def clamp(shift, width, maximum, label):
        return f'ubfx r1,r5,#{shift},#{width};cmp r1,#{maximum};bls mlm_ap_{label}_ok;movs r1,#0;mlm_ap_{label}_ok:'

    def compare(offset, label, bit):
        return (
            f'ldr r0,[r7,#{offset}];cmp r0,r1;beq mlm_ap_{label}_same;'
            f'orr r6,r6,#{bit};mlm_ap_{label}_same:str r1,[r7,#{offset}];'
        )

    out = ['mlm_apply:push {r4-r7,lr};mov r4,r0;mov r5,r1;movs r6,#0;']
    if plut is not None:
        out += [
            c('r7', plut) + 'add r7,r4,r7;',
            clamp(1, 5, 16, 'plut') + compare(0, 'plut', 1),
            clamp(6, 2, 3, 'pstr') + compare(64, 'pstr', 2),
        ]
    if plut is not None and np3 is not None:
        out += ['ldr r0,[r7];cmp r0,#0;it ne;bicne r5,r5,#0x1f00;']
    if np3 is not None:
        out += [c('r7', np3) + 'add r7,r4,r7;', clamp(8, 5, 16, 'np3') + compare(0, 'np3', 4)]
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
    out += ['mov r0,r6;pop {r4-r7,pc};']
    return ''.join(out)


def _preview_asm(plut, np3, plut_preview, np3_preview):
    """Trigger Photo LUT / Cloud Color live-view preview for changed pointer fields.

    r0 = menu state base, r1 = changed bits (1 LUT slot, 2 strength, 4 NP3 slot).
    Passes flags=0 (task context: allows on-demand slot scan right after boot) and
    orders a cleared (slot==0) preview ahead of an active (slot!=0) one so turning
    Cloud Color OFF does not clobber a newly restored Photo LUT preview.
    """
    from .color_mode import ACTIVE, PREVIOUS

    # Clear the departing engine first. A failed load must also clear its
    # stale MIPU buffer via the normal OFF path before reporting stock.
    out = ['mlm_preview:push {r4-r8,lr};mov r4,r0;mov r5,r1;']
    engines = [('lut', plut, plut_preview, 3), ('cloud', np3, np3_preview, 4)]
    for active in (False, True):
        for name, offset, preview, mask in engines:
            if offset is None or not preview:
                continue
            end = f'mlm_{name}_{int(active)}'
            skip = 'beq' if active else 'bne'
            out += [
                f'tst r5,#{mask};beq {end};',
                c('r6', offset) + 'add r6,r4,r6;ldr r1,[r6];',
                f'cmp r1,#0;{skip} {end};mov r0,r6;movs r2,#0;' + n(preview),
            ]
            if active:
                out += [
                    f'cmp r0,#0;bne {end};movs r1,#0;str r1,[r6];dmb ish;mov r0,r6;movs r2,#0;',
                    n(preview),
                ]
            out += [end + ':']
    if plut is not None and np3 is not None:
        out += [
            c('r6', np3) + 'add r6,r4,r6;ldr r1,[r6];',
            c('r2', plut) + 'ldr r0,[r4,r2];cmp r1,#0;it ne;addne r0,r1,#16;',
            f'ldr r1,[r6,#{ACTIVE}];cmp r0,r1;beq mlm_prev_done;',
            f'str r1,[r6,#{PREVIOUS}];str r0,[r6,#{ACTIVE}];dmb ish;',
        ]
    out += ['mlm_prev_done:pop {r4-r8,pc};']
    return ''.join(out)


def _store_asm(plut, np3, grain, soft):
    # A smaller build can update its own effects without erasing the rest
    # of a valid snapshot saved by a larger build on the same card.
    keep = sum(
        mask for effect, mask in ((plut, 0xFE), (np3, 0x1F00), (grain, 0x1FE000), (soft, 0x1E00000)) if effect is None
    )
    merge = (
        f"""tst r1,#{VALID};beq merged;{c('r2', keep)}
        ands r2,r1;orrs r0,r2;merged:"""
        if keep
        else ''
    )
    return f"""
        mlm_store:push {{r4-r6,lr}};mov r4,r0;mov r6,r2;mov r0,r1;bl mlm_pack;orr r0,r0,#{VALID};
        adds r6,#1;ldr r1,[r4,r6,lsl #2];{merge}cmp r0,r1;beq mlm_stored;
        str r0,[r4,r6,lsl #2];lsrs r6,r6,#2;movs r1,#1;lsls r1,r1,r6;
        ldr r0,[r4,#{DIRTY}];orrs r0,r1;str r0,[r4,#{DIRTY}];
        mlm_stored:pop {{r4-r6,pc}};
    """


def _persist_asm(cfg_write):
    # A failed write (including cfg_write contention) retains its dirty bit.
    return ''.join(
        f"""
        ldr r0,[r4,#{DIRTY}];tst r0,#{1 << i};beq mlm_next_{i};
        {c('r0', tag)}add r1,r4,#{16 * i};{n(cfg_write)}
        cmp r0,#1;bne mlm_unlock;ldr r0,[r4,#{DIRTY}];bic r0,r0,#{1 << i};str r0,[r4,#{DIRTY}];
        mlm_next_{i}:
    """
        for i, tag in enumerate(TAGS)
    )


def _tick_asm(state_offset, get, prop_get, plut, np3, grain, soft, plut_preview, np3_preview, cfg_write):
    from .photo_lut import AF_WORKING, MS_CLOCK, ST_BUSY, VG_UI_PHASE, VG_VIEW_KIND
    from .photo_lut_ui import PENDING as lut_pending
    from .cloud_np3_ui import PENDING as cloud_pending

    guard = ''.join(
        c('r0', offset + field) + 'ldr r0,[r7,r0];cmp r0,#0;bne mlm_unlock;'
        for offset, field in ((plut, ST_BUSY), (plut, lut_pending), (np3, cloud_pending))
        if offset is not None
    )
    return f"""
        modelook_tick:push {{r4-r8,lr}};
        {n(get)}cmp r0,#0;beq mlm_out;mov r7,r0;
        {c('r0', state_offset)}add r4,r7,r0;
        {try_lock('r4', 'mlm_out')}
        ldr r0,[r4,#{ENABLED}];cmp r0,#1;beq mlm_on;
        movs r0,#{INITIAL_LAST_MODE};str r0,[r4,#{LAST_MODE}];b mlm_unlock;
        mlm_on:
        {c('r0', MS_CLOCK)}ldr r0,[r0];cmp r0,#{BOOT_MS};blo mlm_unlock;
        {c('r0', VG_UI_PHASE)}ldrb r0,[r0];subs r0,#1;cmp r0,#1;bhi mlm_unlock;
        {c('r0', VG_VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne mlm_unlock;
        {c('r0', AF_WORKING)}ldr r0,[r0];cmp r0,#0;bne mlm_unlock;
        {c('r0', CAP)}ldrb r1,[r0,#1];ldrh r2,[r0,#8];orrs r1,r2;bne mlm_unlock;
        {guard}
        {c('r0', MODE_KEY)}{n(prop_get)}cmp r0,#{MODE_COUNT};bhs mlm_unlock;mov r5,r0;
        ldr r6,[r4,#{LAST_MODE}];str r5,[r4,#{LAST_MODE}];
        cmp r5,#{AUTO_MODE};beq mlm_persist;
        cmp r6,r5;beq mlm_seed;
        cmp r6,#{INITIAL_LAST_MODE};beq mlm_switch;cmp r6,#{AUTO_MODE};beq mlm_switch;
        mov r0,r4;mov r1,r7;mov r2,r6;bl mlm_store;
        mlm_switch:add r1,r4,#{SLOTS};ldr r1,[r1,r5,lsl #2];tst r1,#1;beq mlm_seed;
        mov r0,r7;bl mlm_apply;mov r1,r0;mov r0,r7;bl mlm_preview;b mlm_persist;
        mlm_seed:mov r0,r4;mov r1,r7;mov r2,r5;bl mlm_store;
        mlm_persist:{_persist_asm(cfg_write)}
        mlm_unlock:{unlock('r4')}
        mlm_out:pop {{r4-r8,pc}};
        {_store_asm(plut, np3, grain, soft)}
        {_pack_asm(plut, np3, grain, soft)}
        {_apply_asm(plut, np3, grain, soft)}
        {_preview_asm(plut, np3, plut_preview, np3_preview)}
    """


def add(plan):
    """Install the per-mode look-memory worker and its lazy starter."""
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
    scheduler = plan.alloc(bytes(256))
    plan.put(scheduler, assemble(_scheduler(base_get, state_offset, code), scheduler, 256))
    plan.imu_extras = list(getattr(plan, 'imu_extras', ())) + [scheduler]
    plan.features['mode_look_memory'] = dict(
        tick=hex(code | 1),
        hook=hex(scheduler | 1),
        state_offset=state_offset,
        mode_key=hex(MODE_KEY),
        mode_count=MODE_COUNT,
        tags=[hex(tag) for tag in TAGS],
        tags_ascii=['WML0', 'WML1', 'WML2'],
        last_mode_offset=LAST_MODE,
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
        scheduler='WL-MLM worker, 100 ms, changed records only',
        settings_file='Z30/WL.CFG (tags WML0/WML1/WML2)',
        camera_verified=False,
    )
    return code
