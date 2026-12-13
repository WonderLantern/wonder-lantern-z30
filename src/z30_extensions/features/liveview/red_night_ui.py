# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Astro Red Night Mode menu page (Z8-style Mode 1 all-display & Mode 2 menu-only).

Hardware mechanism (Z30 C 1.20 Milbeaut DISP LCD Output RGB Gamma LUT, verified on real
Z30 C 1.20 hardware + DISPFULL.BIN):
  - Stock 0x10281b4c(r_u16[33], g_u16[33], b_u16[33]) computes the current stock LCD RGB
    gamma curves (including the user's Monitor Color Balance).
  - Stock 0x1028a05c(ctx, bank, r_u16[33], g_u16[33], b_u16[33]) writes all 33 entries of
    R, G, B into the inactive DISP LUT SRAM bank (0x24045000..0x240453FF + ctx->tbl_offset).
  - Flipping bit 2 of 0x20145510 (TBLCTL) commits the bank atomically on the next VSYNC.
  - Mode 1 (1..3): applies pure red (100% / 55% / 28%) on ALL LCD screens (LiveView, Menus,
    Playback) — matching Nikon Z8 Warm Display Colors Mode 1.
  - Mode 2 (4..5): applies pure red (100% / 55%) ONLY when a menu/setting screen is open
    (MENU_STACK count > 0, i-menu VIEW_KIND == 3, or OVERLAY_BUSY0/1 != 0) and restores
    stock color on Shooting LiveView and Playback — matching Nikon Z8 Warm Display Colors
    Mode 2.

State block after the 44-byte page object (36 bytes):
  +0   mode        (0 OFF, 1 M1 Red, 2 M1 Dim, 3 M1 Ultra-dim, 4 M2 Menu red, 5 M2 Menu dim)
  +4   fd          (settings file handle)
  +8   unused      (enabled_max = 0)
  +12  apply_count (number of hardware gamma updates performed)
  +16  hook_count  (number of disp_set_output_rgb_gamma interceptions)
  +20  last_bank   (last bank written, 0 or 1)
  +24  last_ret    (last return code from disp_set_output_rgb_gamma)
  +28  applied_lvl (effective level currently loaded in LCD gamma: 0..3)

Persisted in Z30/WL.CFG under tag RNM1 (0x314D4E52).
"""
import struct
from ...assembly import assemble, constant as c, invoke as n
from ..menu.slots import BLOCKS, shared_choice_multi
from ..menu.ui import list_top

PAGE_INDEX = 991   # 990 = shared choice picker
LABELS = (
    'OFF',
    'Mode 1: Red',
    'Mode 1: Dim',
    'Mode 1: Ultra-dim',
    'Mode 2: Menu red',
    'Mode 2: Menu dim',
)
ROWS = len(LABELS)
DEFAULT = 0
TITLE_SLOT, LABEL_SLOT, MARK_SLOT = shared_choice_multi('rednight')
ROOT_SLOT, CURRENT_SLOT = BLOCKS['rednight_root'][0], BLOCKS['rednight_value'][0]
MAGIC = 0x314D4E52  # RNM1
STATE_BYTES = 36
TITLE = 'Red night mode'

LCD_MGR = 0xC1808170            # [LCD_MGR + 0x1C] = LCD DISP ctx
LCD_OUT_TRG = 0x20145200        # bit 0 = LCD Output Data Block active
LCD_TBLCTL = 0x20145510         # bit 1 = RGB gamma EN, bit 2 = bank sel, bit 16 = active bank
MENU_STACK = 0xC181E4F0         # [MENU_STACK] = stack hdr; [hdr + 8] > 0 while full-screen menu open
VIEW_KIND = 0xC18292AC          # u8: 0=photo LV, 3=i-menu, 6=video LV
OVERLAY_BUSY0 = 0xC2016904      # non-zero when setting popup overlay is over LiveView
OVERLAY_BUSY1 = 0xC20168F8      # non-zero when setting popup overlay is over LiveView
COMPUTE_LCD_GAMMA = 0x10281B4C  # (u16 r[33], u16 g[33], u16 b[33]) -> pure leaf
DISP_SET_RGB_GAMMA = 0x1028A05C
DISP_SET_RGB_GAMMA_RESUME = 0x1028A064
DISP_OUT_BASE = 0x20141000

# Effective red level (0..3) -> R-channel Q8 scale factor (0=stock, 1=100%, 2=55%, 3=28%)
R_SCALES = (256, 256, 140, 72)

STATE_APPLIES = 12
STATE_HOOKS = 16
STATE_LAST_BANK = 20
STATE_LAST_RET = 24
STATE_APPLIED_LVL = 28

SIZES = dict(
    rednight_get=96,
    rednight_stock_gamma=32,
    rednight_effective=128,
    rednight_apply=416,
    rednight_labels=384,
    rednight_page_labels=448,
    rednight_open=160,
    rednight_action=320,
    rednight_save=640,
    rednight_restore=640,
    rednight_close=128,
)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    strings = {k: resources.alloc(v) for k, v in dict(title=TITLE, empty='', mark='*').items()}
    labels = plan.alloc(struct.pack(f'<{ROWS}I', *(resources.alloc(s) for s in LABELS)))
    scales = plan.alloc(struct.pack('<4I', *R_SCALES))
    path = plan.alloc(b'A:\\WL-RED.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(
        f, path, state_get='rednight_get', close='rednight_close',
        magic=MAGIC, enabled_offset=8, selected_offset=0, fd_offset=4,
        enabled_max=0, selected_max=ROWS - 1, load_sound=False,
    )
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'rednight_save'), ('restore_settings', 'rednight_restore'),
        ('settings_close', 'rednight_close'))}
    codes['rednight_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    codes['rednight_stock_gamma'] = f'''
        push.w {{r0, r1, r2, r3, r4, r5, r6, r7, r8, r9, r10, r11, lr}};
        {c('r2', DISP_OUT_BASE)}
        mov r5, r1;
        ldr.w pc, ={DISP_SET_RGB_GAMMA_RESUME | 1};'''
    # rednight_effective(r0=mode 0..5) -> r0 = effective red level (0..3) for current screen.
    # Mode 1..3: returns 1..3 always. Mode 4..5 (Mode 2): returns (mode - 3) iff full-screen
    # menu stack is non-empty (MENU_STACK->count > 0), i-menu is open (VIEW_KIND == 3), or
    # a setting overlay is active (OVERLAY_BUSY0/1 != 0); else 0.
    codes['rednight_effective'] = f'''
        cmp r0,#3;bls ret_ok;
        cmp r0,#{ROWS - 1};bhi ret_zero;
        {c('r1',MENU_STACK)}ldr r1,[r1];cmp r1,#0;beq chk_view;
        ldr r1,[r1,#8];cmp r1,#0;bne m2_on;
        chk_view:{c('r1',VIEW_KIND)}ldrb r1,[r1];cmp r1,#3;beq m2_on;
        {c('r1',OVERLAY_BUSY0)}ldr r1,[r1];cmp r1,#0;bne m2_on;
        {c('r1',OVERLAY_BUSY1)}ldr r1,[r1];cmp r1,#0;beq ret_zero;
        m2_on:subs r0,r0,#3;bx lr;
        ret_zero:movs r0,#0;
        ret_ok:bx lr;'''
    # rednight_apply(r0=effective_level 0..3) -> r0 = 1 if applied, 0 otherwise.
    codes['rednight_apply'] = f'''push {{r4-r8,lr}};sub sp,#216;mov r4,r0;
        {c('r0',LCD_OUT_TRG)}ldr r1,[r0];tst r1,#1;beq fail;
        {c('r0',LCD_MGR)}ldr r6,[r0,#0x1c];cmp r6,#0;beq fail;
        cmp r4,#3;it hi;movhi r4,#0;
        add r0,sp,#8;add r1,sp,#76;add r2,sp,#144;{n(COMPUTE_LCD_GAMMA)}
        cmp r4,#0;beq do_write;
        {c('r0',scales)}ldr r5,[r0,r4,lsl #2];
        add r1,sp,#8;add r2,sp,#76;add r3,sp,#144;movs r7,#0;movs r8,#0;
        xform:
        ldrh r0,[r1,r7,lsl #1];mul r0,r0,r5;lsrs r0,r0,#8;strh r0,[r1,r7,lsl #1];
        strh r8,[r2,r7,lsl #1];
        strh r8,[r3,r7,lsl #1];
        adds r7,#1;cmp r7,#33;blo xform;
        do_write:
        {c('r0',LCD_TBLCTL)}ldr r7,[r0];
        ubfx r5,r7,#16,#1;eor r5,r5,#1;
        add r0,sp,#144;str r0,[sp,#0];
        mov r0,r6;mov r1,r5;add r2,sp,#8;add r3,sp,#76;
        {call('rednight_stock_gamma')}
        mov r8,r0;
        {call('rednight_get')}cmp r0,#0;beq chk_ret;
        str r5,[r0,#{STATE_LAST_BANK}];str r8,[r0,#{STATE_LAST_RET}];
        chk_ret:cmp r8,#0;bne fail;
        bic r7,r7,#4;lsl r1,r5,#2;orr r7,r7,r1;orr r7,r7,#2;
        {c('r1',LCD_TBLCTL)}str r7,[r1];dsb sy;
        cmp r0,#0;beq ok;
        str r4,[r0,#{STATE_APPLIED_LVL}];
        ldr r1,[r0,#{STATE_APPLIES}];adds r1,#1;str r1,[r0,#{STATE_APPLIES}];
        ok:movs r0,#1;add sp,#216;pop {{r4-r8,pc}};
        fail:movs r0,#0;add sp,#216;pop {{r4-r8,pc}};'''
    codes['rednight_labels'] = f'''push {{r4-r5,lr}};
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('rednight_get')}movs r4,#0;cmp r0,#0;beq ready;
        ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:{c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r5,pc}};'''
    codes['rednight_page_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}{c('r1',TITLE_SLOT)};movs r2,#0;{call('text')}
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('rednight_get')}movs r4,#0;cmp r0,#0;beq ready;
        ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:movs r5,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r5,lsl #2];{c('r1',LABEL_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        {c('r0',strings['empty'])}cmp r5,r4;bne put;{c('r0',strings['mark'])}
        put:{c('r1',MARK_SLOT)}add r1,r1,r5;movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['rednight_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        {call('rednight_page_labels')}movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1',page_offset)}add r0,r0,r1;
        REDNIGHT_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['rednight_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        {call('rednight_get')}cmp r0,#0;beq done;str r5,[r0];dmb ish;
        mov r0,r5;{call('rednight_effective')}{call('rednight_apply')}
        {call('rednight_save')}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    plan.rednight_get = f['rednight_get']
    plan.rednight_apply = f['rednight_apply']
    plan.rednight_effective = f['rednight_effective']
    plan.rednight_stock_gamma = f['rednight_stock_gamma']
    plan.rednight_ensure = f['ensure']
    plan.rednight_scales = scales
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + STATE_BYTES, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['rednight_open'] = extension['codes']['rednight_open'].replace('REDNIGHT_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['red_night_control'] = dict(
        default=DEFAULT, page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], settings_file='Z30/WL.CFG (tag RNM1)',
        modes=list(LABELS),
        text_slots=dict(title=TITLE_SLOT, root=ROOT_SLOT, labels=LABEL_SLOT, marks=MARK_SLOT, current=CURRENT_SLOT),
        functions={k: hex(f[k] | 1) for k in SIZES}, camera_verified=True)
