#!/usr/bin/env python3
"""Build Z30 SAPP ExMCU 7-frame cold-boot -> C2 PWM mailbox -> clean handoff to MAIN.

Sends all 7 stock cold-boot ExMCU frames from z30-qemu devices.log:
  1. CH 0x01 cmd 0x01 (Boot Hello)
  2. CH 0x02 cmd 0x02
  3. CH 0x11 cmd 0x03
  4. CH 0x0A cmd 0x01 (151 B — from devices.log line 111!)
  5. CH 0x07 cmd 0x05
  6. CH 0x01 cmd 0x08 = 0x09 (LCD power?) -> reply saved to 0x2C011208 (hdr) & 0x2C01122C (pay[0..3])
  7. CH 0x01 cmd 0x0A = 01 0a 0a 01       -> reply saved to 0x2C011308 (hdr) & 0x2C01132C (pay[0..3])
Then restores bank 0x14/0x18, soft-resets SPI0/SPI1, stops 0x04266000, and hands off via 0x1000A22C.
"""

import struct
from pathlib import Path
from keystone import Ks, KS_ARCH_ARM, KS_MODE_ARM

LOAD_ADDR = 0x40100000
DEVICE_ID = 3
MODEL_ID  = 10


def build_exmcu_frame(ch, wire_q, payload):
    buf = bytearray(256)
    buf[0] = ch & 0xFF
    buf[1] = wire_q & 0xFF
    buf[2] = len(payload) & 0xFF
    buf[3] = (len(payload) >> 8) & 0xFF
    buf[8 : 8 + len(payload)] = payload
    buf[0xFC] = 1
    buf[0xFD] = 1
    chk = sum(buf[:0xFF]) & 0xFF
    buf[0xFF] = (0xFF - chk) & 0xFF
    return [int.from_bytes(buf[i : i + 2], "little") for i in range(0, 256, 2)]


def main():
    p1 = bytearray(0x1C)
    p1[0:4] = bytes([0x01, 0x02, 0x00, 0x00])
    p1[4:12] = b"01.20.a0"
    p1[16:20] = b"Z 30"
    p1[24] = 0x6D
    f1 = build_exmcu_frame(0x01, 1, p1)

    p2 = bytearray(0x7C); p2[0] = 0x02
    f2 = build_exmcu_frame(0x02, 2, p2)

    p3 = bytes([0x03, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00])
    f3 = build_exmcu_frame(0x11, 2, p3)

    p4 = bytearray(151)
    p4[0:17] = bytes.fromhex("01000000000005011200010000000000a1")
    f4 = build_exmcu_frame(0x0A, 2, p4)

    p5 = bytes([0x05, 0x00, 0x00, 0x00, 0x16, 0x00, 0x00, 0x00, 0x00, 0x00])
    f5 = build_exmcu_frame(0x07, 2, p5)

    p6 = bytes([0x08, 0x00, 0x00, 0x00, 0x09])
    f6 = build_exmcu_frame(0x01, 2, p6)

    p7 = bytes([0x0A, 0x00, 0x00, 0x00, 0x01, 0x0A, 0x0A, 0x01])
    f7 = build_exmcu_frame(0x01, 3, p7)

    frames_asm = []
    for i, f in enumerate([f1, f2, f3, f4, f5, f6, f7], 1):
        frames_asm.append(f"exmcu_f{i}:\n    .hword " + ", ".join(f"0x{w:04x}" for w in f))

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

    /* Save bank 0x14 & 0x18 config to Boot SRAM 0x04008100 */
    ldr     r4, =0x04282000
    ldr     r5, =0x04008100
    ldr     r0, [r4, #0x114]; str r0, [r5, #0x00]
    ldr     r0, [r4, #0x214]; str r0, [r5, #0x04]
    ldr     r0, [r4, #0x314]; str r0, [r5, #0x08]
    ldr     r0, [r4, #0x414]; str r0, [r5, #0x0c]
    ldr     r0, [r4, #0x118]; str r0, [r5, #0x10]
    ldr     r0, [r4, #0x218]; str r0, [r5, #0x14]
    ldr     r0, [r4, #0x318]; str r0, [r5, #0x18]
    ldr     r0, [r4, #0x418]; str r0, [r5, #0x1c]

    /* Configure bank 0x14 & 0x18 + SPI0/SPI1 */
    ldr     r0, =0x00004037; str r0, [r4, #0x114]
    ldr     r0, =0x00000040; str r0, [r4, #0x214]
    ldr     r0, =0x00000001; str r0, [r4, #0x414]
    ldr     r0, =0x00001e89; str r0, [r4, #0x314]
    ldr     r0, =0x00001780; str r0, [r4, #0x118]
    ldr     r0, =0x00002680; str r0, [r4, #0x218]
    ldr     r0, =0x00000060; str r0, [r4, #0x418]
    ldr     r0, =0x00008c80; str r0, [r4, #0x318]
    ldr     r0, =0x11000000; str r0, [r4, #0x018]

    ldr     r0, =0x0428123c
    ldr     r1, =0x00001800
    str     r1, [r0]

    ldr     r8, =0x2c0a0000; bl sio_init
    ldr     r8, =0x2c0a0100; bl sio_init

    /* Send frames 1..5 */
    ldr     r0, =exmcu_f1; bl send_and_recv
    ldr     r0, =exmcu_f2; bl send_and_recv
    ldr     r0, =exmcu_f3; bl send_and_recv
    ldr     r0, =exmcu_f4; bl send_and_recv
    ldr     r0, =exmcu_f5; bl send_and_recv

    /* Send frame 6 (CH 1 cmd 8 = 0x09) -> store reply hdr & pay[0..3] in PWM ch 2 */
    ldr     r0, =exmcu_f6; bl send_and_recv
    ldr     r5, =0x04008200
    ldr     r6, =0x2c011200
    ldr     r0, [r5, #0x00]; str r0, [r6, #0x08]
    ldr     r0, [r5, #0x08]; str r0, [r6, #0x2c]

    /* Send frame 7 (CH 1 cmd 10 = 01 0a 0a 01) -> store reply hdr & pay[0..3] in PWM ch 3 */
    ldr     r0, =exmcu_f7; bl send_and_recv
    ldr     r5, =0x04008200
    ldr     r6, =0x2c011300
    ldr     r0, [r5, #0x00]; str r0, [r6, #0x08]
    ldr     r0, [r5, #0x08]; str r0, [r6, #0x2c]

    /* Soft-reset SPI0/SPI1 and restore bank 0x14/0x18 before clean C2 handoff */
    ldr     r8, =0x2c0a0000; mov r0, #1; str r0, [r8, #0x60]; mov r0, #0; str r0, [r8, #0x60]
    ldr     r8, =0x2c0a0100; mov r0, #1; str r0, [r8, #0x60]; mov r0, #0; str r0, [r8, #0x60]
    ldr     r5, =0x04008100
    ldr     r0, [r5, #0x0c]; str r0, [r4, #0x414]
    ldr     r0, [r5, #0x08]; str r0, [r4, #0x314]
    ldr     r0, [r5, #0x04]; str r0, [r4, #0x214]
    ldr     r0, [r5, #0x00]; str r0, [r4, #0x114]
    ldr     r0, [r5, #0x1c]; str r0, [r4, #0x418]
    ldr     r0, [r5, #0x18]; str r0, [r4, #0x318]
    ldr     r0, [r5, #0x14]; str r0, [r4, #0x218]
    ldr     r0, [r5, #0x10]; str r0, [r4, #0x118]

    /* Blink green LED 2 times */
    ldr     r5, =0x04282020
    mov     r6, #2
blnk:
    ldr     r0, =0x02000200; str r0, [r5]
    ldr     r0, =150000; bl delay_us
    ldr     r0, =0x02000000; str r0, [r5]
    ldr     r0, =150000; bl delay_us
    subs    r6, r6, #1
    bne     blnk

    /* Stop 48 MHz counter and hand off cleanly to Z30 MAIN via 0x1000A22C */
    ldr     r0, =0x04266000
    ldr     r1, [r0]; bic r1, r1, #3; str r1, [r0]
    mov     r1, #0; str r1, [r0, #0x08]; str r1, [r0, #0x0c]
    dsb; isb
    ldr     sp, =0x04008e00
    ldr     r4, =0x10020000
    mov     lr, r4
    push    {r4, lr}
    ldr     r3, =0x1000a22c
    bx      r3

/* send_and_recv(r0 = frame_ptr) -> reads SPI1 reply into 0x04008200 */
send_and_recv:
    push    {r5-r8, lr}
    mov     r5, r0
    /* Clear SRAM RX buffer 0x04008200..0x040082FF with 0xDEAD0000 sentinel */
    ldr     r0, =0x04008200
    mov     r1, #64
    ldr     r2, =0xdead0000
sr_clr:
    str     r2, [r0], #4
    subs    r1, r1, #1
    bne     sr_clr

    /* TX 128 u16 over SPI0 */
    ldr     r8, =0x2c0a0000
    mov     r0, #0; str r0, [r8, #0x20]; str r0, [r8, #0x3c]
    ldr     r0, =0x1ff; str r0, [r8, #0x28]
    mov     r0, #0x2b; str r0, [r8, #0x0c]
    ldr     r0, =0x0808; str r0, [r8, #0x4c]
    mov     r0, #1; str r0, [r8, #0x3c]
    mov     r6, #128
sr_tx:
    ldr     r0, [r8, #0x14]
    tst     r0, #(1 << 5)
    ldreq   r1, [r8, #0x04]
    tst     r0, #(1 << 4)
    bne     sr_tx
    ldrh    r0, [r5], #2
    str     r0, [r8, #0x00]
    subs    r6, r6, #1
    bne     sr_tx
    ldr     r0, =500; bl delay_us
    mov     r0, #0; str r0, [r8, #0x3c]

    /* Wait up to 80ms for RX_RDY (0x04282014 b10) */
    mrrc    p15, 0, r1, r2, c14
    ldr     r3, =3840000
sr_wait:
    ldr     r0, [r4, #0x14]
    tst     r0, #(1 << 10)
    bne     sr_rx
    mrrc    p15, 0, r2, lr, c14
    sub     r2, r2, r1
    cmp     r2, r3
    blo     sr_wait
    b       sr_done

sr_rx:
    ldr     r8, =0x2c0a0100
    ldr     r5, =0x04008200
    mov     r0, #0; str r0, [r8, #0x20]; str r0, [r8, #0x3c]
    ldr     r0, =0x1ff; str r0, [r8, #0x28]
    mov     r0, #0x2b; str r0, [r8, #0x0c]
    ldr     r0, =0x0808; str r0, [r8, #0x4c]
    mov     r0, #1; str r0, [r8, #0x3c]
    mov     r6, #128
sr_rxlp:
    mov     r0, #0
    str     r0, [r8, #0x00]
sr_rxw:
    ldr     r0, [r8, #0x14]
    tst     r0, #(1 << 5)
    bne     sr_rxw
    ldr     r0, [r8, #0x04]
    strh    r0, [r5], #2
    subs    r6, r6, #1
    bne     sr_rxlp
    ldr     r0, =200; bl delay_us
    mov     r0, #0; str r0, [r8, #0x3c]
    /* Pulse RX_ACK (0x04282018 b12) */
    ldr     r0, =0x10001000; str r0, [r4, #0x18]
    ldr     r0, =2000; bl delay_us
    ldr     r0, =0x10000000; str r0, [r4, #0x18]
    ldr     r0, =5000; bl delay_us
sr_done:
    pop     {r5-r8, pc}

sio_init:
    mov     r0, #1; str r0, [r8, #0x60]
    mov     r0, #0; str r0, [r8, #0x60]; str r0, [r8, #0x3c]
    mov     r0, #0x2b; str r0, [r8, #0x0c]
    ldr     r0, =0x00000f00; str r0, [r8, #0x10]
    mov     r0, #0x10; str r0, [r8, #0x08]
    mov     r0, #0; str r0, [r8, #0x38]; str r0, [r8, #0x18]; str r0, [r8, #0x1c]
    ldr     r0, =0x00000990; str r0, [r8, #0x34]
    mov     r0, #0; str r0, [r8, #0x3c]
    ldr     r0, =0x00000808; str r0, [r8, #0x4c]
    bx      lr

delay_us:
    push    {r1, r2, r3, lr}
    mov     r3, #48
    mul     r3, r0, r3
    mrrc    p15, 0, r1, r2, c14
dw:
    mrrc    p15, 0, r2, lr, c14
    sub     r2, r2, r1
    cmp     r2, r3
    blo     dw
    pop     {r1, r2, r3, pc}

    .ltorg
    .align 2
__FRAMES__
"""
    asm = asm.replace("__FRAMES__", "\n".join(frames_asm))
    ks = Ks(KS_ARCH_ARM, KS_MODE_ARM)
    enc, _ = ks.asm(asm, addr=LOAD_ADDR)
    code = bytes(enc)
    while len(code) % 16 != 0:
        code += b"\x00"
    hdr = struct.pack("<IIII", DEVICE_ID, MODEL_ID, LOAD_ADDR, len(code))
    out = Path("output/sapp-exmcu-mbox/SAPP.BIN")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(hdr + code)
    print(f"Wrote {out}: {len(hdr) + len(code)} bytes (code={len(code)} B)")


if __name__ == "__main__":
    main()
