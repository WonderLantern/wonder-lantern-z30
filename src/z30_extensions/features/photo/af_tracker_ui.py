# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""AF-C tracking (OFF / ON), a row in the photo shooting menu, saved to WL-AFTRK.CFG;
read by the built-in tracker (features/photo/af_tracker.py).

v59 (2026-11-28, the user): only on / off, the zone group always 3 x 3 (v54..v58 had
OFF / 3x3 / 5x3 / 7x5). The saved value is the row flipped, value = row ^ 1, so a fresh
state (value 0) is ON. aftrk_choice returns the row: 0 OFF, 1 ON, which the tracker
reads as its size 1 (3 x 3). A v58 file (values 2, 3) reads as ON.
A direct row in the stock photo shooting menu and a row of the focus category
(menu/framework.py). No free run of 11 text slots is left, so its slots come in
three short runs (menu/slots.split_page_slots).
"""
import struct
from ...assembly import constant as c, invoke as n, assemble
from ..menu.ui import list_top
from ..menu.slots import page_slots

PAGE_INDEX = 978   # 976 photo LUT / Free Wi-Fi, 977 Fn zebra (upstream), 979 focus limit, 980 network priority
OFF, ON = range(2)
LABELS = ('OFF', 'ON')
ROWS = len(LABELS)
DEFAULT = ON
TITLE_SLOT, ROOT_SLOT, LABEL_SLOT, MARK_SLOT, CURRENT_SLOT = page_slots('aftrk', ROWS)   # slots 256.. (menu/slots.py HIGH_BLOCKS)
MAGIC = 0x31544157  # WAT1
TITLE = 'Enhanced AF-C'   # v95: was 'AF-C tracking' (the user)
SIZES = dict(aftrk_get=96, aftrk_choice=96, aftrk_labels=384, aftrk_page_labels=384, aftrk_open=160,
             aftrk_action=320, aftrk_save=640, aftrk_restore=640, aftrk_close=128)
# stored value <-> row: v ^ 1 both ways (two rows; a stored value over 1 is clamped to 0 = ON first)
ROW_OF = 'eor {r},{r},#1;'


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    strings = {k: resources.alloc(v) for k, v in dict(title=TITLE, empty='', mark='*').items()}
    labels = plan.alloc(struct.pack(f'<{ROWS}I', *(resources.alloc(s) for s in LABELS)))
    path = plan.alloc(b'A:\\WL-AFTRK.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(f, path, state_get='aftrk_get', close='aftrk_close',
        magic=MAGIC, enabled_offset=8, selected_offset=0, fd_offset=4,
        enabled_max=0, selected_max=ROWS - 1, load_sound=False)
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'aftrk_save'), ('restore_settings', 'aftrk_restore'),
        ('settings_close', 'aftrk_close'))}
    codes['aftrk_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    # The row of the saved choice, restored on first use from any task (the tracker asks
    # from the IMU task); the default row without state.
    codes['aftrk_choice'] = f'''push {{r4,lr}};{call('ensure')}
        {call('aftrk_get')}movs r4,#{DEFAULT};cmp r0,#0;beq done;
        ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;{ROW_OF.format(r='r4')}
        done:mov r0,r4;pop {{r4,pc}};'''
    # v106: the framework's refresh calls every page's aftrk_labels; the title, labels and marks
    # are shared with other pages (menu/slots.py shared_choice), so only aftrk_open writes them
    # (aftrk_page_labels); the refresh writes the root label and current value only.
    codes['aftrk_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('aftrk_get')}movs r4,#0;cmp r0,#0;beq ready;ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:{ROW_OF.format(r='r4')}
        {c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['aftrk_page_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}{c('r1',TITLE_SLOT)};movs r2,#0;{call('text')}
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('aftrk_get')}movs r4,#0;cmp r0,#0;beq ready;ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:{ROW_OF.format(r='r4')}movs r5,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r5,lsl #2];add r1,r5,#{LABEL_SLOT};movs r2,#0;{call('text')}
        {c('r0',strings['empty'])}cmp r5,r4;bne put;{c('r0',strings['mark'])}
        put:add r1,r5,#{MARK_SLOT};movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['aftrk_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        {call('aftrk_page_labels')}movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1',page_offset)}add r0,r0,r1;
        AFTRK_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['aftrk_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        {ROW_OF.format(r='r5')}
        {call('aftrk_get')}cmp r0,#0;beq done;str r5,[r0];dmb ish;
        {call('aftrk_save')}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    plan.aftrk_choice = f['aftrk_choice']
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + 16, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['aftrk_open'] = extension['codes']['aftrk_open'].replace('AFTRK_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['af_tracker_control'] = dict(
        default='ON', page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], settings_file='WL-AFTRK.CFG',
        selections={'0': 'OFF (stock)', '1': 'ON (3x3 group)'},
        stored_value='row ^ 1, so a fresh state is ON',
        choice=hex(f['aftrk_choice'] | 1),
        restore_policy='Restored on first use from any task (aftrk_choice runs ensure); ON without state',
        functions={k: hex(f[k] | 1) for k in SIZES})
