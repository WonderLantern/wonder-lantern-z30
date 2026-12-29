# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Cloud Color (NP3 Direct-ISP) menu page: choose OFF or B01..B16 from A:\\Z30\\NP3\\*.YF4,
saved together with Photo LUT in WL.CFG (WCL1), importing legacy WNP1.
The SD folder and Direct-ISP buffer remain independent.
"""
import struct
from . import color_mode
from ...assembly import assemble, constant as c, invoke as n
from ..menu.layout import MAX_ROWS
from ..menu.slots import BLOCKS, shared
from ..menu.ui import list_top

PAGE_INDEX = 992
SLOTS = ('OFF', *(f'B{i:02d}' for i in range(1, 17)))
ROWS = len(SLOTS)                            # OFF + B01..B16
VISIBLE = MAX_ROWS                           # 8 rows per screen
ROOT_SLOT = BLOCKS['np3_root'][0]            # high slot 282 (loaded with movw)
CURRENT_SLOT = BLOCKS['np3_value'][0]        # high slot 283 (loaded with movw)
TITLE_SLOT = ROOT_SLOT
_ROWS_BASE = BLOCKS['plut_rows'][0]          # 289..299
_CHOICE = shared('choice6', 'np3')           # 263, 266..277
SCREEN_LABEL_SLOTS = (_CHOICE[0], *range(_ROWS_BASE, _ROWS_BASE + 7))
SCREEN_MARK_SLOTS = (*range(_ROWS_BASE + 7, _ROWS_BASE + 11), *_CHOICE[-4:])
LABEL_SLOT = SCREEN_LABEL_SLOTS[0]
MARK_SLOT = SCREEN_MARK_SLOTS[0]
ROW_SLOTS = tuple((SCREEN_LABEL_SLOTS[i % VISIBLE], SCREEN_MARK_SLOTS[i % VISIBLE]) for i in range(ROWS))
MAGIC = 0x31504E57  # 'WNP1'
PENDING = 32
HEADER = 64         # state: page header copy (7 words)
STATE_BYTES = HEADER + 32
SIZES = dict(np3_get=96, np3_list=128, np3_labels=160, np3_rows=640, np3_header=128,
             np3_open=352, np3_action=352, np3_select=224,
             color_restore=384, np3_save=64, np3_restore=640, np3_close=128)
TITLE = ('云创色彩', '雲創色彩')


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    title = resources.alloc('Cloud Color', TITLE)
    slot_names = plan.alloc(struct.pack(f'<{len(SLOTS)}I', *(resources.alloc(s) for s in SLOTS)))
    # Filled by photo_lut.add() with np3_core_addr:
    #   +0 scan, +4 apply_preview, +8 slot_name, +12 next_slot
    core_cell = plan.alloc(bytes(4))
    f['np3_core_cell'] = core_cell
    path = plan.alloc(b'A:\\WL-NP3.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(
        f, path, state_get='np3_get', close='np3_close',
        magic=MAGIC, enabled_offset=8, selected_offset=0, fd_offset=4,
        enabled_max=1, selected_max=len(SLOTS) - 1,
        load_sound=False, restore_enabled=False,
    )
    codes = {new: persistence[old] for old, new in (
        ('restore_settings', 'np3_restore'),
        ('settings_close', 'np3_close'))}
    from .photo_lut_ui import LAST_LUT
    plan.put(f['color_save'], assemble(color_mode.save(f, LAST_LUT), f['color_save'], color_mode.SAVE_BYTES))
    codes['color_restore'] = color_mode.restore(f, LAST_LUT)
    codes['np3_save'] = f"push {{r4,lr}};movs r0,#{color_mode.CLOUD};{call('color_save')}pop {{r4,pc}};"
    codes['np3_get'] = (
        f'push {{r4,lr}};{call("get")}cmp r0,#0;beq done;'
        f'{c("r1", state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'
    )

    def core(entry, reg='r2'):
        return f'{c(reg, core_cell)}ldr {reg},[{reg}];adds {reg},#{entry + 1};'

    def ui_preview(skip):
        return (f'{c("r3", core_cell)}ldr r3,[r3];cmp r3,#0;beq {skip};adds r3,#5;'
                'mov r0,r6;ldr r1,[r6];movs r2,#1;blx r3;')

    row_slots = plan.alloc(struct.pack(f'<{2 * VISIBLE}H', *SCREEN_LABEL_SLOTS, *SCREEN_MARK_SLOTS))
    empty_ascii, mark_ascii, off_ascii = plan.alloc(b'\0'), plan.alloc(b'*\0'), plan.alloc(b'OFF\0')
    codes['np3_list'] = (
        'push {r4-r6,lr};mov r4,r0;movs r0,#0;strb r0,[r4];movs r5,#1;movs r6,#0;'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq every;'
        f'more:mov r0,r6;movs r1,#1;{core(12)}blx r2;cmp r0,r6;bls done;mov r6,r0;'
        f'strb r6,[r4,r5];adds r5,#1;cmp r5,#{len(SLOTS)};blo more;b done;'
        f'every:strb r5,[r4,r5];adds r5,#1;cmp r5,#{len(SLOTS)};blo every;'
        'done:mov r0,r5;pop {r4-r6,pc};'
    )
    codes['np3_labels'] = (
        f'push {{r4,lr}};{c("r0", title)}{c("r1", ROOT_SLOT)}movs r2,#0;{call("text")}'
        f'{call("np3_get")}movs r4,#0;cmp r0,#0;beq ready;'
        f'ldr r4,[r0];cmp r4,#{len(SLOTS) - 1};it hi;movhi r4,#0;'
        f'ready:{c("r0", slot_names)}ldr r0,[r0,r4,lsl #2];{c("r1", CURRENT_SLOT)}movs r2,#0;{call("text")}'
        'movs r0,#0;pop {r4,pc};'
    )
    # np3_rows(page): render "OFF" or "B01 <title>" into the 8 visible row slots.
    codes['np3_rows'] = (
        'push {r4-r11,lr};sub sp,#68;mov r5,r0;'
        f'{call("np3_get")}mov r6,r0;movs r4,#0;cmp r6,#0;beq ready;'
        f'ldr r4,[r6];cmp r4,#{len(SLOTS) - 1};it hi;movhi r4,#0;'
        f'ready:mov r0,sp;{call("np3_list")}mov r8,r0;ldrh r9,[r5,#24];'
        f'movs r7,#0;{c("r11", row_slots)}'
        'row:add r0,r9,r7;cmp r0,r8;bhs blank;ldrb r10,[sp,r0];add r0,sp,#20;'
        f'cmp r10,#0;bne number;{c("r1", off_ascii)}ldr r1,[r1];str r1,[r0];b line;'
        'number:movs r1,#66;strb r1,[r0];'  # 'B'
        'movs r1,#10;udiv r2,r10,r1;mls r3,r2,r1,r10;adds r2,#48;strb r2,[r0,#1];adds r3,#48;strb r3,[r0,#2];'
        'movs r1,#32;strb r1,[r0,#3];movs r1,#0;strb r1,[r0,#4];'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq line;mov r0,r10;{core(8)}blx r2;'
        'add r1,sp,#24;movs r2,#0;'
        'copy:ldrb r3,[r0,r2];strb r3,[r1,r2];cmp r3,#0;beq line;adds r2,#1;cmp r2,#18;blo copy;movs r3,#0;strb r3,[r1,r2];'
        f'line:add r0,sp,#20;add r1,r9,r7;and r1,r1,#{VISIBLE - 1};ldrh r1,[r11,r1,lsl #1];movs r2,#0;{call("text_ascii")}'
        f'{c("r0", empty_ascii)}cmp r10,r4;bne put_mark;{c("r0", mark_ascii)}'
        f'put_mark:add r1,r9,r7;and r1,r1,#{VISIBLE - 1};adds r1,#{VISIBLE};ldrh r1,[r11,r1,lsl #1];movs r2,#0;{call("text_ascii")}b next_row;'
        f'blank:{c("r0", empty_ascii)}add r1,r9,r7;and r1,r1,#{VISIBLE - 1};ldrh r1,[r11,r1,lsl #1];movs r2,#0;{call("text_ascii")}'
        f'{c("r0", empty_ascii)}add r1,r9,r7;and r1,r1,#{VISIBLE - 1};adds r1,#{VISIBLE};ldrh r1,[r11,r1,lsl #1];movs r2,#0;{call("text_ascii")}'
        f'next_row:adds r7,#1;cmp r7,#{VISIBLE};blo row;'
        'movs r0,#0;add sp,#68;pop {r4-r11,pc};'
    )
    codes['np3_header'] = (
        f'push {{r4-r6,lr}};mov r4,r0;mov r5,r1;{call("np3_get")}cmp r0,#0;beq done;'
        f'add r6,r0,#{HEADER};ldr r1,[r4,#40];cmp r1,r6;beq set;'
        'movs r2,#0;cp:ldr r3,[r1,r2];str r3,[r6,r2];adds r2,#4;cmp r2,#28;blo cp;'
        f'set:mov r0,r5;cmp r0,#{VISIBLE};it hi;movhi r0,#{VISIBLE};orr r0,r5,r0,lsl #16;'
        'str r0,[r6,#20];dmb ish;str r6,[r4,#40];'
        'done:pop {r4-r6,pc};'
    )
    codes['np3_open'] = (
        f'push {{r4-r6,lr}};sub sp,#24;{call("ensure")}cmp r0,#0;beq done;{list_top(page_offset)}'
        f'{c("r5", page_offset)}add r5,r0,r5;'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq listed;movs r0,#1;{core(0)}blx r2;'
        f'listed:mov r0,sp;{call("np3_list")}mov r6,r0;movs r4,#0;'
        f'{call("np3_get")}cmp r0,#0;beq sized;ldr r1,[r0];cmp r1,#0;it eq;ldreq r1,[r0,#{color_mode.LAST_CLOUD}];'
        'find:ldrb r2,[sp,r4];cmp r2,r1;beq sized;adds r4,#1;cmp r4,r6;blo find;movs r4,#0;'
        f'sized:mov r0,r5;mov r1,r6;{call("np3_header")}'
        f'bic r0,r4,#{VISIBLE - 1};strh r0,[r5,#24];subs r1,r4,r0;strh r1,[r5,#22];'
        f'mov r0,r5;{call("np3_rows")}{call("np3_labels")}'
        f'movs r0,#2;{c("r1", PAGE_INDEX)}{n(0x1045f732)}'
        f'mov r0,r5;NP3_IDS;ldr r1,[r1,r4,lsl #2];{n(0x1045d54c)}'
        'done:movs r0,#0;add sp,#24;pop {r4-r6,pc};'
    )
    codes['np3_action'] = (
        f'push {{r4-r7,lr}};sub sp,#28;mov r4,r0;'
        f'ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;'
        f'{call("np3_get")}movs r6,r0;beq redraw;'
        f'mov r0,sp;{call("np3_list")}mov r7,r0;cmp r5,r7;bhs redraw;ldrb r1,[sp,r5];'
        f'adds r1,#1;str r1,[r6,#{PENDING}];dmb ish;{call("np3_save")}movs r1,#0;str r1,[r6,#{PENDING}];cmp r0,#1;beq preview;'
        f'mov r0,r4;{call("show_error")}b done;'
        f'preview:{ui_preview("back")}'
        f'back:mov r0,r4;{call("page_return")}b done;'
        f'redraw:mov r0,r4;{call("np3_rows")}'
        'done:movs r0,#0;add sp,#28;pop {r4-r7,pc};'
    )
    codes['np3_select'] = (
        f'push {{r4-r7,lr}};mov r5,r0;movs r4,#0;cmp r5,#{len(SLOTS) - 1};bhi done;'
        f'{call("np3_get")}cmp r0,#0;beq done;mov r6,r0;cmp r5,#0;beq valid;'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq done;subs r0,r5,#1;movs r1,#1;{core(12)}blx r2;cmp r0,r5;bne done;'
        f'valid:adds r1,r5,#1;str r1,[r6,#{PENDING}];dmb ish;'
        f'{call("np3_save")}movs r1,#0;str r1,[r6,#{PENDING}];cmp r0,#1;bne done;'
        f'apply:{ui_preview("chosen")}'
        'chosen:movs r4,#1;done:mov r0,r4;pop {r4-r7,pc};'
    )
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + STATE_BYTES, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['np3_open'] = extension['codes']['np3_open'].replace('NP3_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['cloud_np3_control'] = dict(
        default=0, page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], core_cell=hex(f['np3_core_cell']),
        settings_file='Z30/WL.CFG', settings_tag='WCL1', slots=list(SLOTS),
        functions={name: hex(f[name] | 1) for name in SIZES},
    )
