# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Photo live-view integration on Z30 C 1.20. The camera owns all timing math.

Only replace Tv in a stack copy of the live timing message. No register writes,
saved exposure settings, image edits or frame skipping. See docs/starlight.md.
"""
import struct

from ...assembly import assemble, constant as c, invoke as n, jump
from ..menu.page import ListPage, Option
from ..menu.slots import BLOCKS
from ..portrait.layout import PHOTO_BACKEND, UI_SERVICE_PHASE, VIEW_KIND
from .dual import SNAPSHOT

PAGE_INDEX = 993
ROOT_SLOT, CURRENT_SLOT, FN_SLOT = range(BLOCKS['star'][0], sum(BLOCKS['star']))
LABELS = ('OFF', 'Low  1/15 s', 'Normal  1/8 s', 'High  1/4 s')
TV = (0, 750, 576, 384)
# Volatile page state (not saved): selected, reserved fd, previous nonzero selection.
PAGE = ListPage('star', PAGE_INDEX, ('Starlight view', ('星光视图', '星光視圖')),
                [Option('OFF'), Option((LABELS[1], ('弱  1/15 s', '弱  1/15 s'))),
                 Option((LABELS[2], ('标准  1/8 s', '標準  1/8 s'))), Option((LABELS[3], ('强  1/4 s', '強  1/4 s')))],
                slots=(ROOT_SLOT, CURRENT_SLOT), state_bytes=12)
# Intercept a call-free prologue, never the pair of BLs in the sensor dispatcher.
SITE, CALLER = 0x10117C30, 0x100F001F
STOCK = bytes.fromhex('7cb5 0546 a949 a94c')
RESUME = SITE + len(STOCK)
REQUEST, MESSAGE = 0xC18E4EBC, 0xC239BBC0
REC, SW0 = 0xC18C9D71, 0xC1F87A74
EXTRA = dict(star_toggle=96, star_active=256, star_timing=288)


def prepare(plan, f, resources, allocation_size):
    tv = plan.alloc(struct.pack('<4H', *TV))

    def call(name):
        return n(f[name])

    page = PAGE.prepare(plan, f, resources, allocation_size, PAGE.reserve(plan, f, EXTRA),
                        store='cmp r5,#0;beq keep_last;str r5,[r6,#8];keep_last:')
    codes = page['codes']
    codes['star_toggle'] = f'''push {{r4,lr}};{call('star_get')}cbz r0,done;
        ldr r1,[r0];cbnz r1,off;ldr r1,[r0,#8];subs r1,#1;cmp r1,#2;
        it hi;movhi r1,#1;adds r1,#1;b put;
        off:movs r1,#0;put:str r1,[r0];dmb ish;done:pop {{r4,pc}};'''
    # The stock zoom toggle at 0x103684C4 checks UI state 7 as well as
    # the zoom flag. Keep all photo timing guards in the magnified view.
    # This getter does not initialize the menu, allocate memory or touch the card.
    # Not while a pre-capture burst or a Live Photo session is still finishing after the key is up:
    # they change the sensor mode and the memory profile.
    busy = ''
    for key, function, mask in (('jpeg_controller', 'pc_busy', 3), ('live_photo', 'lp_busy', 0xFF)):
        if key in plan.features:
            other = plan.features[key]
            busy += f"{c('r0',other['state'])}{n(other['functions'][function])}tst r0,#{mask};bne no;"
    codes['star_active'] = f'''push {{r4,lr}};{call('star_get')}cmp r0,#0;beq no;
        ldr r4,[r0];subs r4,#1;cmp r4,#2;bhi no;
        {c('r1',REQUEST)}ldrb r0,[r1];cmp r0,#9;bne no;
        {c('r1',SNAPSHOT)}ldrb r0,[r1,#0x44];cmp r0,#0;bne no;
        {c('r1',REC)}ldrb r0,[r1];cmp r0,#0;bne no;
        {c('r1',PHOTO_BACKEND)}ldr r0,[r1];cmp r0,#1;bne no;
        {c('r1',UI_SERVICE_PHASE)}ldrb r0,[r1];subs r0,#1;cmp r0,#1;bhi no;
        {c('r1',VIEW_KIND)}ldrb r0,[r1];cmp r0,#0;beq photo;cmp r0,#7;bne no;
        photo:
        {c('r1',SW0)}ldr r0,[r1];tst r0,#0xc0000000;bne no;
        {busy}
        adds r0,r4,#1;pop {{r4,pc}};no:movs r0,#0;pop {{r4,pc}};'''
    # Keep the native caller's stack for unmodified requests. For an override,
    # reserve 64 bytes for 15 words, with the required eight-byte alignment.
    controller = plan.features.get('jpeg_controller')
    dark = f"{c('r0',controller['state'])}{n(controller['functions']['pc_dark'])}" if controller else ''
    codes['star_timing'] = f'''push {{r0-r6,lr}};mov r4,r0;
        {c('r1',CALLER)}cmp lr,r1;bne stock;
        {call('star_active')}cmp r0,#0;beq stock;
        {c('r1',MESSAGE)}cmp r1,r4;bne stock;
        {c('r1',tv)}ldrh r5,[r1,r0,lsl #1];
        sub sp,#64;movs r1,#0;
        copy:ldr r2,[r4,r1];str r2,[sp,r1];adds r1,#4;cmp r1,#60;blo copy;
        ldrb r0,[sp,#0x24];cmp r0,#4;beq rate;cmp r0,#2;bne reject;
        rate:
        ldrb r0,[sp,#0x38];cmp r0,#0;bne reject;
        ldr r0,[sp,#8];cmp r0,#192;bne reject;
        ldr r0,[sp,#12];cmp r0,r5;ble reject;cmp r0,#2496;bhi reject;
        str r5,[sp,#12];{dark}mov r0,sp;bl replay;
        add sp,#72;pop {{r2-r6,pc}};
        reject:add sp,#64;
        stock:pop {{r0-r6,lr}};
        replay:push {{r2-r6,lr}};mov r5,r0;{c('r1',REQUEST)}mov r4,r1;
        ldr.w pc,={RESUME | 1};'''
    plan.star_active = f['star_active']
    return dict(page, default=0)


def finish(plan, f, page, identifiers):
    if plan.image.words(0x10117EDC, 1) != (REQUEST,) or plan.image.words(0x101E3914, 1) != (SW0 - 0x38,):
        raise ValueError('Unexpected timing or SW0 literal')
    plan.edit(SITE, jump(SITE, f['star_timing'], len(STOCK)), 'Starlight: photo LV timing only', STOCK)
    plan.features['starlight'] = dict(PAGE.finish(plan, f, page, identifiers),
        default=0, modes=list(LABELS), tv192=list(TV), site=hex(SITE), camera_verified=False)


def suppress_graph(active):
    """Called after saving painter arguments. Return success without drawing."""
    return f'''{n(active)}cmp r0,#0;beq draw;
        pop {{r0-r3,r12,lr}};movs r0,#1;bx lr;draw:''' if active else ''


def add_stock_graph_guard(plan):
    from .custom_disp import HIST_DRAW_SITE, HIST_DRAW_EXPECTED, HIST_DRAW_CONTINUE, HIST_DRAW_SB
    entry = plan.alloc(bytes(80))
    plan.put(entry, assemble(f'''push {{r0-r3,r12,lr}};{suppress_graph(plan.star_active)}
        pop {{r0-r3,r12,lr}};push.w {{r0-r12,lr}};{c('sb',HIST_DRAW_SB)}
        mov r6,r0;ldr.w pc,={HIST_DRAW_CONTINUE | 1};''', entry, 80))
    plan.edit(HIST_DRAW_SITE, jump(HIST_DRAW_SITE, entry, len(HIST_DRAW_EXPECTED)),
              'Starlight: suppress histogram in assisted photo LV', HIST_DRAW_EXPECTED)
