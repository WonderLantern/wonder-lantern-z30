# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Native Free Wi-Fi STA toggle menu page embedded directly in WL.PATCH.

Reads A:\\Z30\\LINUX\\WIFI.CONF and drives the stock RTOS CAM_WIFI* IPC stack
directly without requiring Nikon Wireless Transmitter Utility or SD Modules.
"""
import struct
from ...assembly import constant as c, invoke as n, assemble
from ..menu.slots import BLOCKS
from . import free_wifi_payload as payload

PAGE_INDEX = 976
ROWS = 2
STATE_BYTES = 64  # u32 state, u32 last_err, char text[56]

BASE_SLOT = BLOCKS['freewifi'][0]
TITLE_SLOT = BASE_SLOT
ROOT_SLOT = BASE_SLOT + 1
TOGGLE_SLOT = BASE_SLOT + 2
LABEL_SLOT = TOGGLE_SLOT
STATUS_LABEL_SLOT = BASE_SLOT + 3
CURRENT_SLOT = BASE_SLOT + 4
EMPTY_SLOT = BASE_SLOT + 5
MARK_SLOT = EMPTY_SLOT

SIZES = dict(
    freewifi_get=96,
    freewifi_labels=384,
    freewifi_open=160,
    freewifi_action=256,
)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    payload_addr = plan.alloc(payload.CODE)
    page_offset = allocation_size
    state_offset = allocation_size + 44

    strings = {
        k: resources.alloc(v)
        for k, v in dict(
            title='Free Wi-Fi',
            toggle='Toggle Wi-Fi',
            status='Status',
            off='OFF',
            empty='',
        ).items()
    }
    call = lambda name: n(f[name])
    codes = {}
    codes['freewifi_get'] = f'''
        push {{r4,lr}}; {call('get')} cmp r0,#0; beq done;
        {c('r1', state_offset)} add r0,r0,r1;
        done: pop {{r4,pc}};
    '''
    codes['freewifi_labels'] = f'''
        push {{r4-r6,lr}};
        {c('r0', strings['title'])} movs r1,#{TITLE_SLOT}; movs r2,#0; {call('text')}
        {c('r0', strings['title'])} movs r1,#{ROOT_SLOT}; movs r2,#0; {call('text')}
        {c('r0', strings['toggle'])} movs r1,#{TOGGLE_SLOT}; movs r2,#0; {call('text')}
        {c('r0', strings['status'])} movs r1,#{STATUS_LABEL_SLOT}; movs r2,#0; {call('text')}
        {c('r0', strings['empty'])} movs r1,#{EMPTY_SLOT}; movs r2,#0; {call('text')}
        {call('freewifi_get')} mov r4,r0;
        cmp r4,#0; beq show_off;
        ldrb r0,[r4,#8]; cmp r0,#0; beq show_off;
        add r0,r4,#8; movs r1,#{CURRENT_SLOT}; movs r2,#0; {call('text_ascii')}
        b done;
        show_off:
        {c('r0', strings['off'])} movs r1,#{CURRENT_SLOT}; movs r2,#0; {call('text')}
        done: movs r0,#0; pop {{r4-r6,pc}};
    '''
    codes['freewifi_open'] = f'''
        push {{r4,lr}}; {call('ensure')} cmp r0,#0; beq done;
        {call('labels')} movs r0,#2; {c('r1', PAGE_INDEX)} {n(0x1045F732)}
        done: movs r0,#0; pop {{r4,pc}};
    '''
    codes['freewifi_action'] = f'''
        push {{r4,lr}}; mov r4,r0;
        ldrh r1,[r4,#22]; ldrh r2,[r4,#24]; adds r1,r1,r2;
        cmp r1,#0; bne redraw;
        {call('freewifi_get')} cmp r0,#0; beq redraw;
        {n(payload_addr)}
        redraw: mov r0,r4; {call('render')}
        {c('r0', 0x10453AC3)} movs r1,#3; movs r2,#7; {n(0x10453FAC)}
        movs r0,#0; pop {{r4,pc}};
    '''
    return dict(
        page_offset=page_offset,
        state_offset=state_offset,
        allocation_size=state_offset + STATE_BYTES,
        payload_addr=payload_addr,
        codes=codes,
    )


def finish(plan, f, extension, identifiers):
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['free_wifi'] = dict(
        page_index=PAGE_INDEX,
        page_offset=extension['page_offset'],
        state_offset=extension['state_offset'],
        payload_address=hex(extension['payload_addr'] | 1),
        payload_sha256=payload.SHA256,
        config_file='A:\\Z30\\LINUX\\WIFI.CONF',
        functions={k: hex(f[k] | 1) for k in SIZES},
        controls=list(identifiers),
    )
