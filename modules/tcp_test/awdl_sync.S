/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* BCM43455c0 7.45.244 SoftAP, only in the dedicated Z30 discovery build.
 * No packets leave the radio here. The only result is three 32-bit counts.
 * Addresses and layout checked against the C1.20 payload at build time. */
.syntax unified
.cpu cortex-r4
.thumb
.section .control,"ax"
.thumb_func
stock_control:
    nop
.section .receive,"ax"
.thumb_func
stock_receive:
    nop
.section .entry,"ax"
.thumb_func
.global sync_entry
sync_entry:
    cmp.w r10, #50
    blo.n stock_receive
    ldrb r1, [r6, #16]
    lsls r1, #31
    bmi.n stock_receive
    b.w sync_count

.section .text,"ax"
.thumb_func
.global sync_summary
sync_summary:
    cmp.w r1, #0x6000
    bne stock
    cmp r3, #16
    blo stock
    cbz r2, stock
    b.w read_counts
stock:
    b.w stock_control

/* Only reached while discovery is armed. The stock receive routine has
 * already removed the variable hardware header and any two-byte pad.
 * r8 points at the PHY prefix, r10 is contiguous length. r6 is status.
 * Return directly to normal handling. Never forward raw frames to SDIO. */
.thumb_func
sync_count:
    ldr r0, counters
    ldr r1, [r0]
    adds r1, #1
    str r1, [r0]
    mov r1, r8
    ldrb r2, [r1, #6]
    cmp r2, #0xd0
    bne done
    adds r1, #24
    adr r2, identity
    movs r3, #10
check:
    push {r4,r5}
    ldrh r4, [r1,r3]
    ldrh r5, [r2,r3]
    cmp r4, r5
    pop {r4,r5}
    bne done
    cmp r3, #6
    it eq
    subeq r1, #2
    subs r3, #2
    bpl check
    ldrh r1, [r1, #14]
    cbz r1, psf
    cmp r1, #3
    bne done
    adds r0, #4
psf:
    ldr r1, [r0, #4]
    adds r1, #1
    str r1, [r0, #4]
    b.w classify_sync
done:
    b.w stock_receive
.balign 4
counters:
    .word 0x00206a80
identity:
    .byte 0,0x25,0,0xff,0x94,0x73,0x7f,0,0x17,0xf2,8,0x10

/* Replace the unused monitor-output formatter only during this scan.
 * Even secondary callers at the old entry must never export a frame. */
.section .format,"ax"
.thumb_func
quiet:
    movs r0, #0
    bx lr
.thumb_func
read_counts:
    push {r4}
    ldr r0, totals
    ldmia r0, {r0,r1,r3,r4}
    orr r4, r4, #0x35
    stmia r2!, {r0,r1,r3,r4}
    pop {r4}
    movs r0, #0
    bx lr
.thumb_func
classify_sync:
    add.w r0, r8, #6
    sub.w r1, r10, #10     /* PHY prefix and FCS */
    bl observe_ios
    b.w stock_receive
.balign 4
totals:
    .word 0x00206a80
