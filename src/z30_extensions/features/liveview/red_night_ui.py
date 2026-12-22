# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Astro Red Night Mode menu page (Z8-style Mode 1 all-display & Mode 2 OSD/Menu/HUD-only).

Hardware mechanism (Z30 C 1.20 Milbeaut DISP1, verified on real Z30 C 1.20 + DISPFULL.BIN):
  - Mode 1 (1..3, All screens): uses LCD Output RGB Gamma LUT (0x10281b4c + 0x1028a05c +
    0x20145510) to scale R (100% / 55% / 28%) and zero G & B on ALL LCD screens (LiveView,
    Menus, Playback) — matching Nikon Z8 Warm Display Colors Mode 1.
  - Mode 2 (4..5, Menu + LiveView HUD + Playback info): keeps LCD Output RGB Gamma LUT at
    stock (so LiveView video & Playback photos stay 100% normal color!) and programs the
    dedicated hardware LCD GR0 (OSD) YCbCr->RGB matrix (GRY2R at 0x20146840..0x20146848,
    latched via GRRPGEN 0x20146110) to pure luminance-to-red (R = 1.0*Y or 0.55*Y, G = 0,
    B = 0). Zero CPU overhead; turns all menus, i-menu, LiveView HUD icons/text/AF boxes,
    and Playback EXIF/histogram overlays pure red while leaving the image untouched!

State block after the 44-byte page object (36 bytes):
  +0   mode        (0 OFF, 1 M1 Red, 2 M1 Dim, 3 M1 Ultra-dim, 4 M2 Menu/UI red, 5 M2 Menu/UI dim)
  +4   fd          (settings file handle)
  +8   unused      (enabled_max = 0)
  +12  apply_count (number of hardware gamma/GRY2R updates performed)
  +16  hook_count  (number of disp_set_output_rgb_gamma interceptions)
  +20  last_bank   (last gamma bank written, 0 or 1)
  +24  last_ret    (last return code from disp_set_output_rgb_gamma)
  +28  applied_lvl (effective gamma level currently loaded: 0..3)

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
    'Mode 2: Menu/UI red',
    'Mode 2: Menu/UI dim',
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
LCD_GR_TRG = 0x20146100         # bit 0 = LCD GR0 (OSD) block active (0x3 when running)
LCD_GR_RPGEN = 0x20146110       # bit 0 = LCD GR0 register reflection enable
LCD_GR_Y2R0 = 0x20146840        # LCD GR0 Y2R Row 0 (R): stock 0x005A0040 (+64*Y + 90*Cr)
LCD_GR_Y2R1 = 0x20146844        # LCD GR0 Y2R Row 1 (G): stock 0x00D2EA40 (+64*Y - 22*Cb - 46*Cr)
LCD_GR_Y2R2 = 0x20146848        # LCD GR0 Y2R Row 2 (B): stock 0x00007140 (+64*Y + 113*Cb)
GR_Y2R_STOCK = (0x005A0040, 0x00D2EA40, 0x00007140)
GR_Y2R_RED = 0x00000040         # R = +64*Y (100% pure luminance -> red), G = 0, B = 0
GR_Y2R_DIM = 0x00000023         # R = +35*Y (~55% pure luminance -> red), G = 0, B = 0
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
    rednight_effective=48,
    rednight_apply_osd=144,
    rednight_apply=480,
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
    # rednight_effective(r0=mode 0..5) -> r0 = effective LCD output gamma level (0..3).
    # Mode 1..3: returns 1..3 (all-screen red via RGB gamma LUT).
    # Mode 0 or Mode 2 (4..5): returns 0 (stock LCD RGB gamma LUT; Mode 2 tints OSD via GRY2R).
    codes['rednight_effective'] = '''
        cmp r0,#3;it hi;movhi r0,#0;bx lr;'''
    # rednight_apply_osd(r0=mode 0..5): program LCD GR0 (OSD) hardware Y2R matrix (0x20146840..48).
    # Mode 4 -> pure red 100%, Mode 5 -> pure red 55%, all other modes -> stock BT.601.
    codes['rednight_apply_osd'] = f'''
        {c('r1',LCD_GR_TRG)}ldr r2,[r1];tst r2,#1;beq osd_ret;
        {c('r1',LCD_GR_Y2R0)}
        cmp r0,#4;beq osd_red;
        cmp r0,#5;beq osd_dim;
        {c('r2',GR_Y2R_STOCK[0])}str r2,[r1,#0];
        {c('r2',GR_Y2R_STOCK[1])}str r2,[r1,#4];
        {c('r2',GR_Y2R_STOCK[2])}str r2,[r1,#8];
        b osd_latch;
        osd_red:movs r2,#{GR_Y2R_RED};b osd_mono;
        osd_dim:movs r2,#{GR_Y2R_DIM};
        osd_mono:movs r3,#0;str r2,[r1,#0];str r3,[r1,#4];str r3,[r1,#8];
        osd_latch:{c('r1',LCD_GR_RPGEN)}movs r2,#1;str r2,[r1];dsb sy;
        osd_ret:bx lr;'''
    # rednight_apply(r0=mode 0..5) -> r0 = 1 if applied, 0 otherwise.
    # Applies both LCD GR0 Y2R (for Mode 2 OSD-only) and LCD RGB Output Gamma LUT (for Mode 1).
    codes['rednight_apply'] = f'''push {{r4-r8,lr}};sub sp,#216;mov r5,r0;
        {call('rednight_apply_osd')}
        mov r0,r5;{call('rednight_effective')}mov r4,r0;
        {c('r0',LCD_OUT_TRG)}ldr r1,[r0];tst r1,#1;beq fail;
        {c('r0',LCD_MGR)}ldr r6,[r0,#0x1c];cmp r6,#0;beq fail;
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
        mov r0,r5;{call('rednight_apply')}
        {call('rednight_save')}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    plan.rednight_get = f['rednight_get']
    plan.rednight_apply = f['rednight_apply']
    plan.rednight_apply_osd = f['rednight_apply_osd']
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
