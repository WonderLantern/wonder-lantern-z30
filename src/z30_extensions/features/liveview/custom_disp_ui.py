# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Custom DISP menu pages and state (Z5-style per-DISP customization).

Menu under Focus & display -> Custom DISP (two pages):
  Root (981, 5 rows):
    0: Custom DISP    ON / OFF (OFF restores 100% stock Z30 DISP 0..4)
    1: DISP 0         summary -> opens detail subpage for DISP 0
    2: DISP 1         summary -> opens detail subpage for DISP 1
    3: DISP 2         summary -> opens detail subpage for DISP 2
    4: DISP 3         summary -> opens detail subpage for DISP 3
    (DISP 4 stays stock Monitor Off.)

  Detail subpage (989, 3 rows, shared for DISP 0..3):
    0: Level          OFF / Stock / Type A
    1: Histogram      OFF / Stock / Luma Wave / RGB Parade / RGB Wave / RGB Hist
    2: Detailed info  OFF / ON (OFF = Simple info)

State block after the 44-byte root page object (32 bytes):
  +0  enabled       (u32: 0 = OFF / stock, 1 = ON; default 1)
  +4  pages         (u32: 4 packed bytes, byte p = config for DISP p in 0..3)
                    bits 1:0 = level (0 OFF, 1 Stock, 2 Type A)
                    bit 2    = histogram (0 OFF, 1 ON)
                    bit 3    = detailed info (0 Simple, 1 Detailed)
                    bits 6:4 = graph style when bit 2 is set:
                               0 Stock, 1 Luma Wave, 2 RGB Parade, 3 RGB Wave, 4 RGB Hist
                    default 0x0E060008:
                      DISP 0 = 0x08 (Detailed)
                      DISP 1 = 0x00 (Simple)
                      DISP 2 = 0x06 (Histogram + Type A level)
                      DISP 3 = 0x0E (Detailed + Histogram + Type A level)
  +8  fd            (u32: unused / reserved)
  +12 editing       (u32: 0..3, which DISP page is open in detail subpage)
  +16 type_a_flag   (u32: scratch word set by cdisp_level_get() for photo/level.py & focus_lock.py)
  +32 last_draw, +36 last_post  (u32 ms: photo/level.py refresh, type_a_flag + 16 / + 20)

Persisted in Z30/WL.CFG under tag CDS1 (0x31534443).
"""
import struct
from types import SimpleNamespace

from ...assembly import constant as c, invoke as n
from ..menu.layout import EMPTY_SLOT, RESULT
from ..menu.page import ListPage, Pick, Row
from ..menu.slots import BLOCKS, shared

PAGE_INDEX = 981          # takes over Focus & display's Level type page index
DETAIL_INDEX = 989        # shared DISP 0..3 options subpage (988 = photo_lut_strength_ui)

MAGIC = 0x31534443        # CDS1
STATE_BYTES = 40           # to the end of photo/level.py LAST_POST (+16 + 20 + 4)
DEFAULT_ENABLED = 1
# DISP 0 = Detail (0x08), DISP 1 = Simple (0x00), DISP 2 = Hist + Type A (0x06),
# DISP 3 = Detail + Hist + Type A (0x0E).
DEFAULT_PAGES = 0x0E060008

SNAPSHOT = 0xC2016A68
DISP_OFFSET = 0x196
HIST_MASKS = 0xC1826718
HIST_MASK_COUNT = 9
STOCK_HIST_MASK = 0x444

TITLE = 'Custom DISP'
DISP_TITLES = ('DISP 0', 'DISP 1', 'DISP 2', 'DISP 3')
LEVEL_LABELS = ('OFF', 'Stock', 'Type A')
TOGGLE_LABELS = ('OFF', 'ON')
HIST_LABELS = ('OFF', 'Stock', 'Luma Wave', 'RGB Parade', 'RGB Wave', 'RGB Hist')
DETAIL_LABELS = ('Level', 'Histogram', 'Detailed info')
# 12 summary strings indexed by detail * 6 + hist * 3 + level (level in 0..2).
SUMMARY_LABELS = (
    'Simple',          # 0: detail=0, hist=0, level=0
    'Stock lvl',       # 1: detail=0, hist=0, level=1
    'Type A',          # 2: detail=0, hist=0, level=2
    'Hist',            # 3: detail=0, hist=1, level=0
    'Hist+Stock',      # 4: detail=0, hist=1, level=1
    'Hist+Type A',     # 5: detail=0, hist=1, level=2
    'Detail',          # 6: detail=1, hist=0, level=0
    'Detail+Stock',    # 7: detail=1, hist=0, level=1
    'Detail+Type A',   # 8: detail=1, hist=0, level=2
    'Detail+Hist',     # 9: detail=1, hist=1, level=0
    'All (Stock)',     # 10: detail=1, hist=1, level=1
    'All (Type A)',    # 11: detail=1, hist=1, level=2
)

EXTRA = dict(cdisp_choice=64, cdisp_level_get=112, cdisp_hist_for_disp=96, cdisp_hist_on=48, cdisp_graph_mode=96,
             cdisp_apply=144, cdisp_save=144, cdisp_restore=224, cdisp_commit=112)

# r1 = byte of the DISP being edited (r0 state; kept in store fragments as r2 = its address).
_EDITED = lambda state: f'ldr r3,[{state},#12];cmp r3,#3;it hi;movhi r3,#0;add r2,{state},#4;add r2,r2,r3;ldrb r1,[r2];'
ROOT_PAGE = ListPage(
    'cdisp', PAGE_INDEX, TITLE, [Pick(TITLE, TOGGLE_LABELS, default=DEFAULT_ENABLED, name='enable'), *map(Row, DISP_TITLES)],
    slots=(BLOCKS['level_root'][0], BLOCKS['level_value'][0]), wide=True, state_bytes=STATE_BYTES)
# Opened from ROOT_PAGE, so the rows of both are in the widget tree: it has a slot ring of its own.
DETAIL_PAGE = ListPage(
    'cdispd', DETAIL_INDEX, DISP_TITLES[0], [
        Pick(DETAIL_LABELS[0], LEVEL_LABELS, name='level',
             load=_EDITED('r0') + 'and r1,r1,#3;cmp r1,#2;it hi;movhi r1,#0;',
             store=_EDITED('r6') + 'bic r1,r1,#3;orr r1,r1,r4;strb r1,[r2];'),
        Pick(DETAIL_LABELS[1], HIST_LABELS, name='hist',
             load=_EDITED('r0') + 'mov r3,r1;movs r1,#0;tst r3,#4;beq hist_off;ubfx r1,r3,#4,#3;cmp r1,#4;it hi;movhi r1,#0;'
                  'adds r1,#1;hist_off:',
             store=_EDITED('r6') + 'bic r1,r1,#0x74;cmp r4,#0;beq hist_off;subs r3,r4,#1;orr r1,r1,#4;'
                   'orr r1,r1,r3,lsl #4;hist_off:strb r1,[r2];'),
        Pick(DETAIL_LABELS[2], TOGGLE_LABELS, name='detail',
             load=_EDITED('r0') + 'ubfx r1,r1,#3,#1;',
             store=_EDITED('r6') + 'bic r1,r1,#8;orr r1,r1,r4,lsl #3;strb r1,[r2];'),
    ], slots=(EMPTY_SLOT, EMPTY_SLOT), state='cdisp_get', wide=True, ring_slots=shared('page_rows2', 'cdispd'))
# What menu/framework.py register() takes.
ROOT = SimpleNamespace(PAGE_INDEX=PAGE_INDEX, PAGE=ROOT_PAGE)
DETAIL = SimpleNamespace(PAGE_INDEX=DETAIL_INDEX, PAGE=DETAIL_PAGE)


def pages(plan):
    if not hasattr(plan, 'trap_state'):
        return ROOT_PAGE, DETAIL_PAGE
    t = plan.trap_state
    detail = ListPage('cdispd', DETAIL_INDEX, DISP_TITLES[0], [*DETAIL_PAGE.rows,
        Pick(('Manual lens focus aid', ('手动头合焦指示','手動頭合焦指示')), TOGGLE_LABELS, name='readout',
             load=_EDITED('r0')+c('r0',t)+'ldr r1,[r0,#20];lsrs r1,r3;and r1,r1,#1;',
             store=_EDITED('r6')+c('r0',t)+'ldr r1,[r0,#20];movs r2,#1;lsls r2,r3;bics r1,r2;'
                   'lsl r2,r4,r3;orrs r1,r2;str r1,[r0,#20];')],
        slots=(EMPTY_SLOT,EMPTY_SLOT),state='cdisp_get',wide=True,ring_slots=shared('page_rows2','cdispd'))
    return ROOT_PAGE, detail


def prepare(plan, f, resources, allocation_size):
    root_spec, detail_spec = pages(plan)
    save_mf = restore_mf = ''
    extra = EXTRA
    if hasattr(plan, 'trap_state'):
        # A tagged third CDS1 word holds only the readout mask. Ignore legacy burst choices.
        extra = dict(EXTRA, cdisp_save=208, cdisp_restore=320)
        loc = c('r0', plan.trap_state)
        save_mf = f'{loc}ldr r1,[r0,#20];orr r1,r1,#0x100;str r1,[sp,#8];'
        restore_mf = f'''ldr r1,[sp,#8];lsr r2,r1,#4;subs r2,#16;cmp r2,#2;bhi apply;
            {loc}and r1,r1,#15;str r1,[r0,#20];'''
    sizes, detail_sizes = root_spec.reserve(plan, f, extra), detail_spec.reserve(plan, f)
    call = lambda name: n(f[name])
    # Without focus-lock's payload nothing draws Type A: the choice and its names fall back to Stock.
    type_a = bool(getattr(plan, 'focus_lock_entries', None))
    summaries = SUMMARY_LABELS if type_a else tuple(x.replace('Type A', 'Stock') for x in SUMMARY_LABELS)
    table = lambda texts: plan.alloc(struct.pack(f'<{len(texts)}I', *(resources.alloc(s) for s in texts)))
    summary_tbl, disp_tbl = table(summaries), table(DISP_TITLES)

    # Rows 1..4: the DISP's settings in a word or two; OK opens them.
    summary = f'''{call('cdisp_get')}{c('r1', DEFAULT_PAGES)}cmp r0,#0;beq have_pages;ldr r1,[r0,#4];
        have_pages:subs r2,r5,#1;lsls r2,r2,#3;lsrs r1,r2;and r3,r1,#3;cmp r3,#2;it hi;movhi r3,#0;
        tst r1,#4;it ne;addne r3,r3,#3;tst r1,#8;it ne;addne r3,r3,#6;
        {c('r0', summary_tbl)}ldr r0,[r0,r3,lsl #2];'''
    disp = lambda row: dict(value=summary.replace('have_pages', f'have_pages_{row}'),
                            action=f"subs r5,r5,#1;str r5,[r6,#12];{call('cdispd_open')}")
    rows = {row: disp(row) for row in range(1, root_spec.ROWS)}
    root_page = root_spec.prepare(plan, f, resources, allocation_size, sizes, write=call('cdisp_commit'), rows=rows)
    state_offset, codes = root_page['state_offset'], root_page['codes']
    detail_page = detail_spec.prepare(
        plan, f, resources, root_page['allocation_size'], detail_sizes, write=call('cdisp_commit'),
        state_offset=state_offset, rows={} if type_a else {0: dict(options=LEVEL_LABELS[:2])},
        title=f"""{call('cdisp_get')}movs r1,#0;cmp r0,#0;beq titled;ldr r1,[r0,#12];cmp r1,#3;it hi;movhi r1,#0;
            titled:{c('r0', disp_tbl)}ldr r0,[r0,r1,lsl #2];""")

    # cdisp_choice() -> ensures menu state block exists (restoring CDS1 & applying masks) and returns enabled.
    codes['cdisp_choice'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;
        {c('r1', state_offset)}ldr r0,[r0,r1];done:pop {{r4,pc}};'''

    # cdisp_level_get() -> pointer to u32 (bit 0 = Type A, bit 2 = protect graph, 0 = stock), or 0.
    # Exported as plan.level_get so photo/level.py and photo/focus_lock.py work per DISP page unchanged.
    codes['cdisp_level_get'] = f'''push {{r4,lr}};{call('cdisp_get')}cbz r0,done;
        mov r4,r0;movs r3,#0;
        ldr r1,[r4];cmp r1,#1;bne store;
        {c('r2', SNAPSHOT)}ldrb.w r2,[r2,#{DISP_OFFSET}];cmp r2,#3;bhi store;
        add r1,r4,#4;ldrb r1,[r1,r2];and r2,r1,#3;cmp r2,#2;itt eq;andeq r3,r1,#4;orreq r3,r3,#1;
        store:str r3,[r4,#16];add r0,r4,#16;
        done:pop {{r4,pc}};'''

    # cdisp_hist_for_disp(r0 = disp) -> r0 = 1 if histogram is enabled for disp, else 0.
    guard = (call('star_active') + 'cmp r0,#0;bne no;') if 'star_active' in f else ''
    codes['cdisp_hist_for_disp'] = f'''push {{r4,lr}};mov r4,r0;{guard}
        {call('cdisp_get')}cbz r0,stock;
        ldr r1,[r0];cmp r1,#1;bne stock;
        cmp r4,#3;bhi no;
        add r1,r0,#4;ldrb r1,[r1,r4];tst r1,#4;bne yes;
        no:movs r0,#0;pop {{r4,pc}};
        stock:cmp r4,#2;bne no;
        yes:movs r0,#1;pop {{r4,pc}};'''

    # cdisp_hist_on() -> r0 = 1 if histogram is enabled for the current live-view DISP page, else 0.
    codes['cdisp_hist_on'] = f'''push {{r4,lr}};
        {c('r0', SNAPSHOT)}ldrb.w r0,[r0,#{DISP_OFFSET}];
        {call('cdisp_hist_for_disp')}pop {{r4,pc}};'''

    # cdisp_graph_mode() -> r0 = 0 Stock, 1 Luma Wave, 2 RGB Parade, 3 RGB Wave, 4 RGB Hist.
    codes['cdisp_graph_mode'] = f'''push {{r4,lr}};
        {call('cdisp_get')}cbz r0,zero;
        ldr r1,[r0];cmp r1,#1;bne zero;
        {c('r2', SNAPSHOT)}ldrb.w r2,[r2,#{DISP_OFFSET}];cmp r2,#3;bhi zero;
        add r1,r0,#4;ldrb r1,[r1,r2];tst r1,#4;beq zero;
        ubfx r0,r1,#4,#3;cmp r0,#4;bhi zero;pop {{r4,pc}};
        zero:movs r0,#0;pop {{r4,pc}};'''

    # cdisp_apply() -> writes the 9 histogram visibility mask words at 0xC1826718.
    # If Custom DISP is OFF (or state missing), writes stock 0x444.
    # If ON, writes union of (0x111 << p) for each DISP p in 0..3 with bit 2 set.
    codes['cdisp_apply'] = f'''push {{r4-r6,lr}};
        {call('cdisp_get')}movw r4,#{STOCK_HIST_MASK};cbz r0,write;
        ldr r1,[r0];cmp r1,#1;bne write;
        movs r4,#0;movs r2,#0;add r5,r0,#4;movw r6,#0x111;
        loop:ldrb r3,[r5,r2];tst r3,#4;beq next;
        lsl r1,r6,r2;orr r4,r4,r1;
        next:adds r2,#1;cmp r2,#4;blo loop;
        write:{c('r0', HIST_MASKS)}movs r2,#0;
        wloop:str r4,[r0,r2,lsl #2];adds r2,#1;cmp r2,#{HIST_MASK_COUNT};blo wloop;
        dmb ish;pop {{r4-r6,pc}};'''

    # cdisp_save() -> writes [enabled, pages, 0, 0] to Z30/WL.CFG tag CDS1; returns 1 on success, 0 on fail.
    codes['cdisp_save'] = f'''push {{r4,lr}};sub sp,#16;
        {call('cdisp_get')}cbz r0,fail;
        ldr r1,[r0];ldr r2,[r0,#4];movs r3,#0;
        str r1,[sp];str r2,[sp,#4];str r3,[sp,#8];str r3,[sp,#12];{save_mf}
        {c('r0', MAGIC)}mov r1,sp;{call('cfg_write')}
        add sp,#16;pop {{r4,pc}};
        fail:movs r0,#0;add sp,#16;pop {{r4,pc}};'''

    # cdisp_restore() -> sets defaults, loads tag CDS1 if present & valid, then calls cdisp_apply().
    codes['cdisp_restore'] = f'''push {{r4-r6,lr}};sub sp,#16;
        {call('cdisp_get')}cmp r0,#0;beq done;mov r4,r0;
        movs r1,#{DEFAULT_ENABLED};str r1,[r4];
        {c('r1', DEFAULT_PAGES)}str r1,[r4,#4];
        {c('r0', MAGIC)}mov r1,sp;{call('cfg_read')}cmp r0,#1;bne apply;
        ldr r5,[sp];cmp r5,#1;bhi apply;
        ldr r6,[sp,#4];
        movs r2,#0;
        check:lsl r3,r2,#3;lsr r1,r6,r3;and r1,r1,#0xFF;
        tst r1,#0x80;bne apply;
        ubfx r3,r1,#4,#3;cmp r3,#4;bhi apply;
        and r1,r1,#3;cmp r1,#2;bhi apply;
        adds r2,#1;cmp r2,#4;blo check;
        str r5,[r4];str r6,[r4,#4];{restore_mf}
        apply:dmb ish;{call('cdisp_apply')}
        done:movs r0,#1;add sp,#16;pop {{r4-r6,pc}};'''

    # cdisp_commit() -> apply and save; 1, or 0 with the popup's message set.
    codes['cdisp_commit'] = f'''push {{r4,lr}};{call('cdisp_apply')}{call('cdisp_save')}cmp r0,#1;beq ok;
        {call('get')}cmp r0,#0;beq fail;movs r1,#8;str r1,[r0,#{RESULT}];
        fail:movs r0,#0;ok:pop {{r4,pc}};'''

    # Export level_get / level_choice / level_restore so photo/level.py and photo/focus_lock.py
    # seamlessly draw Type A level per DISP page, and cdisp_hist_on for portrait/layout.py.
    plan.level_get = f['cdisp_level_get']
    plan.level_choice = f['cdisp_choice']
    plan.level_restore = f['cdisp_restore']
    plan.cdisp_get = f['cdisp_get']
    plan.cdisp_hist_for_disp = f['cdisp_hist_for_disp']
    plan.cdisp_hist_on = f['cdisp_hist_on']
    plan.cdisp_graph_mode = f['cdisp_graph_mode']

    root_page['fd_offset'] = detail_page['fd_offset'] = 8
    detail_page['allocation_size'] = detail_page['page_offset'] + 44
    return root_page, detail_page


def finish(plan, f, root_page, detail_page, root_ids, detail_ids):
    root_spec, detail_spec = pages(plan)
    root = root_spec.finish(plan, f, root_page, root_ids)
    detail = detail_spec.finish(plan, f, detail_page, detail_ids)
    plan.features['custom_disp_control'] = dict(
        root_index=PAGE_INDEX, detail_index=DETAIL_INDEX,
        root_offset=root_page['page_offset'], detail_offset=detail_page['page_offset'],
        state_offset=root_page['state_offset'],
        root_controls=list(root_ids), detail_controls=list(detail_ids),
        default_enabled=DEFAULT_ENABLED, default_pages=hex(DEFAULT_PAGES),
        settings_file='Z30/WL.CFG (tag CDS1)',
        text_slots=dict(
            root=root_spec.ROOT_SLOT, current=root_spec.CURRENT_SLOT, title=root_spec.TITLE_SLOT,
            root_labels=list(root_spec.LABEL_SLOTS), root_values=list(root_spec.MARK_SLOTS),
            detail_title=detail_spec.TITLE_SLOT,
            detail_labels=list(detail_spec.LABEL_SLOTS), detail_values=list(detail_spec.MARK_SLOTS),
        ),
        functions={**root['functions'], **detail['functions']},
        physical_verified=False,
    )
