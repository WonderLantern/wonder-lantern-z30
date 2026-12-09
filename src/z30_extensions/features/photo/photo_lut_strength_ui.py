# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Photo LUT strength page (100% / 75% / 50% / 25%): a row of the Image effects category,
right under Photo LUT (2026-12-08; it was the last row of the LUT list before).

No state of its own: the strength is the Photo LUT state's STRENGTH word, saved with the LUT
in WL-PLUT.CFG (plut_save). Choosing a strength refreshes the live-view preview the UI-task
way (plut_apply_preview flags 1: no card I/O, no sleep, no PROP_SET).

The root row's value also shows how long the LUT took on the last photo's main image
("100% 980ms"; the hook's MS word, written only for the main JPEG / RAW, previews excluded;
the first photo after choosing a LUT includes reading the table from the card), so the
time can be read in the Image effects list without opening a page.

Text slots: the root label and current value own plut_st; the title, 4 labels and 4 marks
borrow the shared pool choice6 (shared_choice_multi), rewritten on open.
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from ..menu.slots import BLOCKS, shared_choice_multi
from ..menu.ui import list_top
from . import photo_lut_ui as pl
from .photo_lut import ST_COUNT, ST_MS

PAGE_INDEX = 988   # 985 Image effects category, 986 / 987 mod list and detail
LEVELS = ('100%', '75%', '50%', '25%')     # state STRENGTH 0..3 (photo_lut.ST_STRENGTH)
ROWS = len(LEVELS)
TITLE_SLOT, LABEL_SLOT, MARK_SLOT = shared_choice_multi('plutst')
ROOT_SLOT = BLOCKS['plut_st'][0]
CURRENT_SLOT = ROOT_SLOT + 1
TITLE = 'LUT strength'
SIZES = dict(plutst_labels=384, plutst_page_labels=384, plutst_open=160, plutst_action=320)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset = allocation_size
    strings = {k: resources.alloc(v) for k, v in dict(title=TITLE, empty='', mark='*').items()}
    labels = plan.alloc(struct.pack(f'<{ROWS}I', *(resources.alloc(s) for s in LEVELS)))
    # ASCII copies of LEVELS, 8 bytes each, for the root value built on the stack.
    ascii_levels = plan.alloc(b''.join(s.encode('ascii').ljust(8, b'\0') for s in LEVELS))
    core_cell = f['plut_core_cell']
    call = lambda name: n(f[name])
    # r4 = strength 0..3 (0 without the LUT state).
    strength = (f"{call('plut_get')}movs r4,#0;cmp r0,#0;beq ready;"
                f"ldr r4,[r0,#{pl.STRENGTH}];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;ready:")
    codes = {}
    # Root value: "<level>" or, once a photo went through the LUT, "<level> <ms>ms", built in
    # sp[0..19]; the decimal digits are formed backwards in sp[20..31].
    codes['plutst_labels'] = f'''push {{r4-r6,lr}};sub sp,#32;
        {c('r0',strings['title'])}movs r1,#{ROOT_SLOT};movs r2,#0;{call('text')}
        {call('plut_get')}mov r6,r0;movs r4,#0;cmp r0,#0;beq ready;
        ldr r4,[r0,#{pl.STRENGTH}];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;ready:
        {c('r1',ascii_levels)}add r1,r1,r4,lsl #3;mov r2,sp;
        lv:ldrb r3,[r1],#1;strb r3,[r2],#1;cmp r3,#0;bne lv;subs r2,#1;
        cmp r6,#0;beq put;ldr r0,[r6,#{ST_COUNT}];cmp r0,#0;beq put;
        movs r3,#32;strb r3,[r2],#1;
        ldr r0,[r6,#{ST_MS}];add r5,sp,#31;movs r3,#0;strb r3,[r5];movs r1,#10;
        dg:udiv r3,r0,r1;mls r12,r3,r1,r0;add r12,r12,#48;strb r12,[r5,#-1]!;movs r0,r3;bne dg;
        cp:ldrb r3,[r5],#1;strb r3,[r2],#1;cmp r3,#0;bne cp;subs r2,#1;
        movs r3,#109;strb r3,[r2],#1;movs r3,#115;strb r3,[r2],#1;movs r3,#0;strb r3,[r2];
        put:mov r0,sp;movs r1,#{CURRENT_SLOT};movs r2,#0;{call('text_ascii')}
        movs r0,#0;add sp,#32;pop {{r4-r6,pc}};'''
    codes['plutst_page_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}{c('r1',TITLE_SLOT)}movs r2,#0;{call('text')}
        {strength}movs r5,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r5,lsl #2];{c('r1',LABEL_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        {c('r0',strings['empty'])}cmp r5,r4;bne put;{c('r0',strings['mark'])}
        put:{c('r1',MARK_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {call('plutst_labels')}movs r0,#0;pop {{r4-r6,pc}};'''
    # Opens on the current strength's row.
    codes['plutst_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        {call('plutst_page_labels')}movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {strength}{call('get')}{c('r1',page_offset)}add r0,r0,r1;
        PLUTST_IDS;ldr r1,[r1,r4,lsl #2];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    # OK: store, save, refresh the preview (UI-task form) and go back.
    codes['plutst_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        {call('plut_get')}movs r6,r0;beq done;str r5,[r6,#{pl.STRENGTH}];dmb ish;
        {call('plut_save')}cmp r0,#1;beq preview;
        mov r0,r4;{call('show_error')}b done;
        preview:{c('r3',core_cell)}ldr r3,[r3];cmp r3,#0;beq root;adds r3,#17;
        mov r0,r6;ldr r1,[r6];movs r2,#1;blx r3;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    # 8 bytes after the page object: the framework's page copy stores -1 at state + 4 (the
    # settings fd word every page has); nothing else uses them.
    return dict(page_offset=page_offset, state_offset=page_offset + 44,
                allocation_size=page_offset + 52, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['plutst_open'] = extension['codes']['plutst_open'].replace('PLUTST_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['photo_lut_strength_control'] = dict(
        page_index=PAGE_INDEX, page_offset=extension['page_offset'], levels=list(LEVELS),
        state='photo_lut_control state + STRENGTH', settings_file='WL-PLUT.CFG',
        text_slots=dict(title=TITLE_SLOT, root=ROOT_SLOT, labels=LABEL_SLOT, marks=MARK_SLOT,
                        current=CURRENT_SLOT),
        functions={k: hex(f[k] | 1) for k in SIZES})
