# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
"""Photo LUT menu page: choose OFF or one of the LUTs on the card (LUT01..16 .YF4, 64 MiB),
saved to Z30/WL.CFG (tag WPL1).

A choice list (2026-12-05), as the stock menus choose: 8 rows on one screen.
  Rows 0..6: seven entries of the list OFF + the LUTs on the card (photo_lut core: a slot
             with a valid .YF4 header; every slot when the card has none), each "NN <title
             from the .YF4 header>", '*' on the chosen one. OK chooses it and goes back.
  Row 7:     "Next page" with "page/pages": the next seven entries (wraps).
The page opens on the seven entries holding the chosen LUT, its row focused.
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from ...host.photo_lut import SLOTS
from ..menu.slots import BLOCKS, page_slots
from ..menu.ui import list_top

PAGE_INDEX = 976
CHOICES = 7                                  # list rows per screen
ROWS = CHOICES + 1
NEXT_ROW = CHOICES
TITLE_SLOT, ROOT_SLOT, LABEL_SLOT, MARK_SLOT, CURRENT_SLOT = page_slots('plut', 1)
_ROWS_BASE = BLOCKS['plut_rows'][0]          # high slots (>= 256): always loaded with movw / ldrh
CHOICE_LABEL_SLOTS = (LABEL_SLOT, *range(_ROWS_BASE, _ROWS_BASE + 5), BLOCKS['plut_st'][0])
CHOICE_MARK_SLOTS = (MARK_SLOT, *range(_ROWS_BASE + 5, _ROWS_BASE + 10), BLOCKS['plut_st'][0] + 1)
NEXT_LABEL_SLOT, NEXT_VALUE_SLOT = BLOCKS['plut_name'][0], _ROWS_BASE + 10
# The framework's rows: (label slot, value slot).
ROW_SLOTS = (*zip(CHOICE_LABEL_SLOTS, CHOICE_MARK_SLOTS), (NEXT_LABEL_SLOT, NEXT_VALUE_SLOT))
MAGIC = 0x324C5057  # 'WPL2'
STATE_BYTES = 104
STRENGTH = 64       # state: 0=100%, 1=75%, 2=50%, 3=25% (matches photo_lut.ST_STRENGTH)
WINDOW = 100        # state: first list entry on the screen (the core uses +0..+67)
SIZES = dict(plut_get=96, plut_list=128, plut_labels=896, plut_open=320,
             plut_action=544, plut_up=320, plut_down=320, plut_select=224,
             plut_set_strength=192,
             plut_save=640, plut_restore=640, plut_close=128)
TITLE = ('照片 LUT', '照片 LUT')


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    title = resources.alloc('Photo LUT', TITLE)
    slot_names = plan.alloc(struct.pack(f'<{len(SLOTS)}I', *(resources.alloc(s) for s in SLOTS)))
    # Filled by photo_lut.add() with core_addr:
    #   +0 hook, +4 release, +8 ensure, +12 scan, +16 preview, +20 slot_name, +24 next_slot, +28 hud
    core_cell = plan.alloc(bytes(4))
    f['plut_core_cell'] = core_cell
    path = plan.alloc(b'A:\\WL-PLUT.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(
        f, path, state_get='plut_get', close='plut_close',
        magic=MAGIC, enabled_offset=STRENGTH, selected_offset=0, fd_offset=4,
        enabled_max=3, selected_max=len(SLOTS) - 1,
        load_sound=False, restore_enabled=True,
    )
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'plut_save'), ('restore_settings', 'plut_restore'),
        ('settings_close', 'plut_close'))}
    codes['plut_get'] = (
        f'push {{r4,lr}};{call("get")}cmp r0,#0;beq done;'
        f'{c("r1", state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'
    )
    def core(entry, reg='r2'):
        """{reg} = the photo_lut core entry (Thumb); branch-free callers check the cell first."""
        return f'{c(reg, core_cell)}ldr {reg},[{reg}];adds {reg},#{entry + 1};'
    row_slots = plan.alloc(struct.pack(f'<{2 * CHOICES}H', *CHOICE_LABEL_SLOTS, *CHOICE_MARK_SLOTS))   # u16: high slots
    empty_ascii, mark_ascii, off_ascii = plan.alloc(b'\0'), plan.alloc(b'*\0'), plan.alloc(b'OFF\0')
    label_strength = resources.alloc('Strength', ('强度', '強度'))
    str_pct = plan.alloc(b'100%\x0075%\x00\x0050%\x00\x0025%\x00\x00')  # 5 bytes per entry: 0, 5, 10, 15
    # plut_list(buf) -> count: buf[0] = 0 (OFF), then the slots with a LUT on the card in order
    # (core next_slot from 0 until it wraps); without the core, every slot.
    codes['plut_list'] = (
        'push {r4-r6,lr};mov r4,r0;movs r0,#0;strb r0,[r4];movs r5,#1;movs r6,#0;'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq every;'
        f'more:mov r0,r6;movs r1,#1;{core(24)}blx r2;cmp r0,r6;bls done;mov r6,r0;'
        f'strb r6,[r4,r5];adds r5,#1;cmp r5,#{len(SLOTS)};blo more;b done;'
        f'every:strb r5,[r4,r5];adds r5,#1;cmp r5,#{len(SLOTS)};blo every;'
        'done:mov r0,r5;pop {r4-r6,pc};'
    )
    # r4 = selected slot (0..16), r6 = state ptr, r8 = list count,
    # r9 = window, sp+0 the list, sp+20 a 44-byte ASCII line.
    codes['plut_labels'] = (
        'push {r4-r11,lr};sub sp,#68;'
        f'{c("r0", title)}movs r1,#{TITLE_SLOT};movs r2,#0;{call("text")}'
        f'{c("r0", title)}movs r1,#{ROOT_SLOT};movs r2,#0;{call("text")}'
        f'{call("plut_get")}mov r6,r0;movs r4,#0;movs r9,#0;cmp r6,#0;beq ready;'
        f'ldr r4,[r6];cmp r4,#{len(SLOTS) - 1};it hi;movhi r4,#0;'
        f'ldr r9,[r6,#{WINDOW}];'
        f'ready:mov r0,sp;{call("plut_list")}mov r8,r0;cmp r9,r8;it hs;movhs r9,#0;'
        f'movs r7,#0;{c("r11", row_slots)}'
        'row:add r0,r9,r7;cmp r0,r8;bhs blank;ldrb r10,[sp,r0];add r0,sp,#20;'
        f'cmp r10,#0;bne number;{c("r1", off_ascii)}ldr r1,[r1];str r1,[r0];b line;'
        'number:movs r1,#10;udiv r2,r10,r1;mls r3,r2,r1,r10;adds r2,#48;strb r2,[r0];adds r3,#48;strb r3,[r0,#1];'
        'movs r1,#32;strb r1,[r0,#2];movs r1,#0;strb r1,[r0,#3];'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq line;mov r0,r10;{core(20)}blx r2;'
        'add r1,sp,#23;movs r2,#0;'
        'copy:ldrb r3,[r0,r2];strb r3,[r1,r2];cmp r3,#0;beq line;adds r2,#1;cmp r2,#40;blo copy;movs r3,#0;strb r3,[r1,r2];'
        f'line:add r0,sp,#20;ldrh r1,[r11,r7,lsl #1];movs r2,#0;{call("text_ascii")}'
        f'{c("r0", empty_ascii)}cmp r10,r4;bne put_mark;{c("r0", mark_ascii)}'
        f'put_mark:add r1,r11,#{2 * CHOICES};ldrh r1,[r1,r7,lsl #1];movs r2,#0;{call("text_ascii")}b next_row;'
        f'blank:{c("r0", empty_ascii)}ldrh r1,[r11,r7,lsl #1];movs r2,#0;{call("text_ascii")}'
        f'{c("r0", empty_ascii)}add r1,r11,#{2 * CHOICES};ldrh r1,[r1,r7,lsl #1];movs r2,#0;{call("text_ascii")}'
        f'next_row:adds r7,#1;cmp r7,#{CHOICES};blo row;'
        # Row 7: "Strength" and "<100%|75%|50%|25%> <page>/<pages>".
        f'{c("r0", label_strength)}{c("r1", NEXT_LABEL_SLOT)}movs r2,#0;{call("text")}'
        f'movs r0,#0;cmp r6,#0;beq st_str;ldr r0,[r6,#{STRENGTH}];cmp r0,#3;it hi;movhi r0,#0;'
        f'st_str:movs r1,#5;mul r0,r0,r1;{c("r2", str_pct)}add r2,r2,r0;add r0,sp,#20;movs r3,#0;'
        'st_cp:ldrb r1,[r2,r3];cmp r1,#0;beq st_pg;strb r1,[r0,r3];adds r3,#1;b st_cp;'
        f'st_pg:movs r1,#32;strb r1,[r0,r3];adds r3,#1;'
        f'movs r1,#{CHOICES};udiv r2,r9,r1;adds r2,#49;strb r2,[r0,r3];adds r3,#1;'
        'movs r2,#47;strb r2,[r0,r3];adds r3,#1;'
        f'add r2,r8,#{CHOICES - 1};udiv r2,r2,r1;adds r2,#48;strb r2,[r0,r3];adds r3,#1;'
        'movs r2,#0;strb r2,[r0,r3];'
        f'{c("r1", NEXT_VALUE_SLOT)}movs r2,#0;{call("text_ascii")}'
        f'set_cur:{c("r0", slot_names)}ldr r0,[r0,r4,lsl #2];movs r1,#{CURRENT_SLOT};movs r2,#0;{call("text")}'
        'movs r0,#0;add sp,#68;pop {r4-r11,pc};'
    )
    # Open: rescan the card (new or renamed files show at once), show the six entries holding
    # the chosen LUT and focus its row.
    codes['plut_open'] = (
        f'push {{r4-r6,lr}};sub sp,#24;{call("ensure")}cmp r0,#0;beq done;{list_top(page_offset)}'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq listed;movs r0,#1;{core(12)}blx r2;'
        f'listed:mov r0,sp;{call("plut_list")}mov r5,r0;movs r4,#0;'
        f'{call("plut_get")}mov r6,r0;cmp r6,#0;beq shown;ldr r1,[r6];'
        'find:ldrb r2,[sp,r4];cmp r2,r1;beq found;adds r4,#1;cmp r4,r5;blo find;movs r4,#0;'
        f'found:movs r1,#{CHOICES};udiv r2,r4,r1;mul r2,r2,r1;str r2,[r6,#{WINDOW}];sub r4,r4,r2;'
        f'shown:{call("plut_labels")}movs r0,#2;{c("r1", PAGE_INDEX)}{n(0x1045f732)}'
        f'{call("get")}{c("r1", page_offset)}add r0,r0,r1;'
        f'PLUT_IDS;ldr r1,[r1,r4,lsl #2];{n(0x1045d54c)}'
        'done:movs r0,#0;add sp,#24;pop {r4-r6,pc};'
    )
    # OK on a list row: choose it (save, instant live-view preview; the 64 MiB table loads
    # on the first capture) and go back. "Next page": the next six. Status: redraw.
    codes['plut_action'] = (
        f'push {{r4-r7,lr}};sub sp,#28;mov r4,r0;'
        f'ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;'
        f'{call("plut_get")}movs r6,r0;beq redraw;'
        f'mov r0,sp;{call("plut_list")}mov r7,r0;ldr r1,[r6,#{WINDOW}];cmp r1,r7;it hs;movhs r1,#0;'
        f'cmp r5,#{NEXT_ROW};bne not_next;'
        f'ldr r0,[r6,#{STRENGTH}];adds r0,#1;and r0,r0,#3;str r0,[r6,#{STRENGTH}];dmb ish;{call("plut_save")}'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq redraw;mov r0,r6;ldr r1,[r6];{core(16)}blx r2;b redraw;'
        f'not_next:bhi redraw;add r0,r1,r5;cmp r0,r7;bhs redraw;ldrb r1,[sp,r0];'
        f'str r1,[r6];dmb ish;{call("plut_save")}cmp r0,#1;beq preview;'
        f'mov r0,r4;{call("show_error")}b done;'
        f'preview:{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq back;'
        f'mov r0,r6;ldr r1,[r6];{core(16)}blx r2;'
        'ldr r1,[r6];cmp r1,#0;bne back;movs r0,#0;str r0,[r6,#24];'
        f'back:mov r0,r4;{call("page_return")}b done;'
        f'redraw:{call("plut_labels")}movs r0,#2;{c("r1", PAGE_INDEX)}{n(0x1045f732)}'
        f'mov r0,r4;PLUT_IDS;ldr r1,[r1,r5,lsl #2];{n(0x1045d54c)}'
        'done:movs r0,#0;add sp,#28;pop {r4-r7,pc};'
    )
    # Up on row 0 flips to the previous page (focusing its last populated LUT row);
    # otherwise falls through to stock menu-up navigation 0x1045FA65.
    codes['plut_up'] = (
        f'push {{r4-r7,lr}};sub sp,#28;mov r4,r0;'
        f'ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#0;bne stock_up;'
        f'{call("plut_get")}movs r6,r0;beq stock_up;'
        f'mov r0,sp;{call("plut_list")}mov r7,r0;cmp r7,#{CHOICES};bls stock_up;'
        f'ldr r1,[r6,#{WINDOW}];cmp r1,r7;it hs;movhs r1,#0;'
        f'cmp r1,#{CHOICES};blo wrap_last;subs r1,#{CHOICES};b set_win;'
        f'wrap_last:subs r0,r7,#1;movs r2,#{CHOICES};udiv r1,r0,r2;mul r1,r1,r2;'
        f'set_win:str r1,[r6,#{WINDOW}];'
        f'subs r5,r7,r1;cmp r5,#{CHOICES};it hi;movhi r5,#{CHOICES};subs r5,#1;'
        f'{call("plut_labels")}movs r0,#2;{c("r1", PAGE_INDEX)}{n(0x1045f732)}'
        f'mov r0,r4;PLUT_IDS;ldr r1,[r1,r5,lsl #2];{n(0x1045d54c)}'
        f'movs r0,#0;add sp,#28;pop {{r4-r7,pc}};'
        f'stock_up:mov r0,r4;add sp,#28;pop {{r4-r7,lr}};{c("r12", 0x1045FA65)}bx r12;'
    )
    # Down on Row 7 (Strength) flips to the next page (focusing row 0);
    # otherwise falls through to stock menu-down navigation 0x1045FA71.
    codes['plut_down'] = (
        f'push {{r4-r7,lr}};sub sp,#28;mov r4,r0;'
        f'ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{NEXT_ROW};bne stock_dn;'
        f'{call("plut_get")}movs r6,r0;beq stock_dn;'
        f'mov r0,sp;{call("plut_list")}mov r7,r0;cmp r7,#{CHOICES};bls stock_dn;'
        f'ldr r1,[r6,#{WINDOW}];cmp r1,r7;it hs;movhs r1,#0;'
        f'adds r1,#{CHOICES};cmp r1,r7;it hs;movhs r1,#0;str r1,[r6,#{WINDOW}];'
        f'{call("plut_labels")}movs r0,#2;{c("r1", PAGE_INDEX)}{n(0x1045f732)}'
        f'mov r0,r4;PLUT_IDS;ldr r1,[r1];{n(0x1045d54c)}'
        f'movs r0,#0;add sp,#28;pop {{r4-r7,pc}};'
        f'stock_dn:mov r0,r4;add sp,#28;pop {{r4-r7,lr}};{c("r12", 0x1045FA71)}bx r12;'
    )
    # plut_set_strength(strength 0..3) -> 1: used by imenu-page2 double-row strip.
    # Also refreshes live-view MIPU preview immediately so strength changes show in real time.
    codes['plut_set_strength'] = (
        'push {r4-r6,lr};mov r5,r0;movs r4,#0;cmp r5,#3;bhi done;'
        f'{call("plut_get")}cmp r0,#0;beq done;mov r6,r0;'
        f'str r5,[r6,#{STRENGTH}];dmb ish;{call("plut_save")}'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq st_ok;'
        'adds r2,#17;mov r0,r6;ldr r1,[r6];blx r2;'
        'st_ok:movs r4,#1;done:mov r0,r4;pop {r4-r6,pc};'
    )
    # plut_select(slot) -> 1 when the slot is stored: used by imenu-page2 and Fn+dial.
    # Saves, then immediately refreshes the MIPU live-view preview (<1ms) without blocking on 64 MiB I/O.
    codes['plut_select'] = (
        f'push {{r4-r6,lr}};mov r5,r0;movs r4,#0;cmp r5,#{len(SLOTS) - 1};bhi done;'
        f'{call("plut_get")}cmp r0,#0;beq done;mov r6,r0;str r5,[r6];dmb ish;{call("plut_save")}'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq chosen;'
        'adds r2,#17;mov r0,r6;mov r1,r5;blx r2;'
        'cmp r5,#0;bne chosen;movs r0,#0;str r0,[r6,#24];'
        'chosen:movs r4,#1;done:mov r0,r4;pop {r4-r6,pc};'
    )
    end = state_offset + STATE_BYTES
    ram_offset = None
    if not getattr(plan, 'card', False):
        # v105: photo_lut's writable buffers (the tail is read-only on the camera), 64-aligned
        # in the 64-aligned menu block.
        from .photo_lut import ram_layout
        ram_offset = (end + 63) & ~63
        end = ram_offset + ram_layout()[1]
    return dict(page_offset=page_offset, state_offset=state_offset, ram_offset=ram_offset,
                allocation_size=end, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    for name in ('plut_open', 'plut_action', 'plut_up', 'plut_down'):
        extension['codes'][name] = extension['codes'][name].replace('PLUT_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['photo_lut_control'] = dict(
        default=0, page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], core_cell=hex(f['plut_core_cell']),
        ram_offset=extension['ram_offset'],
        settings_file='WL-PLUT.CFG', slots=list(SLOTS),
        functions={name: hex(f[name] | 1) for name in SIZES},
    )
