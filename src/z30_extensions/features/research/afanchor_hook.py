# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research-only dormant hook on the auto-area AF search window centre, for SD modules.

Each AF cycle the point selector's window (block 0xC21A23C0 +0x92, docs
af-tracking-research.md v34) is built at 0x101AC5A4 from the centre at block
+0x7E / +0x80, the previous main point's cell on the 25 x 11 phase-point grid
(written at 0x101AC8A0 after the pick), with 0x101D8F54(centre, size, out).
Because that centre is the last main point, the window, and with it the AF-C
zone group, jumps whenever the main point does.

The two instructions there (add.w r0,r4,#0x7E; bl 0x101D8F54) jump to a stub
that, only while ANCHOR_CELL is non-zero, first calls cb(block) so a module can
rewrite +0x7E / +0x80 (an anchored region that follows the main point slowly),
then runs them and returns to 0x101AC5AC. ANCHOR_CELL is the face_hook /
afsel_hook cell 0xC1832D40: the three never build together.
"""
from ...assembly import assemble, jump

SITE = 0x101AC5A4
RETURN = 0x101AC5AC
WINDOW = 0x101D8F54
STOCK = bytes.fromhex('04f17e00 2cf0d4fc')     # add.w r0,r4,#0x7e; bl 0x101D8F54
ANCHOR_CELL = 0xC1832D40


def source():
    return f'''
        push {{r0, r1, r2, r3, r4, r5, r12, lr}};
        movw r3, #{ANCHOR_CELL & 0xFFFF}; movt r3, #{ANCHOR_CELL >> 16}; ldr r3, [r3];
        cbz r3, skip;
        mov r0, r4;
        blx r3;
        skip: pop {{r0, r1, r2, r3, r4, r5, r12, lr}};
        add.w r0, r4, #0x7e;
        ldr.w r12, ={WINDOW | 1}; blx r12;
        ldr.w pc, ={RETURN | 1};
    '''


def add(plan):
    if plan.image.read(SITE, len(STOCK)) != STOCK:
        raise ValueError('Unexpected stock bytes at the AF search window centre')
    if plan.image.words(ANCHOR_CELL, 1) != (0,):
        raise ValueError('Anchor hook cell is not zero in stock data')
    code = plan.alloc(bytes(64))
    raw = assemble(source(), code, 64)
    for target in (WINDOW | 1, RETURN | 1):
        if target.to_bytes(4, 'little') not in raw:
            raise ValueError('Anchor hook lost a stock target')
    plan.put(code, raw)
    plan.edit(SITE, jump(SITE, code, 8), 'afanchor-window-hook', expected=STOCK)
    plan.features['afanchor_hook'] = dict(
        site=hex(SITE), code=hex(code), cell=hex(ANCHOR_CELL),
        callback='cb(selection block) before the window is built from block +0x7E / +0x80, in the AF task',
        dormant='The stock window is built unchanged while the cell is zero')
    return code
