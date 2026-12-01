# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
"""Photo LUT menu page: select OFF or LUT 1..4 (64 MiB .YF4), saved to WL-PLUT.CFG.

Row 0: LUT (OFF / LUT 1..4)
Row 1: Status (Idle / OK / E2 Pool / E3 Desc / E4 Mode / E5 Page / E6 Mem / E7 Open / E8 Size / E9 Read)
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from ...host.photo_lut import SLOTS
from ..menu.slots import BLOCKS, page_slots
from ..menu.ui import list_top

PAGE_INDEX = 976
ROWS = 2
SLOT_ROW, STATUS_ROW = 0, 1
TITLE_SLOT, ROOT_SLOT, LABEL_SLOT, MARK_SLOT, CURRENT_SLOT = page_slots('plut', 1)
STATUS_LABEL_SLOT, STATUS_VAL_SLOT = BLOCKS['plut_st'][0], BLOCKS['plut_st'][0] + 1
MAGIC = 0x314C5057  # 'WPL1'
STATE_BYTES = 104
SIZES = dict(plut_get=96, plut_labels=640, plut_open=160,
             plut_action=448, plut_select=192, plut_save=640, plut_restore=640, plut_close=128)
TITLE = ('照片 LUT', '照片 LUT')
STATUS_TEXTS = (
    'Idle',      # 0 (no calls yet)
    'OK',        # 1 R_OK
    'E2a NoAvl', # 2 R_POOL_NO_AVAIL
    'E3 Desc',   # 3 R_DESCRIPTOR
    'E4 Mode',   # 4 R_MODE
    'E5 Page',   # 5 R_TRANSLATION
    'E6 Mem',    # 6 R_MEMORY
    'E7 Open',   # 7 R_FS_OPEN
    'E8 Size',   # 8 R_FS_SIZE
    'E9 Read',   # 9 R_FS_READ
    'E2b Alloc', # 10 R_POOL_ALLOC_NULL
    'E2c Range', # 11 R_POOL_RANGE
    'E2d Page',  # 12 R_POOL_PAGE
)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    title = resources.alloc('Photo LUT', TITLE)
    label_slot = resources.alloc('LUT')
    label_status = resources.alloc('Status')
    slot_names = plan.alloc(struct.pack(f'<{len(SLOTS)}I', *(resources.alloc(s) for s in SLOTS)))
    status_names = plan.alloc(struct.pack(f'<{len(STATUS_TEXTS)}I', *(resources.alloc(s) for s in STATUS_TEXTS)))
    # Dynamic "OK <ms>ms" TextResources record: {ascii_ptr, utf16_en, utf16_zh_cn, utf16_zh_tw}
    ms_ascii = plan.alloc(bytes(24))
    ms_utf16 = plan.alloc(bytes(48))
    ms_record = plan.alloc(struct.pack('<4I', ms_ascii, ms_utf16, ms_utf16, ms_utf16))
    core_cell = plan.alloc(bytes(4))  # filled by photo_lut.add() with core_addr (entry table: +0 hook, +4 release, +8 load)
    f['plut_core_cell'] = core_cell
    path = plan.alloc(b'A:\\WL-PLUT.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(
        f, path, state_get='plut_get', close='plut_close',
        magic=MAGIC, enabled_offset=0, selected_offset=0, fd_offset=4,
        enabled_max=len(SLOTS) - 1, selected_max=len(SLOTS) - 1,
        load_sound=False, restore_enabled=True,
    )
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'plut_save'), ('restore_settings', 'plut_restore'),
        ('settings_close', 'plut_close'))}
    codes['plut_get'] = (
        f'push {{r4,lr}};{call("get")}cmp r0,#0;beq done;'
        f'{c("r1", state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'
    )
    # r4 = selected slot, r5 = status code (0..12), r6 = state ptr (for ms readout at +28)
    codes['plut_labels'] = (
        f'push {{r4-r7,lr}};'
        f'{c("r0", title)}movs r1,#{TITLE_SLOT};movs r2,#0;{call("text")}'
        f'{c("r0", title)}movs r1,#{ROOT_SLOT};movs r2,#0;{call("text")}'
        f'{call("plut_get")}mov r6,r0;movs r4,#0;movs r5,#0;cmp r6,#0;beq ready;'
        f'ldr r4,[r6];cmp r4,#{len(SLOTS) - 1};it hi;movhi r4,#0;'
        f'ldr r5,[r6,#24];cmp r5,#{len(STATUS_TEXTS) - 1};it hi;movhi r5,#0;'
        f'ready:{c("r0", label_slot)}movs r1,#{LABEL_SLOT};movs r2,#0;{call("text")}'
        f'{c("r0", slot_names)}ldr r0,[r0,r4,lsl #2];movs r1,#{MARK_SLOT};movs r2,#0;{call("text")}'
        f'{c("r0", label_status)}movs r1,#{STATUS_LABEL_SLOT};movs r2,#0;{call("text")}'
        # When status == 1 (OK) and ST_MS > 0, format "OK <ms>ms" into ms_ascii + ms_utf16 and pass ms_record.
        'cmp r5,#1;bne static_status;cmp r6,#0;beq static_status;'
        'ldr r0,[r6,#28];cmp r0,#0;beq static_status;'
        f'{c("r7", ms_ascii)}{c("r2", ms_utf16)}'
        'movs r1,#79;strb r1,[r7],#1;strh r1,[r2],#2;'
        'movs r1,#75;strb r1,[r7],#1;strh r1,[r2],#2;'
        'movs r1,#32;strb r1,[r7],#1;strh r1,[r2],#2;'
        'sub sp,#16;movs r3,#0;'
        'ms_div:movs r1,#10;udiv r12,r0,r1;mls r1,r12,r1,r0;adds r1,#48;strb r1,[sp,r3];adds r3,#1;mov r0,r12;cmp r0,#0;bne ms_div;'
        'ms_rev:subs r3,#1;ldrb r1,[sp,r3];strb r1,[r7],#1;strh r1,[r2],#2;cmp r3,#0;bne ms_rev;'
        'add sp,#16;'
        'movs r1,#109;strb r1,[r7],#1;strh r1,[r2],#2;'
        'movs r1,#115;strb r1,[r7],#1;strh r1,[r2],#2;'
        'movs r1,#0;strb r1,[r7];strh r1,[r2];'
        f'{c("r0", ms_record)}movs r1,#{STATUS_VAL_SLOT};movs r2,#0;{call("text")}b set_cur;'
        f'static_status:{c("r0", status_names)}ldr r0,[r0,r5,lsl #2];movs r1,#{STATUS_VAL_SLOT};movs r2,#0;{call("text")}'
        f'set_cur:{c("r0", slot_names)}ldr r0,[r0,r4,lsl #2];movs r1,#{CURRENT_SLOT};movs r2,#0;{call("text")}'
        f'movs r0,#0;pop {{r4-r7,pc}};'
    )
    codes['plut_open'] = (
        f'push {{r4,lr}};{call("ensure")}cmp r0,#0;beq done;{list_top(page_offset)}'
        f'{call("plut_labels")}movs r0,#2;{c("r1", PAGE_INDEX)}{n(0x1045f732)}'
        f'{call("get")}{c("r1", page_offset)}add r0,r0,r1;'
        f'PLUT_IDS;ldr r1,[r1];{n(0x1045d54c)}'
        f'done:movs r0,#0;pop {{r4,pc}};'
    )
    codes['plut_action'] = (
        f'push {{r4-r6,lr}};mov r4,r0;'
        f'ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{SLOT_ROW};bne redraw;'
        f'{call("plut_get")}cmp r0,#0;beq done;mov r6,r0;'
        f'ldr r1,[r6];adds r1,#1;cmp r1,#{len(SLOTS) - 1};it hi;movhi r1,#0;str r1,[r6];'
        f'dmb ish;{call("plut_save")}cmp r0,#1;beq preload;'
        f'mov r0,r4;{call("show_error")}b done;'
        # Preload 64 MiB .YF4 (or release on OFF) in menu context so shutter path does 0 SD I/O!
        f'preload:{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq redraw;'
        'ldr r1,[r6];cmp r1,#0;bne do_preload;'
        'adds r2,#5;mov r0,r6;blx r2;movs r0,#0;str r0,[r6,#24];b redraw;'
        'do_preload:adds r2,#9;mov r0,r6;blx r2;str r0,[r6,#24];'
        f'redraw:{call("plut_labels")}movs r0,#2;{c("r1", PAGE_INDEX)}{n(0x1045f732)}'
        f'mov r0,r4;PLUT_IDS;ldr r1,[r1,r5,lsl #2];{n(0x1045d54c)}'
        f'done:movs r0,#0;pop {{r4-r6,pc}};'
    )
    # plut_select(slot) -> 1 when the slot is stored: plut_action's choice without the page
    # (for the i-menu item of imenu-page2). Saves, then preloads the table (or releases it
    # on OFF) as the page does; a failed save keeps the choice, as the page does.
    codes['plut_select'] = (
        f'push {{r4-r6,lr}};mov r5,r0;movs r4,#0;cmp r5,#{len(SLOTS) - 1};bhi done;'
        f'{call("plut_get")}cmp r0,#0;beq done;mov r6,r0;str r5,[r6];dmb ish;{call("plut_save")}'
        f'{c("r2", core_cell)}ldr r2,[r2];cmp r2,#0;beq chosen;'
        'cmp r5,#0;bne do_preload;'
        'adds r2,#5;mov r0,r6;blx r2;movs r0,#0;str r0,[r6,#24];b chosen;'
        'do_preload:adds r2,#9;mov r0,r6;blx r2;str r0,[r6,#24];'
        'chosen:movs r4,#1;done:mov r0,r4;pop {r4-r6,pc};'
    )
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + STATE_BYTES, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    for name in ('plut_open', 'plut_action'):
        extension['codes'][name] = extension['codes'][name].replace('PLUT_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['photo_lut_control'] = dict(
        default=0, page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], core_cell=hex(f['plut_core_cell']),
        settings_file='WL-PLUT.CFG', slots=list(SLOTS),
        functions={name: hex(f[name] | 1) for name in SIZES},
    )
