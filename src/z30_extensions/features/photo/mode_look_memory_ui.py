# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Mode look memory page: OFF / ON (OFF by default), a row of the Image effects category.

The page only owns its state block; the compact per-mode snapshots in the same
block are saved to Z30/WL.CFG by the three WML0/WML1/WML2 records and restored
when the menu framework creates its state block. The runtime tick
(photo/mode_look_memory.py) switches looks in a dedicated task.
"""

from ...assembly import constant as c, invoke as n
from ..menu.layout import RESULT
from ..menu.page import ListPage, Pick, own_slots
from . import mode_look_memory as mlm

PAGE_INDEX = 1003  # 955..1002 are all taken (1000 facev2, 1001 birdv1, 1002 tonemode)
LABELS = ('OFF', 'ON')
STATE_BYTES = mlm.STATE_BYTES
PAGE = ListPage(
    'modelook',
    PAGE_INDEX,
    'Mode look memory',
    [Pick('Mode look memory', LABELS)],
    direct=True,
    slots=own_slots('modelook'),
    state_bytes=STATE_BYTES,
)
SAVE_SIZE, RESTORE_SIZE = 384, 512


def save_source(get, cfg_write):
    call_get, call_write = n(get), n(cfg_write)
    # Publish the enable bit only after both other records were saved.
    return f"""
        push {{r4,lr}};{call_get}movs r4,r0;beq failed;
        {c('r0', mlm.TAG_WML1)}add r1,r4,#16;{call_write}cmp r0,#1;bne failed;
        {c('r0', mlm.TAG_WML2)}add r1,r4,#32;{call_write}cmp r0,#1;bne failed;
        {c('r0', mlm.TAG_WML0)}mov r1,r4;{call_write}pop {{r4,pc}};
        failed:movs r0,#0;pop {{r4,pc}};
    """


def sync_source(get):
    """Merge a user edit into its existing WML record in the same cfg_write.

    Input: tag, staged words, config buffer, record count. Return the lock,
    RAM slot and new word to publish only after a successful write and close.
    When the worker hasn't seen the new dial position yet, live settings
    already contain the edit. Invalidate its previous-mode association
    under the lock, even for a new slot or AUTO. The next tick will load
    the destination (or seed it) without saving these values to the old slot.
    """
    from ...host.config import HEADER_BYTES, RECORD_BYTES
    from . import color_mode, film_grain_ui, soft_focus_ui

    return f"""
        push {{r4-r10,lr}};mov r4,r0;mov r5,r1;mov r6,r2;mov r7,r3;
        {c('r0', color_mode.TAG)}cmp r4,r0;beq edit;
        {c('r0', film_grain_ui.MAGIC)}cmp r4,r0;beq edit;
        {c('r0', soft_focus_ui.MAGIC)}cmp r4,r0;bne skip;
        edit:{n(get)}movs r8,r0;beq skip;ldr r0,[r8];cmp r0,#1;bne skip;
        {mlm.try_lock('r8', 'skip')}
        {c('r0', mlm.MODE_KEY)}{n(mlm.PROP_GET)}
        ldr r1,[r8,#{mlm.LAST_MODE}];cmp r0,r1;beq current;
        movs r1,#{mlm.INITIAL_LAST_MODE};str r1,[r8,#{mlm.LAST_MODE}];
        current:
        cmp r0,#{mlm.MODE_COUNT};bhs release;cmp r0,#{mlm.AUTO_MODE};beq release;
        adds r0,#1;add r9,r8,r0,lsl #2;ldr r10,[r9];tst r10,#1;beq release;
        and r1,r0,#3;lsrs r0,r0,#2;{c('r2', mlm.TAG_WML0)}add r2,r2,r0,lsl #24;
        adds r6,#{HEADER_BYTES};
        scan:cmp r7,#0;beq release;ldr r0,[r6];cmp r0,r2;beq found;
        adds r6,#{RECORD_BYTES};subs r7,#1;b scan;
        found:add r7,r6,#20;adds r6,#4;add r6,r6,r1,lsl #2;
        ldr r0,[r5];ldr r1,[r5,#4];
        {c('r2', color_mode.TAG)}cmp r4,r2;bne grain;
        bfc r10,#1,#12;cmp r0,#{color_mode.LUT};bne cloud;
        bfi r10,r1,#1,#5;b strength;
        cloud:cmp r0,#{color_mode.CLOUD};bne strength;ldr r1,[r5,#8];bfi r10,r1,#8,#5;
        strength:ldr r0,[r5,#12];bfi r10,r0,#6,#2;b update;
        grain:{c('r2', film_grain_ui.MAGIC)}cmp r4,r2;bne soft;
        bfi r10,r1,#13,#4;bfi r10,r0,#17,#3;lsrs r0,#8;bfi r10,r0,#20,#1;b update;
        soft:bfi r10,r1,#21,#2;bfi r10,r0,#23,#2;
        update:ldr r0,[r6];str r10,[r6];
        ldr r2,[r7];eor r2,r2,r0;eor r2,r2,r10;str r2,[r7];
        add r0,r8,#{mlm.LOCK};mov r1,r9;mov r2,r10;pop {{r4-r10,pc}};
        release:{mlm.unlock('r8')}
        skip:movs r0,#0;pop {{r4-r10,pc}};
    """


def restore_source(get, cfg_read):
    call_get, call_read = n(get), n(cfg_read)
    return (
        'push {r4-r8,lr};' + call_get + 'cmp r0,#0;beq mlm_rest_done;mov r4,r0;'
        'movs r0,#0;mov r1,r4;movs r2,#12;mlm_rest_zero:str r0,[r1],#4;subs r2,#1;bne mlm_rest_zero;'
        + f'movs r0,#{mlm.INITIAL_LAST_MODE};str r0,[r4,#{mlm.LAST_MODE}];'
        + c('r0', mlm.TAG_WML0)
        + 'mov r1,r4;'
        + call_read
        + c('r0', mlm.TAG_WML1)
        + 'add r1,r4,#16;'
        + call_read
        + c('r0', mlm.TAG_WML2)
        + 'add r1,r4,#32;'
        + call_read
        + 'ldr r0,[r4];and r0,r0,#1;str r0,[r4];'
        + 'add r1,r4,#4;movs r2,#11;'
        + c('r3', mlm.SLOT_MASK)
        + 'mlm_rest_mask:ldr r0,[r1];and r0,r0,r3;str r0,[r1],#4;subs r2,#1;bne mlm_rest_mask;'
        + 'mlm_rest_done:movs r0,#0;pop {r4-r8,pc};'
    )


def prepare(plan, f, resources, allocation_size):
    sizes = PAGE.reserve(
        plan, f, extra={'modelook_save': SAVE_SIZE, 'modelook_restore': RESTORE_SIZE, 'modelook_sync': 384}
    )
    call = lambda name: n(f[name])
    store = f'{mlm.try_lock("r6", "busy")}ldr r7,[r6];str r4,[r6];'
    write = f"""
        {call('modelook_save')}movs r8,r0;cmp r8,#1;beq saved;
        str r7,[r6];b release;
        saved:movs r0,#0;str r0,[r6,#{mlm.DIRTY}];movs r0,#{mlm.INITIAL_LAST_MODE};str r0,[r6,#{mlm.LAST_MODE}];
        release:{mlm.unlock('r6')}b report;
        busy:movs r8,#0;
        report:{call('get')}cmp r0,#0;beq result;movs r1,#0;cmp r8,#1;it ne;movne r1,#8;
        str r1,[r0,#{RESULT}];result:mov r0,r8;
    """
    page = PAGE.prepare(plan, f, resources, allocation_size, sizes=sizes, rows={0: dict(store=store)}, write=write)
    page['codes']['modelook_sync'] = sync_source(f['modelook_get'])
    page['fd_offset'] = mlm.FD_OFFSET
    page['codes']['modelook_save'] = save_source(f['modelook_get'], f['cfg_write'])
    page['codes']['modelook_restore'] = restore_source(f['modelook_get'], f['cfg_read'])
    return page


def finish(plan, f, extension, identifiers):
    plan.features['mode_look_memory_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers),
        default=LABELS[0],
        settings_file='Z30/WL.CFG (tags WML0/WML1/WML2)',
        tags=[hex(tag) for tag in mlm.TAGS],
        selections=dict(enumerate(LABELS)),
        mode_count=mlm.MODE_COUNT,
        camera_verified=False,
    )
