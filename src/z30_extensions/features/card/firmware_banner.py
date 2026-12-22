# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
# See licenses/Wonder-Lantern.txt and THIRD_PARTY_NOTICES.md.
"""Append '+WL<version>' suffix to the C firmware version on Setup -> Firmware version.

Z30 C 1.20 (0x104D0550):
  void set_fw_version_value(const char *ver, void *widget, u16 *slot_counter)
  Displaced 8-byte prologue at 0x104D0550:
    push {r3-r7, lr}; movs r5, r1; mov r4, r2; mov r7, r0
  Followed at 0x104D0558 by: beq 0x104D05AC (tests Z flag from movs r5, r1).

For component 0 ("C"), the label uses slot 0 and the version value ("01.20")
uses slot 1. When *slot_counter == 1 and widget != 0, this hook copies the
stock version string into a stack buffer, appends '+WL2.4' (yielding
' 1.20+WL2.4' after the stock leading-zero strip at 0x104D0576), and forwards
to the stock body. Copyright, host version, and live loader status live in the
dedicated Extensions -> Status menu page so nothing is truncated on the stock
Firmware version screen.
"""
from ...assembly import assemble, constant as c, jump
from . import loader as card_loader

SITE = 0x104D0550
EXPECTED = bytes.fromhex('f8b50d0014460746')  # push {r3-r7,lr}; movs r5,r1; mov r4,r2; mov r7,r0
RESUME = 0x104D0558
SUFFIX = f'+WL{card_loader.VERSION}'.encode('ascii')
SIZES = dict(orig=24, hook=128)


def add(plan):
    if plan.image.read(SITE, len(EXPECTED)) != EXPECTED:
        raise ValueError('Unexpected stock bytes at the firmware version value setter')
    suffix_addr = plan.alloc(SUFFIX + b'\0')
    f = {name: plan.alloc(bytes(size)) for name, size in SIZES.items()}
    # Stock prologue trampoline; preserves Z flag from movs r5, r1 for 0x104D0558 beq.
    plan.put(f['orig'], assemble(f'''
        push {{r3-r7,lr}}; mov r4,r2; mov r7,r0; movs r5,r1;
        .balign 4; ldr.w pc,[pc,#0]; .word {RESUME | 1};
    ''', f['orig'], SIZES['orig']))
    # Hook: if widget != 0 and *slot_counter == 1, copy stock version + suffix into stack buffer.
    plan.put(f['hook'], assemble(f'''
        cmp r1,#0; beq pass;
        ldrh r3,[r2]; cmp r3,#1; bne pass;
        push {{r4-r7,lr}}; sub sp,#36; mov r4,r0; mov r5,r1; mov r6,r2;
        mov r7,sp; movs r3,#16;
        cp_v: ldrb r0,[r4],#1; cbz r0,add_s; strb r0,[r7],#1; subs r3,#1; bne cp_v;
        add_s: {c('r4', suffix_addr)}
        cp_s: ldrb r0,[r4],#1; strb r0,[r7],#1; cmp r0,#0; bne cp_s;
        mov r0,sp; mov r1,r5; mov r2,r6; {c('r12', f['orig'] | 1)} blx r12;
        add sp,#36; pop {{r4-r7,pc}};
        pass: {c('r12', f['orig'] | 1)} bx r12;
    ''', f['hook'], SIZES['hook']))
    plan.edit(SITE, jump(SITE, f['hook'], len(EXPECTED)), 'firmware version suffix', expected=EXPECTED)
    plan.features['firmware_banner'] = dict(
        site=hex(SITE),
        suffix=SUFFIX.decode('ascii'),
        display=f'1.20{SUFFIX.decode("ascii")}',
        functions={k: hex(v) for k, v in f.items()},
    )
    return f
