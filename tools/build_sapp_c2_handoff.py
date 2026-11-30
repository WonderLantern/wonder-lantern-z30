#!/usr/bin/env python3
"""Build Z30 C2 minimal SAPP.BIN:
  1. CPU1 returns immediately to Z30 BootLoader WFE mailbox (0x100126A0).
  2. CPU0 uses on-chip Boot SRAM stack (0x04008E00), enables CNTPCT (0x04266000 |= 3),
     blinks green SD LED (0x04282020 bit 9) 3 times (200ms ON / 200ms OFF) to prove
     SAPP ran.
  3. Writes 4 key SAPP-entry registers into timer-channel mailbox (0x2C011208/2C,
     0x2C011308/2C, unused by stock MAIN at boot):
       - 0x2C011208 = 0x5A30C201 (magic marker)
       - 0x2C01122C = *(0x04281058) (CRG soft-reset at SAPP entry)
       - 0x2C011308 = *(0x04282014) (ExMCU TX_RDY/RX_RDY bank at SAPP entry)
       - 0x2C01132C = *(0x04282018) (ExMCU TX_ACK/SPI0 bank at SAPP entry)
  4. Cleanly stops 0x04266000 and hands off to Z30 BootLoader 0x1000A22C
     (DDR reset -> dual-core launch of stock MAIN 0x10020000).
100% read-only (zero NOR writes, zero SD writes).
"""

import struct
from pathlib import Path
from keystone import Ks, KS_ARCH_ARM, KS_MODE_ARM

LOAD_ADDR = 0x40100000
DEVICE_ID = 3
MODEL_ID  = 10

ASM = r"""
    .arm
_start:
    /* CPU1 returns immediately to Z30 BootLoader WFE mailbox (0x100126A0) */
    mrc     p15, 0, r0, c0, c0, 5
    ands    r0, r0, #0xf
    beq     cpu0_entry
    ldr     r1, =0x100126a0
    bx      r1

cpu0_entry:
    cpsid   if
    ldr     sp, =0x04008e00

    /* Snapshot 3 key SAPP-entry regs + magic into timer channels 2 & 3 mailbox */
    ldr     r4, =0x2c011200
    ldr     r0, =0x5a30c201
    str     r0, [r4, #0x08]
    ldr     r1, =0x04281058
    ldr     r0, [r1]
    str     r0, [r4, #0x2c]

    ldr     r4, =0x2c011300
    ldr     r1, =0x04282014
    ldr     r0, [r1]
    str     r0, [r4, #0x08]
    ldr     r1, =0x04282018
    ldr     r0, [r1]
    str     r0, [r4, #0x2c]

    /* Enable 48 MHz Generic Timer (CNTPCT) */
    ldr     r0, =0x04266000
    ldr     r1, [r0]
    orr     r1, r1, #3
    str     r1, [r0]
    dsb
    isb

    /* Blink green SD LED (0x04282020 bit 9) 3 times: 200ms ON / 200ms OFF */
    ldr     r4, =0x04282020
    mov     r5, #3
blink_loop:
    ldr     r0, =0x02000200
    str     r0, [r4]
    ldr     r0, =200000
    bl      delay_us
    ldr     r0, =0x02000000
    str     r0, [r4]
    ldr     r0, =200000
    bl      delay_us
    subs    r5, r5, #1
    bne     blink_loop

    /* Cleanly stop 48 MHz counter before returning to MAIN (verified in Z5 C2) */
    ldr     r0, =0x04266000
    ldr     r1, [r0]
    bic     r1, r1, #3
    str     r1, [r0]
    mov     r1, #0
    str     r1, [r0, #0x08]
    str     r1, [r0, #0x0c]
    dsb
    isb

    /* Clean handoff to Z30 BootLoader 0x1000A22C -> DDR reset -> MAIN 0x10020000 */
    ldr     sp, =0x04008e00
    ldr     r4, =0x10020000
    mov     lr, r4
    push    {r4, lr}
    ldr     r3, =0x1000a22c
    bx      r3

delay_us:
    push    {r1, r2, r3, lr}
    mov     r3, #48
    mul     r3, r0, r3
    mrrc    p15, 0, r1, r2, c14
delay_wait:
    mrrc    p15, 0, r2, lr, c14
    sub     r2, r2, r1
    cmp     r2, r3
    blo     delay_wait
    pop     {r1, r2, r3, pc}

    .ltorg
"""


def main():
    ks = Ks(KS_ARCH_ARM, KS_MODE_ARM)
    encoding, _ = ks.asm(ASM, LOAD_ADDR)
    code = bytes(encoding)
    pad = (-len(code)) % 16
    code += b"\x00" * pad
    trailer = struct.pack("<4sIBB6s", b"SAPP", LOAD_ADDR, DEVICE_ID, MODEL_ID, b"\x00" * 6)
    blob = code + trailer
    out = Path("output/sapp-c2/SAPP.BIN")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    Path("SAPP.BIN").write_bytes(blob)
    print(f"Wrote {out} and SAPP.BIN: {len(blob)} bytes (code={len(code)} B)")


if __name__ == "__main__":
    main()
