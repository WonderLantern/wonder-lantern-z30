/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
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
#ifdef QNN_EXPAND_PAIR
    /* Variable-length pair buffer below the locals. r1 points to locals. */
    #define LOCALS r1
#else
    #define LOCALS sp
#endif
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
#ifdef QNN_EXPAND_PAIR
    ldmia   r0!, {r8-r11}
    ldrd    r12, lr, [r2], #8
#else
    ldr     r8, [r0], #4
    ldr     r9, [r1], #4
    ldrd    r12, lr, [r2], #8
    uxtb16  r10, r8, ror #8
    uxtb16  r8, r8
    uxtb16  r11, r9, ror #8
    uxtb16  r9, r9
#endif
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
#ifdef QNN_UNROLL
#ifdef QNN_FIXED_PACK
    /* Expand two pixels once per pair, reusing packed lanes across channels.
     * Only for fixed sizes: at most 24*16 additional stack bytes. */
    .macro FIXED pairs
    .align 3
.Lpw\pairs:
    sub     sp, sp, #(16*\pairs)
    mov     r6, sp
    movs    r7, #\pairs
1:  ldr     r8, [r0], #4
    ldr     r9, [r1], #4
    uxtb16  r10, r8, ror #8
    uxtb16  r11, r9, ror #8
    uxtb16  r8, r8
    uxtb16  r9, r9
    stmia   r6!, {r8-r11}
    subs    r7, r7, #1
    bne     1b
#ifdef QNN_PIPE
    /* Keep two input/weight pairs in flight. Each LDRD is separated from
     * its first dependent multiply. No speculative read beyond the last pair. */
2:  ldrd    r12, lr, [r2], #8
    ldrd    r8, r9, [sp]
    .set off, 0
    .rept \pairs
    ldrd    r0, r1, [r2], #8
    .if off == 0
    smuad   r4, r8, r12
    smuad   r5, r8, lr
    ldrd    r10, r11, [sp, #(off+8)]
    smuad   r6, r9, r12
    smuad   r7, r9, lr
    .else
    smlad   r4, r8, r12, r4
    smlad   r5, r8, lr, r5
    ldrd    r10, r11, [sp, #(off+8)]
    smlad   r6, r9, r12, r6
    smlad   r7, r9, lr, r7
    .endif
    .set off, off + 16
    .if off < 16*\pairs
    ldrd    r12, lr, [r2], #8
    .endif
    smlad   r4, r10, r0, r4
    smlad   r5, r10, r1, r5
    .if off < 16*\pairs
    ldrd    r8, r9, [sp, #off]
    .endif
    smlad   r6, r11, r0, r6
    smlad   r7, r11, r1, r7
    .endr
#else
    ldr     r1, [sp, #(16*\pairs + S_OC2)]
2:  mov     r0, sp
    .set off, 0
    .rept \pairs
    ldmia   r0!, {r8-r11}
    ldrd    r12, lr, [r2], #8
    .if off == 0
    smuad   r4, r8, r12
    smuad   r5, r8, lr
    smuad   r6, r9, r12
    smuad   r7, r9, lr
    .else
    HALF    r8, r9
    .endif
    ldrd    r12, lr, [r2], #8
    HALF    r10, r11
    .set off, off + 4
    .endr
#endif
#if defined(BIRD_HYBRID) && defined(QNN_PIPE)
    /* Fetch both sets of scale and bias together. The last two input
     * registers are now free to hold the first copy of the 64-bit bias. */
    ldmia   r3!, {r8-r12, lr}
    mov     r0, r9
    mov     r1, r10
    smlal   r9, r10, r4, r8
    smlal   r0, r1, r6, r8
    mov     r8, r12
    mov     r9, lr
    smlal   r12, lr, r5, r11
    smlal   r8, r9, r7, r11
    usat    r4, #8, r10, asr #2
    usat    r6, #8, r1, asr #2
    ldrd    r10, r11, [sp, #(16*\pairs + S_OA)]
    usat    r5, #8, lr, asr #2
    usat    r7, #8, r9, asr #2
    ldr     r1, [sp, #(16*\pairs + S_OC2)]
    orr     r4, r4, r5, lsl #8
    orr     r6, r6, r7, lsl #8
    strh    r4, [r10], #2
    strh    r6, [r11], #2
    subs    r1, r1, #1
    strd    r10, r11, [sp, #(16*\pairs + S_OA)]
#else
#ifdef QNN_PIPE
    ldr     r1, [sp, #(16*\pairs + S_OC2)]
#endif
    REQUANT r4, r6
    REQUANT r5, r7
    ldrd    r8, r9, [sp, #(16*\pairs + S_OA)]
    orr     r4, r4, r5, lsl #8
    orr     r6, r6, r7, lsl #8
    strh    r4, [r8], #2
    strh    r6, [r9], #2
    subs    r1, r1, #1
    strd    r8, r9, [sp, #(16*\pairs + S_OA)]
#endif
#ifdef QNN_PIPE
    str     r1, [sp, #(16*\pairs + S_OC2)]
#endif
    bne     2b
    add     sp, sp, #(16*\pairs + 12)
    pop     {r4-r11, pc}
    .endm
    ldr     r4, [sp, #S_IC4]
    .irp size,4,5,6,8,9,10,12,16,17,20,24
    cmp     r4, #\size
    beq     .Lpw\size
    .endr
    b       .Lgeneral
    .irp size,4,5,6,8,9,10,12,16,17,20,24
    FIXED \size
    .endr
.Lgeneral:
#else
    /* Constant strides keep both source pointers and rq in registers. */
    .macro FIXED pairs
    .align 3
.Lpw\pairs:
    .set off, 0
    .rept \pairs
    ldr     r8, [r0, #off]
    ldr     r9, [r1, #off]
    ldrd    r12, lr, [r2], #8
    uxtb16  r10, r8, ror #8
    uxtb16  r11, r9, ror #8
    uxtb16  r8, r8
    uxtb16  r9, r9
    .if off == 0
    smuad   r4, r8, r12
    smuad   r5, r8, lr
    smuad   r6, r9, r12
    smuad   r7, r9, lr
    .else
    HALF    r8, r9
    .endif
    ldrd    r12, lr, [r2], #8
    HALF    r10, r11
    .set off, off + 4
    .endr
    REQUANT r4, r6
    REQUANT r5, r7
    ldrd    r8, r9, [sp, #S_OA]
    ldr     r10, [sp, #S_OC2]
    orr     r4, r4, r5, lsl #8
    orr     r6, r6, r7, lsl #8
    strh    r4, [r8], #2
    strh    r6, [r9], #2
    subs    r10, r10, #1
    strd    r8, r9, [sp, #S_OA]
    str     r10, [sp, #S_OC2]
    bne     .Lpw\pairs
    add     sp, sp, #12
    pop     {r4-r11, pc}
    .endm
    ldr     r4, [sp, #S_IC4]
    .irp size,4,5,6,9,10,17,20
    cmp     r4, #\size
    beq     .Lpw\size
    .endr
    b       .Lgeneral
    .irp size,4,5,6,9,10,17,20
    FIXED \size
    .endr
.Lgeneral:
#endif
#endif
#ifdef QNN_EXPAND_PAIR
    /* Unpack a pair just once, reusing it across all output channels.
     * Each block is A_even, B_even, A_odd, B_odd in SMLAD order. */
    mov     r7, sp
    ldr     r4, [sp, #S_IC4]
    lsl     r5, r4, #4
    sub     sp, sp, r5
    mov     r6, sp
0:  ldr     r8, [r0], #4
    ldr     r9, [r1], #4
    uxtb16  r10, r8, ror #8
    uxtb16  r11, r9, ror #8
    uxtb16  r8, r8
    uxtb16  r9, r9
    stmia   r6!, {r8-r11}
    subs    r4, r4, #1
    bne     0b
    mov     r1, r7
    str     r3, [r1, #S_RQ]
1:  mov     r0, sp
#else
    strd    r0, r1, [sp, #S_A]
    str     r3, [sp, #S_RQ]
1:  ldrd    r0, r1, [sp, #S_A]
#endif
    ldr     r3, [LOCALS, #S_IC4]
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
3:  ldr     r3, [LOCALS, #S_RQ]
    REQUANT r4, r6
    REQUANT r5, r7
    str     r3, [LOCALS, #S_RQ]
    ldrd    r8, r9, [LOCALS, #S_OA]
    orr     r4, r4, r5, lsl #8
    orr     r6, r6, r7, lsl #8
    strh    r4, [r8], #2
    strh    r6, [r9], #2
    strd    r8, r9, [LOCALS, #S_OA]
    ldr     r3, [LOCALS, #S_OC2]
    subs    r3, r3, #1
    str     r3, [LOCALS, #S_OC2]
    bne     1b
#ifdef QNN_EXPAND_PAIR
    mov     sp, r1
#endif
    add     sp, sp, #12
    pop     {r4-r11, pc}
    .size qnn_pw2, . - qnn_pw2
