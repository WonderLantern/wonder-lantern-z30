# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Extensions > Mods (Phase 4): the card mods of MODS.LST and each mod's own page.

Two pages of the menu framework, both drawn from text the Core runtime prepares
(core_rt.c "Mods page"); this file is only the menu glue:

  list   (986)  "[state] name" of every MODS.LST entry. OK on an entry opens its page.
  detail (987)  the mod's own row first ("name version", value its state): OK toggles
                the entry in MODS.LST (commented out with '#', effective at the next
                boot); then the items the mod registered with register_menu (Core API
                v3/v4, sdk/include/wl_menu.h): OK runs an ACTION, flips a SWITCH, and
                starts or ends adjusting a CHOICE, which up / down then step.

Both scroll as every extension list does (menu/scroll.py): the header copy in the page's
state gets the length when the page opens, the stock list moves the window, and the row
writers fill the screen ring. Both titles are the fixed "Mods" text: nothing else is
written to a title bar (dynamic title text breaks the stock back-button drawing).

The list sits in the Experimental category (menu/framework.py CATEGORIES 'lab').

Text slots (no free block is left, menu/slots.py):
  root label 216 / root value 217 and six list rows 218..223: the research SD module
  host's block ('modules'), which never shares a build with the card Core.
  list title 263 and the other two list rows 289, 290; detail title 256, labels
  258..261, 266..269 and values 270..277: the shared pools, written only while one of
  these pages opens, draws or scrolls. The two pages share none, as both are in the
  widget tree at once.
"""
import struct
from types import SimpleNamespace

from ...assembly import assemble, constant as c, invoke as n
from ..menu.layout import EMPTY_SLOT, MAX_ROWS, RESULT
from ..menu import scroll
from ..menu.slots import BLOCKS, shared
from ..menu.ui import list_top

LIST_INDEX, DETAIL_INDEX = 986, 987     # 985 Image effects category
LIST_ROWS, DETAIL_ROWS = 32, 17         # core_api.MAX_MODS; the mod's row + WL_MENU_MAX_ITEMS
_BASE = BLOCKS['modules'][0]
ROOT_SLOT, CURRENT_SLOT = _BASE, _BASE + 1
_TWO, _SIX = shared('choice2', 'modsd'), shared('choice6', 'modsd')
LIST_LABEL_SLOTS = (*range(_BASE + 2, _BASE + 8), *shared('plut_rows', 'mods')[:2])
LIST_TITLE_SLOT = shared('choice6', 'mods')[0]
DETAIL_TITLE_SLOT = _TWO[0]
DETAIL_LABEL_SLOTS = _TWO[1:5] + _SIX[1:5]
DETAIL_MARK_SLOTS = _SIX[5:13]
TITLE = 'Mods'
# core_mods_text(which): root summary, then list rows, detail labels and detail values + row
TEXT_SUMMARY, TEXT_LIST, TEXT_LABEL, TEXT_MARK = 8, 0x100, 0x200, 0x300
HEADER = 44 + 8                         # page header copy, from the page object
# MODS_OPS words (features/card/core_api.py)
OP_OPEN, OP_LIST_ACTION, OP_DETAIL_ACTION, OP_TEXT, OP_STEP, OP_COUNT = range(6)
# Stock menu up / down navigation (menu/framework.py events()).
STOCK_UP, STOCK_DOWN = 0x1045FA65, 0x1045FA71
SIZES = dict(mods_labels=128, mods_rows=192, mods_header=96, mods_open=224, mods_action=128,
             modsd_labels=8, modsd_rows=256, modsd_open=224, modsd_action=320,
             modsd_up=128, modsd_down=128)

# The two pages as the framework's register() expects a page module.
LIST = SimpleNamespace(PAGE_INDEX=LIST_INDEX, ROWS=LIST_ROWS, ROOT_SLOT=ROOT_SLOT, CURRENT_SLOT=CURRENT_SLOT,
                       TITLE_SLOT=LIST_TITLE_SLOT, LABEL_SLOTS=scroll.ring(LIST_LABEL_SLOTS, LIST_ROWS),
                       MARK_SLOTS=(EMPTY_SLOT,) * LIST_ROWS, LABEL_SLOT=LIST_LABEL_SLOTS[0], MARK_SLOT=EMPTY_SLOT)
DETAIL = SimpleNamespace(PAGE_INDEX=DETAIL_INDEX, ROWS=DETAIL_ROWS, ROOT_SLOT=EMPTY_SLOT, CURRENT_SLOT=EMPTY_SLOT,
                         TITLE_SLOT=DETAIL_TITLE_SLOT, LABEL_SLOTS=scroll.ring(DETAIL_LABEL_SLOTS, DETAIL_ROWS),
                         MARK_SLOTS=scroll.ring(DETAIL_MARK_SLOTS, DETAIL_ROWS),
                         LABEL_SLOT=DETAIL_LABEL_SLOTS[0], MARK_SLOT=DETAIL_MARK_SLOTS[0])


_slots = (ROOT_SLOT, CURRENT_SLOT, LIST_TITLE_SLOT, *LIST_LABEL_SLOTS, DETAIL_TITLE_SLOT, *DETAIL_LABEL_SLOTS,
          *DETAIL_MARK_SLOTS)
if len(set(_slots)) != len(_slots):
    raise ValueError('Mods page text slots overlap')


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
    list_slots = plan.alloc(struct.pack(f'<{MAX_ROWS}H', *LIST_LABEL_SLOTS))
    detail_slots = plan.alloc(struct.pack(f'<{2 * MAX_ROWS}H', *DETAIL_LABEL_SLOTS, *DETAIL_MARK_SLOTS))
    list_offset = allocation_size
    detail_offset = list_offset + HEADER + 28
    call = lambda name: n(f[name])
    op = lambda index: f"{c('r12', ops)}ldr r12,[r12,#{4 * index}];blx r12;"
    codes = {}
    # Global labels pass: root label and value only; the rows are screen rings.
    codes['mods_labels'] = f'''push {{r4,lr}};
        {c('r0', title)}{c('r1', ROOT_SLOT)}movs r2,#0;{call('text')}
        movs r0,#{TEXT_SUMMARY};{op(OP_TEXT)}{c('r1', CURRENT_SLOT)}movs r2,#0;{call('text_ascii')}
        movs r0,#0;pop {{r4,pc}};'''
    codes['modsd_labels'] = 'movs r0,#0;bx lr;'
    # Row writers (page object): the title and the rows from the first visible one on.
    put_row = lambda text, slots: (
        f"add r0,r4,#{text};{op(OP_TEXT)}{c('r1', slots)}and r2,r4,#{MAX_ROWS - 1};ldrh r1,[r1,r2,lsl #1];"
        f"movs r2,#0;{call('text_ascii')}")
    for name, title_slot, rows in (
            ('mods_rows', LIST_TITLE_SLOT, ((TEXT_LIST, list_slots),)),
            ('modsd_rows', DETAIL_TITLE_SLOT, ((TEXT_LABEL, detail_slots), (TEXT_MARK, detail_slots + 2 * MAX_ROWS)))):
        codes[name] = f'''push {{r4-r6,lr}};ldrh r4,[r0,#24];add r5,r4,#{MAX_ROWS};
            {c('r0', title)}{c('r1', title_slot)}movs r2,#0;{call('text')}
            row:{''.join(put_row(*part) for part in rows)}
            adds r4,#1;cmp r4,r5;blo row;
            movs r0,#0;pop {{r4-r6,pc}};'''
    codes['mods_header'] = scroll.header_code(HEADER)
    for name, offset, which, index, ids in (('mods', list_offset, 0, LIST_INDEX, 'MODS_IDS;'),
                                            ('modsd', detail_offset, 1, DETAIL_INDEX, 'MODSD_IDS;')):
        codes[name + '_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(offset)}
            {c('r1', offset)}add r4,r0,r1;{op(OP_OPEN) if not which else ''}
            movs r0,#{which};{op(OP_COUNT)}mov r1,r0;mov r0,r4;{call('mods_header')}
            mov r0,r4;{call(name + '_rows')}{call('mods_labels') if not which else ''}
            movs r0,#2;{c('r1', index)}{n(0x1045f732)}
            mov r0,r4;{ids}ldr r1,[r1];{n(0x1045d54c)}
            done:movs r0,#0;pop {{r4,pc}};'''
    # OK on the list: open the entry's page (2).
    codes['mods_action'] = f'''push {{r4,lr}};
        ldrh r1,[r0,#22];ldrh r0,[r0,#24];add r0,r0,r1;{op(OP_LIST_ACTION)}cmp r0,#2;bne done;
        {call('modsd_open')}
        done:movs r0,#0;pop {{r4,pc}};'''
    # Draw page r4 again with the focus on row r5.
    redraw = f'''mov r0,r4;{call('modsd_rows')}movs r0,#2;{c('r1', DETAIL_INDEX)}{n(0x1045f732)}
        mov r0,r4;MODSD_IDS;ldr r1,[r1,r5,lsl #2];{n(0x1045d54c)}'''
    # OK on the detail page: 1 done, 3 MODS.LST not written (the "Settings not saved" popup).
    codes['modsd_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;
        mov r0,r5;{op(OP_DETAIL_ACTION)}movs r6,r0;beq done;
        {redraw}
        cmp r6,#3;bne done;
        {call('get')}cmp r0,#0;beq done;movs r1,#8;str r1,[r0,#{RESULT}];
        mov r0,r4;{call('show_error')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''
    # Up / down on the detail page: the value of a CHOICE being adjusted, otherwise
    # (0xFFFFFFFF) the stock navigation, which scrolls.
    for name, down in (('modsd_up', 0), ('modsd_down', 1)):
        codes[name] = f'''push {{r4-r6,lr}};mov r4,r0;
            ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r0,r5,r0;movs r1,#{down};{op(OP_STEP)}adds r1,r0,#1;beq stock;mov r5,r0;
            {redraw}
            movs r0,#0;pop {{r4-r6,pc}};
            stock:mov r0,r4;pop {{r4-r6,lr}};{c('r12', STOCK_DOWN if down else STOCK_UP)}bx r12;'''
    listing = dict(page_offset=list_offset, state_offset=list_offset + 44,
                   allocation_size=detail_offset, codes=codes)
    detail = dict(page_offset=detail_offset, state_offset=detail_offset + 44,
                  allocation_size=detail_offset + HEADER + 28, codes={})
    return listing, detail


def finish(plan, f, listing, detail, list_ids, detail_ids):
    codes = listing['codes']
    tables = {'MODS_IDS;': list_ids, 'MODSD_IDS;': detail_ids}
    tables = {word: c('r1', plan.alloc(struct.pack(f'<{len(ids)}I', *ids))) for word, ids in tables.items()}
    for key in codes:
        for word, load in tables.items():
            codes[key] = codes[key].replace(word, load)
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
