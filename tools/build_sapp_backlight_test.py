#!/usr/bin/env python3
"""
Build a pure bare-metal SAPP.BIN (no EG dependency) to test Nikon Z30 LCD wake / backlight:
  - Parks Core 1 (MPIDR & 0xF != 0)
  - Configures LCD_RST (0x0428201C bit 3) and 3-wire 9-bit SPI pins
    (0x04282010: bit 8 = CS, bit 5 = SCLK, bit 7 = MOSI) as GPIO outputs
  - Pulses LCD_RST (HIGH 5ms -> LOW 2ms -> HIGH 20ms)
  - Bit-bangs 9-bit SPI Mode 3 (CPOL=1, CPHA=1, MSB-first):
      0x011 (SLPOUT) + 120ms delay
      0x029 (DISPON) + 20ms delay
      0x023 (ALLPON - All Pixels On)
      0x051, 0x1FF (WRDISBV - max brightness)
      0x053, 0x12C (WRCTRLD - backlight ON)
  - Blinks green SD card LED (0x04282020 bit 9) forever to confirm execution.
"""

import struct
from keystone import Ks, KS_ARCH_ARM, KS_MODE_ARM

LOAD_ADDR = 0x40100000
DEVICE_ID = 3
MODEL_ID  = 10

ASM = r"""
    .arm
_start:
    /* Park secondary core (Core 1) */
    mrc     p15, 0, r0, c0, c0, 5
    ands    r0, r0, #0xf
    beq     core0_main
park_loop:
    wfe
    b       park_loop

core0_main:
    /* Disable IRQ/FIQ and set up stack in DRAM */
    cpsid   if
    ldr     sp, =0x40110000

    /* GPIO base = 0x04282000 */
    ldr     r4, =0x04282000

    /* 1. Configure LCD_RST (reg +0x1C, bit 3): pinmux=GPIO (0), dir=OUT (1) */
    ldr     r0, [r4, #0x21c]
    bic     r0, r0, #(1 << 3)
    str     r0, [r4, #0x21c]
    ldr     r0, [r4, #0x11c]
    orr     r0, r0, #(1 << 3)
    str     r0, [r4, #0x11c]

    /* 2. Configure LCD SPI pins in reg +0x10:
     *    bit 5 = SCLK, bit 7 = MOSI, bit 8 = CS
     *    Set pinmux=GPIO (0), dir=OUT (1)
     */
    ldr     r1, =((1 << 5) | (1 << 7) | (1 << 8))
    ldr     r0, [r4, #0x210]
    bic     r0, r0, r1
    str     r0, [r4, #0x210]
    ldr     r0, [r4, #0x110]
    orr     r0, r0, r1
    str     r0, [r4, #0x110]

    /* Idle state: CS=1 (bit 8), SCLK=1 (bit 5), MOSI=0 (bit 7) */
    ldr     r0, =(((1 << 5) | (1 << 7) | (1 << 8)) << 16) | (1 << 5) | (1 << 8)
    str     r0, [r4, #0x10]

    /* 3. LCD_RST sequence (from EG 0x1029fdb0):
     *    delay 2ms -> HIGH -> delay 5ms -> LOW -> delay 2ms -> HIGH -> delay 20ms
     */
    ldr     r0, =2000
    bl      delay_us
    ldr     r0, =((1 << 3) << 16) | (1 << 3)
    str     r0, [r4, #0x1c]
    ldr     r0, =5000
    bl      delay_us
    ldr     r0, =((1 << 3) << 16)
    str     r0, [r4, #0x1c]
    ldr     r0, =2000
    bl      delay_us
    ldr     r0, =((1 << 3) << 16) | (1 << 3)
    str     r0, [r4, #0x1c]
    ldr     r0, =20000
    bl      delay_us

    /* 4. Send 9-bit SPI commands */
    /* SLPOUT (0x11) + 120ms */
    mov     r0, #0x011
    bl      spi_send9
    ldr     r0, =120000
    bl      delay_us

    /* DISPON (0x29) + 20ms */
    mov     r0, #0x029
    bl      spi_send9
    ldr     r0, =20000
    bl      delay_us

    /* ALLPON (0x23) - All Pixels On (white) */
    mov     r0, #0x023
    bl      spi_send9
    ldr     r0, =10000
    bl      delay_us

    /* WRDISBV (0x51, data 0xFF) */
    mov     r0, #0x051
    bl      spi_send9
    ldr     r0, =0x1ff
    bl      spi_send9

    /* WRCTRLD (0x53, data 0x2C: BCTRL|DD|BL) */
    mov     r0, #0x053
    bl      spi_send9
    ldr     r0, =0x12c
    bl      spi_send9

    /* 5. Blink green SD card LED (0x04282020 bit 9) forever */
led_loop:
    ldr     r0, =0x02000200
    str     r0, [r4, #0x20]
    ldr     r0, =250000
    bl      delay_us
    ldr     r0, =0x02000000
    str     r0, [r4, #0x20]
    ldr     r0, =250000
    bl      delay_us
    b       led_loop

/* spi_send9(r0 = 9-bit word: bit8=D/C, bit7..0=byte)
 * Uses r4 = 0x04282000. Preserves r4, lr.
 * SPI Mode 3: CPOL=1 (idle HIGH), CPHA=1 (shift on falling, sample on rising).
 * CS = bit 8, SCLK = bit 5, MOSI = bit 7 in reg +0x10.
 */
spi_send9:
    push    {r5, r6, r7, lr}
    mov     r5, r0

    /* CS LOW (bit 8 = 0), SCLK HIGH (bit 5 = 1) */
    ldr     r0, =((1 << 8) << 16)
    str     r0, [r4, #0x10]
    mov     r0, #2
    bl      delay_us

    mov     r6, #8              /* bit index 8 down to 0 */
spi_bit_loop:
    /* SCLK LOW + set MOSI = (r5 >> r6) & 1 */
    mov     r7, r5, lsr r6
    ands    r7, r7, #1
    ldr     r0, =(((1 << 5) | (1 << 7)) << 16)
    orrne   r0, r0, #(1 << 7)
    str     r0, [r4, #0x10]
    mov     r0, #2
    bl      delay_us

    /* SCLK HIGH (panel samples MOSI on rising edge) */
    ldr     r0, =((1 << 5) << 16) | (1 << 5)
    str     r0, [r4, #0x10]
    mov     r0, #2
    bl      delay_us

    subs    r6, r6, #1
    bge     spi_bit_loop

    /* CS HIGH (bit 8 = 1) */
    ldr     r0, =((1 << 8) << 16) | (1 << 8)
    str     r0, [r4, #0x10]
    mov     r0, #5
    bl      delay_us

    pop     {r5, r6, r7, pc}

/* delay_us(r0 = microseconds) using pure CPU busy-loop (no CNTPCT dependency)
 * With MMU/I-cache off after LAPP deinit, ~10 loop iterations ~= 1..5 us.
 */
delay_us:
    push    {r1, r2, lr}
    mov     r1, #12
    mul     r2, r0, r1
delay_wait:
    subs    r2, r2, #1
    bne     delay_wait
    pop     {r1, r2, pc}

    .ltorg
"""

def main():
    ks = Ks(KS_ARCH_ARM, KS_MODE_ARM)
    encoding, _ = ks.asm(ASM, LOAD_ADDR)
    code = bytes(encoding)
    # Pad code to 16-byte boundary before trailer
    pad = (-len(code)) % 16
    code += b"\x00" * pad
    trailer = struct.pack("<4sIBB6s", b"SAPP", LOAD_ADDR, DEVICE_ID, MODEL_ID, b"\x00" * 6)
    blob = code + trailer
    with open("SAPP.BIN", "wb") as f:
        f.write(blob)
    print(f"Wrote SAPP.BIN: {len(blob)} bytes (code={len(code)} B, load=0x{LOAD_ADDR:08x}, dev={DEVICE_ID}, model={MODEL_ID})")

if __name__ == "__main__":
    main()
