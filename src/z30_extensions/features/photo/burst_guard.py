# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Limit the stock release group to its first image while C30 owns H+.

The C30 sensor loop still reads the real shutter. Only the stock event-4
comparison for a held shutter may shorten the current group. The next
release calculates its own limit again. No DPC or button writes.
"""

from ...assembly import assemble

ACTIVE = 0xF7C4
SITE = 0x10063F90
BEFORE = bytes.fromhex('d1 e9 0e 23 9a 42 fa d2')
SIZE, STATS = 0x100, 0xC0


def guard(base, offset, *, shutter=112752, new_photo=114400):
    # r0=1 and r1=&release. r2/r3 are outputs of the displaced LDRD.
    # Replay the entire suffix through both BX LR returns, including flags.
    # The diagnostic words are owned by the serialized stock release task.
    src = f"""
        push {{r4-r7}}
        ldr r2, ={base + ACTIVE:#x}
        ldr r4, [r2]
        cmp r4, #0
        beq original
        dmb sy
        ldr r2, =0x10064027
        cmp lr, r2
        bne original
        ldr r2, =0xc23a63c0
        cmp r1, r2
        bne original
        ldr r2, [r4]
        cmp r2, #1
        bne original
        ldr r5, =108428
        ldr r2, [r4,r5]
        cmp r2, #2
        bne original
        ldr r5, =104896
        ldr r2, [r4,r5]
        cmp r2, #1
        bne original
        ldr r5, ={shutter}
        add r5, r4
        ldr r2, [r5]
        cmp r2, #0
        bne original
        ldr r2, [r5,#{new_photo - shutter}]
        cmp r2, #0
        bne original
        ldr r5, =0xc2525574
        ldr r2, [r5]
        cmp r2, #1
        bne original
        ldr r2, [r5,#4]
        cmp r2, #2
        bne original
        ldr r2, [r5,#0x848]
        cmp r2, #1
        bne original
        ldrb r2, [r1,#0x12]
        cmp r2, #3
        bne original
        ldr r5, ={base + offset + STATS:#x}
        ldr r6, [r5]
        adds r6, #1
        str r6, [r5]
        ldr r7, [r1,#0x34]
        ldrd r2,r3, [r1,#0x38]
        str r7, [r5,#8]
        str r2, [r5,#12]
        str r3, [r5,#16]
        cmp r7, #1
        bne original
        cmp r2, #1
        bne original
        cmp r3, #1
        bls original
        str r2, [r1,#0x3c]
        ldr r6, [r5,#4]
        adds r6, #1
        str r6, [r5,#4]
    original:
        pop {{r4-r7}}
        ldrd r2,r3, [r1,#0x38]
        cmp r2,r3
        bhs done
        ldr r1, [r1,#0x40]
        cmp r1, #0
        beq done
        movs r0, #0
    done:
        bx lr
        .ltorg
    """
    return assemble(src, base + offset, STATS).ljust(SIZE, b'\0')
