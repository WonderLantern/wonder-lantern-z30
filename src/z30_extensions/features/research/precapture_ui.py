# SPDX-License-Identifier: MIT
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Volatile Z30 JPEG controller. The queue is pinned in the card tail."""
import struct
from ...assembly import assemble, constant as c, invoke
from ..menu.slots import page_slots

PAGE_INDEX = 960
ROWS = 4
TITLE_SLOT, ROOT_SLOT, LABEL_SLOT, MARK_SLOT, CURRENT_SLOT = page_slots('video', ROWS)
PROFILES = ('Off', 'Measure only', 'Pre-capture 5 frames', 'Pre-capture 3 frames')
STATUS = ('Off', 'Measure', 'Armed', 'Fault - restart', 'Working', 'Set silent',
          'Set JPEG or RAW', 'Set H or H+', 'Low memory', 'Not ready', 'Slow shutter')
SIZES = dict(bitrate_labels=640, bitrate_open=160, bitrate_action=160, bitrate_restore=8)


def prepare(plan, f, resources, allocation_size):
    p = plan.features['jpeg_controller']
    q, api = p['state'], p['functions']
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    title, star = resources.alloc('Pre-capture'), resources.alloc('*')
    labels = plan.alloc(struct.pack(f'<{ROWS}I', *(resources.alloc(s) for s in PROFILES)))
    statuses = plan.alloc(struct.pack(f'<{len(STATUS)}I', *(resources.alloc(s) for s in STATUS)))
    empty = resources.alloc('')
    rate = plan.alloc(b'00.0 fps\0')
    text = invoke(f['text'])
    codes = dict(bitrate_restore='movs r0,#0;bx lr;')
    codes['bitrate_labels'] = f'''
        push {{r4-r6,lr}};
        {c('r0',title)}movs r1,#{TITLE_SLOT};movs r2,#0;{text}
        {c('r0',title)}movs r1,#{ROOT_SLOT};movs r2,#0;{text}
        movs r5,#0;
      rows:
        {c('r0',labels)}ldr r0,[r0,r5,lsl #2];add r1,r5,#{LABEL_SLOT};movs r2,#0;{text}
        {c('r0',empty)}add r1,r5,#{MARK_SLOT};movs r2,#0;{text}
        adds r5,#1;cmp r5,#{ROWS};blo rows;
        {c('r0',q)}{invoke(api['pc_status'])}mov r4,r0;
        {c('r0',statuses)}ldr r0,[r0,r4,lsl #2];movs r1,#{CURRENT_SLOT};movs r2,#0;{text}
        {c('r0',q)}{invoke(api['pc_row'])}cmp r0,#0;beq done;add r6,r0,#{MARK_SLOT};
        {c('r0',star)}mov r1,r6;movs r2,#0;{text}
        {c('r0',q)}{invoke(api['pc_rate'])}cmp r0,#0;beq done;
        {c('r1',rate)}movs r2,#48;
      tens:
        cmp r0,#100;blo ones;subs r0,#100;adds r2,#1;b tens;
      ones:
        strb r2,[r1];movs r2,#48;
      digit:
        cmp r0,#10;blo output;subs r0,#10;adds r2,#1;b digit;
      output:
        strb r2,[r1,#1];adds r0,#48;strb r0,[r1,#3];mov r0,r1;
        mov r1,r6;
        movs r2,#0;{invoke(f['text_ascii'])}
      done:
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['bitrate_open'] = f'''
        push {{r4,lr}};{invoke(f['ensure'])}cmp r0,#0;beq done;
        {invoke(f['bitrate_labels'])}
        movs r0,#2;movw r1,#{PAGE_INDEX};{invoke(0x1045F732)}
        {invoke(f['get'])}{c('r1',allocation_size)}add r0,r0,r1;
        PRE_IDS;ldr r1,[r1];{invoke(0x1045D54C)}
      done:
        movs r0,#0;pop {{r4,pc}};'''
    codes['bitrate_action'] = f'''
        push {{r4,lr}};ldrh r1,[r0,#22];ldrh r0,[r0,#24];add r1,r0;
        cmp r1,#{ROWS-1};bhi done;{c('r0',q)}{c('r2',p['media'])}
        {c('r3',plan.features['jpeg_callback'])}{invoke(api['pc_select'])}
        {invoke(f['bitrate_labels'])}movs r0,#2;movw r1,#955;{invoke(0x1045F732)}
      done:
        movs r0,#0;pop {{r4,pc}};'''
    return dict(page_offset=allocation_size, state_offset=allocation_size+44,
                allocation_size=allocation_size+52, default=0, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source.replace('PRE_IDS;', c('r1', ids)), f[name], SIZES[name]))
    plan.features['jpeg_menu'] = {k: f[k] for k in SIZES}
