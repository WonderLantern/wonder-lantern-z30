# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""OFF/ON page for the portrait live-view layout; the drawing hooks are in layout.py."""
from ...assembly import constant as c, invoke as n
from ..menu.page import ListPage, Option, Row, Save, own_slots

PAGE_INDEX = 965
MAGIC = 0x31564C57  # WLV1
SETTINGS_FILE = 'WL-VUI.CFG'
# The hooks keep their runtime fields after the persisted ones (+0 choice, +4 fd, +8 enabled).
RUNTIME_OFFSET = 16
READOUT = 36            # first readout word; portrait_ui.R_KINDS
TEXT_A, TEXT_B = 56, 84  # two 28-byte ASCII lines
# Draw log while upright: header (magic, next index, frozen, capacity) then
# 16-byte records; see portrait_ui portrait_log and tools/read_portrait_log.py.
LOG, LOG_MAGIC, LOG_CAPACITY, LOG_STRIDE = 112, 0x314C5657, 256, 16  # WVL1
# Redraw-request trace: header (magic, next index) then 16-byte records
# (caller, predicate, what, screens) of every 0x10453FAC call while the switch is on.
REQ, REQ_MAGIC, REQ_CAPACITY, REQ_STRIDE = LOG + 16 + LOG_CAPACITY * LOG_STRIDE, 0x31525657, 64, 16  # WVR1
# UI event trace: header (magic, next index) then 16-byte records
# (entry | pose << 8, caller, r0, r1) from the four UI dispatch wrappers at 10310BF8.
EVT, EVT_MAGIC, EVT_CAPACITY, EVT_STRIDE = REQ + 16 + REQ_CAPACITY * REQ_STRIDE, 0x31455657, 128, 16  # WVE1
# Redraw traversal trace: header (magic, next index) then 16-byte records
# (container object, callback, caller, view kind | pose << 8) from 0x102BD3BA.
TRV, TRV_MAGIC, TRV_CAPACITY, TRV_STRIDE = EVT + 16 + EVT_CAPACITY * EVT_STRIDE, 0x31545657, 64, 16  # WVT1
# Live-view widgets the stock traversal actually drew: header (count) then pointers.
WID, WID_CAPACITY = TRV + 16 + TRV_CAPACITY * TRV_STRIDE, 256
WID_STRIDE = 8  # widget, last-draw stamp; header +0 count, +4 stamp counter
# Portrait touch: header (magic, next index, touch state, landscape offset x/y as two
# halfwords) then 16-byte records of every touch event while upright: the panel point
# before and after, the type and contact bytes, the view kind, the touch state and the
# layout mode. See portrait_ui portrait_touch.
TCH, TCH_MAGIC, TCH_CAPACITY, TCH_STRIDE = WID + 16 + WID_CAPACITY * WID_STRIDE, 0x31485657, 64, 16  # WVH1
# Portrait histogram: drawn ori (0 none), dirty, last draw ms, masks saved, primitive
# ori/colour/function, counters, the 9 saved stock masks, then the 64 drawn bar heights.
# See portrait_ui portrait_hist and portrait_hmask.
HST, HST_SIZE = TCH + 16 + TCH_CAPACITY * TCH_STRIDE, 160
STATE_SIZE = HST + HST_SIZE
LOG_FILE = 'WL-VUI.DBG'
# Research builds turn this on: two readout lines below OFF/ON, and opening the
# page writes the state block (switch, readout, draw log) to WL-VUI.DBG.
DIAGNOSTICS = False


def _page(diagnostics):
    return ListPage('portrait', PAGE_INDEX, 'Portrait UI',
                    [Option('OFF'), Option('ON'), *([Row(''), Row('')] if diagnostics else [])],
                    slots=own_slots('portrait'), save=Save(MAGIC, SETTINGS_FILE), state_bytes=STATE_SIZE,
                    wide=diagnostics)


PAGE = _page(DIAGNOSTICS)


def set_diagnostics(on):
    """Research builds: show the readout rows and export WL-VUI.DBG; call before building."""
    global DIAGNOSTICS, PAGE
    DIAGNOSTICS = bool(on)
    PAGE = _page(DIAGNOSTICS)


def prepare(plan, f, resources, allocation_size):
    sizes = PAGE.reserve(plan, f, dict(portrait_hex=64, portrait_export=384) if DIAGNOSTICS else {})
    call, rows, codes, after_open = lambda name: n(f[name]), None, {}, ''
    if DIAGNOSTICS:
        log_path = plan.alloc(b'A:\\' + LOG_FILE.encode() + b'\0')
        rows, codes = _readout(f, call), _export(call, log_path)
        after_open = call('portrait_export')
    # Only the choice word changes here. The drawing hooks notice the change on
    # their next call and clear the old layout once, back in live view.
    page = PAGE.prepare(
        plan, f, resources, allocation_size, sizes, rows=rows, after_open=after_open,
        guard='cmp r5,#1;bhi done;',
        store=f"""movs r1,#0;movs r2,#{RUNTIME_OFFSET};wipe:str r1,[r6,r2];adds r2,#4;cmp r2,#{TEXT_A};blo wipe;
            str r1,[r6,#{LOG + 4}];movw r2,#{REQ + 4};str r1,[r6,r2];movw r2,#{EVT + 4};str r1,[r6,r2];movw r2,#{TRV + 4};str r1,[r6,r2];
            movw r2,#{TCH + 4};str r1,[r6,r2];movw r2,#{TCH + 8};str r1,[r6,r2];""")
    page['codes'].update(codes)
    return page


def _readout(f, call):
    """The two diagnostic rows: a state line built in the state block, shown in the right column."""
    def put(char):
        return f'movs r1,#{ord(char)};strb r1,[r0],#1;'
    def hexfield(char, offset, digits):
        return f"{put(char)}ldr r1,[r6,#{offset}];movs r2,#{digits};{call('portrait_hex')}"
    # K view kinds, T targets; P phases, B overlay words, C full-layer copy targets,
    # R refresh passes, F forced repaints. Offsets follow portrait_ui.R_*.
    line_a = hexfield('K', 36, 8) + put(' ') + hexfield('T', 40, 8)
    line_b = (hexfield('P', 44, 2) + hexfield('B', 48, 1) + hexfield('C', 52, 8)
              + hexfield('R', 28, 4) + hexfield('F', 32, 2))
    def value(text, line):
        return (f"{call('portrait_get')}cmp r0,#0;beq next;mov r6,r0;add r0,r6,#{text};{line}"
                f"movs r1,#0;strb r1,[r0];add r0,r6,#{text};")
    return {2: dict(value=value(TEXT_A, line_a), ascii=True), 3: dict(value=value(TEXT_B, line_b), ascii=True)}


def _export(call, log_path):
    codes = {}
    # r0 -> buffer, r1 value, r2 digits; returns the end of the digits.
    codes['portrait_hex'] = '''push {r4,lr};add r0,r0,r2;mov r3,r0;
        loop:and r4,r1,#15;cmp r4,#10;ite lo;addlo r4,#48;addhs r4,#55;strb r4,[r3,#-1]!;
        lsr r1,r1,#4;subs r2,#1;bne loop;pop {r4,pc};'''
    # Opening the page writes the whole block (switch, readout, log) to the card.
    # Recording pauses meanwhile; a failed write changes nothing else.
    codes['portrait_export'] = f'''push {{r4-r6,lr}};sub sp,#64;{call('portrait_get')}cmp r0,#0;beq done;mov r4,r0;
        movs r0,#1;str r0,[r4,#{LOG + 8}];dmb ish;
        mov r0,sp;movs r1,#48;{n(0x10199c40)}
        mvn r0,#0;str r0,[sp,#8];mov r0,sp;{c('r1',log_path)}{n(0x1033829e)}
        mov r0,sp;{c('r1',0x301)}movs r2,#0;{n(0x103382a2)}
        {c('r1',0x04370080)}cmp r0,r1;bne thaw;
        movs r0,#0;str r0,[sp,#48];ldr r0,[sp,#8];mov r1,r4;{c('r2',STATE_SIZE)}add r3,sp,#48;{n(0x102c8a6a)}
        mov r0,sp;{n(0x1033832e)}
        thaw:movs r0,#0;dmb ish;str r0,[r4,#{LOG + 8}];
        done:add sp,#64;pop {{r4-r6,pc}};'''
    return codes


def finish(plan, f, extension, identifiers):
    plan.features['portrait_ui_control'] = dict(
        PAGE.finish(plan, f, extension, identifiers), default=0, runtime_offset=RUNTIME_OFFSET,
        settings_file=SETTINGS_FILE, diagnostics=DIAGNOSTICS, log_file=LOG_FILE if DIAGNOSTICS else None, log_offset=LOG, log_capacity=LOG_CAPACITY,
        log_stride=LOG_STRIDE, state_size=STATE_SIZE, request_offset=REQ, request_capacity=REQ_CAPACITY, event_offset=EVT, event_capacity=EVT_CAPACITY, traversal_offset=TRV, traversal_capacity=TRV_CAPACITY, widget_offset=WID, widget_capacity=WID_CAPACITY,
        touch_offset=TCH, touch_capacity=TCH_CAPACITY, histogram_offset=HST, histogram_size=HST_SIZE,
        restore_policy='First custom-menu initialization; OFF before initialization',
        physical_verified=False)
