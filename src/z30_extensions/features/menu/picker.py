# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Shared subpage choice picker (2..24 options, stock ON/OFF list style).

Any feature page row that selects from 2..24 values (Soft focus Style/Strength,
Film grain Style/Strength/Write to NEF, Date stamp Color/Glow, Gyroflow data,
Custom DISP switches and options) can open this single choice subpage instead
of cycling values in place. More than eight choices scroll as every extension list
does (menu/scroll.py); the page opens on the screen that holds the current one.

Each caller passes a 4-word static descriptor to picker_show(r0=desc, r1=current, r2=parent):
  +0  count       (2..24)
  +4  title_str   (TextResources pointer for the page header)
  +8  options_tbl (pointer to `count` TextResources pointers)
  +12 callback    (Thumb function pointer with bit 0 set: int cb(uint32_t row, void *picker_page))

On OK, picker_action calls callback(chosen_row, picker_page). If callback returns
nonzero, picker_action calls page_return(picker_page) to go back to the parent
page (which redraws with the updated value). On error, callback shows the error
popup and returns 0 so picker_action leaves the popup on screen.

State after the 44-byte page object (72 bytes):
  +0   count
  +4   title_str
  +8   options_tbl
  +12  current
  +16  callback
  +20  fd (unused, initialized to -1 by menu ensure)
  +24  meta_copy (28 bytes: RAM copy of metas[PAGE_INDEX] with dynamic row count)
  +52  geom_copy (16 bytes: RAM copy of geometry with dynamic visible count)

Text slots: borrows shared('choice6', 'picker') (title 263, labels 266..271,
marks 272..277) and, for the 7th and 8th row of a screen only, the last four of
shared('plut_rows', 'picker') (labels 296, 297, marks 298, 299). Never written in global refresh (picker_labels is a no-op);
written only by picker_page_labels, for the rows on the screen, on open, render and scroll.
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from .layout import EMPTY_SLOT, MAX_ROWS
from .scroll import ring
from .slots import shared

PAGE_INDEX = 990        # 989 = cdispd (custom_disp_ui detail subpage)
MAX_CHOICES = 24
ROWS = MAX_CHOICES
_SHARED6 = shared('choice6', 'picker')
TITLE_SLOT = _SHARED6[0]
_EXTRA = shared('plut_rows', 'picker')[-4:]
SCREEN_LABEL_SLOTS = _SHARED6[1:7] + _EXTRA[:2]    # 266..271, 296, 297
SCREEN_MARK_SLOTS = _SHARED6[7:13] + _EXTRA[2:]    # 272..277, 298, 299
LABEL_SLOTS, MARK_SLOTS = ring(SCREEN_LABEL_SLOTS, ROWS), ring(SCREEN_MARK_SLOTS, ROWS)
LABEL_SLOT = LABEL_SLOTS[0]
MARK_SLOT = MARK_SLOTS[0]
ROOT_SLOT = EMPTY_SLOT
CURRENT_SLOT = EMPTY_SLOT

FD_OFFSET = 20
META_COPY_OFFSET = 24
GEOM_COPY_OFFSET = 52
STATE_BYTES = 72

SIZES = dict(
    picker_get=64,
    picker_labels=16,
    picker_page_labels=320,
    picker_show=320,
    picker_action=160,
)


def prepare(plan, f, resources, allocation_size, meta_address):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    s_empty = resources.alloc('')
    s_mark = resources.alloc('*')
    slot_table = plan.alloc(struct.pack(f'<{2 * MAX_ROWS}H', *SCREEN_LABEL_SLOTS, *SCREEN_MARK_SLOTS))
    call = lambda name: n(f[name])

    codes = {}
    codes['picker_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1', state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''

    # Global refresh must never touch shared choice6 slots.
    codes['picker_labels'] = 'movs r0,#0;bx lr;'

    # Draw hook & open helper: title, the rows on the screen (from page +24)
    # and the '*' mark on the current one.
    codes['picker_page_labels'] = f'''push {{r3-r9,lr}};
        {call('picker_get')}cmp r0,#0;beq done;mov r4,r0;
        ldr r5,[r4];cmp r5,#1;blo done;cmp r5,#{MAX_CHOICES};it hi;movhi r5,#{MAX_CHOICES};
        ldr r0,[r4,#4];{c('r1', TITLE_SLOT)}movs r2,#0;{call('text')}
        ldr r6,[r4,#8];ldr r7,[r4,#12];ldrh r8,[r4,#-20];add r9,r8,#{MAX_ROWS};cmp r9,r5;it hi;movhi r9,r5;
        loop:cmp r8,r9;bhs done;ldr r0,[r6,r8,lsl #2];{c('r1', slot_table)}and r2,r8,#{MAX_ROWS - 1};ldrh r1,[r1,r2,lsl #1];movs r2,#0;{call('text')}
        {c('r0', s_empty)}cmp r8,r7;bne put_mark;{c('r0', s_mark)}
        put_mark:{c('r1', slot_table + 2 * MAX_ROWS)}and r2,r8,#{MAX_ROWS - 1};ldrh r1,[r1,r2,lsl #1];movs r2,#0;{call('text')}
        adds r8,#1;b loop;
        done:movs r0,#0;pop {{r3-r9,pc}};'''

    # picker_show(r0=desc_ptr, r1=current, r2=parent_page)
    codes['picker_show'] = f'''push {{r4-r8,lr}};mov r5,r0;mov r6,r1;mov r7,r2;
        {call('get')}cmp r0,#0;beq done;
        {c('r1', page_offset)}add r8,r0,r1;
        {c('r1', state_offset)}add r4,r0,r1;
        ldr r0,[r5,#0];cmp r0,#1;blo done;cmp r0,#{MAX_CHOICES};it hi;movhi r0,#{MAX_CHOICES};
        str r0,[r4,#0];
        ldr r1,[r5,#4];str r1,[r4,#4];
        ldr r1,[r5,#8];str r1,[r4,#8];
        cmp r6,r0;it hs;movhs r6,#0;
        str r6,[r4,#12];
        ldr r1,[r5,#12];str r1,[r4,#16];
        {c('r1', meta_address)}add r2,r4,#{META_COPY_OFFSET};movs r3,#0;
        cp_meta:ldr r5,[r1,r3];str r5,[r2,r3];adds r3,#4;cmp r3,#28;blo cp_meta;
        ldr r1,[r2,#4];add r5,r4,#{GEOM_COPY_OFFSET};movs r3,#0;
        cp_geom:ldr r12,[r1,r3];str r12,[r5,r3];adds r3,#4;cmp r3,#16;blo cp_geom;
        str r5,[r2,#4];
        mov r1,r0;cmp r1,#{MAX_ROWS};it hi;movhi r1,#{MAX_ROWS};
        str r1,[r5,#0];
        orr r1,r0,r1,lsl #16;str r1,[r2,#20];
        str r2,[r8,#40];
        str r7,[r8,#4];
        bic r1,r6,#{MAX_ROWS - 1};strh r1,[r8,#24];subs r1,r6,r1;strh r1,[r8,#22];
        PICKER_SETUP;
        {call('picker_page_labels')}
        movs r0,#2;{c('r1', PAGE_INDEX)}{n(0x1045f732)}
        mov r0,r8;PICKER_IDS;ldr r1,[r1,r6,lsl #2];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4-r8,pc}};'''

    # picker_action(r0=picker_page): invoke callback(row, picker_page); return to parent if nonzero.
    codes['picker_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;
        {call('picker_get')}cmp r0,#0;beq done;mov r6,r0;
        ldr r1,[r6,#0];cmp r5,r1;bhs done;
        ldr r3,[r6,#16];cmp r3,#0;beq done;
        mov r0,r5;mov r1,r4;blx r3;
        cmp r0,#0;beq done;
        mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''

    return dict(page_offset=page_offset, state_offset=state_offset, fd_offset=FD_OFFSET,
                allocation_size=state_offset + STATE_BYTES, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    # The optional setup receives the picker page after its private metadata
    # has been reset. It must leave the shared metadata and other picks alone.
    setup = 'mov r0,r8;' + n(extension['on_show']) if extension.get('on_show') else ''
    extension['codes']['picker_show'] = (extension['codes']['picker_show']
                                         .replace('PICKER_IDS;', c('r1', ids)).replace('PICKER_SETUP;', setup))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['choice_picker'] = dict(
        page_index=PAGE_INDEX,
        page_offset=extension['page_offset'],
        state_offset=extension['state_offset'],
        max_choices=MAX_CHOICES,
        controls=list(identifiers),
        text_slots=dict(title=TITLE_SLOT, labels=list(LABEL_SLOTS), marks=list(MARK_SLOTS)),
        functions={k: hex(f[k] | 1) for k in SIZES},
    )
