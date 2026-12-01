# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Experimental: a Fn button set to None in the stock menu toggles the photo zebra switch.

Research: docs/quick-access-research.md. A press of Fn1 / Fn2 in live view reaches
0x1036938C / 0x103693EE (the live-view action switch at 0x10301F36 calls them for
action codes 0x0B / 0x28 and 0xB0 / 0xB1). Those handlers act only on Zoom on/off
(0x19) and 0x4D; with the stock function None (0) a press does nothing there.

The extension page "Fn zebra key" (OFF / Fn1 / Fn2, saved in WL-FNKEY.CFG) picks the
button. A jump at each handler entry runs fn_take: in photo mode, with the stock
function of that button None and the page set to that button, it toggles the photo
zebra switch the zebra page owns (same nudge of 0x1182 and save to WL-ZEBRA.CFG)
and returns 0, as the stock handler does for None. Everything else replays the
displaced entry and resumes the stock handler.

Nothing is stored in a stock setting: without the card the button is None again.
"""
import struct
from ...assembly import assemble, constant as c, invoke as n, jump
from ..menu.ui import list_top
from ..menu.slots import BLOCKS

PAGE_INDEX = 977   # 970-973 categories, 974 status, 975 film grain, 976 photo LUT / Free Wi-Fi
ROWS = 3           # OFF, Fn1, Fn2: the row number is the button number
LABEL_SLOT, MARK_SLOT = BLOCKS['fnkey'][0], BLOCKS['fnkey2'][0]
TITLE_SLOT, ROOT_SLOT = BLOCKS['fnkey3'][0], BLOCKS['fnkey3'][0] + 1
CURRENT_SLOT = BLOCKS['fnkey4'][0]
MAGIC = 0x4B464C57  # WLFK
TITLE = ('Fn zebra key', ('Fn键切换高光', 'Fn鍵切換高光'))
SIZES = dict(fnkey_get=96, fnkey_labels=384, fnkey_open=160, fnkey_action=384,
             fnkey_save=640, fnkey_restore=640, fnkey_close=128)

# Live-view Fn press handlers (stock entry: push {r4-r6,lr}; mov r5,r0; ldr r0,=MODE;
# movs r4,#0; ldrb.w r0,[r0,#0x44]). MODE+0x44 is 0 in photo mode.
MODE = 0xC2016A68
ENTRY_BYTES = 12
HANDLERS = (
    dict(button=1, site=0x1036938C, literal=0x103696B0, keys=(0x1141, 0x1170),
         stock=bytes.fromhex('70b50546c748002490f84400')),
    dict(button=2, site=0x103693EE, literal=0x103696B0, keys=(0x1144, 0x1173),
         stock=bytes.fromhex('70b50546af48002490f84400')),
)
GET, SET = 0x10465984, 0x10465990
HIGHLIGHT = 0x1182   # stock highlight pattern; the zebra page nudges it to re-derive
SIZES_HOOK = dict(fn_take=256, fn_toggle=192, fn_entry1=64, fn_entry2=64)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    strings = {k: resources.alloc(v) for k, v in dict(off='OFF', fn1='Fn1', fn2='Fn2', empty='', mark='*').items()}
    strings['title'] = resources.alloc(TITLE[0], TITLE[1])
    labels = plan.alloc(struct.pack('<3I', strings['off'], strings['fn1'], strings['fn2']))
    path = plan.alloc(b'A:\\WL-FNKEY.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(f, path, state_get='fnkey_get', close='fnkey_close',
        magic=MAGIC, enabled_offset=8, selected_offset=0, fd_offset=4,
        enabled_max=0, selected_max=ROWS - 1, load_sound=False)
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'fnkey_save'), ('restore_settings', 'fnkey_restore'),
        ('settings_close', 'fnkey_close'))}
    codes['fnkey_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    codes['fnkey_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}movs r1,#{TITLE_SLOT};movs r2,#0;{call('text')}
        {c('r0',strings['title'])}movs r1,#{ROOT_SLOT};movs r2,#0;{call('text')}
        {call('fnkey_get')}movs r4,#0;cmp r0,#0;beq ready;ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:movs r5,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r5,lsl #2];add r1,r5,#{LABEL_SLOT};movs r2,#0;{call('text')}
        {c('r0',strings['empty'])}cmp r5,r4;bne put;{c('r0',strings['mark'])}
        put:add r1,r5,#{MARK_SLOT};movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {c('r0',labels)}ldr r0,[r0,r4,lsl #2];movs r1,#{CURRENT_SLOT};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['fnkey_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1',page_offset)}add r0,r0,r1;
        FNKEY_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['fnkey_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        {call('fnkey_get')}cmp r0,#0;beq done;str r5,[r0];dmb ish;
        {call('fnkey_save')}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + 16, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['fnkey_open'] = extension['codes']['fnkey_open'].replace('FNKEY_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['fn_zebra_control'] = dict(
        default=0, page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], settings_file='WL-FNKEY.CFG',
        functions={k: hex(f[k] | 1) for k in SIZES}, physical_verified=False)


def add(plan):
    """The handler-entry jumps; after the menu framework (fnkey page) and photo-zebra."""
    im = plan.image
    menu = plan.features['menu_framework']['functions']
    zebra = plan.features['photo_zebra_control']['functions']
    control = plan.features['fn_zebra_control']['functions']
    for h in HANDLERS:
        if im.read(h['site'], ENTRY_BYTES) != h['stock'] or im.words(h['literal'], 1)[0] != MODE:
            raise ValueError('Unexpected stock Fn press handler')
    f = {name: plan.alloc(bytes(size)) for name, size in SIZES_HOOK.items()}
    fn = lambda name: n(f[name])
    ext = lambda table, name: n(int(table[name], 16))
    # fn_toggle: flip the photo zebra switch, re-derive the native pattern, save.
    codes = {'fn_toggle': f'''push {{r4-r6,lr}};
        {ext(zebra,'zebra_get')}cmp r0,#0;beq done;
        ldr r1,[r0];cmp r1,#0;ite eq;moveq r1,#1;movne r1,#0;str r1,[r0];dmb ish;
        {c('r0',HIGHLIGHT)}{n(GET)}mov r6,r0;cmp r6,#2;bhi save;
        {c('r0',HIGHLIGHT)}movs r1,#0;cmp r6,#0;it eq;moveq r1,#1;{n(SET)}
        {c('r0',HIGHLIGHT)}mov r1,r6;{n(SET)}
        save:{ext(zebra,'zebra_save')}
        done:pop {{r4-r6,pc}};'''}
    # fn_take(button, photo key): 1 when the press was taken (zebra toggled).
    codes['fn_take'] = f'''push {{r4-r6,lr}};mov r4,r0;mov r5,r1;
        {c('r0',MODE)}ldrb r0,[r0,#0x44];cmp r0,#0;bne no;
        mov r0,r5;{n(GET)}uxtb r0,r0;cmp r0,#0;bne no;
        {ext(menu,'ensure')}{ext(control,'fnkey_get')}cmp r0,#0;beq no;
        ldr r1,[r0];cmp r1,r4;bne no;
        {fn('fn_toggle')}movs r0,#1;pop {{r4-r6,pc}};
        no:movs r0,#0;pop {{r4-r6,pc}};'''
    for h in HANDLERS:
        name = f"fn_entry{h['button']}"
        resume = h['site'] + ENTRY_BYTES
        # The stock entry is replayed with the literal as a constant (it was PC relative);
        # r1-r3 reach the stock handler as they arrived.
        codes[name] = f'''push {{r4-r6,lr}};mov r5,r0;push {{r1-r3}};
            movs r0,#{h['button']};{c('r1',h['keys'][0])}{fn('fn_take')}pop {{r1-r3}};cmp r0,#0;beq stock;
            movs r0,#0;pop {{r4-r6,pc}};
            stock:{c('r0',MODE)}movs r4,#0;ldrb.w r0,[r0,#0x44];
            ldr.w pc,={resume | 1};'''
    for name, source in codes.items():
        plan.put(f[name], assemble(source, f[name], SIZES_HOOK[name]))
    for h in HANDLERS:
        plan.edit(h['site'], jump(h['site'], f[f"fn_entry{h['button']}"], ENTRY_BYTES),
                  f"Fn{h['button']} press: extension zebra key", h['stock'])
    plan.features['fn_zebra'] = dict(
        handlers=[dict(button=f"Fn{h['button']}", site=hex(h['site']), resume=hex(h['site'] + ENTRY_BYTES),
                       photo_key=hex(h['keys'][0]), entry=hex(f[f"fn_entry{h['button']}"] | 1)) for h in HANDLERS],
        functions={k: hex(v | 1) for k, v in f.items()},
        condition='photo mode, stock function None (0), page set to this button',
        action='toggle the photo zebra switch (WL-ZEBRA.CFG) and re-derive 0x1182',
        stock_setting_written=False, camera_verified=False)
