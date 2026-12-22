# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Auto ISO by a double press of the ISO button (v100, 2026-12-05): Enable / Disable,
a row of the Photo category, saved in Z30/WL.CFG (tag WID1). Row 0 (Enable) is what a
fresh state holds, so a camera without the saved row has the gesture on.

The gesture (photo/iso_double_click.py) runs in the shooting task and keeps its phase and
times after the persisted words of this page's state block (+0 row, +4 fd, +8 enabled).

Text slots: title, labels and marks are shared with the Enhanced AF-C page and written again
when the page opens; root label and current value are the free low slots 83 / 116
(menu/slots.py). All are loaded with movw.
"""
import struct
from ...assembly import constant as c, invoke as n, assemble
from ..menu.ui import list_top
from ..menu.slots import BLOCKS, shared_choice

PAGE_INDEX = 982   # 978 Enhanced AF-C, 979 focus limit, 980 network priority, 981 level type
ENABLE, DISABLE = 0, 1
LABELS = ('Enable', 'Disable')
ROWS = len(LABELS)
DEFAULT = ENABLE
# Title, labels and marks: Enhanced AF-C's slots, rewritten on open (menu/slots.py shared_choice);
# root label and current value: low slots of its own.
TITLE_SLOT, LABEL_SLOT, MARK_SLOT = shared_choice('isodbl')
ROOT_SLOT, CURRENT_SLOT = BLOCKS['isodbl_root'][0], BLOCKS['isodbl_value'][0]
MAGIC = 0x31444957  # WID1
TITLE = 'ISO x2: Auto'
# Runtime words after the persisted ones: gesture phase, first-press time, release time.
PHASE, PRESS_MS, RELEASE_MS = 16, 20, 24
SIZES = dict(isodbl_get=96, isodbl_choice=96, isodbl_labels=384, isodbl_page_labels=384, isodbl_open=160,
             isodbl_action=320, isodbl_save=640, isodbl_restore=640, isodbl_close=128)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    strings = {k: resources.alloc(v) for k, v in dict(title=TITLE, empty='', mark='*').items()}
    labels = plan.alloc(struct.pack(f'<{ROWS}I', *(resources.alloc(s) for s in LABELS)))
    path = plan.alloc(b'A:\\WL-ISODBL.CFG\0')
    call = lambda name: n(f[name])
    from ..sound.settings import settings_code
    persistence = settings_code(f, path, state_get='isodbl_get', close='isodbl_close',
        magic=MAGIC, enabled_offset=8, selected_offset=0, fd_offset=4,
        enabled_max=0, selected_max=ROWS - 1, load_sound=False)
    codes = {new: persistence[old] for old, new in (
        ('save_settings', 'isodbl_save'), ('restore_settings', 'isodbl_restore'),
        ('settings_close', 'isodbl_close'))}
    codes['isodbl_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    # The saved row (ensure restores it on first use); Enable without state.
    codes['isodbl_choice'] = f'''push {{r4,lr}};{call('ensure')}
        {call('isodbl_get')}movs r4,#{DEFAULT};cmp r0,#0;beq done;
        ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#{DEFAULT};
        done:mov r0,r4;pop {{r4,pc}};'''
    # v106: the framework's refresh calls every page's isodbl_labels; the title, labels and marks
    # are shared with other pages (menu/slots.py shared_choice), so only isodbl_open writes them
    # (isodbl_page_labels); the refresh writes the root label and current value only.
    codes['isodbl_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('isodbl_get')}movs r4,#0;cmp r0,#0;beq ready;ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:
        {c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['isodbl_page_labels'] = f'''push {{r4-r6,lr}};
        {c('r0',strings['title'])}{c('r1',TITLE_SLOT)};movs r2,#0;{call('text')}
        {c('r0',strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {call('isodbl_get')}movs r4,#0;cmp r0,#0;beq ready;ldr r4,[r0];cmp r4,#{ROWS - 1};it hi;movhi r4,#0;
        ready:movs r5,#0;
        loop:{c('r0',labels)}ldr r0,[r0,r5,lsl #2];add r1,r5,#{LABEL_SLOT};movs r2,#0;{call('text')}
        {c('r0',strings['empty'])}cmp r5,r4;bne put;{c('r0',strings['mark'])}
        put:add r1,r5,#{MARK_SLOT};movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {c('r0',labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''
    codes['isodbl_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        {call('isodbl_page_labels')}movs r0,#2;{c('r1',PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1',page_offset)}add r0,r0,r1;
        ISODBL_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['isodbl_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        {call('isodbl_get')}cmp r0,#0;beq done;str r5,[r0];movs r1,#0;str r1,[r0,#{PHASE}];dmb ish;
        {call('isodbl_save')}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    plan.isodbl_get = f['isodbl_get']
    plan.isodbl_choice = f['isodbl_choice']
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + 32, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['isodbl_open'] = extension['codes']['isodbl_open'].replace('ISODBL_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['iso_double_click_control'] = dict(
        default='Enable', page_index=PAGE_INDEX, page_offset=extension['page_offset'],
        state_offset=extension['state_offset'], settings_file='Z30/WL.CFG (tag WID1)',
        selections={'0': 'Enable', '1': 'Disable'}, text_slots=dict(
            title=TITLE_SLOT, root=ROOT_SLOT, labels=LABEL_SLOT, marks=MARK_SLOT, current=CURRENT_SLOT),
        choice=hex(f['isodbl_choice'] | 1), functions={k: hex(f[k] | 1) for k in SIZES})
