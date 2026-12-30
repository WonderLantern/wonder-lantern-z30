/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* qnn_dw4: one output pixel of a 3x3 depthwise convolution, four channels at a time, SMLAD.
 *
 * The nine window positions are taken as pairs (0,1) (2,3) (4,5) (6,7) (8,-); PKH puts the two
 * positions of one channel into one register. Weights: per pair int16 (first, second) for the
 * channels in the order 0, 2, 1, 3.
 *
 * void qnn_dw4(p, dx, dy, w, rq, out, n4)   p: top left, dx / dy: byte steps between positions */
    .syntax unified
    .thumb
    .cpu cortex-a7
    .section .text.qnn_dw4, "ax", %progbits
    .align 3
    .global qnn_dw4
    .type qnn_dw4, %function
    .thumb_func
    .equ S_P, 0
    .equ S_DY, 4
    .equ ARGS, 44                   /* 8 bytes of locals + 36 saved */
    .equ S_RQ, ARGS
    .equ S_OUT, ARGS + 4
    .equ S_N4, ARGS + 8

    .macro SPLIT                    /* r8, r9 -> even bytes r10, r11, odd bytes r8, r9 */
    uxtb16  r10, r8
    uxtb16  r11, r9
    uxtb16  r8, r8, ror #8
    uxtb16  r9, r9, ror #8
    .endm

    .macro TWO x, y, u, v           /* channels \x (bottom) and \y (top) */
    ldrd    r12, lr, [r3], #8
    pkhbt   r2, \u, \v, lsl #16
    pkhtb   \u, \v, \u, asr #16
    smlad   \x, r2, r12, \x
    smlad   \y, \u, lr, \y
    .endm

    .macro PAIR
    SPLIT
    TWO     r4, r6, r10, r11
    TWO     r5, r7, r8, r9
    .endm

    .macro REQUANT x
    ldmia   r2!, {r8, r9, r10}
    smlal   r9, r10, \x, r8
    usat    \x, #8, r10, asr #2
    .endm

qnn_dw4:
    push    {r4-r11, lr}
    sub     sp, sp, #8
#if defined(BIRD_HYBRID) && defined(QNN_PIPE)
    /* Pack the two spatial taps first. Their low and high halfwords
     * contain adjacent channels, so UXTB16 produces the four pairs
     * without borrowing the row stride. Start fetching the next taps
     * while finishing the odd lanes of the current pair. */
    .macro TAPS first, next
    ldrd    r12, lr, [r3], #8
    pkhbt   r10, r8, r9, lsl #16
    pkhtb   r11, r9, r8, asr #16
    uxtb16  r8, r10
    uxtb16  r9, r11
    uxtb16  r10, r10, ror #8
    uxtb16  r11, r11, ror #8
    .if \first
    smuad   r4, r8, r12
    smuad   r6, r9, lr
    .else
    smlad   r4, r8, r12, r4
    smlad   r6, r9, lr, r6
    .endif
    ldrd    r12, lr, [r3], #8
    .if \next == 2
    ldr     r8, [r0, r1, lsl #1]
    add     r0, r0, r2
    ldr     r9, [r0]
    .elseif \next == 4
    ldr     r8, [r0, r1]
    ldr     r9, [r0, r1, lsl #1]
    .elseif \next == 6
    add     r0, r0, r2
    ldr     r8, [r0]
    ldr     r9, [r0, r1]
    .else
    ldr     r8, [r0, r1, lsl #1]
    sub     r0, r0, r2, lsl #1
    add     r0, r0, #4
    .endif
    .if \first
    smuad   r5, r10, r12
    smuad   r7, r11, lr
    .else
    smlad   r5, r10, r12, r5
    smlad   r7, r11, lr, r7
    .endif
    .endm
1:  ldr     r8, [r0]
    ldr     r9, [r0, r1]
    TAPS    1, 2
    TAPS    0, 4
    TAPS    0, 6
    TAPS    0, 8
    ldmia   r3!, {r9-r12}
    uxtb16  lr, r8
    uxtb16  r8, r8, ror #8
    smlabb  r4, lr, r9, r4
    smlatb  r6, lr, r10, r6
    ldr     lr, [sp, #S_RQ]
    smlabb  r5, r8, r11, r5
    smlatb  r7, r8, r12, r7
    .macro RQ_PAIR a, b
    ldmia   lr!, {r8-r10}
    ldr     r11, [lr], #4
    smlal   r9, r10, \a, r8
    ldrd    r8, r12, [lr], #8
    usat    \a, #8, r10, asr #2
    smlal   r8, r12, \b, r11
    usat    \b, #8, r12, asr #2
    .endm
    RQ_PAIR r4, r5
    RQ_PAIR r6, r7
    ldrd    r11, r12, [sp, #S_OUT]
    str     lr, [sp, #S_RQ]
    orr     r4, r4, r5, lsl #8
    orr     r6, r6, r7, lsl #8
    orr     r4, r4, r6, lsl #16
    str     r4, [r11], #4
    subs    r12, r12, #1
    strd    r11, r12, [sp, #S_OUT]
    bne     1b
#else
    str     r0, [sp, #S_P]
    str     r2, [sp, #S_DY]
1:
#ifdef QNN_FIRST_PAIR
    /* Compute the first two taps directly, removing the four accumulator clears. */
    ldr     r8, [r0]
    ldr     r9, [r0, r1]
    SPLIT
    ldrd    r12, lr, [r3], #8
    pkhbt   r2, r10, r11, lsl #16
    pkhtb   r10, r11, r10, asr #16
    smuad   r4, r2, r12
    smuad   r6, r10, lr
    ldrd    r12, lr, [r3], #8
    pkhbt   r2, r8, r9, lsl #16
    pkhtb   r8, r9, r8, asr #16
    smuad   r5, r2, r12
    smuad   r7, r8, lr
#else
    movs    r4, #0
    movs    r5, #0
    movs    r6, #0
    movs    r7, #0
    ldr     r8, [r0]
    ldr     r9, [r0, r1]
    PAIR
#endif
    ldr     r2, [sp, #S_DY]
    ldr     r8, [r0, r1, lsl #1]
    add     r0, r0, r2
    ldr     r9, [r0]
    PAIR
    ldr     r8, [r0, r1]
    ldr     r9, [r0, r1, lsl #1]
    PAIR
    ldr     r2, [sp, #S_DY]
    add     r0, r0, r2
    ldr     r8, [r0]
    ldr     r9, [r0, r1]
    PAIR
    ldr     r8, [r0, r1, lsl #1]
    uxtb16  r10, r8
    uxtb16  r8, r8, ror #8
    ldrd    r12, lr, [r3], #8
    smlabb  r4, r10, r12, r4
    smlatb  r6, r10, lr, r6
    ldrd    r12, lr, [r3], #8
    smlabb  r5, r8, r12, r5
    smlatb  r7, r8, lr, r7
    ldr     r2, [sp, #S_RQ]
    REQUANT r4
    REQUANT r5
    REQUANT r6
    REQUANT r7
    str     r2, [sp, #S_RQ]
    ldrd    r11, r12, [sp, #S_OUT]  /* out, n4 */
    orr     r4, r4, r5, lsl #8
    orr     r6, r6, r7, lsl #8
    orr     r4, r4, r6, lsl #16
    str     r4, [r11], #4
    ldr     r0, [sp, #S_P]
    adds    r0, r0, #4
    str     r0, [sp, #S_P]
    subs    r12, r12, #1
    strd    r11, r12, [sp, #S_OUT]
    bne     1b
#endif
    add     sp, sp, #8
    pop     {r4-r11, pc}
    .size qnn_dw4, . - qnn_dw4
