# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Photo live-view integration on Z30 C 1.20. The camera owns all timing math.

Only replace Tv in a stack copy of the live timing message. No register writes,
saved exposure settings, image edits or frame skipping. See docs/starlight.md.
"""
import struct

from ...assembly import assemble, constant as c, invoke as n, jump
from ..menu.slots import BLOCKS, shared_choice_multi
from ..menu.ui import list_top
from ..portrait.layout import PHOTO_BACKEND, UI_SERVICE_PHASE, VIEW_KIND
from .dual import SNAPSHOT

PAGE_INDEX = 993
# The invisible Fn state page lends its unused three row labels in these builds.
ROOT_SLOT = BLOCKS['fnkey'][0]
CURRENT_SLOT, FN_SLOT = ROOT_SLOT + 1, ROOT_SLOT + 2
TITLE_SLOT, LABEL_SLOT, MARK_SLOT = shared_choice_multi('star')
LABELS = ('OFF', 'Low  1/15 s', 'Normal  1/8 s', 'High  1/4 s')
TV = (0, 750, 576, 384)
ROWS = len(TV)
# Intercept a call-free prologue, never the pair of BLs in the sensor dispatcher.
SITE, CALLER = 0x10117C30, 0x100F001F
STOCK = bytes.fromhex('7cb5 0546 a949 a94c')
RESUME = SITE + len(STOCK)
REQUEST, MESSAGE = 0xC18E4EBC, 0xC239BBC0
REC, SW0 = 0xC18C9D71, 0xC1F87A74
# Volatile page state: selected, reserved fd, previous nonzero selection.
SIZES = dict(star_get=64, star_labels=160, star_page_labels=256, star_action=112,
             star_open=144, star_toggle=96, star_active=256, star_timing=288)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    state = allocation_size + 44
    title = resources.alloc('Starlight view', ('星光视图', '星光視圖'))
    labels = plan.alloc(struct.pack('<4I', resources.alloc('OFF'),
        resources.alloc(LABELS[1], ('弱  1/15 s', '弱  1/15 s')),
        resources.alloc(LABELS[2], ('标准  1/8 s', '標準  1/8 s')),
        resources.alloc(LABELS[3], ('强  1/4 s', '強  1/4 s'))))
    empty, mark = resources.alloc(''), resources.alloc('*')
    tv = plan.alloc(struct.pack('<4H', *TV))

    def call(name):
        return n(f[name])

    codes = {}
    codes['star_get'] = f'''push {{r4,lr}};{call('get')}cbz r0,done;
        {c('r1',state)}add r0,r1;done:pop {{r4,pc}};'''
    codes['star_labels'] = f'''push {{r4,lr}};
        {c('r0',title)}movs r1,#{ROOT_SLOT};movs r2,#0;{call('text')}
        {call('star_get')}cbz r0,ready;ldr r0,[r0];cmp r0,#3;it hi;movhi r0,#0;
        ready:{c('r1',labels)}ldr r0,[r1,r0,lsl #2];movs r1,#{CURRENT_SLOT};
        movs r2,#0;{call('text')}movs r0,#0;pop {{r4,pc}};'''
    codes['star_page_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',title)}{c('r1',TITLE_SLOT)}movs r2,#0;{call('text')}
        {call('star_get')}mov r4,r0;cbz r0,ready;ldr r4,[r0];
        ready:movs r5,#0;{c('r6',labels)}
        loop:ldr r0,[r6,r5,lsl #2];movw r1,#{LABEL_SLOT};add r1,r5;movs r2,#0;{call('text')}
        {c('r0',empty)}cmp r4,r5;bne put;{c('r0',mark)}
        put:movw r1,#{MARK_SLOT};add r1,r5;movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};blo loop;movs r0,#0;pop {{r4-r6,pc}};'''
    codes['star_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;
        {list_top(allocation_size)}{call('star_page_labels')}
        movs r0,#2;movw r1,#{PAGE_INDEX};{n(0x1045f732)}
        {call('get')}{c('r1',allocation_size)}add r0,r1;STAR_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['star_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r1,[r4,#24];add r5,r1;cmp r5,#3;bhi done;
        {call('star_get')}cbz r0,done;cbz r5,apply;str r5,[r0,#8];
        apply:str r5,[r0];dmb ish;mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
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
    return dict(page_offset=allocation_size, state_offset=state, allocation_size=state + 12,
                codes=codes, default=0)


def finish(plan, f, page, identifiers):
    ids = plan.alloc(struct.pack('<4I', *identifiers))
    for name, source in page['codes'].items():
        plan.put(f[name], assemble(source.replace('STAR_IDS;', c('r1', ids)), f[name], SIZES[name]))
    if plan.image.words(0x10117EDC, 1) != (REQUEST,) or plan.image.words(0x101E3914, 1) != (SW0 - 0x38,):
        raise ValueError('Unexpected timing or SW0 literal')
    plan.edit(SITE, jump(SITE, f['star_timing'], len(STOCK)), 'Starlight: photo LV timing only', STOCK)
    plan.features['starlight'] = dict(page_index=PAGE_INDEX, state_offset=page['state_offset'],
        default=0, modes=list(LABELS), tv192=list(TV), site=hex(SITE), camera_verified=False,
        functions={k: hex(f[k] | 1) for k in SIZES})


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
