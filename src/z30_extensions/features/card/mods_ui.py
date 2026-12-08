# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Extensions > Mods (Phase 4): the card mods of MODS.LST and each mod's own page.

Two pages of the menu framework, both drawn from text the Core runtime prepares
(core_rt.c "Mods page"); this file is only the menu glue:

  list   (986)  rows 0..4 "[state] name" of the MODS.LST entries, row 5 "More (p/n)"
                when there are more than five. OK on an entry opens its page.
  detail (987)  title "name version"; row 0 "Enabled" toggles the entry in MODS.LST
                (commented out with '#', effective at the next boot); rows 1..4 are
                the items the mod registered with register_menu (Core API v3/v4,
                sdk/include/wl_menu.h): OK runs an ACTION, flips a SWITCH, steps a CHOICE.
                More than four items (v4): rows 1..3 show three at a time and row 4
                "More (p/n)" steps to the next three; core_rt.c does the paging.

The list sits in the Experimental category (menu/framework.py CATEGORIES 'lab').

Text slots (no free block is left, menu/slots.py):
  root label 216 / root value 217 and the list rows 218..223: the research SD module
  host's block ('modules'), which never shares a build with the card Core.
  list title 263 (focus limit's title), detail title 256 (Enhanced AF-C's title),
  detail labels 258..261, 272 and values 273..277: the slots the shared choice pages
  rewrite when they open; these pages rewrite them when they open. The list rows
  are rewritten by the global labels pass (they are this page's own), so a toggle
  made on the detail page shows when back returns to the list.
"""
import struct
from types import SimpleNamespace

from ...assembly import assemble, constant as c, invoke as n
from ..menu.layout import EMPTY_SLOT, RESULT
from ..menu.slots import BLOCKS, HIGH_BLOCKS
from ..menu.ui import list_top

LIST_INDEX, DETAIL_INDEX = 986, 987     # 985 Image effects category
LIST_ROWS, DETAIL_ROWS = 6, 5
_BASE = BLOCKS['modules'][0]
ROOT_SLOT, CURRENT_SLOT = _BASE, _BASE + 1
LIST_LABEL_SLOTS = tuple(range(_BASE + 2, _BASE + 8))
LIST_TITLE_SLOT = HIGH_BLOCKS['flock'][0]
DETAIL_TITLE_SLOT = HIGH_BLOCKS['aftrk'][0]
DETAIL_LABEL_SLOTS = (HIGH_BLOCKS['aftrk'][0] + 2, HIGH_BLOCKS['aftrk'][0] + 3, HIGH_BLOCKS['aftrk'][0] + 4,
                      HIGH_BLOCKS['aftrk'][0] + 5, HIGH_BLOCKS['flock'][0] + 9)
DETAIL_MARK_SLOTS = tuple(range(HIGH_BLOCKS['flock'][0] + 10, HIGH_BLOCKS['flock'][0] + 15))
TITLE = 'Mods'
# core_mods_text(which): list rows 0..5, root summary 8, detail title 16, labels 17.., values 24..
TEXT_SUMMARY, TEXT_TITLE, TEXT_LABEL, TEXT_MARK = 8, 16, 17, 24
# MODS_OPS words (features/card/core_api.py)
OP_OPEN, OP_LIST_ACTION, OP_DETAIL_ACTION, OP_TEXT = range(4)
SIZES = dict(mods_labels=192, mods_page_labels=64, mods_open=192, mods_action=256,
             modsd_labels=8, modsd_page_labels=192, modsd_open=192, modsd_action=320)

# The two pages as the framework's register() expects a page module.
LIST = SimpleNamespace(PAGE_INDEX=LIST_INDEX, ROWS=LIST_ROWS, ROOT_SLOT=ROOT_SLOT, CURRENT_SLOT=CURRENT_SLOT,
                       TITLE_SLOT=LIST_TITLE_SLOT, LABEL_SLOTS=LIST_LABEL_SLOTS,
                       MARK_SLOTS=(EMPTY_SLOT,) * LIST_ROWS, LABEL_SLOT=LIST_LABEL_SLOTS[0], MARK_SLOT=EMPTY_SLOT)
DETAIL = SimpleNamespace(PAGE_INDEX=DETAIL_INDEX, ROWS=DETAIL_ROWS, ROOT_SLOT=EMPTY_SLOT, CURRENT_SLOT=EMPTY_SLOT,
                         TITLE_SLOT=DETAIL_TITLE_SLOT, LABEL_SLOTS=DETAIL_LABEL_SLOTS, MARK_SLOTS=DETAIL_MARK_SLOTS,
                         LABEL_SLOT=DETAIL_LABEL_SLOTS[0], MARK_SLOT=DETAIL_MARK_SLOTS[0])


def _check_slots():
    own = {ROOT_SLOT, CURRENT_SLOT, *LIST_LABEL_SLOTS}
    shared = {LIST_TITLE_SLOT, DETAIL_TITLE_SLOT, *DETAIL_LABEL_SLOTS, *DETAIL_MARK_SLOTS}
    if len(own) != 8 or len(shared) != 12 or own & shared:
        raise ValueError('Mods page text slots overlap')
    # The status page's info rows borrow focus limit's slots +3..+8; the global labels
    # pass rewrites those, so these pages must stay clear of them.
    status = set(range(HIGH_BLOCKS['flock'][0] + 3, HIGH_BLOCKS['flock'][0] + 9))
    if shared & status:
        raise ValueError('Mods page uses a status page slot')


_check_slots()


def prepare(plan, f, resources, allocation_size):
    """Both pages' functions and state; returns (list page dict, detail page dict)."""
    core = getattr(plan, 'core_api', None)
    if core is None:
        raise ValueError('The Mods page needs the card Core API (core_api=True)')
    core['menu_page'] = True
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    ops = core['mods_ops']
    title = resources.alloc(TITLE, ('插件', '外掛'))
    list_slots = plan.alloc(struct.pack(f'<{LIST_ROWS}H', *LIST_LABEL_SLOTS))
    detail_slots = plan.alloc(struct.pack(f'<{2 * DETAIL_ROWS}H', *DETAIL_LABEL_SLOTS, *DETAIL_MARK_SLOTS))
    list_offset = allocation_size
    detail_offset = list_offset + 44 + 8
    call = lambda name: n(f[name])
    op = lambda index: f"{c('r12', ops)}ldr r12,[r12,#{4 * index}];blx r12;"
    redraw = f"{c('r0', 0x10453AC3)}movs r1,#3;movs r2,#7;{n(0x10453FAC)}"
    codes = {}
    # Global labels pass: root label, root value and the list rows (own slots).
    codes['mods_labels'] = f'''push {{r4,lr}};
        {c('r0', title)}{c('r1', ROOT_SLOT)};movs r2,#0;{call('text')}
        movs r0,#{TEXT_SUMMARY};{op(OP_TEXT)}{c('r1', CURRENT_SLOT)};movs r2,#0;{call('text_ascii')}
        movs r4,#0;
        row:mov r0,r4;{op(OP_TEXT)}{c('r1', list_slots)}ldrh r1,[r1,r4,lsl #1];movs r2,#0;{call('text_ascii')}
        adds r4,#1;cmp r4,#{LIST_ROWS};bne row;
        movs r0,#0;pop {{r4,pc}};'''
    codes['mods_page_labels'] = f'''push {{r4,lr}};
        {c('r0', title)}{c('r1', LIST_TITLE_SLOT)};movs r2,#0;{call('text')}
        {call('mods_labels')}pop {{r4,pc}};'''
    codes['mods_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(list_offset)}
        {op(OP_OPEN)}{call('mods_page_labels')}
        movs r0,#2;{c('r1', LIST_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1', list_offset)}add r0,r0,r1;
        MODS_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    # OK on the list: open the entry's page (2) or show the next list page (1).
    codes['mods_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;
        mov r0,r5;{op(OP_LIST_ACTION)}cmp r0,#2;beq detail;cmp r0,#1;bne done;
        mov r0,r4;{call('render')}{redraw}b done;
        detail:{call('modsd_open')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    # The detail page's slots are shared: written only while it opens or acts.
    codes['modsd_labels'] = 'movs r0,#0;bx lr;'
    codes['modsd_page_labels'] = f'''push {{r4,lr}};
        movs r0,#{TEXT_TITLE};{op(OP_TEXT)}{c('r1', DETAIL_TITLE_SLOT)};movs r2,#0;{call('text_ascii')}
        movs r4,#0;
        row:add r0,r4,#{TEXT_LABEL};{op(OP_TEXT)}{c('r1', detail_slots)}ldrh r1,[r1,r4,lsl #1];movs r2,#0;{call('text_ascii')}
        add r0,r4,#{TEXT_MARK};{op(OP_TEXT)}{c('r1', detail_slots + 2 * DETAIL_ROWS)}ldrh r1,[r1,r4,lsl #1];movs r2,#0;{call('text_ascii')}
        adds r4,#1;cmp r4,#{DETAIL_ROWS};bne row;
        pop {{r4,pc}};'''
    codes['modsd_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(detail_offset)}
        {call('modsd_page_labels')}
        movs r0,#2;{c('r1', DETAIL_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1', detail_offset)}add r0,r0,r1;
        MODSD_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''
    # OK on the detail page: 1 done, 3 MODS.LST not written (the "Settings not saved" popup).
    codes['modsd_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;
        mov r0,r5;{op(OP_DETAIL_ACTION)}movs r6,r0;beq done;
        {call('modsd_page_labels')}mov r0,r4;{call('render')}{redraw}
        cmp r6,#3;bne done;
        {call('get')}cmp r0,#0;beq done;movs r1,#8;str r1,[r0,#{RESULT}];
        mov r0,r4;{call('show_error')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    shared = dict(codes=codes)
    listing = dict(page_offset=list_offset, state_offset=list_offset + 44,
                   allocation_size=list_offset + 44 + 8, **shared)
    detail = dict(page_offset=detail_offset, state_offset=detail_offset + 44,
                  allocation_size=detail_offset + 44 + 8, codes={})
    return listing, detail


def finish(plan, f, listing, detail, list_ids, detail_ids):
    codes = listing['codes']
    for key, ids, word in (('mods_open', list_ids, 'MODS_IDS;'), ('modsd_open', detail_ids, 'MODSD_IDS;')):
        codes[key] = codes[key].replace(word, c('r1', plan.alloc(struct.pack(f'<{len(ids)}I', *ids))))
    for name, source in codes.items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['mods_page'] = dict(
        list_index=LIST_INDEX, detail_index=DETAIL_INDEX,
        list_offset=listing['page_offset'], detail_offset=detail['page_offset'],
        list_controls=list(list_ids), detail_controls=list(detail_ids),
        text_slots=dict(root=ROOT_SLOT, current=CURRENT_SLOT, list_title=LIST_TITLE_SLOT,
                        list_rows=list(LIST_LABEL_SLOTS), detail_title=DETAIL_TITLE_SLOT,
                        detail_labels=list(DETAIL_LABEL_SLOTS), detail_values=list(DETAIL_MARK_SLOTS)),
        mods_ops=hex(plan.core_api['mods_ops']), list_file='Z30/MODS/MODS.LST',
        functions={k: hex(f[k] | 1) for k in SIZES}, physical_verified=False)
