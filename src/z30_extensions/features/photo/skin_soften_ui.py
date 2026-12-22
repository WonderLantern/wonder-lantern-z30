# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Portrait skin softening page (OFF / Low / Mid / Strong), saved in Z30/WL.CFG (tag WLK1).

State after the 44-byte page object (160 bytes, 40 words):
  +0 level (0 OFF, 1 Low, 2 Mid, 3 Strong)
  +4 settings fd
  +8 unused
  +12..156 runtime diagnostics, live face latch and shot cache (modules/skin_soften/skin_soften.c).

Text slots: title, 4 labels and 4 marks borrow shared_choice_multi() (flock's slots,
rewritten on open); root label and current value own low slots skin_root / skin_value.
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from ...host.skin_soften import LEVELS
from ..menu.slots import BLOCKS, shared_choice_multi
from ..menu.ui import list_top

PAGE_INDEX = 984   # 983 soft focus
ROWS = len(LEVELS)
TITLE_SLOT, LABEL_SLOT, MARK_SLOT = shared_choice_multi('skin')
ROOT_SLOT, CURRENT_SLOT = BLOCKS['skin_root'][0], BLOCKS['skin_value'][0]
MAGIC = 0x314B4C57  # WLK1
STATE_BYTES = 160
TITLE = 'Skin softening'
SIZES = dict(skin_get=96, skin_labels=384, skin_page_labels=448, skin_open=160,
             skin_action=320, skin_save=640, skin_restore=640, skin_close=128)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    strings = {k: resources.alloc(v) for k, v in dict(title=TITLE, empty='', mark='*').items()}
    labels = plan.alloc(struct.pack(f'<{ROWS}I', *(resources.alloc(s) for s in LEVELS)))
    path = plan.alloc(b'A:\\WL-SKIN.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(
        f, path, state_get='skin_get', close='skin_close',
        magic=MAGIC, enabled_offset=8, selected_offset=0, fd_offset=4,
        enabled_max=0, selected_max=ROWS - 1, load_sound=False,
    )
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'skin_save'), ('restore_settings', 'skin_restore'),
        ('settings_close', 'skin_close'))}
    codes['skin_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    codes['skin_labels'] = f'''push {{r4-r5,lr}};
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('skin_get')}movs r4,#0;cmp r0,#0;beq ready;
        ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:{c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r5,pc}};'''
    codes['skin_page_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}{c('r1',TITLE_SLOT)};movs r2,#0;{call('text')}
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('skin_get')}movs r4,#0;cmp r0,#0;beq ready;
        ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:movs r5,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r5,lsl #2];{c('r1',LABEL_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        {c('r0',strings['empty'])}cmp r5,r4;bne put;{c('r0',strings['mark'])}
        put:{c('r1',MARK_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['skin_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        {call('skin_page_labels')}movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1',page_offset)}add r0,r0,r1;
        SKIN_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['skin_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        {call('skin_get')}cmp r0,#0;beq done;str r5,[r0];dmb ish;
        {call('skin_save')}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + STATE_BYTES, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['skin_open'] = extension['codes']['skin_open'].replace('SKIN_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['skin_soften_control'] = dict(
        default=0, page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], settings_file='Z30/WL.CFG (tag WLK1)',
        levels=list(LEVELS),
        text_slots=dict(title=TITLE_SLOT, root=ROOT_SLOT, labels=LABEL_SLOT, marks=MARK_SLOT, current=CURRENT_SLOT),
        functions={k: hex(f[k] | 1) for k in SIZES}, physical_verified=False)
