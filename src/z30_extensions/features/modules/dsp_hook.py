# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Research-only dormant hooks on the coprocessor mailbox, for SD modules.

The subject detector (face / eye / pet) runs on a coprocessor whose 0xD4680-byte
program the ARM copies from 0x105B4C4C at start-up (0x1019E45A). The ARM talks to
it through a mailbox at 0x24020000; see docs/subject-detect-research.md.

Send: 0x1019E5AE(cmd, p1, p2) queues one three-word command. Its first ten bytes
    push {r4,r5,r6,lr}; mov r5,r2; mov r6,r1; mov r4,r0; lsls r0,r0,#18
are position independent; they move to a stub that first, only while DSP_CELL
is non-zero, calls cb(cmd, p1, p2, 0) in the caller's task, then runs them and
returns to 0x1019E5B8 (bpl, which uses the flags of the moved lsls).

Reply: 0x1019E6A4 drains the reply FIFO: it reads three words from 0x24020000
into a list node (+4, +8, +0xC), then acknowledges with 4 at 0x24020008:
    0x1019E6CC  ldr r1, =0x2402000C; str r0, [r4,#0xC]; subs r1, #4; movs r0, #4
    0x1019E6D4  str r0, [r1]
The stub stores the third word, calls cb(w0, w1, w2, 1) while the cell is
non-zero, rebuilds r1 = 0x24020008 and r0 = 4, and returns to 0x1019E6D4. The
flags it changes are dead there (next compare at 0x1019E6F0).

DSP_CELL is the detection hook's cell (+0x1C of the page-0 menu record), so the
two hooks are never built together.
"""
from ...assembly import assemble, jump
from .face_hook import FACE_CELL

DSP_CELL = FACE_CELL
SEND = 0x1019E5AE
SEND_RETURN = 0x1019E5B8
SEND_STOCK = bytes.fromhex('70b5 1546 0e46 0446 8004')
REPLY = 0x1019E6CC
REPLY_RETURN = 0x1019E6D4
REPLY_STOCK = bytes.fromhex('1149 e060 091f 0420')
PUBLISH = 0x100AD3F0
PUBLISH_RETURN = 0x100AD3F8
PUBLISH_STOCK = bytes.fromhex('10b5 4168 8eb0 0446')
EYES = 0x100ACD86
EYES_RETURN = 0x100ACD92
EYES_STOCK = bytes.fromhex('2de9ff4f c14c 0746 d0f88c01')
EYES_LITERAL = 0xC18A89A8
ACK = 0x24020008


def _load_cell(cell=DSP_CELL):
    return f'movw r12, #{cell & 0xFFFF}; movt r12, #{cell >> 16}; ldr.w r12, [r12];'


def send_source(cell=DSP_CELL):
    # eight registers pushed: the callback gets an 8-byte aligned stack
    return f'''
        push {{r0, r1, r2, r3, r4, r5, r12, lr}};
        {_load_cell(cell)}
        cmp.w r12, #0; beq skip;
        movs r3, #0;
        blx r12;
        skip: pop {{r0, r1, r2, r3, r4, r5, r12, lr}};
        push {{r4, r5, r6, lr}};
        mov r5, r2;
        mov r6, r1;
        mov r4, r0;
        lsls r0, r0, #18;
        ldr.w pc, ={SEND_RETURN | 1};
    '''


def reply_source(cell=DSP_CELL):
    return f'''
        str r0, [r4, #0xC];
        push {{r0, r1, r2, r3, r4, r5, r12, lr}};
        {_load_cell(cell)}
        cmp.w r12, #0; beq skip;
        ldr r0, [r4, #4]; ldr r1, [r4, #8]; ldr r2, [r4, #0xC];
        movs r3, #1;
        blx r12;
        skip: pop {{r0, r1, r2, r3, r4, r5, r12, lr}};
        movw r1, #{ACK & 0xFFFF}; movt r1, #{ACK >> 16};
        movs r0, #4;
        ldr.w pc, ={REPLY_RETURN | 1};
    '''


def publish_source(cell=DSP_CELL):
    return f'''
        push {{r0, r1, r2, r3, r4, r5, r12, lr}};
        {_load_cell(cell)}
        cmp.w r12, #0; beq skip;
        movs r1, #0;
        movs r2, #0;
        movs r3, #2;
        blx r12;
        skip: pop {{r0, r1, r2, r3, r4, r5, r12, lr}};
        push {{r4, lr}};
        ldr r1, [r0, #4];
        sub sp, #0x38;
        mov r4, r0;
        ldr.w pc, ={PUBLISH_RETURN | 1};
    '''


def eyes_source(cell=DSP_CELL):
    return f'''
        push {{r0, r1, r2, r3, r4, r5, r12, lr}};
        {_load_cell(cell)}
        cmp.w r12, #0; beq skip;
        movs r1, #0;
        movs r2, #0;
        movs r3, #3;
        blx r12;
        skip: pop {{r0, r1, r2, r3, r4, r5, r12, lr}};
        push.w {{r0, r1, r2, r3, r4, r5, r6, r7, r8, r9, r10, r11, lr}};
        movw r4, #{EYES_LITERAL & 0xFFFF}; movt r4, #{EYES_LITERAL >> 16};
        mov r7, r0;
        ldr.w r0, [r0, #0x18C];
        ldr.w pc, ={EYES_RETURN | 1};
    '''


def _stub(plan, site, stock, ret, source, name):
    if plan.image.read(site, len(stock)) != stock:
        raise ValueError(f'Unexpected stock bytes at the {name} site')
    code = plan.alloc(bytes(96))
    raw = assemble(source, code, 96)
    if (ret | 1).to_bytes(4, 'little') not in raw:
        raise ValueError(f'{name} stub lost its return')
    plan.put(code, raw)
    plan.edit(site, jump(site, code, len(stock)), name, expected=stock)
    return code


def add(plan, eyes=False, cell=DSP_CELL):
    """eyes: also the entry of 0x100ACD86(ctx, ..), which picks a face of the finished list and has the coprocessor
    look for its eyes (push.w {r0-r11,lr}; ldr r4,[pc,..]; mov r7,r0;
    ldr.w r0,[r0,#0x18C]); it calls cb(ctx, 0, 0, 3)."""
    if cell == DSP_CELL and plan.image.words(DSP_CELL, 1) != (0,):
        raise ValueError('Mailbox hook cell is not zero in stock data')
    send = _stub(plan, SEND, SEND_STOCK, SEND_RETURN, send_source(cell), 'dsp-mailbox-send-hook')
    reply = _stub(plan, REPLY, REPLY_STOCK, REPLY_RETURN, reply_source(cell), 'dsp-mailbox-reply-hook')
    publish = _stub(plan, PUBLISH, PUBLISH_STOCK, PUBLISH_RETURN, publish_source(cell), 'dsp-publish-hook')
    plan.features['dsp_hook'] = dict(
        send_site=hex(SEND), send_code=hex(send), reply_site=hex(REPLY), reply_code=hex(reply),
        publish_site=hex(PUBLISH), publish_code=hex(publish), cell=hex(cell),
        callback='cb(w0, w1, w2, kind): kind 0 = command (cmd, p1, p2) before it is queued, '
                 'in the caller task; kind 1 = reply words after they are read; '
                 'kind 2 = publish entry 0x100AD3F0(ctx, 0, 0, 2)',
        dormant='All stock paths run unchanged while the cell is zero')
    if eyes:
        if plan.image.words(((EYES + 4 + 4) & ~3) + 0x304, 1) != (EYES_LITERAL,):
            raise ValueError('Unexpected literal at the eye check')
        code = _stub(plan, EYES, EYES_STOCK, EYES_RETURN, eyes_source(cell), 'dsp-eyes-hook')
        plan.features['dsp_hook'].update(eyes_site=hex(EYES), eyes_code=hex(code))
    return send, reply, publish
