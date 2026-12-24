/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* qnn_pw2: 1x1 convolution, 2 pixels x 2 output channels at a time, SMLAD.
 *
 * Four input channels per step: UXTB16 splits a word of uint8 into channels (0, 2) and (1, 3).
 * The weights are int16 pairs in just that order: out0(0,2) out1(0,2) out0(1,3) out1(1,3).
 * 16 multiply-accumulates take 16 instructions plus the loop. Requantization is
 * usat8((acc * M + B) >> 34) with a 64-bit B holding bias, zero point and rounding.
 *
 * void qnn_pw2(a, b, w, rq, oa, ob, ic4, oc2) */
    .syntax unified
    .thumb
    .cpu cortex-a7
    .section .text.qnn_pw2, "ax", %progbits
    .align 3
    .global qnn_pw2
    .type qnn_pw2, %function
    .thumb_func
    .equ S_A, 0
    .equ S_B, 4
    .equ S_RQ, 8
    .equ ARGS, 48                   /* 12 bytes of locals + 36 saved */
    .equ S_OA, ARGS
    .equ S_OB, ARGS + 4
    .equ S_IC4, ARGS + 8
    .equ S_OC2, ARGS + 12

    .macro HALF pa, pb
    smlad   r4, \pa, r12, r4
    smlad   r5, \pa, lr, r5
    smlad   r6, \pb, r12, r6
    smlad   r7, \pb, lr, r7
    .endm

    .macro STEP4
    ldr     r8, [r0], #4
    ldr     r9, [r1], #4
    ldrd    r12, lr, [r2], #8
    uxtb16  r10, r8, ror #8
    uxtb16  r8, r8
    uxtb16  r11, r9, ror #8
    uxtb16  r9, r9
    HALF    r8, r9
    ldrd    r12, lr, [r2], #8
    HALF    r10, r11
    .endm

    /* accumulators \x (pixel a) and \y (pixel b) of one output channel; r3 = rq */
    .macro REQUANT x, y
    ldmia   r3!, {r8, r9, r10}
    mov     r11, r9
    mov     r12, r10
    smlal   r11, r12, \x, r8
    smlal   r9, r10, \y, r8
    usat    \x, #8, r12, asr #2
    usat    \y, #8, r10, asr #2
    .endm

qnn_pw2:
    push    {r4-r11, lr}
    sub     sp, sp, #12
    strd    r0, r1, [sp, #S_A]
    str     r3, [sp, #S_RQ]
1:  ldrd    r0, r1, [sp, #S_A]
    ldr     r3, [sp, #S_IC4]
    movs    r4, #0
    movs    r5, #0
    movs    r6, #0
    movs    r7, #0
    lsrs    r3, r3, #1              /* pairs of steps; carry: one odd step first */
    bcc     2f
    STEP4
    beq     3f                      /* Z still from lsrs: nothing in STEP4 sets flags */
2:  STEP4
    STEP4
    subs    r3, r3, #1
    bne     2b
3:  ldr     r3, [sp, #S_RQ]
    REQUANT r4, r6
    REQUANT r5, r7
    str     r3, [sp, #S_RQ]
    ldrd    r8, r9, [sp, #S_OA]
    orr     r4, r4, r5, lsl #8
    orr     r6, r6, r7, lsl #8
    strh    r4, [r8], #2
    strh    r6, [r9], #2
    strd    r8, r9, [sp, #S_OA]
    ldr     r3, [sp, #S_OC2]
    subs    r3, r3, #1
    str     r3, [sp, #S_OC2]
    bne     1b
    add     sp, sp, #12
    pop     {r4-r11, pc}
    .size qnn_pw2, . - qnn_pw2
