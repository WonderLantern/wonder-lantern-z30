# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""AF jump confirm (docs/af-jump-confirm.md): run modules/af_jump_confirm after a stock AF-C check.

0x101B2518(in, out) answers in out[0] whether the newest phase measurement still belongs to the
followed subject; its only caller is 0x101B3BC8. The first 14 bytes hold no call, so they move into
a stub that runs the whole stock function and then, when it returned 0 and the menu row is not OFF,
the payload. Everything stays stock while the row is OFF.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from .af_jump_confirm_payload import CODE, SHA256, SIZE

SITE = 0x101B2518
STOCK = bytes.fromhex('2de9f047' 'ff4d' '8146' '0327' '4ff0000a')
DECISION = 0xC1885978          # what the displaced ldr r5, [pc, #0x3fc] loads


def add(plan):
    if plan.image.words(((SITE + 8) & ~3) + 0x3FC, 1) != (DECISION,):
        raise ValueError('Unexpected literal of the AF-C subject check')
    code = bytes(CODE)
    if len(code) != SIZE or len(code) % 4:
        raise ValueError('AF jump confirm payload is truncated')
    plan.alloc(bytes(-plan.address % 8))
    payload = plan.alloc(code)
    stub = plan.alloc(bytes(128))
    plan.put(stub, assemble(f'''
        push {{r4, r5, r6, lr}}; mov r4, r1;
        bl stock;
        cmp r0, #0; bne done;
        {n(plan.jumpcf_get)} cmp r0, #0; beq zero;
        ldr r1, [r0]; cmp r1, #0; beq zero;
        mov r1, r0; mov r0, r4; {n(payload)}
        zero: movs r0, #0;
        done: pop {{r4, r5, r6, pc}};
        stock: push.w {{r4, r5, r6, r7, r8, sb, sl, lr}};
        {c('r5', DECISION)} mov sb, r0; movs r7, #3; mov.w sl, #0;
        {c('r12', (SITE + 14) | 1)} bx r12;
    ''', stub, 128))
    plan.edit(SITE, jump(SITE, stub, 14), 'AF jump confirm: subject check', STOCK)
    if 'shutter_sound' not in plan.features:
        from ..sound import half_press as sw
        keys = plan.alloc(bytes(128))
        plan.put(keys, assemble(sw.key_observer(dict(jumpcf_get=plan.jumpcf_get)), keys, 128))
        plan.edit(sw.SITE, jump(sw.SITE, keys, len(sw.STOCK)), 'AF jump confirm: shutter edges', sw.STOCK)
    plan.features['af_jump_confirm'] = dict(
        payload_sha256=SHA256, payload_bytes=SIZE, source='modules/af_jump_confirm/af_jump_confirm.c',
        site=hex(SITE), stub=hex(stub), payload=hex(payload), camera_verified=True)
