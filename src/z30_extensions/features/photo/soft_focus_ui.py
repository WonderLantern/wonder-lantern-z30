# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Soft focus page (White Mist / Black Mist, Low / Mid / Strong), saved in Z30/WL.CFG (tag WLS1).

Rows: Style (OFF / White Mist / Black Mist) and Strength (Low / Mid / Strong)
open the shared choice picker subpage (stock ON/OFF list style).
State after the 44-byte page object (64 bytes, 16 words):
  +0 style (0 OFF, 1 White Mist, 2 Black Mist)
  +4 settings fd
  +8 level (0 Low, 1 Mid, 2 Strong)
  +12..60 runtime diagnostics written by modules/soft_focus/soft_focus.c.

Text slots: title, 2 labels and 2 marks borrow shared_choice() (rewritten on open);
root label and current value own low slots soft_root / soft_value.
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from ...host.soft_focus import LEVELS, STYLES
from ..menu.slots import BLOCKS, shared_choice
from ..menu.ui import list_top

PAGE_INDEX = 983   # 981 level type, 982 ISO double click
ROWS = 2
STYLE_ROW, LEVEL_ROW = range(ROWS)
TITLE_SLOT, LABEL_SLOT, MARK_SLOT = shared_choice('soft')
ROOT_SLOT, CURRENT_SLOT = BLOCKS['soft_root'][0], BLOCKS['soft_value'][0]
MAGIC = 0x31534C57  # WLS1
LEVEL_FIELD = 8
STATE_BYTES = 64
TITLE = 'Soft focus'
SIZES = dict(soft_get=96, soft_labels=384, soft_page_labels=448, soft_open=160,
             soft_action=256, soft_pick_style=128, soft_pick_level=128,
             soft_save=640, soft_restore=640, soft_close=128)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    title = resources.alloc(TITLE)
    s_style = resources.alloc('Style')
    s_strength = resources.alloc('Strength')
    labels = plan.alloc(struct.pack(f'<{ROWS}I', s_style, s_strength))
    styles = plan.alloc(struct.pack(f'<{len(STYLES)}I', *(resources.alloc(s) for s in STYLES)))
    levels = plan.alloc(struct.pack(f'<{len(LEVELS)}I', *(resources.alloc(s) for s in LEVELS)))
    style_desc = plan.alloc(struct.pack('<4I', len(STYLES), s_style, styles, f['soft_pick_style'] | 1))
    level_desc = plan.alloc(struct.pack('<4I', len(LEVELS), s_strength, levels, f['soft_pick_level'] | 1))
    path = plan.alloc(b'A:\\WL-SOFT.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(
        f, path, state_get='soft_get', close='soft_close',
        magic=MAGIC, enabled_offset=LEVEL_FIELD, selected_offset=0, fd_offset=4,
        enabled_max=len(LEVELS) - 1, selected_max=len(STYLES) - 1,
        load_sound=False, restore_enabled=True,
    )
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'soft_save'), ('restore_settings', 'soft_restore'),
        ('settings_close', 'soft_close'))}
    codes['soft_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    # Framework refresh only updates root label + current value (shared choice slots stay untouched).
    codes['soft_labels'] = f'''push {{r4-r5,lr}};
        {c('r0',title)}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('soft_get')}movs r4,#0;cmp r0,#0;beq ready;
        ldr r4,[r0];cmp r4,#{len(STYLES) - 1};it hi;movhi r4,#0;
        ready:{c('r0',styles)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r5,pc}};'''
    codes['soft_page_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',title)}{c('r1',TITLE_SLOT)};movs r2,#0;{call('text')}
        {c('r0',title)}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('soft_get')}movs r4,#0;movs r6,#1;cmp r0,#0;beq ready;
        ldr r4,[r0];cmp r4,#{len(STYLES) - 1};it hi;movhi r4,#0;
        ldr r6,[r0,#{LEVEL_FIELD}];cmp r6,#{len(LEVELS) - 1};it hi;movhi r6,#1;
        ready:movs r5,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r5,lsl #2];{c('r1',LABEL_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        cmp r5,#{STYLE_ROW};bne level_val;{c('r0',styles)}ldr r0,[r0,r4,lsl #2];b put;
        level_val:{c('r0',levels)}ldr r0,[r0,r6,lsl #2];
        put:{c('r1',MARK_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {c('r0',styles)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['soft_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        {call('soft_page_labels')}movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1',page_offset)}add r0,r0,r1;
        SOFT_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['soft_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{LEVEL_ROW};bhi done;
        {call('soft_get')}cmp r0,#0;beq done;
        cmp r5,#{STYLE_ROW};bne level;
        ldr r1,[r0];cmp r1,#{len(STYLES) - 1};it hi;movhi r1,#0;
        {c('r0', style_desc)}mov r2,r4;{call('picker_show')}b done;
        level:ldr r1,[r0,#{LEVEL_FIELD}];cmp r1,#{len(LEVELS) - 1};it hi;movhi r1,#1;
        {c('r0', level_desc)}mov r2,r4;{call('picker_show')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    codes['soft_pick_style'] = f'''push {{r4-r5,lr}};mov r4,r0;mov r5,r1;
        {call('soft_get')}cmp r0,#0;beq fail;
        str r4,[r0];dmb ish;{call('soft_save')}cmp r0,#1;beq ok;
        mov r0,r5;{call('show_error')}
        fail:movs r0,#0;pop {{r4-r5,pc}};
        ok:movs r0,#1;pop {{r4-r5,pc}};'''
    codes['soft_pick_level'] = f'''push {{r4-r5,lr}};mov r4,r0;mov r5,r1;
        {call('soft_get')}cmp r0,#0;beq fail;
        str r4,[r0,#{LEVEL_FIELD}];dmb ish;{call('soft_save')}cmp r0,#1;beq ok;
        mov r0,r5;{call('show_error')}
        fail:movs r0,#0;pop {{r4-r5,pc}};
        ok:movs r0,#1;pop {{r4-r5,pc}};'''
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + STATE_BYTES, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['soft_open'] = extension['codes']['soft_open'].replace('SOFT_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['soft_focus_control'] = dict(
        default=0, page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], level_offset=extension['state_offset'] + LEVEL_FIELD,
        settings_file='Z30/WL.CFG (tag WLS1)', styles=list(STYLES), levels=list(LEVELS),
        rows=['Style', 'Strength'],
        text_slots=dict(title=TITLE_SLOT, root=ROOT_SLOT, labels=LABEL_SLOT, marks=MARK_SLOT, current=CURRENT_SLOT),
        functions={k: hex(f[k] | 1) for k in SIZES}, physical_verified=False)
