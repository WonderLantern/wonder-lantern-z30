# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Network priority (v96, 2026-11-29): Default / High / Aggressive, saved to WL-NETPR.CFG;
applied by the IMU-task tick of features/connect/net_priority.py.

The stored value is the row (a fresh state, 0, is Default = stock). The page is always a
root row (menu/framework.py CATEGORIES 'net'). Its text slots are a block above 255
(menu/slots.py HIGH_BLOCKS), loaded with movw.
"""
import struct
from ...assembly import constant as c, invoke as n, assemble
from ..menu.ui import list_top
from ..menu.slots import BLOCKS, shared_choice_multi

PAGE_INDEX = 980   # 978 Enhanced AF-C, 979 focus limit
LABELS = ('Default', 'High', 'Aggressive')
ROWS = len(LABELS)
DEFAULT = 0
TITLE_SLOT, LABEL_SLOT, MARK_SLOT = shared_choice_multi('netpr')
ROOT_SLOT, CURRENT_SLOT = BLOCKS['netpr_root'][0], BLOCKS['netpr_value'][0]
MAGIC = 0x3150454E  # NEP1
TITLE = 'Network priority'
APPLIED = 12        # state word: the level the tick applied last, + 1 (0: never)
LAST_WINDOW = 16    # state word: the 2 s window the tick ran in last
SIZES = dict(netpr_get=96, netpr_choice=96, netpr_labels=384, netpr_page_labels=448, netpr_open=160,
             netpr_action=320, netpr_save=640, netpr_restore=640, netpr_close=128)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    strings = {k: resources.alloc(v) for k, v in dict(title=TITLE, empty='', mark='*').items()}
    labels = plan.alloc(struct.pack(f'<{ROWS}I', *(resources.alloc(s) for s in LABELS)))
    path = plan.alloc(b'A:\\WL-NETPR.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(f, path, state_get='netpr_get', close='netpr_close',
        magic=MAGIC, enabled_offset=8, selected_offset=0, fd_offset=4,
        enabled_max=0, selected_max=ROWS - 1, load_sound=False)
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'netpr_save'), ('restore_settings', 'netpr_restore'),
        ('settings_close', 'netpr_close'))}
    codes['netpr_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    # The saved row, restored on first use from any task (the IMU tick asks); Default without state.
    codes['netpr_choice'] = f'''push {{r4,lr}};{call('ensure')}
        {call('netpr_get')}movs r4,#{DEFAULT};cmp r0,#0;beq done;
        ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#{DEFAULT};
        done:mov r0,r4;pop {{r4,pc}};'''
    codes['netpr_labels'] = f'''push {{r4-r5,lr}};
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('netpr_get')}movs r4,#0;cmp r0,#0;beq ready;ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:{c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r5,pc}};'''
    codes['netpr_page_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}{c('r1',TITLE_SLOT)};movs r2,#0;{call('text')}
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('netpr_get')}movs r4,#0;cmp r0,#0;beq ready;ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:movs r5,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r5,lsl #2];{c('r1',LABEL_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        {c('r0',strings['empty'])}cmp r5,r4;bne put;{c('r0',strings['mark'])}
        put:{c('r1',MARK_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['netpr_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        {call('netpr_page_labels')}movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1',page_offset)}add r0,r0,r1;
        NETPR_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['netpr_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        {call('netpr_get')}cmp r0,#0;beq done;str r5,[r0];dmb ish;
        {call('netpr_save')}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    plan.netpr_choice = f['netpr_choice']
    plan.netpr_get = f['netpr_get']
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + 24, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['netpr_open'] = extension['codes']['netpr_open'].replace('NETPR_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['net_priority_control'] = dict(
        default='Default (stock)', page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], settings_file='WL-NETPR.CFG',
        selections={'0': 'Default (stock 30..36)', '1': 'High (26..30)', '2': 'Aggressive (25..29)'},
        choice=hex(f['netpr_choice'] | 1), functions={k: hex(f[k] | 1) for k in SIZES})
