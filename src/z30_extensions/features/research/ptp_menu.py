# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Keep local menu controls available while the Z30 C1.20 remote is loaded."""

from ...assembly import assemble, constant as c, invoke, jump
from ..card import debug_ptp as px

SITE = 0x104BACE0
EXPECTED = bytes.fromhex('58f83610 0d5d 912d')
# Rule numbers from 0x109F67E4. Never change the USB state reported to PTP.
# Predicate 0x06 is USB && connection_kind != 1. Leave Delete (0x00) alone.
LOCAL = (0x02, 0x03, 0x08, 0x0A, 0x65)  # playback folder/review/rating, storage folder, monitor color
# Predicate 0x0F is the direct ConnectStateUsb check.
USB = (0x04, 0x1F, 0x2D, 0x4F, 0x97)  # slide show, photo/movie PC, multiple exposure, retouch
# Predicate 0x31 contains seven checks, only the second is USB specific.
SEQUENCES = (0x32, 0x38, 0x3B)  # interval timer, time-lapse, focus shift


def _allow(rules):
    return ''.join(f'cmp r6, #{rule}; beq eligible;' for rule in rules) + 'b stock;'


def add(plan, file_open=None):
    # Re-enter the original compound predicate at its second CBNZ, carrying
    # the first check's result. Both CBNZs target the same refusal path.
    if plan.image.read(0x104BCED2, 20) != bytes.fromhex('70b500240546fef7eefcb8b92846fff7d0fc98b9'):
        raise ValueError('Unexpected sequence menu checks')
    sequence = plan.alloc(bytes(32))
    plan.put(
        sequence,
        assemble(
            f"""
        push {{r4-r6,lr}}; movs r4,#0; mov r5,r0;
        {invoke(0x104BB8B8)}
        {c('r12', 0x104BCEE5)} bx r12;
    """,
            sequence,
            32,
        ),
    )

    # Replay the displaced instructions. r6 = rule, r5 = predicate, r0 =
    # last result. Stock BHS at SITE+8 skips just this one predicate. The
    # remote permission flag is also set in idle USB sessions on real bodies.
    guard = ''
    if file_open is not None:
        guard = f'{c("r12", file_open)} ldr.w r12,[r12]; cmp.w r12,#0; bne stock;'
    address = plan.alloc(bytes(192))
    code = f"""
        ldr.w r1,[r8,r6,lsl #3]; ldrb r5,[r1,r4];
        cmp r5,#0x0f; beq usb;
        cmp r5,#6; beq local;
        cmp r5,#0x31; bne stock;
        {_allow(SEQUENCES)}
    local: {_allow(LOCAL)}
    usb: {_allow(USB)}
    eligible:
        {c('r12', px.DEBUG_STATE_CELL)}
        ldr.w r12,[r12]; cmp.w r12,#0; beq stock;
        ldr.w r12,[r12,#{px.S_STATE}]; cmp.w r12,#0; bne stock;
        {guard}
        cmp r5,#0x31; beq composite;
        cmp r5,r5; b resume;
    stock:
        cmp r5,#0x91;
    resume:
        {c('r12', (SITE + len(EXPECTED)) | 1)} bx r12;
    composite:
        {c('r1', sequence | 1)}
        {c('r12', 0x104BACEF)} bx r12;
    """
    plan.put(address, assemble(code, address, 192))
    plan.edit(SITE, jump(SITE, address), 'PTP local menu conditions', expected=EXPECTED)
