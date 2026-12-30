# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research-only dormant hook on the final AF zone list, for SD modules.

0x101AADD8 ends by calling 0x101AA128(sl, block, count, block + 0xBC) at
0x101AB01A; 0x101AA128 writes the zone list the camera reports and shows:
block +0xBC = {u16 count, u16 zone[...]} with zone = (row - 1) * 9 +
(column - 1) on the 9 x 9 zone grid, the group centre first when it is in
focus (0x101AA4AC..0x101AA508). In auto-area AF-C the zones are the in-focus
ones inside the group window (0x101A9F64), which need not touch each other.

The 10 bytes at 0x101AB016 (mov r1,r6; mov r0,sl; bl 0x101AA128; add sp,
#0x54; nothing branches into them, r2 / r3 are already set; 8 bytes are not
enough at an address 2 mod 4) jump to a wrapper that makes the same call,
then, only while ZONE_CELL is non-zero, calls cb(block) with the call's
return value preserved, frees the frame and returns to the pop.w at
0x101AB020 (a branch target itself, kept). The
module may rewrite the list (fewer zones, same format). ZONE_CELL is +0x08 of
the unused page-0 menu record 0xC1832D24 (see afwin_hook for the others).
"""
from ...assembly import assemble, jump

SITE = 0x101AB016
RETURN = 0x101AB020
LISTER = 0x101AA128
STOCK = bytes.fromhex('3146 5046 fff785f8 15b0')   # mov r1,r6; mov r0,sl; bl 0x101AA128; add sp,#0x54
ZONE_CELL = 0xC1832D2C


def source():
    return f'''
        mov r1, r6; mov r0, sl;
        ldr.w r12, ={LISTER | 1}; blx r12;
        push {{r0, r1, r2, r3, r4, r5, r12, lr}};
        movw r4, #{ZONE_CELL & 0xFFFF}; movt r4, #{ZONE_CELL >> 16}; ldr r4, [r4];
        cbz r4, skip;
        mov r0, r6;
        blx r4;
        skip: pop {{r0, r1, r2, r3, r4, r5, r12, lr}};
        add sp, #0x54;
        ldr.w pc, ={RETURN | 1};
    '''


def add(plan):
    if plan.image.read(SITE, len(STOCK)) != STOCK:
        raise ValueError('Unexpected stock bytes at the AF zone list call')
    if plan.image.words(ZONE_CELL, 1) != (0,):
        raise ValueError('Zone hook cell is not zero in stock data')
    code = plan.alloc(bytes(64))
    raw = assemble(source(), code, 64)
    for target in (LISTER | 1, RETURN | 1):
        if target.to_bytes(4, 'little') not in raw:
            raise ValueError('Zone hook lost a stock target')
    plan.put(code, raw)
    plan.edit(SITE, jump(SITE, code, len(STOCK)), 'afzone-list-hook', expected=STOCK)
    plan.features['afzone_hook'] = dict(
        site=hex(SITE), code=hex(code), cell=hex(ZONE_CELL),
        callback='cb(selection block) after 0x101AA128 wrote the zone list at block +0xBC, in the AF task',
        dormant='The stock list is kept unchanged while the cell is zero')
    return code
