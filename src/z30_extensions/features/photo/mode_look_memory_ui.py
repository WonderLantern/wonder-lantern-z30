# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Mode look memory page: OFF / ON (OFF by default), a row of the Image effects category.

The page only owns its state block; the compact per-mode snapshots in the same
block are saved to Z30/WL.CFG by the three WML0/WML1/WML2 records and restored
when the menu framework creates its state block. The runtime tick
(photo/mode_look_memory.py) does the switching in the stock IMU task.
"""

from ...assembly import constant as c, invoke as n
from ..menu.layout import RESULT
from ..menu.page import ListPage, Pick, own_slots
from . import mode_look_memory as mlm

PAGE_INDEX = 1003  # 955..1002 are all taken (1000 facev2, 1001 birdv1, 1002 tonemode)
LABELS = ('OFF', 'ON')
STATE_BYTES = mlm.STATE_BYTES
_PICK_STORE = f'ldr r7,[r6,#{mlm.ENABLED}];movs r0,#1;str r0,[r6,#{mlm.UI_SAVING}];dmb ish;str r4,[r6,#{mlm.ENABLED}];'
PAGE = ListPage(
    'modelook',
    PAGE_INDEX,
    'Mode look memory',
    [Pick('Mode look memory', LABELS, store=_PICK_STORE)],
    direct=True,
    slots=own_slots('modelook'),
    state_bytes=STATE_BYTES,
)
SAVE_SIZE, RESTORE_SIZE = 512, 512


def save_source(get, cfg_write, menu_get=None):
    call_get, call_write = n(get), n(cfg_write)
    report_result = (
        ''
        if menu_get is None
        else (
            n(menu_get)
            + 'cmp r0,#0;beq mlm_save_ret;movs r1,#0;cmp r5,#1;it ne;movne r1,#8;'
            + f'str r1,[r0,#{RESULT}];mlm_save_ret:'
        )
    )
    return (
        'push {r4-r8,lr};movs r5,#0;'
        + call_get
        + 'cmp r0,#0;beq mlm_save_report;mov r4,r0;movs r5,#1;'
        + c('r0', mlm.TAG_WML0)
        + 'mov r1,r4;'
        + call_write
        + f'cmp r0,#1;bne mlm_save_f0;ldr r1,[r4,#{mlm.DIRTY_MASK}];bic r1,r1,#1;str r1,[r4,#{mlm.DIRTY_MASK}];b mlm_save_w1;'
        + 'mlm_save_f0:movs r5,#0;mlm_save_w1:'
        + c('r0', mlm.TAG_WML1)
        + 'add r1,r4,#16;'
        + call_write
        + f'cmp r0,#1;bne mlm_save_f1;ldr r1,[r4,#{mlm.DIRTY_MASK}];bic r1,r1,#2;str r1,[r4,#{mlm.DIRTY_MASK}];b mlm_save_w2;'
        + 'mlm_save_f1:movs r5,#0;mlm_save_w2:'
        + c('r0', mlm.TAG_WML2)
        + 'add r1,r4,#32;'
        + call_write
        + f'cmp r0,#1;bne mlm_save_f2;ldr r1,[r4,#{mlm.DIRTY_MASK}];bic r1,r1,#4;str r1,[r4,#{mlm.DIRTY_MASK}];b mlm_save_report;'
        + 'mlm_save_f2:movs r5,#0;'
        + 'mlm_save_report:'
        + report_result
        + 'mov r0,r5;pop {r4-r8,pc};'
    )


def restore_source(get, cfg_read):
    call_get, call_read = n(get), n(cfg_read)
    return (
        'push {r4-r8,lr};' + call_get + 'cmp r0,#0;beq mlm_rest_done;mov r4,r0;'
        'movs r0,#0;mov r1,r4;movs r2,#12;mlm_rest_zero:str r0,[r1],#4;subs r2,#1;bne mlm_rest_zero;'
        + f'movs r0,#{mlm.INITIAL_LAST_MODE};str r0,[r4,#{mlm.LAST_MODE}];'
        + f'movs r0,#0;str r0,[r4,#{mlm.DIRTY_MASK}];str r0,[r4,#{mlm.UI_SAVING}];'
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
    sizes = PAGE.reserve(plan, f, extra={'modelook_save': SAVE_SIZE, 'modelook_restore': RESTORE_SIZE})
    call = lambda name: n(f[name])
    write = (
        call('modelook_save')
        + f'cmp r0,#1;it ne;strne r7,[r6,#{mlm.ENABLED}];'
        + f'movs r1,#0;dmb ish;str r1,[r6,#{mlm.UI_SAVING}];dmb ish;'
    )
    page = PAGE.prepare(plan, f, resources, allocation_size, sizes=sizes, write=write)
    page['fd_offset'] = mlm.FD_OFFSET
    page['codes']['modelook_save'] = save_source(f['modelook_get'], f['cfg_write'], menu_get=f['get'])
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
