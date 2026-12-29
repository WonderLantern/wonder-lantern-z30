# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Cold-start support for the v89 USB test interface in the R02 builds."""

from dataclasses import replace
from struct import unpack

from link_v89 import Camera, card, check, loader as cl
from z30_extensions.assembly import assemble, constant as c, invoke
from z30_extensions.features.card.debug_ptp import DEBUG_STATE_CELL, S_EXT_HANDLER, STATE_BYTES

DEV = b'A:\\Z30\\WL.DEV\0'
LOOKUP = 0x139E9
PAGE_INIT = 0x101A5
FALLBACK = 256


def wrapper(base, offset):
    start = base + offset
    # Like resident debug_ptp.check_dev. Do not replace another opcode extension.
    asm = f"""
        push {{r4-r6,lr}}; mov r4,r0; mov r5,r1; mov r6,r2; sub sp,#48;
        mov r0,sp; movs r1,#48; {invoke(cl.MEMSET)} mvn r0,#0; str r0,[sp,#8];
        mov r0,sp; {c('r1', start + 224)} {invoke(cl.SET_PATH)}
        mov r0,sp; movs r1,#0; movs r2,#0; {invoke(cl.OPEN)}
        {c('r1', cl.SUCCESS)} cmp r0,r1; beq enabled;
        ldr r0,[sp,#8]; cmp r0,#0; blt page; {invoke(cl.FD_CLOSE)} b page;
    enabled:
        mov r0,sp; {invoke(cl.CLOSE)}
        {c('r0', DEBUG_STATE_CELL)} ldr r1,[r0]; cmp r1,#0; bne have;
        {c('r1', start + FALLBACK)} str r1,[r0];
    have:
        ldr r2,[r1,#{S_EXT_HANDLER}]; cmp r2,#0; bne page;
        {c('r2', base + LOOKUP)} str r2,[r1,#{S_EXT_HANDLER}];
    page:
        add sp,#48; mov r0,r4; mov r1,r5; mov r2,r6;
        {invoke(base + PAGE_INIT)} pop {{r4-r6,pc}};
    """
    return assemble(asm, start, 224).ljust(224, b'\0') + DEV.ljust(32, b'\0') + bytes(STATE_BYTES)


def usb_build(res, data):
    p = card.parse(data)
    offset = len(p.tail)
    check(p.init == [0x13FEC, 0x13A00] and offset == 0x14004 and p.link_base == card.LINK_BASE, 'Wrong v89 shell')
    check(p.tail[0x139E8:0x139EC] == assemble('movw r1,#0x9ffb;', 0, 4), 'Unexpected opcode')
    a, b, d = (wrapper(x, offset) for x in (p.link_base, *card.CHECK_BASES))
    extra = card.find_relocs(a, b, card.CHECK_BASES[0] - p.link_base)
    check(card.relocate(a, extra, card.CHECK_BASES[1] - p.link_base) == d, 'Bad relocation')
    pkg = replace(p, init=[p.init[0], offset], tail=p.tail + a, relocs=p.relocs + [(offset + x, k) for x, k in extra])
    blob = card.pack(pkg)
    functions = {k: int(v, 16) for k, v in res.report['features']['card_loader']['functions'].items()}
    for dev in (False, True):
        files = {cl.PATH[:-1].decode(): blob}
        if dev:
            files[DEV[:-1].decode()] = b''
        cam = Camera(res.image, functions, files)
        for _ in range(cl.START):
            check(cam.tick(), 'USB loader tick failed')
        base = cam.cell() & 0xFFFF0000
        check('S=01' in cam.files[cl.LOG_PATH[:-1].decode()].decode(), 'USB loader failed')
        state = unpack('<I', cam.read_mem(DEBUG_STATE_CELL, 4))[0]
        check(state == (base + offset + FALLBACK if dev else 0), 'WL.DEV gate failed')
        if dev:
            check(unpack('<I', cam.read_mem(state + S_EXT_HANDLER, 4))[0] == base + LOOKUP, 'USB lookup mismatch')
        print('WL.DEV', dev, 'debug state', hex(state))
    return blob
