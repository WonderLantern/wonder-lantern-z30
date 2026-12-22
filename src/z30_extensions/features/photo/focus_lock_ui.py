# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Focus limit (2026-11-28): a row of the focus category,
OFF / ON / Near / Far / Reset this lens / Reset all lenses (features/photo/focus_lock.py,
docs/lens-focus-lock.md).

The page keeps no state of its own: every row calls the payload's fl_menu(row), which
updates and saves A:\\WL-FOCUS.CFG (per lens, by its serial number); the labels ask
fl_state() for the ON / OFF mark. Near / Far take the distance the lens reports now: at
the near end (the camera's scale 0) Near clears the near limit, at infinity (scale 100)
Far clears the far limit. A lens that reports no distance (third-party) shows the error.
v94 (the user): the attached lens is shown (fl_text(6): "SN 1234567 50mm" / "No lens"),
the Near / Far rows show the lens's limits in metres ("0.45m", "-1" = not set,
fl_text(2 / 3); v95: in the row's right column, the labels stay "Near = now" / "Far = now"),
and two rows reset the attached lens's limits / every lens's.
2026-12-08 (the user): nothing is written to the title bar (dynamic title text breaks the
stock back-button drawing): the title is the fixed "Focus limit" and the lens is the right
column of "Reset this lens" (no text slot is left for a row of its own).
"""
import struct
from ...assembly import constant as c, invoke as n, assemble
from ..menu.ui import list_top
from ..menu.slots import BLOCKS

PAGE_INDEX = 979   # 978 Enhanced AF-C
LABELS = ('OFF', 'ON', 'Near = now', 'Far = now', 'Reset this lens', 'Reset all lenses')
DYNAMIC = (2, 3)   # rows whose right column (mark slot) is fl_text(row): the limit, v95
INFO = 6           # fl_text(6): the lens
INFO_ROW = 4       # its right column: "Reset this lens" (the title bar stays the fixed title)
ROWS = len(LABELS)
# Text slots (menu/slots.py BLOCKS flock, flock_current, flock_labels, flock_marks): no free
# run of three is left, so title / root and the current value are apart.
_BASE = BLOCKS['flock'][0]          # slots 256.. (menu/slots.py HIGH_BLOCKS): loaded with movw / ldrh
TITLE_SLOT, ROOT_SLOT, CURRENT_SLOT = _BASE, _BASE + 1, _BASE + 2
LABEL_SLOTS = tuple(range(_BASE + 3, _BASE + 9))
MARK_SLOTS = tuple(range(_BASE + 9, _BASE + 15))
LABEL_SLOT, MARK_SLOT = LABEL_SLOTS[0], MARK_SLOTS[0]
TITLE = 'Focus limit'
SIZES = dict(flock_get=96, flock_labels=256, flock_page_labels=512, flock_open=160, flock_action=192)


def prepare(plan, f, resources, allocation_size, entries):
    """entries: the payload's entry table (focus_lock.add): +8 fl_menu, +12 fl_state, +16 fl_text."""
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    page_offset, state_offset = allocation_size, allocation_size + 44
    strings = {k: resources.alloc(v) for k, v in dict(title=TITLE, empty='', mark='*').items()}
    labels = plan.alloc(struct.pack(f'<{ROWS}I', *(resources.alloc(s) for s in LABELS)))
    call = lambda name: n(f[name])
    menu, state, text = (entries + 8) | 1, (entries + 12) | 1, (entries + 16) | 1
    slots = plan.alloc(struct.pack(f'<{2 * ROWS}H', *LABEL_SLOTS, *MARK_SLOTS))   # u16: slots above 255
    codes = {}
    codes['flock_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1',state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''
    # Framework refresh writes ONLY root label + current value so pages borrowing flock's
    # choice slots (menu/slots.py shared_choice_multi, e.g. skin softening) are never clobbered.
    codes['flock_labels'] = f'''push {{r3-r5,lr}};
        {c('r0', strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {n(state)}mov r4,r0;cmp r4,#1;it hi;movhi r4,#1;
        {c('r0', labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r3-r5,pc}};'''
    codes['flock_page_labels'] = f'''push {{r3-r7,lr}};   # v97: six registers, SP stays 8-byte aligned
        {c('r0', strings['title'])}{c('r1',TITLE_SLOT)};movs r2,#0;{call('text')}
        {c('r0', strings['title'])}{c('r1',ROOT_SLOT)};movs r2,#0;{call('text')}
        {n(state)}mov r4,r0;cmp r4,#1;it hi;movhi r4,#1;movs r5,#0;{c('r7', slots)}
        loop:{c('r0', labels)}ldr r0,[r0,r5,lsl #2];ldrh r1,[r7,r5,lsl #1];movs r2,#0;{call('text')}
        cmp r5,#{DYNAMIC[0]};beq dyn;cmp r5,#{DYNAMIC[1]};beq dyn;cmp r5,#{INFO_ROW};beq info;
        {c('r0', strings['empty'])}cmp r5,r4;bne put;{c('r0', strings['mark'])}
        put:add r1,r7,#{2 * ROWS};ldrh r1,[r1,r5,lsl #1];movs r2,#0;{call('text')}b next;
        dyn:mov r0,r5;b dyn_put;
        info:movs r0,#{INFO};
        dyn_put:{n(text)}add r1,r7,#{2 * ROWS};ldrh r1,[r1,r5,lsl #1];movs r2,#0;{call('text_ascii')}
        next:        adds r5,#1;cmp r5,#{ROWS};bne loop;
        {c('r0', labels)}ldr r0,[r0,r4,lsl #2];{c('r1',CURRENT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#0;pop {{r3-r7,pc}};'''
    codes['flock_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(page_offset)}
        {call('flock_page_labels')}movs r0,#2;{c('r1', PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1', page_offset)}add r0,r0,r1;
        FLOCK_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    codes['flock_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROWS - 1};bhi done;
        mov r0,r5;{n(menu)}cmp r0,#1;beq root;
        mov r0,r4;{call('show_error')}b done;
        root:mov r0,r4;{call('page_return')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    return dict(page_offset=page_offset, state_offset=state_offset,
                allocation_size=state_offset + 16, codes=codes)


def finish(plan, f, extension, identifiers):
    ids = plan.alloc(struct.pack(f'<{ROWS}I', *identifiers))
    extension['codes']['flock_open'] = extension['codes']['flock_open'].replace('FLOCK_IDS;', c('r1', ids))
    for name, source in extension['codes'].items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['focus_lock_control'] = dict(
        page_index=PAGE_INDEX, page_offset=extension['page_offset'], rows=list(LABELS),
        settings_file='WL-FOCUS.CFG (the payload writes it)',
        functions={k: hex(f[k] | 1) for k in SIZES})
