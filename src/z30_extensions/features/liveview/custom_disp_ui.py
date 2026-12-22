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

from ...assembly import assemble, constant as c, invoke as n
from ..menu.layout import EMPTY_SLOT, RESULT
from ..menu.slots import BLOCKS, shared
from ..menu.ui import list_top

PAGE_INDEX = 981          # takes over Focus & display's Level type page index
DETAIL_INDEX = 989        # shared DISP 0..3 options subpage (988 = photo_lut_strength_ui)
ROOT_ROWS = 5
DETAIL_ROWS = 3

ROOT_SLOT, CURRENT_SLOT = BLOCKS['level_root'][0], BLOCKS['level_value'][0]
_SHARED_PLUT = shared('plut_rows', 'cdisp')
_SHARED2 = shared('choice2', 'cdisp')
# Root (981), detail subpage (989), and the shared choice picker (990, on choice6 263, 266..277)
# can all be stacked in the widget tree at once, so their text slots must be pairwise disjoint:
#   - Root (981): title & row 0 label reuse dedicated ROOT_SLOT (71), row 0 value reuses
#     dedicated CURRENT_SLOT (78), and DISP 0..3 rows take plut_rows[0..7] (289..296).
#   - Detail (989): takes all 5 slots of choice2 (256, 258..261) + plut_rows[8..9] (297, 298).
#   - Picker (990): owns choice6 (263, 266..277) exclusively while open from either page.
TITLE_SLOT = ROOT_SLOT
LABEL_SLOTS = (ROOT_SLOT, *_SHARED_PLUT[0:4])    # 71, 289..292
MARK_SLOTS = (CURRENT_SLOT, *_SHARED_PLUT[4:8])  # 78, 293..296
DETAIL_TITLE_SLOT = _SHARED2[0]                  # 256
DETAIL_LABEL_SLOTS = _SHARED2[1:1 + DETAIL_ROWS] # 258, 259, 260
DETAIL_MARK_SLOTS = (_SHARED2[4], _SHARED_PLUT[8], _SHARED_PLUT[9])  # 261, 297, 298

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

SIZES = dict(
    cdisp_get=64,
    cdisp_choice=64,
    cdisp_level_get=112,
    cdisp_hist_for_disp=96,
    cdisp_hist_on=48,
    cdisp_graph_mode=96,
    cdisp_apply=144,
    cdisp_save=144,
    cdisp_restore=224,
    cdisp_labels=144,
    cdisp_page_labels=352,
    cdisp_open=160,
    cdisp_action=224,
    cdispd_labels=16,
    cdispd_page_labels=384,
    cdispd_open=160,
    cdispd_action=288,
    cdisp_commit=112,
    cdisp_pick_enable=96,
    cdisp_pick_level=112,
    cdisp_pick_hist=128,
    cdisp_pick_detail=112,
)

# Page descriptors for menu/framework.py register().
ROOT = SimpleNamespace(
    PAGE_INDEX=PAGE_INDEX, ROWS=ROOT_ROWS,
    ROOT_SLOT=ROOT_SLOT, CURRENT_SLOT=CURRENT_SLOT,
    TITLE_SLOT=TITLE_SLOT, LABEL_SLOTS=LABEL_SLOTS, MARK_SLOTS=MARK_SLOTS,
    LABEL_SLOT=LABEL_SLOTS[0], MARK_SLOT=MARK_SLOTS[0],
    WIDE_VALUES=True,
)
DETAIL = SimpleNamespace(
    PAGE_INDEX=DETAIL_INDEX, ROWS=DETAIL_ROWS,
    ROOT_SLOT=EMPTY_SLOT, CURRENT_SLOT=EMPTY_SLOT,
    TITLE_SLOT=DETAIL_TITLE_SLOT, LABEL_SLOTS=DETAIL_LABEL_SLOTS, MARK_SLOTS=DETAIL_MARK_SLOTS,
    LABEL_SLOT=DETAIL_LABEL_SLOTS[0], MARK_SLOT=DETAIL_MARK_SLOTS[0],
    WIDE_VALUES=True,
)


def prepare(plan, f, resources, allocation_size):
    for name, size in SIZES.items():
        f[name] = plan.alloc(bytes(size))
    root_offset = allocation_size
    state_offset = root_offset + 44
    detail_offset = state_offset + STATE_BYTES

    s_title = resources.alloc(TITLE)
    disp_tbl = plan.alloc(struct.pack('<4I', *(resources.alloc(s) for s in DISP_TITLES)))
    toggle_tbl = plan.alloc(struct.pack('<2I', *(resources.alloc(s) for s in TOGGLE_LABELS)))
    hist_tbl = plan.alloc(struct.pack('<6I', *(resources.alloc(s) for s in HIST_LABELS)))
    type_a = bool(getattr(plan, 'focus_lock_entries', None))
    levels = LEVEL_LABELS if type_a else ('OFF', 'Stock', 'Stock')
    summaries = SUMMARY_LABELS if type_a else tuple(x.replace('Type A', 'Stock') for x in SUMMARY_LABELS)
    level_tbl = plan.alloc(struct.pack('<3I', *(resources.alloc(s) for s in levels)))
    detail_ptrs = [resources.alloc(s) for s in DETAIL_LABELS]
    detail_tbl = plan.alloc(struct.pack('<3I', *detail_ptrs))
    summary_tbl = plan.alloc(struct.pack('<12I', *(resources.alloc(s) for s in summaries)))
    enable_desc = plan.alloc(struct.pack('<4I', 2, s_title, toggle_tbl, f['cdisp_pick_enable'] | 1))
    level_desc = plan.alloc(struct.pack('<4I', 3 if type_a else 2, detail_ptrs[0], level_tbl, f['cdisp_pick_level'] | 1))
    hist_desc = plan.alloc(struct.pack('<4I', len(HIST_LABELS), detail_ptrs[1], hist_tbl, f['cdisp_pick_hist'] | 1))
    detail_desc = plan.alloc(struct.pack('<4I', 2, detail_ptrs[2], toggle_tbl, f['cdisp_pick_detail'] | 1))

    call = lambda name: n(f[name])
    redraw = f"{c('r0', 0x10453ac3)}movs r1,#3;movs r2,#7;{n(0x10453fac)}"

    codes = {}

    # cdisp_get() -> pointer to state block (+0 enabled, +4 pages, +12 editing, +16 type_a_flag), or 0.
    codes['cdisp_get'] = f'''push {{r4,lr}};{call('get')}cmp r0,#0;beq done;
        {c('r1', state_offset)}add r0,r0,r1;done:pop {{r4,pc}};'''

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
        str r1,[sp];str r2,[sp,#4];str r3,[sp,#8];str r3,[sp,#12];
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
        str r5,[r4];str r6,[r4,#4];
        apply:dmb ish;{call('cdisp_apply')}
        done:movs r0,#1;add sp,#16;pop {{r4-r6,pc}};'''

    # cdisp_labels() -> global refresh: writes ONLY dedicated ROOT_SLOT and CURRENT_SLOT.
    codes['cdisp_labels'] = f'''push {{r4,lr}};
        {c('r0', s_title)}{c('r1', ROOT_SLOT)}movs r2,#0;{call('text')}
        {call('cdisp_get')}movs r4,#{DEFAULT_ENABLED};cbz r0,put_val;
        ldr r4,[r0];cmp r4,#1;it hi;movhi r4,#1;
        put_val:{c('r0', toggle_tbl)}ldr r0,[r0,r4,lsl #2];{c('r1', CURRENT_SLOT)}movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4,pc}};'''

    # cdisp_page_labels() -> writes dedicated + shared plut_rows slots for the 5-row Custom DISP root page.
    codes['cdisp_page_labels'] = f'''push {{r4-r7,lr}};
        {c('r0', s_title)}{c('r1', TITLE_SLOT)}movs r2,#0;{call('text')}
        {call('cdisp_get')}mov r4,r0;
        movs r5,#{DEFAULT_ENABLED};{c('r6', DEFAULT_PAGES)}
        cbz r4,have_state;ldr r5,[r4];cmp r5,#1;it hi;movhi r5,#1;ldr r6,[r4,#4];
        have_state:{c('r0', toggle_tbl)}ldr r0,[r0,r5,lsl #2];{c('r1', MARK_SLOTS[0])}movs r2,#0;{call('text')}
        movs r5,#0;
        row_loop:{c('r0', disp_tbl)}ldr r0,[r0,r5,lsl #2];{c('r1', LABEL_SLOTS[1])}add r1,r1,r5;movs r2,#0;{call('text')}
        lsl r2,r5,#3;lsr r7,r6,r2;and r7,r7,#0x0F;
        and r0,r7,#3;cmp r0,#2;it hi;movhi r0,#0;
        tst r7,#4;it ne;addne r0,r0,#3;
        tst r7,#8;it ne;addne r0,r0,#6;
        {c('r2', summary_tbl)}ldr r0,[r2,r0,lsl #2];{c('r1', MARK_SLOTS[1])}add r1,r1,r5;movs r2,#0;{call('text')}
        adds r5,#1;cmp r5,#4;blo row_loop;
        movs r0,#0;pop {{r4-r7,pc}};'''

    codes['cdisp_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(root_offset)}
        {call('cdisp_page_labels')}movs r0,#2;{c('r1', PAGE_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1', root_offset)}add r0,r0,r1;
        CDISP_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''

    # cdisp_action(r0 = page object):
    #   row 0 -> open OFF/ON choice picker
    #   row 1..4 -> set editing = row - 1, open cdispd
    codes['cdisp_action'] = f'''push {{r4-r6,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{ROOT_ROWS - 1};bhi done;
        {call('cdisp_get')}cmp r0,#0;beq done;mov r6,r0;
        cmp r5,#0;bne open_sub;
        ldr r1,[r6];cmp r1,#1;it hi;movhi r1,#1;
        {c('r0', enable_desc)}mov r2,r4;{call('picker_show')}b done;
        open_sub:subs r5,r5,#1;str r5,[r6,#12];
        {call('cdispd_open')}
        done:movs r0,#0;pop {{r4-r6,pc}};'''

    # Detail subpage (cdispd): no global refresh slots; page_labels runs on open & render.
    codes['cdispd_labels'] = 'movs r0,#0;bx lr;'

    codes['cdispd_page_labels'] = f'''push {{r4-r6,lr}};
        {call('cdisp_get')}movs r5,#0;movs r6,#0;cbz r0,have;
        ldr r5,[r0,#12];cmp r5,#3;it hi;movhi r5,#0;
        add r1,r0,#4;ldrb r6,[r1,r5];
        have:{c('r0', disp_tbl)}ldr r0,[r0,r5,lsl #2];{c('r1', DETAIL_TITLE_SLOT)}movs r2,#0;{call('text')}
        movs r4,#0;
        lbl_loop:{c('r0', detail_tbl)}ldr r0,[r0,r4,lsl #2];{c('r1', DETAIL_LABEL_SLOTS[0])}add r1,r1,r4;movs r2,#0;{call('text')}
        adds r4,#1;cmp r4,#{DETAIL_ROWS};blo lbl_loop;
        and r0,r6,#3;cmp r0,#2;it hi;movhi r0,#0;
        {c('r2', level_tbl)}ldr r0,[r2,r0,lsl #2];{c('r1', DETAIL_MARK_SLOTS[0])}movs r2,#0;{call('text')}
        movs r0,#0;tst r6,#4;beq put_hist;
        ubfx r0,r6,#4,#3;cmp r0,#4;it hi;movhi r0,#0;adds r0,r0,#1;
        put_hist:{c('r2', hist_tbl)}ldr r0,[r2,r0,lsl #2];{c('r1', DETAIL_MARK_SLOTS[1])}movs r2,#0;{call('text')}
        ubfx r0,r6,#3,#1;{c('r2', toggle_tbl)}ldr r0,[r2,r0,lsl #2];{c('r1', DETAIL_MARK_SLOTS[2])}movs r2,#0;{call('text')}
        movs r0,#0;pop {{r4-r6,pc}};'''

    codes['cdispd_open'] = f'''push {{r4,lr}};{call('ensure')}cmp r0,#0;beq done;{list_top(detail_offset)}
        {call('cdispd_page_labels')}movs r0,#2;{c('r1', DETAIL_INDEX)}{n(0x1045f732)}
        {call('get')}{c('r1', detail_offset)}add r0,r0,r1;
        CDISPD_IDS;ldr r1,[r1];{n(0x1045d54c)}
        done:movs r0,#0;pop {{r4,pc}};'''

    # cdispd_action(r0 = detail page object):
    #   row 0 -> open Level choice picker (OFF / Stock / Type A)
    #   row 1 -> open Histogram choice picker (OFF / Stock / Luma Wave / RGB Parade / RGB Wave / RGB Hist)
    #   row 2 -> open Detailed info choice picker (OFF / ON)
    codes['cdispd_action'] = f'''push {{r4-r7,lr}};mov r4,r0;
        ldrh r5,[r4,#22];ldrh r0,[r4,#24];add r5,r5,r0;cmp r5,#{DETAIL_ROWS - 1};bhi done;
        {call('cdisp_get')}cmp r0,#0;beq done;mov r6,r0;
        ldr r7,[r6,#12];cmp r7,#3;it hi;movhi r7,#0;
        add r0,r6,#4;ldrb r6,[r0,r7];
        cmp r5,#0;bne not_lvl;
        and r1,r6,#3;cmp r1,#2;it hi;movhi r1,#0;
        {c('r0', level_desc)}mov r2,r4;{call('picker_show')}b done;
        not_lvl:cmp r5,#1;bne not_hist;
        movs r1,#0;tst r6,#4;beq show_hist;
        ubfx r1,r6,#4,#3;cmp r1,#4;it hi;movhi r1,#0;adds r1,r1,#1;
        show_hist:{c('r0', hist_desc)}mov r2,r4;{call('picker_show')}b done;
        not_hist:ubfx r1,r6,#3,#1;
        {c('r0', detail_desc)}mov r2,r4;{call('picker_show')}
        done:movs r0,#0;pop {{r4-r7,pc}};'''

    # cdisp_commit(r0 = picker_page) -> apply, save, show error if failed; returns 1 on ok, 0 on error.
    codes['cdisp_commit'] = f'''push {{r4,lr}};mov r4,r0;
        dmb ish;{call('cdisp_apply')}{call('cdisp_save')}cmp r0,#1;beq ok;
        {call('get')}cmp r0,#0;beq fail;movs r1,#8;str r1,[r0,#{RESULT}];
        mov r0,r4;{call('show_error')}
        fail:movs r0,#0;pop {{r4,pc}};
        ok:movs r0,#1;pop {{r4,pc}};'''

    codes['cdisp_pick_enable'] = f'''push {{r4-r5,lr}};mov r4,r0;mov r5,r1;
        {call('cdisp_get')}cmp r0,#0;beq fail;
        str r4,[r0];mov r0,r5;{call('cdisp_commit')}pop {{r4-r5,pc}};
        fail:movs r0,#0;pop {{r4-r5,pc}};'''

    codes['cdisp_pick_level'] = f'''push {{r4-r6,lr}};mov r4,r0;mov r5,r1;
        {call('cdisp_get')}cmp r0,#0;beq fail;mov r6,r0;
        ldr r2,[r6,#12];cmp r2,#3;it hi;movhi r2,#0;
        add r0,r6,#4;ldrb r1,[r0,r2];bic r1,r1,#3;orr r1,r1,r4;strb r1,[r0,r2];
        mov r0,r5;{call('cdisp_commit')}pop {{r4-r6,pc}};
        fail:movs r0,#0;pop {{r4-r6,pc}};'''

    codes['cdisp_pick_hist'] = f'''push {{r4-r6,lr}};mov r4,r0;mov r5,r1;
        {call('cdisp_get')}cmp r0,#0;beq fail;mov r6,r0;
        ldr r2,[r6,#12];cmp r2,#3;it hi;movhi r2,#0;
        add r0,r6,#4;ldrb r1,[r0,r2];bic r1,r1,#0x74;
        cmp r4,#0;beq put_h;subs r3,r4,#1;lsl r3,r3,#4;orr r1,r1,#4;orr r1,r1,r3;
        put_h:strb r1,[r0,r2];
        mov r0,r5;{call('cdisp_commit')}pop {{r4-r6,pc}};
        fail:movs r0,#0;pop {{r4-r6,pc}};'''

    codes['cdisp_pick_detail'] = f'''push {{r4-r6,lr}};mov r4,r0;mov r5,r1;
        {call('cdisp_get')}cmp r0,#0;beq fail;mov r6,r0;
        ldr r2,[r6,#12];cmp r2,#3;it hi;movhi r2,#0;
        add r0,r6,#4;ldrb r1,[r0,r2];bic r1,r1,#8;
        cmp r4,#0;it ne;orrne r1,r1,#8;strb r1,[r0,r2];
        mov r0,r5;{call('cdisp_commit')}pop {{r4-r6,pc}};
        fail:movs r0,#0;pop {{r4-r6,pc}};'''

    # Export level_get / level_choice / level_restore so photo/level.py and photo/focus_lock.py
    # seamlessly draw Type A level per DISP page, and cdisp_hist_on for portrait/layout.py.
    plan.level_get = f['cdisp_level_get']
    plan.level_choice = f['cdisp_choice']
    plan.level_restore = f['cdisp_restore']
    plan.cdisp_get = f['cdisp_get']
    plan.cdisp_hist_for_disp = f['cdisp_hist_for_disp']
    plan.cdisp_hist_on = f['cdisp_hist_on']
    plan.cdisp_graph_mode = f['cdisp_graph_mode']

    root_page = dict(page_offset=root_offset, state_offset=state_offset, fd_offset=8,
                     allocation_size=detail_offset, codes=codes)
    detail_page = dict(page_offset=detail_offset, state_offset=state_offset, fd_offset=8,
                       allocation_size=detail_offset + 44, codes={})
    return root_page, detail_page


def finish(plan, f, root_page, detail_page, root_ids, detail_ids):
    codes = root_page['codes']
    tables = {'CDISP_IDS;': root_ids, 'CDISPD_IDS;': detail_ids}
    tables = {tok: c('r1', plan.alloc(struct.pack(f'<{len(ids)}I', *ids)))
              for tok, ids in tables.items()}
    for key in codes:
        for tok, load in tables.items():
            codes[key] = codes[key].replace(tok, load)
    for name, source in codes.items():
        plan.put(f[name], assemble(source, f[name], SIZES[name]))
    plan.features['custom_disp_control'] = dict(
        root_index=PAGE_INDEX, detail_index=DETAIL_INDEX,
        root_offset=root_page['page_offset'], detail_offset=detail_page['page_offset'],
        state_offset=root_page['state_offset'],
        root_controls=list(root_ids), detail_controls=list(detail_ids),
        default_enabled=DEFAULT_ENABLED, default_pages=hex(DEFAULT_PAGES),
        settings_file='Z30/WL.CFG (tag CDS1)',
        text_slots=dict(
            root=ROOT_SLOT, current=CURRENT_SLOT, title=TITLE_SLOT,
            root_labels=list(LABEL_SLOTS), root_values=list(MARK_SLOTS),
            detail_labels=list(DETAIL_LABEL_SLOTS), detail_values=list(DETAIL_MARK_SLOTS),
        ),
        functions={k: hex(f[k] | 1) for k in SIZES},
        physical_verified=False,
    )
