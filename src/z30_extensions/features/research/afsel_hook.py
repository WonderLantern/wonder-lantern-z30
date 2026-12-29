# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research-only dormant hook on the auto-area main-point pick, for SD modules.

The AF point selector 0x101AAB98 sorts the candidates of the chosen class and
takes the median: 0x101AAD4A bl 0x101ACF20(list) where list = {u16 count,
u16 mid + 1, then 8-byte entries {+4 u16 point, +8 s32 value}} (sorted by
value up to the median by 0x101A879C); the returned point becomes the main
point (block 0xC21A23C0 +0x60 after the caller stores it). The median ignores
the previous main point, so the AF-C zone group moves whenever the candidate
set changes (docs/af-tracking-research.md v35).

0x101ACF20 has five callers and the call site is out of bl range of the
appended code, so its first eight bytes (push {r4-r6,lr}; cmp r0,#1; mov
r4,r1; beq 0x101ACF54; nothing branches into them) jump to a wrapper. The
wrapper runs them as a local body (rejoining the stock code at 0x101ACF28 /
0x101ACF54, whose pop returns to the wrapper), then, only for the call from
0x101AAD4A (return address 0x101AAD4F) and while SEL_CELL is non-zero, calls
cb(picked, list) and returns its result. The module may return the previous
main point when it is still a candidate (hysteresis). SEL_CELL is the
face_hook cell (+0x1C of the unused page-0 menu record 0xC1832D24): the two
hooks never build together.
"""
from ...assembly import assemble, jump

SITE = 0x101ACF20
CALLER_RETURN = 0x101AAD4E | 1        # after bl 0x101ACF20 at 0x101AAD4A
BODY, ONE = 0x101ACF28, 0x101ACF54
STOCK = bytes.fromhex('70b5 0128 0c46 15d0')
CALL = 0x101AAD4A
CALL_STOCK = bytes.fromhex('02f0e9f8')   # bl 0x101ACF20
SEL_CELL = 0xC1832D40


def source():
    return f'''
        push {{r4, lr}};
        mov r4, r1;
        bl body;
        ldr r3, [sp, #4];
        movw r2, #{CALLER_RETURN & 0xFFFF}; movt r2, #{CALLER_RETURN >> 16};
        cmp r3, r2; bne done;
        movw r3, #{SEL_CELL & 0xFFFF}; movt r3, #{SEL_CELL >> 16}; ldr r3, [r3];
        cbz r3, done;
        mov r1, r4;
        blx r3;
        done: pop {{r4, pc}};
        body: push {{r4, r5, r6, lr}};
        cmp r0, #1;
        mov r4, r1;
        beq one;
        ldr.w pc, ={BODY | 1};
        one: ldr.w pc, ={ONE | 1};
    '''


def add(plan):
    if plan.image.read(SITE, len(STOCK)) != STOCK:
        raise ValueError('Unexpected stock bytes at the main-point pick')
    if plan.image.read(CALL, len(CALL_STOCK)) != CALL_STOCK:
        raise ValueError('Unexpected stock call of the main-point pick')
    if plan.image.words(SEL_CELL, 1) != (0,):
        raise ValueError('Selection hook cell is not zero in stock data')
    code = plan.alloc(bytes(80))
    raw = assemble(source(), code, 80)
    for target in (BODY | 1, ONE | 1):
        if target.to_bytes(4, 'little') not in raw:
            raise ValueError('Pick hook lost its return into the stock body')
    plan.put(code, raw)
    plan.edit(SITE, jump(SITE, code, 8), 'afsel-pick-hook', expected=STOCK)
    plan.features['afsel_hook'] = dict(
        site=hex(SITE), caller=hex(CALL), code=hex(code), cell=hex(SEL_CELL),
        callback='cb(picked point, candidate list) -> point, in the AF task after the stock median pick, '
                 'only for the auto-area selector call 0x101AAD4A',
        dormant='The stock pick is returned unchanged while the cell is zero and for the other four callers')
    return code
