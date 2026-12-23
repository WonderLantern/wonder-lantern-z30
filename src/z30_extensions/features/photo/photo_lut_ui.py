# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Photo LUT menu page: choose OFF or one of the LUTs on the card (LUT01..16 .YF4),
saved with Cloud Color in WL.CFG (WCL1), importing legacy WPL2.

A scrolling choice list as the stock menus (2026-12-08): OFF and the LUTs on the card only
(photo_lut core: slots with valid .YF4 headers), each
"NN <title from the .YF4 header>", '*' on the chosen one. Eight rows a screen; longer lists
scroll with the stock list and its scrollbar. OK chooses and goes back. The strength is a
row and page of its own (photo_lut_strength_ui).

The row count follows the card: on open the page's header (page object +40, read-only in
the tail on flash builds) is copied into the state (HEADER) with the list length as total
rows, and the page object points at the copy. Row i takes text slots ROW_SLOTS[i % 8]: the
eight rows on screen are always eight different slots, written for the rows from the first
visible one (page +24) whenever the page opens, draws (the framework's render calls
plut_rows) or moves.

Moving is the stock list's own (keys, dial and touch alike): every stock path that changes
the first visible row stores it and then rebuilds the row widgets with 0x1045C99C(page, 0).
plut_rows_hook runs at that entry, so the slots hold the new screen's rows before the
widgets read them (2026-12-10: the old own up / down handlers repainted too late, and touch
paging bypassed them and showed the previous screen's text).
"""
import struct
from . import color_mode
from ...assembly import assemble, constant as c, invoke as n, jump
from ...host.photo_lut import SLOTS
from .encode_timing import TL_BYTES
from .parallel import PAR_BYTES
from .pipeline import PIPE_BYTES
from ..menu.layout import MAX_ROWS
from ..menu.slots import BLOCKS, page_slots, shared
from ..menu.ui import list_top

PAGE_INDEX = 976
ROWS = len(SLOTS)                            # controls: OFF + LUT01..16 at most
VISIBLE = MAX_ROWS                           # rows a screen
_SPARE, ROOT_SLOT, LABEL_SLOT, MARK_SLOT, CURRENT_SLOT = page_slots('plut', 1)
TITLE_SLOT = ROOT_SLOT                       # the title is the row label ("Photo LUT")
_ROWS_BASE = BLOCKS['plut_rows'][0]          # high slots (>= 256): always loaded with movw / ldrh
_POOL = shared('choice6', 'plut')[-2:]       # 276, 277: unused by the strength and Status pages
SCREEN_LABEL_SLOTS = (LABEL_SLOT, *range(_ROWS_BASE, _ROWS_BASE + 7))
SCREEN_MARK_SLOTS = (MARK_SLOT, *range(_ROWS_BASE + 7, _ROWS_BASE + 11), _SPARE, *_POOL)
# The framework's rows: (label slot, value slot).
ROW_SLOTS = tuple((SCREEN_LABEL_SLOTS[i % VISIBLE], SCREEN_MARK_SLOTS[i % VISIBLE]) for i in range(ROWS))
MAGIC = 0x324C5057  # 'WPL2'
STRENGTH = 64       # state: 0=100%, 1=75%, 2=50%, 3=25% (matches photo_lut.ST_STRENGTH)
HEADER = 104        # state: the page header copy (7 words; the core uses +0..+83)
# photo_lut keeps its history of the last photos' LUT times after the header copy.
STATE_BYTES = HEADER + 28 + 8 * 32 + TL_BYTES + PAR_BYTES + PIPE_BYTES   # history, timeline, par_for, pipeline
LAST_LUT = STATE_BYTES
FAILED_SLOT = LAST_LUT + 4
PENDING = LAST_LUT + 8
# The last SHOT_RECORDS photos being encoded, each {capture context, the LUT its first image got
# (0 = none), ms clock of its last encode}. photo_lut's hook gives the other images of a photo the
# LUT of the first one.
SHOT_LIST = LAST_LUT + 12
SHOT_RECORDS, SHOT_RECORD_BYTES = 4, 12
STATE_BYTES += 12 + SHOT_RECORDS * SHOT_RECORD_BYTES
SIZES = dict(plut_get=96, plut_list=128, plut_labels=160, plut_rows=640, plut_header=128,
             plut_open=352, plut_action=352, plut_rows_hook=96, plut_select=224,
             plut_set_strength=192,
             plut_save=64, plut_restore=640, plut_close=128)
TITLE = ('照片 LUT', '照片 LUT')
# Stock list row-widget rebuild (page, hide): hooked at its entry; the first ten bytes
# (push.w {r0,r1,r4-r11,lr}; movs r5,r0; mov.w r6,#0) are replayed by plut_rows_hook.
ROWS_BUILD = 0x1045C99C
ROWS_BUILD_ENTRY = bytes.fromhex('2de9f34f 0500 4ff00006')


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
    f['color_save'] = plan.alloc(bytes(color_mode.SAVE_BYTES))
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
        ('restore_settings', 'plut_restore'),
        ('settings_close', 'plut_close'))}
    codes['plut_save'] = f"push {{r4,lr}};movs r0,#{color_mode.LUT};{call('color_save')}pop {{r4,pc}};"
    codes['plut_get'] = (
        f'push {{r4,lr}};{call("get")}cmp r0,#0;beq done;'
        f'{c("r1", state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'
    )
    def core(entry, reg='r2'):
        """{reg} = the photo_lut core entry (Thumb); branch-free callers check the cell first."""
        return f'{c(reg, core_cell)}ldr {reg},[{reg}];adds {reg},#{entry + 1};'
    def ui_preview(skip):
        """plut_apply_preview(state r6, its slot, flags=1): the UI-task form (no card I/O, no
        sleep, no PROP_SET); branches to `skip` without the core."""
        return (f'{c("r3", core_cell)}ldr r3,[r3];cmp r3,#0;beq {skip};adds r3,#17;'
                'mov r0,r6;ldr r1,[r6];movs r2,#1;blx r3;')
    row_slots = plan.alloc(struct.pack(f'<{2 * VISIBLE}H', *SCREEN_LABEL_SLOTS, *SCREEN_MARK_SLOTS))   # u16: high slots
    empty_ascii, mark_ascii, off_ascii = plan.alloc(b'\0'), plan.alloc(b'*\0'), plan.alloc(b'OFF\0')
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
    # The global refresh: the row label and the current value only (the list rows are
    # written by plut_rows while the page opens, draws or moves).
    codes['plut_labels'] = (
        f'push {{r4,lr}};{c("r0", title)}movs r1,#{ROOT_SLOT};movs r2,#0;{call("text")}'
        f'{call("plut_get")}movs r4,#0;cmp r0,#0;beq ready;'
        f'ldr r4,[r0];cmp r4,#{len(SLOTS) - 1};it hi;movhi r4,#0;'
        f'ready:{c("r0", slot_names)}ldr r0,[r0,r4,lsl #2];movs r1,#{CURRENT_SLOT};movs r2,#0;{call("text")}'
        'movs r0,#0;pop {r4,pc};'
    )
    # plut_rows(page): the eight rows from the first visible one (page +24).
    # r4 = selected slot, r5 = page, r8 = list count, r9 = first row, r7 = screen row,
    # sp+0 the list, sp+20 a 44-byte ASCII line.
    codes['plut_rows'] = (
        'push {r4-r11,lr};sub sp,#68;mov r5,r0;'
        f'{call("plut_get")}mov r6,r0;movs r4,#0;cmp r6,#0;beq ready;'
        f'ldr r4,[r6];cmp r4,#{len(SLOTS) - 1};it hi;movhi r4,#0;'
        f'ready:mov r0,sp;{call("plut_list")}mov r8,r0;ldrh r9,[r5,#24];'
        f'movs r7,#0;{c("r11", row_slots)}'
        'row:add r0,r9,r7;cmp r0,r8;bhs blank;ldrb r10,[sp,r0];add r0,sp,#20;'
        f'cmp r10,#0;bne number;{c("r1", off_ascii)}ldr r1,[r1];str r1,[r0];b line;'
        'number:movs r1,#10;udiv r2,r10,r1;mls r3,r2,r1,r10;adds r2,#48;strb r2,[r0];adds r3,#48;strb r3,[r0,#1];'
        'movs r1,#32;strb r1,[r0,#2];movs r1,#0;strb r1,[r0,#3];'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq line;mov r0,r10;{core(20)}blx r2;'
        'add r1,sp,#23;movs r2,#0;'
        'copy:ldrb r3,[r0,r2];strb r3,[r1,r2];cmp r3,#0;beq line;adds r2,#1;cmp r2,#19;blo copy;movs r3,#0;strb r3,[r1,r2];'
        f'line:add r0,sp,#20;add r1,r9,r7;and r1,r1,#{VISIBLE - 1};ldrh r1,[r11,r1,lsl #1];movs r2,#0;{call("text_ascii")}'
        f'{c("r0", empty_ascii)}cmp r10,r4;bne put_mark;{c("r0", mark_ascii)}'
        f'put_mark:add r1,r9,r7;and r1,r1,#{VISIBLE - 1};adds r1,#{VISIBLE};ldrh r1,[r11,r1,lsl #1];movs r2,#0;{call("text_ascii")}b next_row;'
        f'blank:{c("r0", empty_ascii)}add r1,r9,r7;and r1,r1,#{VISIBLE - 1};ldrh r1,[r11,r1,lsl #1];movs r2,#0;{call("text_ascii")}'
        f'{c("r0", empty_ascii)}add r1,r9,r7;and r1,r1,#{VISIBLE - 1};adds r1,#{VISIBLE};ldrh r1,[r11,r1,lsl #1];movs r2,#0;{call("text_ascii")}'
        f'next_row:adds r7,#1;cmp r7,#{VISIBLE};blo row;'
        'movs r0,#0;add sp,#68;pop {r4-r11,pc};'
    )
    # plut_header(page, count): the page's header copy in the state with count rows in
    # total and min(count, 8) a screen; the page object (+40) points at it.
    codes['plut_header'] = (
        f'push {{r4-r6,lr}};mov r4,r0;mov r5,r1;{call("plut_get")}cmp r0,#0;beq done;'
        f'add r6,r0,#{HEADER};ldr r1,[r4,#40];cmp r1,r6;beq set;'
        'movs r2,#0;cp:ldr r3,[r1,r2];str r3,[r6,r2];adds r2,#4;cmp r2,#28;blo cp;'
        f'set:mov r0,r5;cmp r0,#{VISIBLE};it hi;movhi r0,#{VISIBLE};orr r0,r5,r0,lsl #16;'
        'str r0,[r6,#20];dmb ish;str r6,[r4,#40];'
        'done:pop {r4-r6,pc};'
    )
    # Open: rescan the card (new or renamed files show at once; never blocks: a busy scan
    # returns the cached list), size the list, scroll to the chosen LUT and focus its row.
    # r5 = page, r6 = list count, r4 = the chosen LUT's row.
    codes['plut_open'] = (
        f'push {{r4-r6,lr}};sub sp,#24;{call("ensure")}cmp r0,#0;beq done;{list_top(page_offset)}'
        f'{c("r5", page_offset)}add r5,r0,r5;'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq listed;movs r0,#1;{core(12)}blx r2;'
        f'listed:mov r0,sp;{call("plut_list")}mov r6,r0;movs r4,#0;'
        f'{call("plut_get")}cmp r0,#0;beq sized;ldr r1,[r0];cmp r1,#0;it eq;ldreq r1,[r0,#{LAST_LUT}];'
        'find:ldrb r2,[sp,r4];cmp r2,r1;beq sized;adds r4,#1;cmp r4,r6;blo find;movs r4,#0;'
        f'sized:mov r0,r5;mov r1,r6;{call("plut_header")}'
        # first visible row: the 8-row screen holding the chosen row (matches stock paging).
        f'bic r0,r4,#{VISIBLE - 1};strh r0,[r5,#24];subs r1,r4,r0;strh r1,[r5,#22];'
        f'mov r0,r5;{call("plut_rows")}{call("plut_labels")}'
        f'movs r0,#2;{c("r1", PAGE_INDEX)}{n(0x1045f732)}'
        f'mov r0,r5;PLUT_IDS;ldr r1,[r1,r4,lsl #2];{n(0x1045d54c)}'
        'done:movs r0,#0;add sp,#24;pop {r4-r6,pc};'
    )
    # Stage the candidate until WCL1 is written.
    # OK on a row: choose it (save, instant live-view preview; the 64 MiB table loads on the
    # first capture) and go back. A failed save puts the previous LUT back: the preview is not
    # refreshed then, and captures used the new slot under the old LUT's live view (#93).
    codes['plut_action'] = (
        f'push {{r4-r7,lr}};sub sp,#28;mov r4,r0;'
        f'ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;'
        f'{call("plut_get")}movs r6,r0;beq redraw;'
        f'mov r0,sp;{call("plut_list")}mov r7,r0;cmp r5,r7;bhs redraw;ldrb r1,[sp,r5];'
        f'adds r1,#1;str r1,[r6,#{PENDING}];dmb ish;{call("plut_save")}movs r1,#0;str r1,[r6,#{PENDING}];cmp r0,#1;beq preview;'
        f'mov r0,r4;{call("show_error")}b done;'
        f'preview:{ui_preview("back")}'
        'ldr r1,[r6];cmp r1,#0;bne back;movs r0,#0;str r0,[r6,#24];'
        f'back:mov r0,r4;{call("page_return")}b done;'
        f'redraw:mov r0,r4;{call("plut_rows")}'
        'done:movs r0,#0;add sp,#28;pop {r4-r7,pc};'
    )
    # plut_rows_hook: at 0x1045C99C(page r0, hide r1). Showing (hide 0) the Photo LUT page's
    # rows: write them for the page's current first row first. Then the displaced entry
    # (movs r5,r0 sets the flags the next beq reads; movw / movt and bx keep them).
    codes['plut_rows_hook'] = (
        'cmp r1,#0;bne original;cmp r0,#0;beq original;push {r0-r4,lr};mov r4,r0;'
        f'ldrh r2,[r4,#2];{c("r3", PAGE_INDEX)}cmp r2,r3;bne skip;'
        f'{call("plut_get")}cmp r0,#0;beq skip;subs r0,#{state_offset - page_offset};cmp r0,r4;bne skip;'
        f'mov r0,r4;{call("plut_rows")}'
        'skip:pop {r0-r4,lr};'
        f'original:push.w {{r0,r1,r4-r11,lr}};movs r5,r0;mov.w r6,#0;{c("r12", ROWS_BUILD + 10 + 1)}bx r12;'
    )
    # plut_set_strength(strength 0..3) -> 1: used by imenu-page2 double-row strip.
    # Also refreshes live-view MIPU preview immediately so strength changes show in real time.
    codes['plut_set_strength'] = (
        'push {r4-r6,lr};mov r5,r0;movs r4,#0;cmp r5,#3;bhi done;'
        f'{call("plut_get")}cmp r0,#0;beq done;mov r6,r0;'
        f'ldr r0,[r6];cbz r0,done;ldr r4,[r6,#{STRENGTH}];str r5,[r6,#{STRENGTH}];dmb ish;{call("plut_save")}cmp r0,#1;beq st_apply;str r4,[r6,#{STRENGTH}];movs r4,#0;b done;st_apply:'
        f'{ui_preview("st_ok")}'
        'st_ok:movs r4,#1;done:mov r0,r4;pop {r4-r6,pc};'
    )
    # plut_select(slot) -> 1 when the slot is stored: used by imenu-page2 and Fn+dial.
    # Saves, then immediately refreshes the MIPU live-view preview (<1ms) without waiting for the full table.
    codes['plut_select'] = (
        f'push {{r3-r7,lr}};mov r5,r0;movs r4,#0;cmp r5,#{len(SLOTS) - 1};bhi done;'
        f'{call("plut_get")}cmp r0,#0;beq done;mov r6,r0;cmp r5,#0;beq valid;'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq done;subs r0,r5,#1;movs r1,#1;{core(24)}blx r2;cmp r0,r5;bne done;'
        f'valid:adds r1,r5,#1;str r1,[r6,#{PENDING}];dmb ish;{call("plut_save")}movs r1,#0;str r1,[r6,#{PENDING}];cmp r0,#1;bne done;'
        f'{ui_preview("chosen")}'
        'cmp r5,#0;bne chosen;movs r0,#0;str r0,[r6,#24];'
        'chosen:movs r4,#1;done:mov r0,r4;pop {r3-r7,pc};'
    )
    end = state_offset + STATE_BYTES
    if getattr(plan, 'shot_timing', False):
        from .shot_timing import TRACE_BYTES
        end += TRACE_BYTES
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
    for name in ('plut_open',):
        extension['codes'][name] = extension['codes'][name].replace('PLUT_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['photo_lut_control'] = dict(
        default=0, page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], core_cell=hex(f['plut_core_cell']),
        ram_offset=extension['ram_offset'],
        settings_file='Z30/WL.CFG', settings_tag='WCL1', slots=list(SLOTS),
        functions={name: hex(f[name] | 1) for name in SIZES},
    )
