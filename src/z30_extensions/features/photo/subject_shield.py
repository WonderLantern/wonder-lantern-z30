# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Subject shield (docs/subject-shield.md): run modules/subject_shield after the stock phase selector.

0x101AC8F6(block, extra, measurement) picks the phase cell one AF cycle uses; its only caller is
0x1012D632, which hands the measurement on to 0x101ACB28. The first 12 bytes hold no call, so
they move into a stub that runs the whole stock function and then, when it returned 0 and the
menu row is ON, the payload. Everything stays stock while the row is OFF.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from .subject_shield_payload import CODE, SHA256, SIZE

SITE = 0x101AC8F6
STOCK = bytes.fromhex('2de9f04f' '0d46' '7b49' '0446' '8068')
GLOBAL = 0xC1885208        # what the displaced ldr r1, [pc, #0x1ec] loads
CALL_SITE = 0x1012D632


def add(plan):
    if plan.image.words(SITE + 10 + 0x1EC, 1) != (GLOBAL,):
        raise ValueError('Unexpected literal of the phase selector')
    code = bytes(CODE)
    if len(code) != SIZE or len(code) % 4:
        raise ValueError('Subject shield payload is truncated')
    plan.alloc(bytes(-plan.address % 8))
    payload = plan.alloc(code)
    stub = plan.alloc(bytes(128))
    plan.put(stub, assemble(f'''
        push {{r4, r5, r6, lr}}; mov r4, r0; mov r5, r2;
        bl stock;
        cmp r0, #0; bne done;
        {n(plan.shield_get)} cmp r0, #0; beq done;
        ldr r1, [r0]; cmp r1, #1; bne zero;
        mov r2, r0; mov r0, r4; mov r1, r5; {n(payload)}
        zero: movs r0, #0;
        done: pop {{r4, r5, r6, pc}};
        stock: push.w {{r4, r5, r6, r7, r8, sb, sl, fp, lr}};
        mov r5, r1; {c('r1', GLOBAL)} mov r4, r0; ldr r0, [r0, #8];
        {c('r12', (SITE + 12) | 1)} bx r12;
    ''', stub, 128))
    plan.edit(SITE, jump(SITE, stub, 12), 'Subject shield: phase selector', STOCK)
    plan.features['subject_shield'] = dict(
        payload_sha256=SHA256, payload_bytes=SIZE, source='modules/subject_shield/subject_shield.c',
        site=hex(SITE), stub=hex(stub), payload=hex(payload), camera_verified=False)
