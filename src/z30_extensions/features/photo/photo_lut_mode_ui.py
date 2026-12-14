# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Photo LUT table mode page (High Quality 64 MiB lossless / High Efficiency 16 MiB):
a row of the Image effects category, right under LUT strength.

No state of its own: the mode is the Photo LUT state's MODE word (0 = 64 MiB lossless,
1 = 16 MiB), saved in bit 8 of WL-PLUT.CFG's enabled word via photo_lut_ui.plut_save.
Changing the mode releases any loaded LUT table so the next shot loads at the chosen tier.

Text slots: root label and current value own high slots plut_mode_root / plut_mode_value;
the title, 2 labels and 2 marks borrow the shared pool choice2 (shared_choice), rewritten on open.
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from ..menu.slots import BLOCKS, shared_choice
from ..menu.ui import list_top
from . import photo_lut_ui as pl

PAGE_INDEX = 992   # 991 = red_night_ui
MODES = ('High Quality (64M)', 'High Efficiency (16M)')   # state MODE 0..1 (photo_lut.ST_MODE)
ROWS = len(MODES)
TITLE_SLOT, LABEL_SLOT, MARK_SLOT = shared_choice('plutmode')
ROOT_SLOT = BLOCKS['plut_mode_root'][0]
CURRENT_SLOT = BLOCKS['plut_mode_value'][0]
TITLE = 'LUT mode'
SIZES = dict(plutmode_labels=256, plutmode_page_labels=384, plutmode_open=160, plutmode_action=320)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset = allocation_size
    strings = {k: resources.alloc(v) for k, v in dict(title=TITLE, empty='', mark='*').items()}
    labels = plan.alloc(struct.pack(f'<{ROWS}I', *(resources.alloc(s) for s in MODES)))
    core_cell = f['plut_core_cell']
    call = lambda name: n(f[name])
    # r4 = mode 0..1 (0 without the LUT state).
    mode = (f"{call('plut_get')}movs r4,#0;cmp r0,#0;beq ready;"
            f"ldr r4,[r0,#{pl.MODE}];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;ready:")
    codes = {}
    codes['plutmode_labels'] = f'''push {{r4,lr}};
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)}movs r2,#0;{call('text')}
        {mode}{c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)}movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4,pc}};'''
    codes['plutmode_page_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}{c('r1',TITLE_SLOT)}movs r2,#0;{call('text')}
        {mode}movs r5,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r5,lsl #2];{c('r1',LABEL_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        {c('r0',strings['empty'])}cmp r5,r4;bne put;{c('r0',strings['mark'])}
        put:{c('r1',MARK_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {call('plutmode_labels')}movs r0,#0;pop {{r4-r6,pc}};'''
    # Opens on the current mode's row.
    codes['plutmode_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        {call('plutmode_page_labels')}movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {mode}{call('get')}{c('r1',page_offset)}add r0,r0,r1;
        PLUTMODE_IDS;ldr r1,[r1,r4,lsl #2];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    # OK: if changed, store mode and release loaded table pool; save and go back.
    codes['plutmode_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        {call('plut_get')}movs r6,r0;beq done;
        ldr r0,[r6,#{pl.MODE}];cmp r0,r5;beq save_only;
        str r5,[r6,#{pl.MODE}];dmb ish;
        {c('r3',core_cell)}ldr r3,[r3];cmp r3,#0;beq save_only;adds r3,#5;
        mov r0,r6;blx r3;
        save_only:{call('plut_save')}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    return dict(page_offset=page_offset, state_offset=page_offset + 44,
                allocation_size=page_offset + 52, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['plutmode_open'] = extension['codes']['plutmode_open'].replace('PLUTMODE_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['photo_lut_mode_control'] = dict(
        page_index=PAGE_INDEX, page_offset=extension['page_offset'], modes=list(MODES),
        state='photo_lut_control state + MODE', settings_file='WL-PLUT.CFG',
        text_slots=dict(title=TITLE_SLOT, root=ROOT_SLOT, labels=LABEL_SLOT, marks=MARK_SLOT,
                        current=CURRENT_SLOT),
        functions={k: hex(f[k] | 1) for k in SIZES})
