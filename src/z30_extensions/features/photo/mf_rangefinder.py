# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Shared rangefinder for lenses without contacts, Z30 C 1.20 card builds (docs/mf-rangefinder-api.md).

A feature that needs the distance calls add(plan) and then, from any task, the returned Thumb
function read(struct mf_sample *out) -> status. The judgement runs once per measurement in the AF
task, whether or not anybody reads it. It shows nothing and never releases the shutter.
Taken from the MF07 trial (tools/build_mf_log.py), which hooks the same functions: use one of them.
"""

from ...assembly import assemble, constant as c, invoke as n, jump
from .mf_rangefinder_payload import CODE, READ, SHA256, SIZE

VERSION = 1
# enum mf_status
INVALID, WEAK, OUT, PENDING, CONFIRMED, BUSY = range(6)
# struct mf_sample
SEQ, MS, XY, DEFOCUS, GRADE, STATUS = range(0, 24, 4)
SAMPLE_BYTES = 24

LIMIT = 9400
CLOCK = 0xC18EB098
CTX, M = 0xC2192380, 0xC21A23C0
FINISH, FINISH_STOCK = 0x101ACB28, bytes.fromhex('2de9f04f93b0b1f860804a6e')
STAGE, STAGE_STOCK = 0x101B0E32, bytes.fromhex('2de9f047d8b015460f46')
DECIDE, DECIDE_STOCK = 0x101B14E0, bytes.fromhex('2de9fe4f0d460446')

# struct mf_source in modules/mf_rangefinder/source.h
SOURCE_BYTES = 96
GENERATION, AF_MS, AF_DEFOCUS, AF_GRADE, AF_FRAME, STAGE_SEQ = range(0, 24, 4)
(
    STAGE_GEN,
    STAGE_FRAME,
    STAGE_RC,
    NATIVE,
    APPLIED,
    RESIDUAL,
    HISTORY_GRADE,
    TOLERANCE,
    CONDITION,
    DECISION_RC,
    COMPARED,
    VERDICT,
) = range(24, 72, 4)


def finish_code(state):
    """After the stock end of a measurement: store it between an odd and an even generation."""
    return f"""
        push {{r4,lr}};mov r4,r1;bl stock;
        {c('r1', M)}cmp r4,r1;bne done;cmp r0,#0;bne done;
        {c('r1', state)}ldr r2,[r1,#{GENERATION}];adds r2,#1;str r2,[r1,#{GENERATION}];dmb ish;
        {c('r3', CLOCK)}ldr r3,[r3];str r3,[r1,#{AF_MS}];
        ldr r3,[r4,#84];str r3,[r1,#{AF_DEFOCUS}];ldr r3,[r4];str r3,[r1,#{AF_GRADE}];
        {c('r3', CTX + 0x2B8)}ldr r3,[r3];str r3,[r1,#{AF_FRAME}];
        dmb ish;adds r2,#1;str r2,[r1,#{GENERATION}];
        done:pop {{r4,pc}};
        stock:push.w {{r4-r11,lr}};sub sp,#0x4c;ldrh.w r8,[r1,#0x60];ldr r2,[r1,#0x64];
        {c('r12', (FINISH + 12) | 1)}bx r12;
    """


def stage_code(state, publish):
    """Around stock stage 12, the caller of the decision. Publish before stage_seq is even again."""
    return f"""
        {c('r12', CTX)}cmp r0,r12;bne stock;
        {c('r12', CTX + 0x129C)}cmp r1,r12;bne stock;
        {c('r12', M + 0x184)}cmp r2,r12;bne stock;
        push {{r4,lr}};{c('r4', state)}
        ldr r3,[r4,#{STAGE_SEQ}];adds r3,#1;str r3,[r4,#{STAGE_SEQ}];dmb ish;
        ldr r3,[r4,#{GENERATION}];str r3,[r4,#{STAGE_GEN}];
        ldr r3,[r0,#0x2b8];str r3,[r4,#{STAGE_FRAME}];
        movs r3,#0;str r3,[r4,#{APPLIED}];str r3,[r4,#{NATIVE}];
        bl stock;
        str r0,[r4,#{STAGE_RC}];cmp r0,#0;bne publish;
        {c('r1', M + 0x1B4)}ldr r1,[r1];str r1,[r4,#{NATIVE}];
        publish:mov r0,r4;{n(publish)}
        dmb ish;ldr r1,[r4,#{STAGE_SEQ}];adds r1,#1;str r1,[r4,#{STAGE_SEQ}];
        ldr r0,[r4,#{STAGE_RC}];pop {{r4,pc}};
        stock:push.w {{r4-r10,lr}};sub sp,#0x160;mov r5,r2;mov r7,r1;
        {c('r12', (STAGE + 10) | 1)}bx r12;
    """


def decide_code(state, enabled_get=None):
    """Stock decides with a zero tolerance for these lenses. Pass a copy of its arguments with
    LIMIT when the measurement is reliable, near focus and belongs to this photo MF cycle."""
    gate = (
        f"""
        push {{r0-r2,lr}};{n(enabled_get)}cbz r0,disabled;ldr r0,[r0];
        disabled:cmp r0,#1;pop.w {{r0-r2,lr}};bne unchanged;"""
        if enabled_get
        else ''
    )
    return f"""
        {c('r12', state)}ldr r3,[r12,#{STAGE_SEQ}];tst r3,#1;beq stock;
        ldr r2,[r0];{c('r3', CTX)}cmp r2,r3;bne stock;
        ldr r2,[r0,#4];{c('r3', M)}cmp r2,r3;bne stock;
        push {{r4-r6,lr}};mov r4,r12;mov r5,r1;
        ldr r2,[r0,#0x18];ldr r3,[r2];str r3,[r4,#{RESIDUAL}];
        ldr r3,[r2,#0x28];str r3,[r4,#{HISTORY_GRADE}];
        ldr r3,[r0,#8];str r3,[r4,#{TOLERANCE}];ldr r3,[r0,#12];str r3,[r4,#{CONDITION}];
        movs r6,#1;
        ldr r2,[r4,#{TOLERANCE}];cmp r2,#0;bne unchanged;
        ldr r2,[r4,#{CONDITION}];cmp r2,#1;bne unchanged;
        ldr r2,[r4,#{HISTORY_GRADE}];cmp r2,#1;bhi unchanged;
        {c('r3', 0xC1885910)}ldr r3,[r3];ldr r2,[r4,#{RESIDUAL}];cmp r2,r3;bne unchanged;
        movw r3,#{LIMIT};add r2,r3;movw r3,#{2 * LIMIT};cmp r2,r3;bhi unchanged;
        {c('r2', 0xC237C7F9)}ldrb r2,[r2];cmp r2,#0;bne unchanged;
        {c('r2', 0xC2502438)}ldrh r2,[r2];cmp r2,#0;bne unchanged;
        {c('r2', 0xC18292AC)}ldrb r2,[r2];cmp r2,#0;bne unchanged;
        {c('r2', CTX)}ldr r3,[r2,#12];cmp r3,#0;bne unchanged;
        ldr r3,[r2,#0x38];cmp r3,#0;bne unchanged;
        {c('r2', CTX + 0x124C)}ldr r3,[r2];cmp r3,#0;beq unchanged;
        ldr r3,[r3,#0x218];cmp r3,#16;bne unchanged;
        {c('r2', M)}ldr r3,[r2,#4];ldr r2,[r4,#{RESIDUAL}];cmp r3,r2;bne unchanged;
        {gate}
        sub sp,#48;movs r2,#0;
        copy_arg:ldr r3,[r0,r2];str r3,[sp,r2];adds r2,#4;cmp r2,#48;blo copy_arg;
        movw r3,#{LIMIT};str r3,[sp,#8];mov r0,sp;movs r6,#2;
        bl stock;add sp,#48;b captured;
        unchanged:bl stock;
        captured:str r6,[r4,#{APPLIED}];str r0,[r4,#{DECISION_RC}];cmp r0,#0;bne done;
        ldr r2,[r5];str r2,[r4,#{COMPARED}];ldr r2,[r5,#8];str r2,[r4,#{VERDICT}];
        done:pop {{r4-r6,pc}};
        stock:push.w {{r1-r11,lr}};mov r5,r1;mov r4,r0;
        {c('r12', (DECIDE + 8) | 1)}bx r12;
    """


def add(plan):
    """Install once and return the address of read(out). Later callers share it."""
    if 'mf_rangefinder' in plan.features:
        return plan.features['mf_rangefinder']['read']
    if not plan.card:
        raise ValueError('The MF rangefinder needs writable memory: SD card builds only')
    if len(CODE) != SIZE or len(CODE) % 4:
        raise ValueError('MF rangefinder payload is truncated')
    plan.alloc(bytes(-plan.address % 8))
    state = plan.alloc(bytes(SOURCE_BYTES))
    payload = plan.alloc(CODE)

    def function(code, size):
        address = plan.alloc(bytes(size))
        plan.put(address, assemble(code, address, size))
        return address

    read = function(f'mov r1,r0;{c("r0", state)}{c("r12", (payload + READ) | 1)}bx r12;', 24)
    for site, stock, code, size, name in (
        (FINISH, FINISH_STOCK, finish_code(state), 144, 'measurement'),
        (STAGE, STAGE_STOCK, stage_code(state, payload), 192, 'stage 12'),
        (DECIDE, DECIDE_STOCK, decide_code(state, getattr(plan, 'mf_assist_get', None)), 448, 'focus decision'),
    ):
        plan.edit(site, jump(site, function(code, size), len(stock)), f'MF rangefinder: {name}', stock)
    plan.features['mf_rangefinder'] = dict(
        version=VERSION,
        read=read,
        state=state,
        payload=payload,
        payload_sha256=SHA256,
        limit=LIMIT,
        source='modules/mf_rangefinder/mf_rangefinder.c',
        camera_verified=False,
    )
    return read


# A private reader per pre-capture owner. Ordinary readers and the AF task
# keep version 1 semantics. The extra result never authorizes a release.
WAIT = 6
MAX_AGE_MS = 85
MAX_PRECAPTURE_MS = 150


def add_precapture(plan, *, max_gap_ms=MAX_AGE_MS):
    """Return (read, recheck, reset) for one serialized pre-capture task.

    Each entry has its own history. Only a new sequence can confirm a
    candidate. A final read cannot extend the history or count as a vote.
    """
    if type(max_gap_ms) is not int or not MAX_AGE_MS <= max_gap_ms <= MAX_PRECAPTURE_MS:
        raise ValueError('pre-capture interval must be 85..150 ms')
    read = add(plan)
    history = plan.alloc(bytes(16))  # seq, ms, xy, status

    def function(code, size):
        address = plan.alloc(bytes(size))
        plan.put(address, assemble(code, address, size))
        return address

    reset = function(f'{c("r1", history)}movs r0,#0;str r0,[r1];bx lr;', 20)
    # mf_read zeroes the grade and defocus on expiry, but preserves identity.
    # Check the live cell and view again: a moved point can also return INVALID
    # with the previous identity. Never turn an invalid sample into a vote.
    body = function(
        f"""
        push {{r4-r6,lr}};mov r4,r0;mov r6,r1;{n(read)}{c('r5', history)}
        cmp r0,#{BUSY};beq finish;
        ldr r1,[r4,#{SEQ}];cmp r1,#0;beq invalid;
        ldr r2,[r4,#{MS}];{c('r3', CLOCK)}ldr r3,[r3];subs r3,r3,r2;
        cmp r0,#{INVALID};beq expired;
        cmp r3,#{MAX_AGE_MS};bhi invalid;
        cmp r0,#{WEAK};beq clear;
        ldr r3,[r4,#{GRADE}];cmp r3,#1;bhi invalid;
        cmp r6,#0;bne verify;
        cmp r0,#{OUT};beq save;
        ldr r3,[r5];cmp r3,#0;beq save;
        ldr r12,[r4,#{XY}];ldr r6,[r5,#8];cmp r6,r12;bne invalid;
        subs r1,r1,r3;ldr r3,[r5,#4];subs r2,r2,r3;
        cmp r1,#0;beq duplicate;
        cmp r1,#1;bne invalid;cmp r2,#{max_gap_ms};bhi invalid;
        cmp r0,#{PENDING};bne save;
        cmp r2,#{MAX_AGE_MS};bls save;
        ldr r3,[r5,#12];cmp r3,#{PENDING};blo save;
        movs r0,#{CONFIRMED};b save;
        duplicate:cmp r2,#0;bne invalid;ldr r0,[r5,#12];b finish;
        verify:ldr r3,[r5];cmp r1,r3;bne invalid;
        ldr r3,[r5,#4];cmp r2,r3;bne invalid;
        ldr r1,[r4,#{XY}];ldr r3,[r5,#8];cmp r1,r3;bne invalid;
        cmp r0,#{PENDING};blo invalid;ldr r0,[r5,#12];b finish;
        save:ldr r1,[r4,#{SEQ}];str r1,[r5];ldr r1,[r4,#{MS}];str r1,[r5,#4];
        ldr r1,[r4,#{XY}];str r1,[r5,#8];str r0,[r5,#12];b finish;
        expired:cmp r6,#0;bne invalid;
        cmp r3,#{MAX_AGE_MS};bls invalid;cmp r3,#{max_gap_ms};bhi invalid;
        ldr r3,[r5];cmp r1,r3;bne invalid;ldr r3,[r5,#4];cmp r2,r3;bne invalid;
        ldr r1,[r4,#{XY}];ldr r2,[r5,#8];cmp r1,r2;bne invalid;
        {c('r3', M + 0x7E)}ldrh r2,[r3];ldrh r3,[r3,#2];orr r2,r2,r3,lsl #16;cmp r1,r2;bne invalid;
        {c('r1', 0xC237C7F9)}ldrb r1,[r1];cmp r1,#0;bne invalid;
        {c('r1', 0xC2502438)}ldrh r1,[r1];cmp r1,#0;bne invalid;
        {c('r1', 0xC18292AC)}ldrb r1,[r1];cmp r1,#0;bne invalid;
        {c('r1', 0xC181F6FC)}ldrb r1,[r1];subs r1,#1;cmp r1,#1;bhi invalid;
        {c('r1', 0xC2016904)}ldr r1,[r1];cmp r1,#0;bne invalid;
        {c('r1', 0xC20168F8)}ldr r1,[r1];cmp r1,#0;bne invalid;
        movs r0,#{WAIT};b finish;
        invalid:movs r0,#{INVALID};movs r1,#0;str r1,[r4,#{DEFOCUS}];movs r1,#3;str r1,[r4,#{GRADE}];
        clear:movs r1,#0;str r1,[r5];
        finish:str r0,[r4,#{STATUS}];pop {{r4-r6,pc}};
        """,
        480,
    )

    def entry(final):
        return function(f'movs r1,#{final};{c("r12", body | 1)}bx r12;', 16)

    return entry(0), entry(1), reset
