# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Stock-appearance 2-row Fn+dial horizontal strip UI for Photo LUT (Nikon Z30 C 1.20).

Reuses Nikon's native UI State 9 double-row horizontal tile strip engine (flag = 0, same engine as
Picture Control) using dedicated unused IDs so no stock Fn function is borrowed or disturbed:
  - BIND_MODE  = 0x19 (stock 0x00..0x18, set in fn_zebra.py's 0x100836C2 scan hook)
  - UI_MODE    = 0x18 (stock 0x00..0x17, mapped at 0x10080908)
  - STRIP_1A0B = 0x17 (stock 0x00..0x16, written to prop 0x1A0B via 0x1052E242 / 0x1052E522)
  - STRIP_TYPE = 0x19 (stock 0x00..0x18, mapped in 0x10310120 when entering UI State 9)

Two-row layout & dial controls while Fn1/Fn2 (assigned to Photo LUT) is active:
  - Top row (Row 0, rear-dial icon 0x1082): active SD-card Photo LUTs (OFF + 01..16, 64x32 MASK
    icons), scrolled by the rear / main command dial (0x45/0x46, 0x83/0x84, 0x8A/0x8B, ...).
  - Bottom row (Row 1, front-dial icon 0x1081): LUT strength ("100%", "75%", "50%", "25%", native
    mode-3 ASCII tiles; hidden when LUT is OFF), scrolled by the front / sub-command dial
    (0x47/0x48, 0x85/0x86, 0x8C/0x8D, ...).
  - Bottom caption bar: starts on centered "Photo LUT" (widget 0x100, style 101); turning either
    dial hides widget 0x100 and displays the LUT name ("OFF" / "01 <name>" / "LUT NN") or
    "Strength: 100%" via 0x1030CEAC.

Mutable runtime state lives in writable heap RAM at fnkey_get() + 16..+431 (reserved by
fn_zebra.prepare()), so both flash (ROM) builds and card (WL.PATCH) builds are ROM-write-free.
"""
from importlib.resources import files
import struct

from ...assembly import assemble, constant as c, invoke as n, jump
from ..menu import images

# Dedicated unused IDs across the Fn+dial -> 0x1A0B -> UI State 9 pipeline.
BIND_MODE = 0x19
UI_MODE = 0x18
STRIP_1A0B = 0x17
STRIP_TYPE = 0x19
LUT_COUNT = 17  # OFF (slot 0) + LUT01..LUT16
STR_COUNT = 4   # 100%, 75%, 50%, 25%
PLUT_STRENGTH_OFF = 64  # photo_lut_ui.STRENGTH offset inside plut_get()
# 'OFF\0' as a little-endian word. Hoisted out of the asm template: a backslash
# escape inside an f-string expression only parses on Python 3.12+, not on 3.10/3.11.
OFF_KEY = int.from_bytes(b'OFF\0', 'little')

# Writable RAM layout relative to fnkey_get() (432 bytes total: +16..+431, reserved +448).
ST_COUNT = 16     # u32: number of items currently on Row 0 (1..17)
ST_LAST_IDX = 20  # u32: last Row 0 (LUT) index pushed to the strip widget
ST_LAST_DIR = 24  # s32: +1 or -1 from the most recent LUT dial step (0 = none)
ST_LAST_STR = 28  # u32: last Row 1 (Strength) index pushed to the strip widget (0..3)
ST_STR_DIR = 32   # s32: +1 or -1 from the most recent Strength dial step (0 = none)
ST_SLOTS = 36     # u8[20]: slot numbers filled by plut_list (slots[0] == 0)
ST_ICONS = 56     # u16[18]: registered image IDs (dial_icon_base + slots[i])
ST_SUBS = 92      # 17 * 20 = 340 bytes: native sub-strip descriptors (ends at 432)

# Stock RAM / ROM addresses (Nikon Z30 C 1.20).
UI_MODES_STATE = 0xC2588E6C   # +2 = active ui_mode byte
UI_MODES_EVENT = 0xC2588C04   # event flag object posted with 0x20
UI_POST_EVENT = 0x1042702E    # (event_obj, bits)
UI_SET_PROP = 0x104270BE      # (prop_id, value)

STRIP_STATE = 0xC1828BE4      # +0 = subtitle mode (0=title, 1=main name, 2=sub name), +1 = strip_type
STRIP_FLAG_ADDR = 0xC20195EC  # +0 = layout flag (0 = 2-row strip with sub-row)
STRIP_ROW0_GEO = 0xC2019310   # +0x0C (u16) = Row 0 dial icon (0x1082 rear/main, matching stock & i-menu)
STRIP_ROW1_GEO = 0xC2019338   # +0x0C (u16) = Row 1 dial icon (0x1081 front/sub, matching stock & i-menu)
DIAL_ICON_FRONT = 0x1081      # stock front/sub-command dial icon (44x40 MASK)
DIAL_ICON_REAR = 0x1082       # stock rear/main-command dial icon (44x40 MASK)
STRIP_CBS_DST = 0xC201936C    # active 5-word callback table
STRIP_DESC = 0xC2019380       # active 28-byte strip descriptor
STRIP_DLIST = 0xC2019450      # strip display list
STRIP_RET0 = 0x1030FF5D       # stock Thumb stub returning 0 (cbs[3])
STRIP_GET_PROP = 0x10484D90   # (prop_id) -> value
STRIP_CREATE_TITLE = 0x1030BDF8  # (stock_text_id, control_id)
STRIP_CREATE_DYN = 0x1030CDDA    # (entry_idx) -> creates dynamic ASCII widget 0x2000+idx
STRIP_SHOW_ASCII = 0x1030CEAC    # (entry_idx, char* ascii) -> updates bottom bar text
STRIP_TICK_FN = 0x1030C750       # strip poll/animate/name/redraw pass
STRIP_COMMIT_OSD = 0x1032427E    # commit OSD framebuffer

STRIP_FLAGS_TBL = 0x10740F88  # u8[25]
STRIP_TITLE_TBL = 0x10740FA4  # u32[25]
STRIP_POST_TBL = 0x10740EC0   # fn*[25]
STRIP_UPD_TBL = 0x10740F24    # fn*[25]

FIND_CONTROL = 0x10454210     # (control_id, display_list) -> widget
WIDGET_SET = 0x104546C2       # (widget, id_or_slot, kind: 0=none, 1=stock, 2=dynamic ASCII)
TEXT_SLOT_ASCII = 0x10454EFE  # (char* ascii, slot, style)
STRIP_TEXT_STYLE = 101        # centered bold strip text with shadow (0xC1828E70[1].style)

# Exact stock instruction windows at the 11 hook sites (all < 0x10700000, writable in card builds).
HOOKS = dict(
    mode_to_ui=(0x10080908, bytes.fromhex('0146002019290fd2')),
    ui_notify=(0x1052E242, bytes.fromhex('2de9f041334e04460125')),
    ui_apply_1a0b=(0x1052E522, bytes.fromhex('2de9f041854c0546a078')),
    strip_map_1a0b=(0x10310120, bytes.fromhex('2de9f04141f60b2074f132fe')),
    strip_setup_flag=(0x1030BE78, bytes.fromhex('3c4904f1280265785b5d0b70')),
    strip_setup_cbs=(0x1030BEA4, bytes.fromhex('657804f15c01142205eb8500')),
    strip_setup_title=(0x1030BED8, bytes.fromhex('254940f200181c3151f820004146fff787ff')),
    strip_post_init=(0x1030C042, bytes.fromhex('d948617850f8210000b18047')),
    strip_dial_act=(0x1030C1F4, bytes.fromhex('2de9f14f714a82b0684c')),
    strip_tick_upd=(0x1030C788, bytes.fromhex('234927483839497850f82110')),
    strip_ceac_hide=(0x1030CF14, bytes.fromhex('6248407814280dd0')),
)

SIZES = dict(
    strip_init=480,
    strip_update=320,
    strip_name_cb=320,
    strip_str_name_cb=192,
    h_mode_to_ui=64,
    h_ui_notify=96,
    h_ui_apply_1a0b=96,
    h_strip_map_1a0b=96,
    h_strip_setup_flag=80,
    h_strip_setup_cbs=128,
    h_strip_setup_title=192,
    h_strip_post_init=112,
    h_strip_dial_act=80,
    h_strip_tick_upd=80,
    h_strip_ceac_hide=64,
)


def check_stock(im):
    for name, (site, stock) in HOOKS.items():
        if im.read(site, len(stock)) != stock:
            raise ValueError(f'Unexpected stock code at Photo LUT dial strip hook {name} ({site:#x})')


def add(plan, control, plut_ctrl, plut_feat, menu, plut_ascii_label, plut_title_slot):
    """Install the 17 dial strip icons, 2-row strip callbacks, and 11 UI State 9 hooks."""
    im = plan.image
    check_stock(im)

    platform_dir = files('z30_extensions.platform')
    dial_pngs = [(platform_dir.joinpath(f'dial_icon_plut_{i}.png').read_bytes(), images.MASK)
                 for i in range(LUT_COUNT)]
    dial_icon_base = images.register(plan, dial_pngs)
    fallback_icon = plan.alloc(struct.pack('<H', dial_icon_base))
    fallback_sub = plan.alloc(struct.pack('<5I', 0, 3, 0, 0, 0))
    str_tile_ptrs = plan.alloc(struct.pack('<4I', *(plan.alloc(s) for s in (b'100%\0', b'75%\0', b'50%\0', b'25%\0'))))
    str_cap_ptrs = plan.alloc(struct.pack('<4I', *(plan.alloc(s) for s in (
        b'Strength: 100%\0', b'Strength: 75%\0', b'Strength: 50%\0', b'Strength: 25%\0'))))

    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}
    ext = lambda table, name: n(int(table[name], 16))
    plut_fns = plut_ctrl['functions']
    slot_name_fn = int(plut_feat['slot_name'], 16) & ~1

    codes = {}

    # strip_init(): keep stock Row 0 / Row 1 dial icons (rear/main dial = LUT on top, front/sub dial
    # = Strength on bottom, matching stock Fn strips and i-menu), populate RAM strip_state & STRIP_DESC.
    codes['strip_init'] = f'''push {{r4-r9,lr}};sub sp,#4;
        {c('r0', STRIP_ROW0_GEO)}movw r1,#{DIAL_ICON_REAR};strh r1,[r0,#0xc];
        {c('r0', STRIP_ROW1_GEO)}movw r1,#{DIAL_ICON_FRONT};strh r1,[r0,#0xc];
        {ext(menu, 'ensure')}
        {ext(control, 'fnkey_get')}mov r4,r0;cmp r4,#0;beq si_fallback;
        add r0,r4,#{ST_SLOTS};{ext(plut_fns, 'plut_list')}mov r5,r0;
        cmp r5,#0;bne si_hi;movs r0,#0;strb r0,[r4,#{ST_SLOTS}];movs r5,#1;
        si_hi:cmp r5,#{LUT_COUNT};it hi;movhi r5,#{LUT_COUNT};
        add r7,r4,#{ST_SLOTS};add r8,r4,#{ST_ICONS};movs r6,#0;{c('r2', dial_icon_base)}
        si_ic:ldrb r0,[r7,r6];cmp r0,#{LUT_COUNT - 1};it hi;movhi r0,#0;
        add r0,r0,r2;strh r0,[r8,r6,lsl #1];adds r6,#1;cmp r6,r5;blo si_ic;
        movs r8,#0;movs r9,#0;{ext(plut_fns, 'plut_get')}cmp r0,#0;beq si_subs;
        ldr r9,[r0,#{PLUT_STRENGTH_OFF}];cmp r9,#{STR_COUNT - 1};it hi;movhi r9,#0;
        ldr r1,[r0];movs r6,#0;
        si_find:ldrb r0,[r7,r6];cmp r0,r1;beq si_found;adds r6,#1;cmp r6,r5;blo si_find;b si_subs;
        si_found:mov r8,r6;
        si_subs:add r0,r4,#{ST_SUBS};movs r6,#0;{c('r3', str_tile_ptrs)}
        si_slp:ldrb r1,[r7,r6];cmp r1,#0;bne si_sact;
        movs r1,#0;movs r2,#3;str r1,[r0,#0];str r2,[r0,#4];str r1,[r0,#8];str r1,[r0,#12];str r1,[r0,#16];
        b si_snxt;
        si_sact:movs r1,#{STR_COUNT};movs r2,#3;str r1,[r0,#0];str r2,[r0,#4];str r9,[r0,#8];
        movs r1,#1;str r1,[r0,#12];str r3,[r0,#16];
        si_snxt:adds r0,#20;adds r6,#1;cmp r6,r5;blo si_slp;
        str r5,[r4,#{ST_COUNT}];str r8,[r4,#{ST_LAST_IDX}];
        str r9,[r4,#{ST_LAST_STR}];movs r0,#0;str r0,[r4,#{ST_LAST_DIR}];str r0,[r4,#{ST_STR_DIR}];
        {c('r0', STRIP_DESC)}
        str r5,[r0,#0];
        movs r1,#1;strb r1,[r0,#4];
        str r8,[r0,#8];
        cmp r5,#1;ite hi;movhi r1,#1;movls r1,#0;str r1,[r0,#0xc];
        movs r1,#0;str r1,[r0,#0x10];
        add r2,r4,#{ST_ICONS};str r2,[r0,#0x14];
        add r2,r4,#{ST_SUBS};str r2,[r0,#0x18];
        add sp,#4;pop {{r4-r9,pc}};
        si_fallback:{c('r0', STRIP_DESC)}
        movs r1,#1;str r1,[r0,#0];strb r1,[r0,#4];
        movs r1,#0;str r1,[r0,#8];str r1,[r0,#0xc];str r1,[r0,#0x10];
        {c('r2', fallback_icon)}str r2,[r0,#0x14];
        {c('r2', fallback_sub)}str r2,[r0,#0x18];
        add sp,#4;pop {{r4-r9,pc}};'''

    # strip_update(r0 = info_buf) -> 1 if Row 0 (LUT) or Row 1 (Strength) changed, else 0.
    # Clears the unused dial delta word so stale prop 5/6 values never interfere.
    codes['strip_update'] = f'''push {{r4-r8,lr}};mov r4,r0;
        {ext(control, 'fnkey_get')}mov r5,r0;cmp r5,#0;beq su_no;
        ldr r6,[r5,#{ST_COUNT}];cmp r6,#0;beq su_no;
        {ext(plut_fns, 'plut_get')}mov r8,r0;cmp r8,#0;beq su_no;
        cmp r6,#1;bls su_chk_str;
        ldr r1,[r8];add r2,r5,#{ST_SLOTS};movs r7,#0;
        su_find:ldrb r3,[r2,r7];cmp r3,r1;beq su_found;adds r7,#1;cmp r7,r6;blo su_find;movs r7,#0;
        su_found:ldr r2,[r5,#{ST_LAST_IDX}];cmp r2,r7;beq su_chk_str;
        ldr r3,[r5,#{ST_LAST_DIR}];str r3,[r4,#0];
        movs r0,#0;str r0,[r4,#4];str r0,[r5,#{ST_LAST_DIR}];
        movs r0,#1;strb r0,[r4,#8];
        strb r2,[r4,#0x1c];strb r7,[r4,#0x1e];strb r6,[r4,#0x20];
        str r7,[r5,#{ST_LAST_IDX}];
        movs r0,#1;pop {{r4-r8,pc}};
        su_chk_str:ldr r2,[r5,#{ST_LAST_IDX}];cmp r2,#0;beq su_no;
        ldr r7,[r8,#{PLUT_STRENGTH_OFF}];cmp r7,#{STR_COUNT - 1};it hi;movhi r7,#0;
        ldr r2,[r5,#{ST_LAST_STR}];cmp r2,r7;beq su_no;
        ldr r3,[r5,#{ST_STR_DIR}];movs r0,#0;str r0,[r4,#0];str r3,[r4,#4];str r0,[r5,#{ST_STR_DIR}];
        movs r0,#2;strb r0,[r4,#8];
        strb r2,[r4,#0x1c];strb r7,[r4,#0x1e];movs r0,#{STR_COUNT};strb r0,[r4,#0x20];
        str r7,[r5,#{ST_LAST_STR}];
        movs r0,#1;pop {{r4-r8,pc}};
        su_no:movs r0,#0;pop {{r4-r8,pc}};'''

    # strip_name_cb(r0 = idx, r1 = sub): format "OFF" / "NN <name>" / "LUT NN" into stack buffer,
    # display via 0x1030CEAC(1, buf), and mark subtitle mode [0xC1828BE4] = 1.
    codes['strip_name_cb'] = f'''push {{r4-r7,lr}};sub sp,#52;mov r4,r0;movs r5,#0;
        {ext(control, 'fnkey_get')}cmp r0,#0;beq nc_slot;
        ldr r1,[r0,#{ST_COUNT}];cmp r4,r1;bhs nc_slot;
        add r0,r0,#{ST_SLOTS};ldrb r5,[r0,r4];
        nc_slot:cmp r5,#0;bne nc_lut;
        {c('r0', OFF_KEY)}str r0,[sp,#0];b nc_show;
        nc_lut:mov r0,r5;{n(slot_name_fn)}mov r6,r0;
        ldrb r0,[r6];cmp r0,#0;beq nc_bare;
        ldr r0,[r6];{c('r1', int.from_bytes(b'LUT ', 'little'))}cmp r0,r1;bne nc_pref;
        mov r1,sp;b nc_cp0;
        nc_pref:movs r1,#10;udiv r2,r5,r1;mls r3,r2,r1,r5;
        adds r2,#48;adds r3,#48;strb r2,[sp,#0];strb r3,[sp,#1];
        movs r0,#32;strb r0,[sp,#2];
        add r1,sp,#3;
        nc_cp0:movs r2,#0;
        nc_cp:ldrb r3,[r6,r2];strb r3,[r1,r2];cmp r3,#0;beq nc_show;
        adds r2,#1;cmp r2,#36;blo nc_cp;movs r3,#0;strb r3,[r1,r2];b nc_show;
        nc_bare:{c('r0', int.from_bytes(b'LUT ', 'little'))}str r0,[sp,#0];
        movs r1,#10;udiv r2,r5,r1;mls r3,r2,r1,r5;
        adds r2,#48;adds r3,#48;strb r2,[sp,#4];strb r3,[sp,#5];
        movs r0,#0;strb r0,[sp,#6];
        nc_show:movs r0,#1;mov r1,sp;{n(STRIP_SHOW_ASCII)}
        {c('r0', STRIP_STATE)}movs r1,#1;strb r1,[r0];
        add sp,#52;pop {{r4-r7,pc}};'''

    # strip_str_name_cb(r0 = main_idx, r1 = sub_idx): display "Strength: 100%".."25%" via 0x1030CEAC,
    # sync sub[1..count-1].sel = sub_idx (global strength), and mark subtitle mode [0xC1828BE4] = 2.
    codes['strip_str_name_cb'] = f'''push {{r4-r6,lr}};mov r4,r1;cmp r4,#{STR_COUNT - 1};it hi;movhi r4,#0;
        {ext(control, 'fnkey_get')}cmp r0,#0;beq sn_show;
        ldr r5,[r0,#{ST_COUNT}];cmp r5,#1;bls sn_show;
        add r6,r0,#{ST_SUBS + 20};movs r2,#1;
        sn_sync:str r4,[r6,#8];adds r6,#20;adds r2,#1;cmp r2,r5;blo sn_sync;
        sn_show:{c('r2', str_cap_ptrs)}ldr r1,[r2,r4,lsl #2];movs r0,#1;{n(STRIP_SHOW_ASCII)}
        {c('r0', STRIP_STATE)}movs r1,#2;strb r1,[r0];
        pop {{r4-r6,pc}};'''

    # --- Layer 1 hooks: dial_mode (0x19) -> ui_mode (0x18) -> prop 0x1A0B (0x17) ---

    # 1. MODE_TO_UI @ 0x10080908
    codes['h_mode_to_ui'] = f'''cmp r0,#{BIND_MODE};bne m_stock;
        movs r0,#{UI_MODE};bx lr;
        m_stock:mov r1,r0;movs r0,#0;cmp r1,#0x19;bhs m_ret;
        ldr.w pc,={0x10080910 | 1};
        m_ret:bx lr;'''

    # 2. UI_NOTIFY @ 0x1052E242 (skips out-of-bounds 0xC2589178[0x18] write)
    codes['h_ui_notify'] = f'''cmp r0,#{UI_MODE};bne un_stock;
        {c('r1', UI_MODES_STATE)}strb r0,[r1,#2];
        {c('r0', UI_MODES_EVENT)}movs r1,#0x20;
        ldr.w pc,={UI_POST_EVENT | 1};
        un_stock:push.w {{r4-r8,lr}};{c('r6', UI_MODES_STATE)}mov r4,r0;movs r5,#1;
        ldr.w pc,={0x1052E24C | 1};'''

    # 3. UI_APPLY_1A0B @ 0x1052E522 (writes 0x1A0B = 0x17 and skips 0xC2589178[0x18] read)
    codes['h_ui_apply_1a0b'] = f'''push.w {{r4-r8,lr}};
        {c('r4', UI_MODES_STATE)}mov r5,r0;ldrb r0,[r4,#2];
        cmp r0,#{UI_MODE};bne ua_stock;
        movw r0,#0x1a0b;movs r1,#{STRIP_1A0B};{n(UI_SET_PROP)}
        movs r7,#0;ldr.w pc,={0x1052E554 | 1};
        ua_stock:ldr.w pc,={0x1052E52C | 1};'''

    # --- Layer 2 hooks: UI State 9 horizontal strip engine (strip_type = 0x19) ---

    # 4. STRIP_MAP_1A0B @ 0x10310120
    codes['h_strip_map_1a0b'] = f'''push.w {{r4-r8,lr}};
        movw r0,#0x1a0b;{n(STRIP_GET_PROP)}
        cmp r0,#{STRIP_1A0B};bne sm_stock;
        {c('r1', STRIP_STATE)}movs r0,#{STRIP_TYPE};strb r0,[r1,#1];
        movs r0,#1;pop.w {{r4-r8,pc}};
        sm_stock:ldr.w pc,={0x1031012C | 1};'''

    # 5. STRIP_SETUP_FLAG @ 0x1030BE78 (flag = 0: 2-row strip with sub-row, preserves r0!)
    codes['h_strip_setup_flag'] = f'''{c('r1', STRIP_FLAG_ADDR)}
        add.w r2,r4,#0x28;ldrb r5,[r4,#1];
        cmp r5,#{STRIP_TYPE};bne sf_stock;
        movs r3,#0;b sf_store;
        sf_stock:ldrb r3,[r3,r5];
        sf_store:strb r3,[r1];
        ldr.w pc,={0x1030BE84 | 1};'''

    # 6. STRIP_SETUP_CBS @ 0x1030BEA4 (installs callback table and runs strip_init)
    codes['h_strip_setup_cbs'] = f'''ldrb r5,[r4,#1];cmp r5,#{STRIP_TYPE};bne sc_stock;
        {c('r0', STRIP_CBS_DST)}
        {c('r1', f['strip_name_cb'] | 1)}{c('r2', f['strip_str_name_cb'] | 1)}
        str r1,[r0,#0];str r2,[r0,#4];
        movs r2,#0;{c('r3', STRIP_RET0)}
        str r2,[r0,#8];str r3,[r0,#12];str r2,[r0,#16];
        {n(f['strip_init'])}
        ldr.w pc,={0x1030BEC6 | 1};
        sc_stock:add.w r1,r4,#0x5c;movs r2,#0x14;add.w r0,r5,r5,lsl #2;
        ldr.w pc,={0x1030BEB0 | 1};'''

    # 7. STRIP_SETUP_TITLE @ 0x1030BED8 (creates widget 0x100 switched cleanly 1 -> 0 -> 2 to "Photo LUT")
    codes['h_strip_setup_title'] = f'''movw r8,#0x100;cmp r0,#{STRIP_TYPE};bne st_stock;
        {c('r0', plut_ascii_label)}{c('r1', plut_title_slot)}movs r2,#{STRIP_TEXT_STYLE};{n(TEXT_SLOT_ASCII)}
        movw r0,#0x22c;mov r1,r8;{n(STRIP_CREATE_TITLE)}
        mov r0,r8;{c('r1', STRIP_DLIST)}{n(FIND_CONTROL)}
        cmp r0,#0;beq st_done;
        push {{r4,r5}};mov r4,r0;
        movs r1,#0;movs r2,#0;{n(WIDGET_SET)}
        mov r0,r4;{c('r1', plut_title_slot)}movs r2,#2;{n(WIDGET_SET)}
        pop {{r4,r5}};
        st_done:ldr.w pc,={0x1030BEEA | 1};
        st_stock:{c('r1', STRIP_TITLE_TBL)}ldr.w r0,[r1,r0,lsl #2];mov r1,r8;{n(STRIP_CREATE_TITLE)}
        ldr.w pc,={0x1030BEEA | 1};'''

    # 8. STRIP_POST_INIT @ 0x1030C042 (creates dynamic ASCII widgets 0x2001 / 0x2003 for 0x1030CEAC)
    codes['h_strip_post_init'] = f'''ldrb r1,[r4,#1];cmp r1,#{STRIP_TYPE};bne sp_stock;
        movs r0,#1;{n(STRIP_CREATE_DYN)}
        movs r0,#3;{n(STRIP_CREATE_DYN)}
        ldr.w pc,={0x1030C04E | 1};
        sp_stock:{c('r0', STRIP_POST_TBL)}ldr.w r0,[r0,r1,lsl #2];cmp r0,#0;beq sp_done;blx r0;
        sp_done:ldr.w pc,={0x1030C04E | 1};'''

    # 9. STRIP_DIAL_ACT @ 0x1030C1F4 (no-op for our strip_type; fn_dial_try drives all dial updates)
    codes['h_strip_dial_act'] = f'''{c('r1', STRIP_STATE)}ldrb r1,[r1,#1];
        cmp r1,#{STRIP_TYPE};bne sd_stock;
        bx lr;
        sd_stock:push.w {{r0,r4-r11,lr}};{c('r2', STRIP_DLIST)}sub sp,#8;{c('r4', STRIP_STATE)}
        ldr.w pc,={0x1030C1FE | 1};'''

    # 10. STRIP_TICK_UPD @ 0x1030C788 (dispatches our strip_update callback)
    codes['h_strip_tick_upd'] = f'''{c('r1', STRIP_STATE)}ldrb r1,[r1,#1];
        cmp r1,#{STRIP_TYPE};bne su_stock;
        {c('r1', f['strip_update'] | 1)}ldr.w pc,={0x1030C794 | 1};
        su_stock:{c('r0', STRIP_UPD_TBL)}ldr.w r1,[r0,r1,lsl #2];
        ldr.w pc,={0x1030C794 | 1};'''

    # 11. STRIP_CEAC_HIDE @ 0x1030CF14 (hides title widget 0x100 when 0x1030CEAC draws LUT/Strength name)
    codes['h_strip_ceac_hide'] = f'''{c('r0', STRIP_STATE)}ldrb r0,[r0,#1];
        cmp r0,#{STRIP_TYPE};beq ch_hide;
        cmp r0,#0x14;beq ch_hide;
        ldr.w pc,={0x1030CF1C | 1};
        ch_hide:ldr.w pc,={0x1030CF38 | 1};'''

    for name, source in codes.items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))

    for key, (site, stock) in HOOKS.items():
        plan.edit(site, jump(site, f[f'h_{key}'], len(stock)),
                  f'Photo LUT dial strip: {key}', stock)

    info = dict(
        bind_mode=hex(BIND_MODE),
        ui_mode=hex(UI_MODE),
        strip_1a0b=hex(STRIP_1A0B),
        strip_type=hex(STRIP_TYPE),
        dial_icon_base=hex(dial_icon_base),
        dial_icon_count=LUT_COUNT,
        functions={k: hex(v | 1) for k, v in f.items()},
        hooks={k: hex(site) for k, (site, _) in HOOKS.items()},
    )
    plan.features['fn_lut_strip'] = info
    return info
