# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Card builds: a small "ready" mark on the photo live view.

Load: the card loader calls `banner_start` once after every edit is written (in
the stock IMU task). It only stores "armed" and the time, and returns 1.
Drawing never happens there.

Draw: the stock image-draw wrapper (0x103BC43E, the graphics dispatcher's
renderer message 0x4201001A) calls the renderer at 0x103BC4D0 (`bl 0x10477C9C;
add sp,#0x5c; pop {pc}`), the same site battery_percent uses. That call jumps to
`banner_draw`, which lets the stock image draw first, then, in photo live view
on the screen layer (target 2, view 0, UI phase 1/2, no setting page), draws the
banner through the same renderer with a descriptor of its own:
  type 1, class 0 (VG_sABGR_8888, 4 bytes a pixel), +0x08 the pixels, source box
  (0, 0, w, h) at +0x10, screen box (x0, y0, x1, y1) at +0x18, alpha 255, angle
  360, +0x4C/+0x50 the buffer width (a multiple of 16) and height (of 8)
-- the field layout of the stock live-view icons (QEMU, tools/probe_image_descriptors_qemu.py).
The live view draws a few bursts of icons a second, so the mark shows within
about half a second of reaching live view.

The mark is one 48 x 48 image for every language (ready_banner_image.badge: a white
check with a solid dark edge, no plate, the size and weight of the camera's own
live-view OSD icons). No text, so no font tables, no language query at load time --
and 9 KB of pixels instead of the 270 KB of the three 480 x 48 text banners it
replaces.

States (`STATE` word): 1 armed, 2 showing (since `t0`), 3 erase pending, 4 done.
Shown for SHOW_MS from the first live-view draw after loading, however late (the
camera redraws live-view icons only on a change, e.g. a half-press). Erasing paints
the box with colour 0 in VG_BLEND_SRC (vgSeti(0x1104, 0x2000)), as portrait-ui
does on the camera: the stock clear has no effect from a hook. Leaving live view
while it shows defers the erase to the next live-view draw. The screen layer is
the on-screen display only; photos and videos never contain it.
"""
import struct

from ...assembly import assemble, constant as c, invoke as n, jump
from ...platform.z30_120 import BASE
from . import ready_banner_image as art

SITE = 0x103BC4D0
EXPECTED = bytes.fromhex('bbf0e4fb' '17b0' '00bd')  # bl IMAGE; add sp,#0x5c; pop {pc}
IMAGE = 0x10477C9C
# The hook is written at the wrapper's entry, not at SITE: the card loader patches code
# while tasks are live, and a graphics task inside IMAGE at that moment would return to
# SITE + 4, i.e. into the literal of a jump written over SITE (2026-12-13 freeze: the
# dispatcher then loops through the next wrapper, the live view crawls and no key works).
# The entry window holds no call, so nothing can be returning into it. The tail runs a
# verbatim copy of the wrapper's descriptor copy (ENTRY..SITE, PC-independent), then the
# draw code with the same frame as before (sp = descriptor copy, lr pushed).
ENTRY = 0x103BC43E
ENTRY_EXPECTED = bytes.fromhex('00b5' '97b0' '0168' '0091' '4168')  # push {lr}; sub sp,#0x5c; ldr; str; ldr
RECT = 0x1047743C        # r0 -> x, y-up, w, h, rgba, 0, 0
VG_GETI, VG_SETI = 0x1050A47C, 0x1050A406
VG_BLEND, VG_BLEND_SRC = 0x1104, 0x2000
MS_CLOCK = 0xC18EB098
TARGET, OSD_TARGET = 0xC1808758, 2
VIEW_KIND = 0xC18292AC            # u8, 0: photo live view
UI_SERVICE_PHASE = 0xC181F6FC     # u8, 1 or 2 while the live view is up
OVERLAY_BUSY = (0xC2016904, 0xC20168F8)   # both 0 unless a setting page is over the live view
# No time limit for the first showing: the camera's live view only redraws its icons when
# something changes (a half-press, OK), so that first draw can come long after loading
# (2026-11-25: a 30 s limit hid the banner on the camera).
SHOW_MS = 1200                    # long enough to notice, short enough not to sit over the picture
PIXEL_ALIGN = 256
# Repaint trigger (prepare_hooks): off. On the camera (2026-11-25) it never marked a widget
# (the stock shooting-info refresh hardly runs in an idle live view) and, with aligned
# pixels, the stock redraws after loading showed the banner by themselves.
REPAINT_TRIGGER = False
QEMU_TEST_STATE = 0xC1832D40
TOP = 64                          # y (down) of the mark's top edge, below the top icon row
ARMED, SHOWING, ERASE, DONE = 1, 2, 3, 4


def draw_hooked(plan):
    """True when an edit already takes over the image-draw call (SITE or ENTRY)."""
    return any(edit.offset in (SITE - BASE, ENTRY - BASE) for edit in plan.edits)


def hook_draw_call(plan, target, name):
    """Route the wrapper's `bl IMAGE` (SITE) to TARGET, which runs with the stock frame
    (r0 = sp = descriptor copy, lr pushed) and ends with `add sp,#0x5c; pop {pc}`.

    Flash builds rewrite SITE (written before anything runs). Card builds hook ENTRY and
    run a verbatim copy of ENTRY..SITE in the tail first, so no task inside IMAGE can return
    into a jump literal while the loader writes code (see ENTRY). Returns the tail copy's
    address in card builds, else None."""
    if (plan.image.read(SITE, len(EXPECTED)) != EXPECTED
            or plan.image.read(ENTRY, len(ENTRY_EXPECTED)) != ENTRY_EXPECTED):
        raise ValueError('Unexpected stock bytes in the image-draw wrapper')
    if not getattr(plan, 'card', False):
        plan.edit(SITE, jump(SITE, target, len(EXPECTED)), name, EXPECTED)
        return None
    prologue = plan.image.read(ENTRY, SITE - ENTRY)
    entry = plan.alloc(bytes(len(prologue) + 10))
    after = entry + len(prologue)
    plan.put(entry, prologue + jump(after, target, 8 if after % 4 == 0 else 10))
    plan.edit(ENTRY, jump(ENTRY, entry, len(ENTRY_EXPECTED)), name, ENTRY_EXPECTED)
    return entry


def badge():
    """(width, height, pixels) of the one mark every language shows."""
    width, height, pixels = art.badge()
    if width % 16 or height % 8:
        raise ValueError('Banner buffers must be 16 x 8 aligned')
    return width, height, pixels


def descriptor(pixels, width, height, x, y):
    d = bytearray(0x5C)
    struct.pack_into('<3I', d, 0, 1, 0, pixels)                      # type 1, class 0, pixels
    struct.pack_into('<4h', d, 0x10, 0, 0, width, height)             # source box
    struct.pack_into('<4h', d, 0x18, x, y, x + width, y + height)     # screen box (x0, y0, x1, y1), y down
    d[0x20] = 0xFF                                                    # alpha
    struct.pack_into('<h', d, 0x40, 360)                              # angle, as the stock icons
    struct.pack_into('<2I', d, 0x4C, width, height)                   # buffer width (16n) and height (8n)
    return bytes(d)


DEBUG_TEXT = 24                   # characters of the readout, NUL included
# Repaint trigger (card builds with portrait-ui, whose UI hooks call ours): the stock live
# view redraws its icons only on a change, so the banner marks a few widgets the stock
# traversal drew recently (+0x44, as portrait-ui v15-v19 does on the camera) once when it
# should appear and once when it should go; the stock traversal then redraws them.
LIVE_CONTAINER, BACKGROUND_DRAW, DIRTY = 0xC2017AB8, 0x104B45DB, 0x44
PHOTO_BACKEND = 0xC181B278
REFRESH, REFRESH_EARLY_RET, REFRESH_NEXT_CALL = 0x10324286, 0x10324356, 0x104C0200  # stock shooting-info refresh (UI task)
# cmp r0,#0; beq 0x10324356; movs r5,#0; mov r4,r5; bl 0x104C0200 (starts at bl 0x1032B7D0's return; ends right after bl)
REFRESH_EXPECTED = bytes.fromhex('0028' '65d0' '0025' '2c46' '9bf1b7ff')
RING = 8                          # recorded widgets (not the background-only ones)
MARK_SHOW, MARK_ERASE = 1, 2      # state +24 bits


def prepare_hooks(plan):
    """Allocate the banner state (64 bytes) and its two UI-side functions before
    portrait-ui and the menu framework are built (they call or show them).

    state: +0 phase, +4 t0, +8 language, +12 hook calls, +16 target/view/phase/busy,
    +20 draws, +24 marks done, +28 widgets recorded, +32 ring of RING widget pointers.
    """
    return dict(state=plan.alloc(bytes(80)), tick=plan.alloc(bytes(384)), record=plan.alloc(bytes(160)))


# Gate of the repaint trigger: view kind 0 and no setting page, as the draw hook. The UI
# phase (1/2) and photo backend (1) checks of the first trigger never passed in the UI
# update event on the camera (2026-11-25: 124 ticks, no mark), so they are only recorded.
TICK_FAIL_VIEW, TICK_FAIL_PHASE, TICK_FAIL_BACKEND, TICK_FAIL_BUSY0, TICK_FAIL_BUSY1 = 1, 2, 4, 8, 16
TICK_GATE = TICK_FAIL_VIEW | TICK_FAIL_BUSY0 | TICK_FAIL_BUSY1


def _live_view(label):
    """Record the context at state +68.. (r4 = state) and branch to `label` unless view 0 and no
    setting page. +68 failed checks (TICK_FAIL_*), +69 UI phase, +70 photo backend, +71 view."""
    return f'''movs r2,#0;
        {c('r0', VIEW_KIND)}ldrb r1,[r0];strb r1,[r4,#71];cmp r1,#0;it ne;orrne r2,r2,#{TICK_FAIL_VIEW};
        {c('r0', UI_SERVICE_PHASE)}ldrb r1,[r0];strb r1,[r4,#69];subs r1,#1;cmp r1,#1;it hi;orrhi r2,r2,#{TICK_FAIL_PHASE};
        {c('r0', PHOTO_BACKEND)}ldr r1,[r0];strb r1,[r4,#70];cmp r1,#1;it ne;orrne r2,r2,#{TICK_FAIL_BACKEND};
        {c('r0', OVERLAY_BUSY[0])}ldr r1,[r0];cmp r1,#0;it ne;orrne r2,r2,#{TICK_FAIL_BUSY0};
        {c('r0', OVERLAY_BUSY[1])}ldr r1,[r0];cmp r1,#0;it ne;orrne r2,r2,#{TICK_FAIL_BUSY1};
        strb r2,[r4,#68];tst r2,#{TICK_GATE};bne {label};'''


def _hook_code(hooks):
    state = hooks['state']
    # record(widget r0, list r1): called by portrait-ui for every widget the stock traversal
    # draws. Keeps the latest RING distinct live-view widgets with a non-background draw.
    record = f'''push {{r4,lr}};{c('r2', LIVE_CONTAINER + 0x9C)}cmp r1,r2;bne done;
        ldr r2,[r0,#0x4C];cmp r2,#0;beq done;{c('r3', BACKGROUND_DRAW)}cmp r2,r3;beq done;
        {c('r3', state)}ldr r2,[r3,#28];add r12,r3,#32;movs r1,#0;
        seek:cmp r1,r2;bhs add;cmp r1,#{RING};bhs add;ldr r4,[r12,r1,lsl #2];cmp r4,r0;beq done;adds r1,#1;b seek;
        add:and r1,r2,#{RING - 1};str r0,[r12,r1,lsl #2];adds r2,#1;str r2,[r3,#28];
        done:pop {{r4,pc}};'''
    # tick(): portrait-ui's UI update event (UI task, ~5 a second).
    tick = f'''push {{r4-r6,lr}};{c('r4', state)}ldr r0,[r4,#64];adds r0,#1;str r0,[r4,#64];ldr r0,[r4];ldr r5,[r4,#24];
        cmp r0,#{ARMED};bne erase_check;tst r5,#{MARK_SHOW};bne out;movs r6,#{MARK_SHOW};b live;
        erase_check:cmp r0,#{SHOWING};bne out;tst r5,#{MARK_ERASE};bne out;
        {c('r0', MS_CLOCK)}ldr r0,[r0];ldr r1,[r4,#4];subs r0,r0,r1;movw r1,#{SHOW_MS};cmp r0,r1;blo out;
        movs r6,#{MARK_ERASE};
        live:{_live_view('out')}
        ldr r2,[r4,#28];cmp r2,#0;beq out;cmp r2,#{RING};it hi;movhi r2,#{RING};
        add r1,r4,#32;movs r3,#0;
        mark:cmp r3,r2;bhs marked;ldr r0,[r1,r3,lsl #2];
        lsrs r12,r0,#29;cmp r12,#4;blo next;cmp r12,#7;bhs next;tst r0,#3;bne next;
        movs r12,#1;str r12,[r0,#{DIRTY}];
        next:adds r3,#1;b mark;
        marked:orr r5,r5,r6;str r5,[r4,#24];
        out:pop {{r4-r6,pc}};'''
    return record, tick


def prepare_debug(plan):
    """Allocate the diagnostic readout before the menu framework is built (it shows it).

    Returns {'state', 'text', 'record'}: the banner state (32 bytes with counters),
    the Thumb function that formats the readout and returns its text record in r0,
    and that record (ASCII and UTF-16 buffers, as ui_text.TextResources records).
    """
    ascii_buffer, utf16 = plan.alloc(bytes(DEBUG_TEXT)), plan.alloc(bytes(2 * DEBUG_TEXT))
    state = plan.banner_hooks['state'] if getattr(plan, 'banner_hooks', None) else plan.alloc(bytes(80))
    return dict(state=state, text=plan.alloc(bytes(512)), ascii=ascii_buffer, utf16=utf16,
                record=plan.alloc(struct.pack('<4I', ascii_buffer, utf16, utf16, utf16)))


def _debug_text(debug):
    """'P<phase>M<marks>W<widgets>K<ticks>D<draws>R<failed checks>U<ui phase>X<backend>' (21 characters)."""
    def ch(char):
        return f"movs r0,#{ord(char)};strb r0,[r4],#1;strh r0,[r5],#2;"
    def hexd(load, digits):
        out = load + 'mov r7,r0;'
        for i in reversed(range(digits)):
            out += (f"lsrs r0,r7,#{4 * i};" if i else 'mov r0,r7;') + ("and r0,r0,#15;cmp r0,#10;ite lo;"
                    "addlo r0,#48;addhs r0,#55;strb r0,[r4],#1;strh r0,[r5],#2;")
        return out
    s = debug['state']
    # 19 characters: the status page's value column shows about 21 (camera, 2026-11-25).
    # R: checks the trigger saw failing (TICK_FAIL_*), U its UI phase, X its photo backend.
    body = (ch('P') + hexd('ldr r0,[r6];', 1) + ch('M') + hexd('ldr r0,[r6,#24];', 1)
            + ch('W') + hexd('ldr r0,[r6,#28];', 2) + ch('K') + hexd('ldr r0,[r6,#64];', 2)
            + ch('D') + hexd('ldr r0,[r6,#20];', 2) + ch('R') + hexd('ldrb r0,[r6,#68];', 2)
            + ch('U') + hexd('ldrb r0,[r6,#69];', 1) + ch('X') + hexd('ldrb r0,[r6,#70];', 2))
    return f'''push {{r4-r7,lr}};{c('r6', s)}{c('r4', debug['ascii'])}{c('r5', debug['utf16'])}
        {body}movs r0,#0;strb r0,[r4];strh r0,[r5];{c('r0', debug['record'])}pop {{r4-r7,pc}};'''


def add(plan, count, qemu_test=False, debug=None):
    """qemu_test: a flash build for tools/verify_ready_banner_qemu.py, which calls banner_start itself.
    debug: prepare_debug's allocation; the draw hook then counts calls, draws and the last context."""
    if not getattr(plan, 'card', False) and not qemu_test:
        raise ValueError('The ready banner exists only in SD card builds')
    if draw_hooked(plan):
        raise ValueError('The ready banner and battery-percent use the same draw call')
    width, height, pixels = badge()
    x = (720 - width) // 2
    # The GPU needs aligned image data: on the camera the banner showed only from the build
    # whose pixels happened to sit on a 128-byte boundary (offsets 8, 28 and 40 mod 64 drew
    # nothing, 2026-11-25). The card loader puts the tail on a 64 KiB boundary, so aligning
    # the offset in the tail is enough.
    if getattr(plan, 'card', False) and plan.tail_base % PIXEL_ALIGN:
        raise ValueError('The tail base is not aligned for the banner pixels')
    plan.alloc(bytes((-plan.address) % PIXEL_ALIGN))
    pixel = plan.alloc(pixels)
    template = plan.alloc(descriptor(pixel, width, height, x, TOP))
    # phase, t0, language index, pad. The card tail is RAM; a flash test build keeps the
    # state in the unused 16 bytes of stock menu record 0 (STATE_ANCHOR + 0x1C .. +0x2B).
    hooks = getattr(plan, 'banner_hooks', None)
    state = (debug['state'] if debug else hooks['state'] if hooks else
             QEMU_TEST_STATE if qemu_test else plan.alloc(bytes(64)))
    if hooks:
        record, tick = _hook_code(hooks)
        plan.put(hooks['record'], assemble(record, hooks['record'], 160))
        plan.put(hooks['tick'], assemble(tick, hooks['tick'], 384))
        # The tick runs in the stock shooting-info refresh (UI task), right after bl 0x1032B7D0
        # and before its early return: portrait-ui's UI update event does not run in an idle live view
        # (camera, 2026-11-25). Window ends right after bl 0x104C0200 (no return-into-patch race).
        if plan.image.read(REFRESH, len(REFRESH_EXPECTED)) != REFRESH_EXPECTED:
            raise ValueError('Unexpected shooting-info refresh prologue')
        stub = plan.alloc(bytes(112))
        plan.put(stub, assemble(f'''push {{r0-r3,r12,lr}};{n(hooks['tick'])}
            pop {{r0-r3,r12,lr}};
            cmp r0,#0;beq early_ret;
            movs r5,#0;mov r4,r5;{n(REFRESH_NEXT_CALL)}
            ldr.w pc,={(REFRESH + len(REFRESH_EXPECTED)) | 1};
            early_ret:ldr.w pc,={REFRESH_EARLY_RET | 1};''', stub, 112))
        plan.edit(REFRESH, jump(REFRESH, stub, len(REFRESH_EXPECTED)), 'Ready banner: repaint trigger in the shooting-info refresh',
                  REFRESH_EXPECTED)
    if debug:
        plan.put(debug['text'], assemble(_debug_text(debug), debug['text'], 512))
    # Counters in every card build (the camera-verified hook code of 2026-11-25 has them):
    # +12 hook calls, +16 target, view, UI phase, busy bits, +20 draws. Only the readout
    # (debug) is optional. The QEMU test state has 16 bytes, so no counters there.
    count_call = ('' if qemu_test else f'''ldr r0,[r4,#12];adds r0,#1;str r0,[r4,#12];
        {c('r0', TARGET)}ldrb r0,[r0];strb r0,[r4,#16];{c('r0', VIEW_KIND)}ldrb r0,[r0];strb r0,[r4,#17];
        {c('r0', UI_SERVICE_PHASE)}ldrb r0,[r0];strb r0,[r4,#18];movs r1,#0;
        {c('r0', OVERLAY_BUSY[0])}ldr r0,[r0];cmp r0,#0;it ne;orrne r1,r1,#1;
        {c('r0', OVERLAY_BUSY[1])}ldr r0,[r0];cmp r0,#0;it ne;orrne r1,r1,#2;strb r1,[r4,#19];''')
    count_draw = '' if qemu_test else 'ldr r0,[r4,#20];adds r0,#1;str r0,[r4,#20];'
    start = plan.alloc(bytes(96))
    plan.put(start, assemble(f'''
        push {{r4,lr}};
        {c('r4', state)}{c('r0', MS_CLOCK)}ldr r0,[r0];str r0,[r4,#4];
        dmb ish;movs r0,#{ARMED};str r0,[r4];
        movs r0,#1;pop {{r4,pc}};
    ''', start, 96))
    if not qemu_test:
        plan.on_load(start)
    draw = plan.alloc(bytes(768))
    # Each callback sees the original arguments. First replacement wins, but
    # the banner and all post-image overlays still run exactly once.
    pre_image_code = ''.join(f'''push {{r0, r1, r2, r3}};
        {n(pre_image)}
        cmp r0, #0;
        pop {{r0, r1, r2, r3}};
        bne after_image;''' for pre_image in plan.overlay_pre_images)
    overlay_extras = ''.join(n(cb) for cb in getattr(plan, 'overlay_draw_extras', ()))
    plan.put(draw, assemble(f'''
        {pre_image_code}
        {n(IMAGE)}
        after_image:
        push {{r4-r7}};sub sp,#0x60;
        {c('r4', state)}{count_call}ldr r6,[r4];
        cmp r6,#{ARMED};blo out;cmp r6,#{ERASE};bhi out;
        {c('r0', TARGET)}ldrb r0,[r0];cmp r0,#{OSD_TARGET};bne away;
        {c('r0', VIEW_KIND)}ldrb r0,[r0];cmp r0,#0;bne away;
        {c('r0', UI_SERVICE_PHASE)}ldrb r0,[r0];cmp r0,#1;beq phase_ok;cmp r0,#2;bne away;
        phase_ok:
        {c('r0', OVERLAY_BUSY[0])}ldr r0,[r0];cmp r0,#0;bne away;
        {c('r0', OVERLAY_BUSY[1])}ldr r0,[r0];cmp r0,#0;bne away;
        {c('r0', MS_CLOCK)}ldr r5,[r0];ldr r7,[r4,#4];subs r7,r5,r7;
        cmp r6,#{ERASE};beq erase;
        cmp r6,#{SHOWING};beq showing;
        str r5,[r4,#4];movs r7,#0;movs r6,#{SHOWING};str r6,[r4];
        showing:
        movw r0,#{SHOW_MS};cmp r7,r0;bhs erase;
        mov r0,sp;{c('r1', template)}movs r2,#0x5C;{n(0x10199BDC, thumb=False)}
        mov r0,sp;{n(IMAGE)}
        {count_draw}b out;
        erase:
        movw r0,#{VG_BLEND};{n(VG_GETI)}mov r6,r0;
        movw r0,#{VG_BLEND};movw r1,#{VG_BLEND_SRC};{n(VG_SETI)}
        movw r0,#{x};str r0,[sp];movw r0,#{480 - TOP - height};str r0,[sp,#4];
        movw r0,#{width};str r0,[sp,#8];movs r0,#{height};str r0,[sp,#12];
        movs r0,#0;str r0,[sp,#16];str r0,[sp,#20];str r0,[sp,#24];
        mov r0,sp;{n(RECT)}
        movw r0,#{VG_BLEND};mov r1,r6;{n(VG_SETI)}
        expire:
        movs r0,#{DONE};str r0,[r4];b out;
        away:
        cmp r6,#{SHOWING};bne out;movs r0,#{ERASE};str r0,[r4];
        out:
        add sp,#0x60;pop {{r4-r7}};
        {overlay_extras}
        add sp,#0x5c;pop {{pc}};
    ''', draw, 768))
    entry = hook_draw_call(plan, draw, 'Ready banner on the live view')
    plan.features['ready_banner'] = dict(
        site=hex(SITE), entry=hex(ENTRY), clone=hex(entry | 1) if entry else None, draw=hex(draw | 1), on_load=hex(start | 1), state=hex(state), template=hex(template),
        pixels=hex(pixel), size=[width, height], box=[x, TOP, width, height],
        features=count, badge='check with a dark edge, OSD size, one image for every language',
        show_ms=SHOW_MS, live_view='photo live view only (view 0, screen layer)',
        first_draw='the first live-view icon redraw after loading (on the camera: a half-press or OK)',
        pixel_bytes=len(pixels), camera_verified=False,
        repaint=(dict(tick=hex(hooks['tick'] | 1), record=hex(hooks['record'] | 1), ring=RING,
                      via='portrait-ui update event and traversal draw hooks') if hooks else None),
        debug=(dict(text=hex(debug['text'] | 1), record=hex(debug['record']),
                    readout='P<phase>M<marks>W<widgets>K<ticks>D<draws>R<failed checks>U<ui phase>X<photo backend>')
               if debug else None))
