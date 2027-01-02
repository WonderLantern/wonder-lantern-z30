# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See LICENSE and THIRD_PARTY_NOTICES.md.
"""Hyper P: in P mode the front dial pins aperture, the rear dial pins shutter.

Setting 0 is the AE exposure mode (0 P, 1 S, 2 A, 3 M); setting 0x1823 is the UI-layer mode
code the mode dial writes (0x1d P). "Hyper active" = 0x1823 says P while setting 0 is not P,
so no RAM flag is needed. Both command-dial dispatchers (FUN_100842fc, FUN_1008570c) reach
their P branch through an 8-byte window this feature replaces with a jump into the tail:

  * hyper() applies the stock main/sub swap to a copy of the two dial deltas, then writes
    setting 0 := A when the front (aperture) dial moved, else := S when the rear (shutter)
    dial moved. It resumes in the stock S/A/M branch, which steps aperture or shutter.
  * The reset hook (the bytes freed by folding the 13-entry compare ladder) restores
    setting 0 := P when 0x1823 is still P, so a mode-dial change or the Easy exposure-comp
    Auto reset ends a pinned state on its own. It is safe whether Hyper P is On or Off.

The page (photo/hyperp_ui.py) persists On / Off in Z30/WL.CFG (tag WHP1). Each stub reads
that setting through hyperp_choice before doing anything:

  * On  -- hyper() pins the mode, then the stock S/A/M branch steps it.
  * Off -- the stub reproduces the stock P-branch head it replaced and falls into the intact
           program-shift code, so P behaves exactly as stock. Dispatcher A's head ends in
           `mov r0, r6` (r6 = 0x1113, the dial-scaling setting); the stub loads that constant
           itself so it never depends on a callee keeping r6. Dispatcher B's head is
           `ldr r0,[sp]; cbz r0,exit; bl FUN_1008427c`; the tail cannot BL into EG, so the
           stub reaches the stock handler through invoke() (movw/movt + blx r12).

FUN_1008427c is left byte-identical to stock, which is what lets the card loader accept the
edits (a call can return inside it) and what keeps stock program shift available for Off.
Nothing here is camera-verified.
"""

import struct

from ...assembly import assemble, invoke as n, jump

GET, SET, SWAP = 0x101990A0, 0x10199088, 0x100842CC
PROGRAM_SHIFT = 0x1008427C  # FUN_1008427c: stock program-shift handler, left intact
SITEA, SAA = 0x10084338, 0x10084352  # dispatcher A hook window and its S/A/M resume
SITEB, SAB = 0x1008585E, 0x10085842  # dispatcher B hook window and its S/A/M resume
EXIT_A, PROG_A = 0x100842C8, 0x10084340  # dispatcher A: no-dial exit, intact P-branch body
EXIT_B = 0x10085866  # dispatcher B: epilogue after the program shift
LADDER, LADDER_TO, LADDER_END, CASE = 0x1008573C, 0x10085830, 0x10085770, 0x1008A6D4
RESET_HOOK = LADDER + 6
DIAL_SCALE = 0x1113  # the setting number dispatcher A reads before scaling

STOCK_A = bytes.fromhex('00980028c4d03046')  # ldr r0,[sp]; cmp r0,#0; beq exit; mov r0,r6
STOCK_B = bytes.fromhex('009808b1fef70bfd')  # ldr r0,[sp]; cbz r0,exit; bl FUN_1008427c
CASE_STOCK = bytes.fromhex('207b0128')  # ldrb r3,[r0]; cmp r3,#1 (the reset call site)
LADDER_STOCK = bytes.fromhex(  # cmp r2,#0..#0xc each followed by beq <target>
    '002a77d0012a75d0022a73d0032a71d0042a6fd0052a6dd0062a6bd0072a69d0082a67d0092a65d00a2a63d00b2a61d00c2a5fd0'
)
RESET = bytes.fromhex(  # reset_hook(): 0x1823==P and setting0!=P -> P
    '0eb5207b01280fd141f6230013f1a7fcc0b21d2808d1002013f1a1fcc0b218b10021002013f18ffc207b01280ebd'
)

# hyper(): swap/get/set go through invoke() because the tail cannot reach EG with a 32-bit
# BL. Branches are relative, so the bytes are position independent and assemble before the
# tail address is known.
HYPER_SRC = f"""
    push {{r4, r5, lr}}
    sub sp, #8
    ldrd r2, r3, [r0]
    strd r2, r3, [sp]
    mov r0, sp
    add r1, sp, #4
    {n(SWAP)}
    ldrd r4, r5, [sp]
    movs r1, #2
    cbnz r5, keep
    movs r1, #1
    cbz r4, done
keep:
    mov r4, r1
    movs r0, #0
    {n(GET)}
    uxtb r0, r0
    cmp r0, r4
    beq done
    mov r1, r4
    movs r0, #0
    {n(SET)}
done:
    add sp, #8
    pop {{r4, r5, pc}}
"""


def bl(src, dst):
    """Thumb-2 BL at src to dst (4 bytes)."""
    off = dst - (src + 4)
    assert -(1 << 24) <= off < (1 << 24) and off % 2 == 0, hex(off)
    s, i1, i2 = (off >> 24) & 1, (off >> 23) & 1, (off >> 22) & 1
    j1, j2 = (~(i1 ^ s)) & 1, (~(i2 ^ s)) & 1
    return struct.pack(
        '<HH', 0xF000 | (s << 10) | ((off >> 12) & 0x3FF), 0xD000 | (j1 << 13) | (j2 << 11) | ((off >> 1) & 0x7FF)
    )


def b_n(src, dst):
    off = dst - (src + 4)
    assert -2048 <= off < 2048 and off % 2 == 0
    return struct.pack('<H', 0xE000 | ((off >> 1) & 0x7FF))


def bls_n(src, dst):
    off = dst - (src + 4)
    assert -256 <= off < 256 and off % 2 == 0
    return struct.pack('<H', 0xD900 | ((off >> 1) & 0xFF))


def siteb_trampoline(target):
    """ldr.w pc,[pc,#2] at the 2-mod-4 siteB; the literal fills the rest of the 8-byte
    window (0x10085862..0x10085865), leaving the epilogue at 0x10085866 untouched."""
    return bytes.fromhex('dff802f0') + struct.pack('<I', target | 1)


def stub_a_source(hyper_addr, choice_addr):
    """Dispatcher A: On -> hyper() then the S/A/M branch; Off -> the stock P-branch head."""
    return f"""
    {n(choice_addr)}
    cmp r0, #0
    bne off
    mov r0, sp
    {n(hyper_addr)}
    ldr.w pc, ={SAA | 1}
off:
    ldr r0, [sp]
    cmp r0, #0
    bne cont
    ldr.w pc, ={EXIT_A | 1}
cont:
    movw r0, #{DIAL_SCALE}
    ldr.w pc, ={PROG_A | 1}
"""


def stub_b_source(hyper_addr, choice_addr):
    """Dispatcher B: On -> hyper() then the S/A/M branch; Off -> the stock P-branch head."""
    return f"""
    {n(choice_addr)}
    cmp r0, #0
    bne off
    mov r0, sp
    {n(hyper_addr)}
    ldr.w pc, ={SAB | 1}
off:
    ldr r0, [sp]
    cbz r0, exit
    {n(PROGRAM_SHIFT)}
exit:
    ldr.w pc, ={EXIT_B | 1}
"""


def add(plan):
    choice = getattr(plan, 'hyperp_choice', None)
    if not choice:
        raise ValueError('hyper-p needs its menu page (the menu framework)')
    if plan.image.read(SITEA, len(STOCK_A)) != STOCK_A:
        raise ValueError('Unexpected stock dispatcher A P-branch head')
    if plan.image.read(SITEB, len(STOCK_B)) != STOCK_B:
        raise ValueError('Unexpected stock dispatcher B P-branch head')
    if plan.image.read(LADDER, len(LADDER_STOCK)) != LADDER_STOCK:
        raise ValueError('Unexpected stock mode-reset compare ladder')
    if plan.image.read(CASE, len(CASE_STOCK)) != CASE_STOCK:
        raise ValueError('Unexpected stock reset call site')

    hyper = assemble(HYPER_SRC, 0, 256)
    hyper_addr = plan.alloc(hyper)

    stub_a_addr = plan.address
    plan.alloc(assemble(stub_a_source(hyper_addr, choice), stub_a_addr, 160))
    stub_b_addr = plan.address
    plan.alloc(assemble(stub_b_source(hyper_addr, choice), stub_b_addr, 160))

    plan.edit(SITEA, jump(SITEA, stub_a_addr, 8), 'Hyper P: dispatcher A hook', expected=STOCK_A)
    plan.edit(SITEB, siteb_trampoline(stub_b_addr), 'Hyper P: dispatcher B hook', expected=STOCK_B)

    # Reset: fold the 13-entry ladder, park reset_hook in the freed gap, bl it from the
    # 0x1d09 case. reset_hook stays in EG, so its get/set calls are ordinary BLs and
    # FUN_1008427c is never touched. It needs no On/Off check: with Hyper P off, 0x1823==P
    # implies setting0==P, so the hook is a no-op.
    rs = bytearray(RESET)
    rs[0x0C:0x10] = bl(RESET_HOOK + 0x0C, GET)
    rs[0x18:0x1C] = bl(RESET_HOOK + 0x18, GET)
    rs[0x24:0x28] = bl(RESET_HOOK + 0x24, SET)
    fold = bytes.fromhex('0c2a') + bls_n(LADDER + 2, LADDER_TO) + b_n(LADDER + 4, LADDER_END)
    assert len(fold) + len(rs) == len(LADDER_STOCK) == 52
    plan.edit(LADDER, fold + bytes(rs), 'Hyper P: reset hook + ladder fold', expected=LADDER_STOCK)
    plan.edit(CASE, bl(CASE, RESET_HOOK), 'Hyper P: reset call site', expected=CASE_STOCK)

    plan.features['hyperp'] = dict(
        hyper=hex(hyper_addr | 1),
        stub_a=hex(stub_a_addr | 1),
        stub_b=hex(stub_b_addr | 1),
        reset_hook=hex(RESET_HOOK | 1),
        site_a=hex(SITEA),
        site_b=hex(SITEB),
        program_shift=hex(PROGRAM_SHIFT),
        fun_1008427c='stock',
        settings_file='Z30/WL.CFG (tag WHP1)',
        default='On',
        camera_verified=False,
    )
    return plan.features['hyperp']
