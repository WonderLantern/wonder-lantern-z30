# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Dormant switch on the screen's "tracking" test: research SD modules (af_autotrack) and,
since v91, the built-in AF-C tracker (features/photo/af_tracker.py, docs/af-tracker.md).

v78 on a camera (AT000026, docs/af-tracking-research.md): while the stock
tracker runs, rewriting the screen's zone list and clearing 0xC237F688 still
leaves the tracking box on the screen. Static path of the AF frames:

  0x101914AE builds the frame list of the UI message 0xC237C7B4 (+0xBC on)
  from the AF's message copy 0xC237D2D4. At 0x101915B2 it reads
  +0x25 (the tracking state): 0 -> the zone list 0xC237D5B0 / D5BA becomes
  the frame rectangles; 1..3 -> the one tracking box (+0x42) becomes the
  frame, and +0x365 = the state.
  0x101927D0 copies +0x365 to +0x62 of the message; the display task
  0x1039CC14 turns +0x62 = 1 / 3 into frame kind 8 (one box, the tracking
  box) and 0 / 2 into kind 7 (the auto-area frames, up to 42).

v79 on a camera (AT000031): kind 10 and message +0x62 = 1, the hook at
0x101915B2 never ran. A touch-started tracking has the AF message's box mode
+0x24 = 1, so the builder branches at 0x101915A6 to 0x10191738 (the box, from
+0x2CA) before it reads +0x25 at all.

v80: the stock code at 0x101915A6 (ldrb.w r0,[r6,#0x24]; cbz r0; cmp r0,#1;
beq, 10 bytes, no PC-relative operand, no branch into it) becomes a jump to a
wrapper that, while UI_CELL is non-zero, goes straight to the zone list branch
0x101915C6 (no box, no tracking box, +0x2A8 / +0x2A9 left 0 -> kind 7), and
otherwise replays the stock branches. UI_CELL was +0x14 of the page-0 menu
record 0xC1832D24 until v82, which is the menu framework's open lock (set to 1
while its block is built): v82 called it as a function then and could crash.
v83 moves it to +0x08 (0xC1832D2C), the afzone / lensdrv research cell.

v81 (AT000134: kind 7 at last, but the screen showed the stale pre-tracking
zone pair in the middle, the module's 50 ms rewrite of D5B0 / D5BA flashing
in between: every AF message copy restores the frozen list). UI_CELL now
holds a pointer to the module's frame list {u32 n; int16 x0, y0, x1, y1 [n]}
(tracking units, n <= 42). While it is non-zero the wrapper copies the
rectangles to 0xC237D65C (fp + 0x388, where the zone conversion leaves them),
stores n at r4 + 0x28C and continues at 0x10191608, the stock copy of those
rectangles into the frame list: no conversion, no race with the AF message.

v82 (AT000044: during the stock tracking the AF's in-focus list, selection
block +0xBC, stays frozen, so v81 drew stale zones; and it moved only in whole
zones every 50 ms). UI_CELL now holds a Thumb callback n = cb(msg, rects):
the wrapper calls it with the AF message (r6) and RECTS on every frame list
build, in the UI task, stores n (<= 42) at r4 + 0x28C and continues at
0x10191608. The module draws the frames from the live tracking box in the
message, as often as the stock box would be drawn.

Second site, same cell: after the frame list is built, 0x101926FC..0x10192706
copies the AF's own display data over it in plain auto area (when +0x364 and
+0x365 are both 0); while the cell is set that copy is skipped (to 0x10192738),
so the zone list frames stay.
"""
from ...assembly import assemble, jump

SITE = 0x101915A6
STOCK = bytes.fromhex('96f82400 10b1 0128 6ed0')  # ldrb.w r0,[r6,#0x24]; cbz r0,#0x101915b2; cmp r0,#1; beq #0x1019168e
NEXT, PLAIN, BOX, FRAMES = 0x101915B0, 0x101915B2, 0x1019168E, 0x10191608
RECTS = 0xC237D65C                                  # fp (0xC237D2D4) + 0x388
MAX_FRAMES = 42
UI_CELL = 0xC1832D2C      # v83: +0x08 of the page-0 record (afzone / lensdrv research cell); D38 is the menu framework's lock
SITE2 = 0x101926FC
STOCK2 = bytes.fromhex('94f86403 d0b9 94f86503 b8b9')  # ldrb.w r0,[r4,#0x364]; cbnz r0; ldrb.w r0,[r4,#0x365]; cbnz r0
COPY, SKIP = 0x10192708, 0x10192738


def source():
    return f'''
        movw r12, #{UI_CELL & 0xFFFF}; movt r12, #{UI_CELL >> 16}; ldr.w r12, [r12];
        cmp.w r12, #0;
        bne frames;
        ldrb.w r0, [r6, #0x24];
        cmp r0, #0;
        beq plain;
        cmp r0, #1;
        beq box;
        ldr.w pc, ={NEXT | 1};
        plain: ldr.w pc, ={PLAIN | 1};
        box: ldr.w pc, ={BOX | 1};
        frames: mov r0, r6;
        movw r1, #{RECTS & 0xFFFF}; movt r1, #{RECTS >> 16};
        blx r12;
        cmp r0, #{MAX_FRAMES};
        bls count;
        movs r0, #{MAX_FRAMES};
        count: str.w r0, [r4, #0x28c];
        done: ldr.w pc, ={FRAMES | 1};
    '''


def source2():
    return f'''
        movw r12, #{UI_CELL & 0xFFFF}; movt r12, #{UI_CELL >> 16}; ldr.w r12, [r12];
        cmp.w r12, #0;
        bne skip;
        ldrb.w r0, [r4, #0x364];
        cmp r0, #0;
        bne skip;
        ldrb.w r0, [r4, #0x365];
        cmp r0, #0;
        bne skip;
        ldr.w pc, ={COPY | 1};
        skip: ldr.w pc, ={SKIP | 1};
    '''


def add(plan):
    # v83: the cell is shared with afzone_hook / lensdrv_hook and the built-in af-tracker's zone hook
    for other in ('afzone_hook', 'lensdrv_hook', 'af_tracker'):
        if other in plan.features:
            raise ValueError(f'trkui_hook shares its cell with {other}')
    if plan.image.read(SITE, len(STOCK)) != STOCK:
        raise ValueError('Unexpected stock bytes at the frame list tracking test')
    if plan.image.words(UI_CELL, 1) != (0,):
        raise ValueError('Tracking-frame switch cell is not zero in stock data')
    code = plan.alloc(bytes(128))
    raw = assemble(source(), code, 128)
    for target in (NEXT, PLAIN, BOX, FRAMES):
        if (target | 1).to_bytes(4, 'little') not in raw:
            raise ValueError('Tracking-frame switch lost a return target')
    plan.put(code, raw)
    plan.edit(SITE, jump(SITE, code, len(STOCK)), 'trkui-frame-switch', expected=STOCK)
    if plan.image.read(SITE2, len(STOCK2)) != STOCK2:
        raise ValueError('Unexpected stock bytes at the AF display data copy')
    code2 = plan.alloc(bytes(64))
    raw2 = assemble(source2(), code2, 64)
    for target in (COPY, SKIP):
        if (target | 1).to_bytes(4, 'little') not in raw2:
            raise ValueError('Tracking-frame switch lost a return target')
    plan.put(code2, raw2)
    plan.edit(SITE2, jump(SITE2, code2, len(STOCK2)), 'trkui-display-copy-switch', expected=STOCK2)
    plan.features['trkui_hook'] = dict(
        site=hex(SITE), code=hex(code), site2=hex(SITE2), code2=hex(code2), cell=hex(UI_CELL),
        effect='while the cell holds n = cb(AF message, rects) the screen draws those n auto-area frames (kind 7) instead of the box / tracking box, rebuilt on every frame list build',
        dormant='Stock frames while the cell is zero')
    return code
