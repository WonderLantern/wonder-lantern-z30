# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research-only dormant probe on the AF search-window builder, for SD modules.

v39 on a camera (docs/af-tracking-research.md): in auto-area AF-C the window
at selection block 0xC21A23C0 +0x92 follows the centre +0x7E/+0x80 every cycle
and stays 11 x 9 even with 0xC18852E4 set to 7 x 5, yet the afanchor_hook at
0x101AC5A4 was never called. The window is built by another caller of
0x101D8F54(centre, size, out), the leaf that writes
out = {cx - w/2, cy - h/2, cx + w/2, cy + h/2}; it has about twenty callers.

Its first three instructions (push {r4,lr}; ldrsh.w r3,[r1]; ldrh r4,[r0],
8 bytes, no PC-relative operand, no branch into them) become a jump to a
wrapper that, only while WIN_CELL is non-zero, first calls
cb(caller return address, centre, size, out) with all argument registers
preserved, then replays the three instructions and returns to 0x101D8F5C.
The callback may rewrite *centre or *size before the window is built.
WIN_CELL is +0x0C of the unused page-0 menu record 0xC1832D24 (sound, aspect
and LUT use +0x10..+0x18, the other research hooks +0x1C..+0x28), so it can
be built together with afsel_hook (v43: steer the pick and the zone group).
"""
from ...assembly import assemble, jump

SITE = 0x101D8F54
RETURN = 0x101D8F5C
STOCK = bytes.fromhex('10b5 b1f90030 0488')   # push {r4,lr}; ldrsh.w r3,[r1]; ldrh r4,[r0]
WIN_CELL = 0xC1832D30


def source():
    # 8 registers keep the stack 8-byte aligned for the callback.
    return f'''
        push {{r0, r1, r2, r3, r4, r5, r12, lr}};
        movw r4, #{WIN_CELL & 0xFFFF}; movt r4, #{WIN_CELL >> 16}; ldr r4, [r4];
        cbz r4, skip;
        mov r3, r2; mov r2, r1; mov r1, r0; mov r0, lr;
        blx r4;
        skip: pop {{r0, r1, r2, r3, r4, r5, r12, lr}};
        push {{r4, lr}};
        ldrsh.w r3, [r1];
        ldrh r4, [r0];
        ldr.w pc, ={RETURN | 1};
    '''


def add(plan):
    if plan.image.read(SITE, len(STOCK)) != STOCK:
        raise ValueError('Unexpected stock bytes at the AF window builder')
    if plan.image.words(WIN_CELL, 1) != (0,):
        raise ValueError('Window probe cell is not zero in stock data')
    code = plan.alloc(bytes(64))
    raw = assemble(source(), code, 64)
    if (RETURN | 1).to_bytes(4, 'little') not in raw:
        raise ValueError('Window probe lost its return target')
    plan.put(code, raw)
    plan.edit(SITE, jump(SITE, code, 8), 'afwin-builder-probe', expected=STOCK)
    plan.features['afwin_hook'] = dict(
        site=hex(SITE), code=hex(code), cell=hex(WIN_CELL),
        callback='cb(caller return address, centre, size, out) before every window build, in the caller task',
        dormant='Every window is built unchanged while the cell is zero')
    return code
