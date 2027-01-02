# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Track recovery (docs/track-recover.md): run modules/track_recover after the stock tracker's matcher.

The tracker's step 0x100AC7E8 calls the matcher 0x1019A3E2 once a frame, from 0x100AC82A. The 12
bytes before that call only set its arguments. They move into a stub that calls the matcher itself,
then the payload when the menu row or 3D tracking is ON, and goes on behind the stock call. The step ignores what
the matcher returns and reads the position from its work area, so the payload changes it there.
A worker that is inside the matcher while the patch goes in returns behind the window.
"""
from ...assembly import assemble, constant as c, invoke as n, jump
from .track_recover_payload import CODE, SHA256, SIZE

SITE, MATCHER = 0x100AC81C, 0x1019A3E2
STOCK = bytes.fromhex('a0f11003' 'cde90010' '1a1f' '1431')
CALL_SITE, CALL = SITE + 14, bytes.fromhex('edf0dafd')
RESUME = SITE + 18
STUB_BYTES = 192
INIT = 0xC18DCCD8          # s8: 1 = the matcher is about to run on a new template


def add(plan):
    if plan.image.read(CALL_SITE - 2, 6) != b'\x30\x38' + CALL:
        raise ValueError('Unexpected call of the tracker matcher')
    code = bytes(CODE)
    if len(code) != SIZE or len(code) % 4:
        raise ValueError('Track recovery payload is truncated')
    # Whose state is used: the row's own, else 3D tracking's (its choice is the first word of its state).
    # Only reads: the tracker's worker must not wait for the card.
    own, trk3d = getattr(plan, 'trkrec_get', None), None
    if 'tracking3d_control' in plan.features:
        from ..tracking3d.tracking import RECOVER_OFFSET
        trk3d = int(plan.features['tracking3d_control']['functions']['trk3d_get'], 16)
    find = ''
    if own:
        find += f"{n(own)} cmp r0, #0; beq no_row; ldr r1, [r0]; cmp r1, #1; beq found; no_row: "
    if trk3d:
        if 'af_enhance_control' in plan.features:
            # Only the recommended mode inherits 3D's independent recovery state.
            mode = int(plan.features['af_enhance_control']['functions']['aftrk_get'], 16)
            find += f"{n(mode)} cmp r0,#0;beq absent;ldr r1,[r0];cmp r1,#0;bne absent;"
        find += f"{n(trk3d)} cmp r0, #0; beq absent; ldr r1, [r0]; cmp r1, #1; bne absent; add.w r0, r0, #{RECOVER_OFFSET}; b found; "
    plan.alloc(bytes(-plan.address % 8))
    payload = plan.alloc(code)
    stub = plan.alloc(bytes(STUB_BYTES))
    # In: r0 = WORK + 0x30, r1 = WORK + 0x28, [sp], [sp, #4] free for the matcher's last arguments.
    # r6 is saved by the step and not yet in use.
    plan.put(stub, assemble(f'''
        sub.w r3, r0, #0x10; strd r1, r0, [sp]; subs r2, r3, #4; adds r1, #0x14; subs r0, #0x30;
        {c('r6', INIT)} ldrb r6, [r6];
        {n(MATCHER)}
        push {{r0, r1}};
        {find} absent: pop {{r2, r3}}; b done;
        found: pop {{r2, r3}};
        cmp r6, #1; ite eq; moveq r1, #1; movne r1, #0;
        {n(payload)}
        done: {c('r12', RESUME | 1)} bx r12;
    ''', stub, STUB_BYTES))
    plan.edit(SITE, jump(SITE, stub, 12), 'Track recovery: tracker step', STOCK)
    plan.features['track_recover'] = dict(
        payload_sha256=SHA256, payload_bytes=SIZE, source='modules/track_recover/track_recover.c',
        site=hex(SITE), row=bool(own), with_3d_tracking=bool(trk3d), stub=hex(stub), payload=hex(payload),
        camera_verified=bool(trk3d))
