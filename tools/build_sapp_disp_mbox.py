#!/usr/bin/env python3
"""Build Z30 SAPP DISP1/CRG/SyncGen diagnostic -> C2 PWM mailbox -> clean handoff to MAIN.

Runs the exact CRG + PLL8 + SyncGen + DISP1 init from z30-sapp sapp/build.py
(without touching ExMCU/SPI0 so stock MAIN boots cleanly), waits 50ms for VSYNC,
records 4 live hardware register readbacks into PWM ch 2/3 mailbox:
  0x2C011208 = *(0x04281028)  (CRG PLL lock status; LCDDUMP = 0x31004110)
  0x2C01122C = *(0x04281040)  (CRG CLKSTOP2 status; LCDDUMP = 0xDD900900)
  0x2C011308 = *(0x20145210)  (DISP1 IRQ enable;    LCDDUMP = 0x0011F1F1)
  0x2C01132C = (*(0x20145214) & 0xFFFF) | ((*(0x20145200) & 0xFF) << 16) | ((*(0x20060020) & 0xFF) << 24)
Then stops 0x04266000 and cleanly hands off via 0x1000A22C -> stock MAIN -> F:\\Z30\\MBOX.BIN!
"""

import struct
from pathlib import Path
from keystone import Ks, KS_ARCH_ARM, KS_MODE_ARM

import sys

# The bare-metal SAPP builder moved to the sibling repo z30-sapp (sapp/build.py).
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "z30-sapp"))
from sapp.build import load_dump_tables

LOAD_ADDR = 0x40100000
DEVICE_ID = 3
MODEL_ID  = 10


def main():
    reg_writes, _, _ = load_dump_tables()
    # Skip PWM global reset (0x2C010000/04) or run it BEFORE writing mailbox (fine since mailbox is written at end)
    reg_words = []
    for a, v in reg_writes:
        reg_words.append(f"    .word   0x{a:08x}, 0x{v:08x}")
    reg_words.append("    .word   0x00000000, 0x00000000")

    asm = r"""
    .arm
_start:
    mrc     p15, 0, r0, c0, c0, 5
    ands    r0, r0, #0xf
    beq     cpu0_entry
    ldr     r1, =0x100126a0
    bx      r1

cpu0_entry:
    cpsid   if
    ldr     sp, =0x04008e00

    /* Enable 48 MHz CNTPCT */
    ldr     r0, =0x04266000
    ldr     r1, [r0]
    orr     r1, r1, #3
    str     r1, [r0]
    dsb
    isb

    /* CRG early clock-tree + soft-reset + LCDDUMP dividers + PLL8 + muxes + clk_commit */
    ldr     r5, =0x04281000
    ldr     r4, =0x04280000
    ldr     r0, =0x00508880; str r0, [r5, #0x00]
    ldr     r0, =0x80808888; str r0, [r5, #0x04]
    ldr     r0, =0x80300000; str r0, [r5, #0x08]
    ldr     r0, =0x00008008; str r0, [r5, #0x0c]
    ldr     r0, =0xb0100010; str r0, [r5, #0x10]
    ldr     r0, =0x00980009; str r0, [r5, #0x14]
    mov     r0, #1;          str r0, [r5, #0x24]
    ldr     r0, =0x73ffffff; str r0, [r4, #0x78]
    mvn     r0, #0;          str r0, [r4, #0x7c]
    ldr     r0, =0x01ffc1ff; str r0, [r4, #0x80]
    ldr     r0, =0x31ffffff; str r0, [r4, #0x84]
    ldr     r0, =0x000004ee; str r0, [r4, #0x88]

    mov     r0, #0; bl clk_commit
    mov     r0, #1; bl clk_commit
    mov     r0, #3; bl clk_commit

    mov     r0, #0;          str r0, [r5, #0x58]
    ldr     r0, =0x00800000; str r0, [r5, #0x5c]
    mov     r0, #0;          str r0, [r5, #0x5c]

    ldr     r0, =0x00100000; str r0, [r5, #0x08]
    ldr     r0, =0x00040000; str r0, [r5, #0x0c]
    ldr     r0, =0x32000000; str r0, [r5, #0x10]
    ldr     r0, =0x00100001; str r0, [r5, #0x14]
    ldr     r0, =0x07030101; str r0, [r5, #0x1c]
    ldr     r0, =0x00010101; str r0, [r5, #0x20]

    /* PLL8 lock */
    ldr     r0, =0x00032c03; str r0, [r5, #0x30]
    ldr     r0, =200; bl delay_us
    ldr     r0, =0x00032c02; str r0, [r5, #0x30]
    ldr     r0, =2000; bl delay_us
    ldr     r0, =0x00032c00; str r0, [r5, #0x30]
    ldr     r0, =200; bl delay_us
    ldr     r0, =0x09032c00; str r0, [r5, #0x30]

    ldr     r0, =0x01630000; str r0, [r5, #0x2c]
    ldr     r0, =0x20000000; str r0, [r5, #0x34]
    ldr     r0, =0x00000008; str r0, [r5, #0x60]
    ldr     r0, =0x00080009; str r0, [r5, #0x68]
    mov     r0, #0; bl clk_commit
    mov     r0, #1; bl clk_commit
    mov     r0, #3; bl clk_commit

    /* Replay all CRG CLKSTOP + SyncGen + DISP1 writes */
    ldr     r5, =reg_write_table
reg_loop:
    ldr     r0, [r5], #4
    ldr     r1, [r5], #4
    cmp     r0, #0
    beq     reg_done
    str     r1, [r0]
    b       reg_loop
reg_done:

    /* Set DISP1 FB addresses */
    ldr     r0, =0x40200000
    ldr     r1, =0x40300000
    ldr     r2, =0x20144210; str r0, [r2]
    ldr     r2, =0x20144220; str r0, [r2]
    ldr     r2, =0x20146440; str r0, [r2]
    ldr     r2, =0x201464c0; str r1, [r2]

    /* Start DISP1 */
    ldr     r2, =0x20145300; mov r0, #0x11; str r0, [r2]
    ldr     r2, =0x20145100; mov r0, #1;    str r0, [r2]
    ldr     r2, =0x20144100; mov r0, #1;    str r0, [r2]
    ldr     r2, =0x20146100; mov r0, #1;    str r0, [r2]
    ldr     r2, =0x20145200; mov r0, #0x11; str r0, [r2]

    /* Clear 0x20145214 and wait 50ms (~3 frames) */
    ldr     r2, =0x20145214
    mvn     r0, #0
    str     r0, [r2]
    ldr     r0, =50000
    bl      delay_us

    /* Read 4 live diagnostic words */
    ldr     r0, =0x04281028
    ldr     r6, [r0]            /* w0 = CRG PLL lock status */
    ldr     r0, =0x04281040
    ldr     r7, [r0]            /* w1 = CRG CLKSTOP2 */
    ldr     r0, =0x20145210
    ldr     r8, [r0]            /* w2 = DISP1 IRQ enable */

    ldr     r0, =0x20145214
    ldr     r9, [r0]
    ldr     r1, =0x0000ffff
    and     r9, r9, r1
    ldr     r0, =0x20145200
    ldr     r1, [r0]
    and     r1, r1, #0xff
    orr     r9, r9, r1, lsl #16
    ldr     r0, =0x20060020
    ldr     r1, [r0]
    and     r1, r1, #0xff
    orr     r9, r9, r1, lsl #24 /* w3 = (syncgen20<<24)|(disp5200<<16)|disp5214_lo */

    /* Write to C2 PWM ch 2/3 mailbox (0x2C011200/1300) */
    ldr     r0, =0x2c011200
    str     r6, [r0, #0x08]
    str     r7, [r0, #0x2c]
    ldr     r0, =0x2c011300
    str     r8, [r0, #0x08]
    str     r9, [r0, #0x2c]
    dsb

    /* Blink green LED 2x */
    ldr     r4, =0x04282000
    mov     r5, #2
blink_loop:
    ldr     r0, =0x02000200; str r0, [r4, #0x20]
    ldr     r0, =120000; bl delay_us
    ldr     r0, =0x02000000; str r0, [r4, #0x20]
    ldr     r0, =120000; bl delay_us
    subs    r5, r5, #1
    bne     blink_loop

    /* Stop 0x04266000 and cleanly hand off to stock MAIN via 0x1000A22C */
    ldr     r0, =0x04266000
    mov     r1, #0
    str     r1, [r0]
    dsb
    isb
    ldr     r0, =0x1000a22c
    bx      r0

clk_commit:
    push    {r1-r3, lr}
    ldr     r1, =0x04287000
    orr     r2, r0, #0x100
    str     r2, [r1]
    ldr     r3, =200000
cc_poll:
    ldr     r2, [r1]
    tst     r2, #0x100
    beq     cc_done
    subs    r3, r3, #1
    bne     cc_poll
cc_done:
    pop     {r1-r3, pc}

delay_us:
    push    {r1-r4, lr}
    mov     r1, #48
    mul     r4, r0, r1
    mrrc    p15, 0, r2, r3, c14
du_lp:
    mrrc    p15, 0, r0, r1, c14
    sub     r0, r0, r2
    cmp     r0, r4
    blo     du_lp
    pop     {r1-r4, pc}

    .ltorg
    .align 2
reg_write_table:
__REG_WORDS__
"""
    asm = asm.replace("__REG_WORDS__", "\n".join(reg_words))
    ks = Ks(KS_ARCH_ARM, KS_MODE_ARM)
    enc, _ = ks.asm(asm, addr=LOAD_ADDR)
    code = bytes(enc)
    while len(code) % 16 != 0:
        code += b"\x00"
    hdr = struct.pack("<IIII", DEVICE_ID, MODEL_ID, LOAD_ADDR, len(code))
    out = Path("output/sapp-disp-mbox/SAPP.BIN")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(hdr + code)
    print(f"Wrote {out}: {len(hdr) + len(code)} bytes (code={len(code)} B, {len(reg_writes)} MMIO writes)")


if __name__ == "__main__":
    main()
