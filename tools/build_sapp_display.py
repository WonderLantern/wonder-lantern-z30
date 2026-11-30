#!/usr/bin/env python3
"""Build a valid Nikon Z30 SAPP.BIN that boots stock EG to initialize the LCD,
then takes over the live 720x480 YUYV422 overlay to display color bars and
system info text while blinking the green SD card access LED.

Zero NOR writes, zero SD writes. Safe to test on a stock Nikon Z30 (C 1.20):
hold PLAY + i + DELETE while turning the power switch ON.
"""

import pathlib
import struct
from keystone import Ks, KS_ARCH_ARM, KS_MODE_ARM, KS_MODE_LITTLE_ENDIAN

LOAD_ADDR = 0x40100000
RESIDENT_ADDR = 0xCD800000   # Cacheable RWX DRAM, mapped in both boot & runtime L1 tables
DEVICE_ID = 3
MODEL_ID = 10

# Compact 8x8 monochrome bitmap font for ASCII 0x20..0x5F (64 glyphs = 512 bytes)
# Bit 7 = leftmost pixel, bit 0 = rightmost pixel.
FONT_8X8 = {
    ' ': [0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00],
    '!': [0x18, 0x3C, 0x3C, 0x18, 0x18, 0x00, 0x18, 0x00],
    '+': [0x00, 0x18, 0x18, 0x7E, 0x18, 0x18, 0x00, 0x00],
    '-': [0x00, 0x00, 0x00, 0x7E, 0x00, 0x00, 0x00, 0x00],
    '.': [0x00, 0x00, 0x00, 0x00, 0x00, 0x18, 0x18, 0x00],
    '/': [0x06, 0x0C, 0x18, 0x30, 0x60, 0xC0, 0x80, 0x00],
    '0': [0x3C, 0x66, 0x6E, 0x76, 0x66, 0x66, 0x3C, 0x00],
    '1': [0x18, 0x38, 0x18, 0x18, 0x18, 0x18, 0x7E, 0x00],
    '2': [0x3C, 0x66, 0x06, 0x1C, 0x30, 0x60, 0x7E, 0x00],
    '3': [0x3C, 0x66, 0x06, 0x1C, 0x06, 0x66, 0x3C, 0x00],
    '4': [0x0C, 0x1C, 0x3C, 0x6C, 0x7E, 0x0C, 0x0C, 0x00],
    '5': [0x7E, 0x60, 0x7C, 0x06, 0x06, 0x66, 0x3C, 0x00],
    '6': [0x3C, 0x60, 0x7C, 0x66, 0x66, 0x66, 0x3C, 0x00],
    '7': [0x7E, 0x06, 0x0C, 0x18, 0x30, 0x30, 0x30, 0x00],
    '8': [0x3C, 0x66, 0x66, 0x3C, 0x66, 0x66, 0x3C, 0x00],
    '9': [0x3C, 0x66, 0x66, 0x3E, 0x06, 0x0C, 0x38, 0x00],
    ':': [0x00, 0x18, 0x18, 0x00, 0x18, 0x18, 0x00, 0x00],
    '=': [0x00, 0x00, 0x7E, 0x00, 0x7E, 0x00, 0x00, 0x00],
    'A': [0x18, 0x3C, 0x66, 0x66, 0x7E, 0x66, 0x66, 0x00],
    'B': [0x7C, 0x66, 0x66, 0x7C, 0x66, 0x66, 0x7C, 0x00],
    'C': [0x3C, 0x66, 0x60, 0x60, 0x60, 0x66, 0x3C, 0x00],
    'D': [0x78, 0x6C, 0x66, 0x66, 0x66, 0x6C, 0x78, 0x00],
    'E': [0x7E, 0x60, 0x60, 0x7C, 0x60, 0x60, 0x7E, 0x00],
    'F': [0x7E, 0x60, 0x60, 0x7C, 0x60, 0x60, 0x60, 0x00],
    'G': [0x3C, 0x66, 0x60, 0x6E, 0x66, 0x66, 0x3E, 0x00],
    'H': [0x66, 0x66, 0x66, 0x7E, 0x66, 0x66, 0x66, 0x00],
    'I': [0x3C, 0x18, 0x18, 0x18, 0x18, 0x18, 0x3C, 0x00],
    'J': [0x1E, 0x0C, 0x0C, 0x0C, 0x6C, 0x6C, 0x38, 0x00],
    'K': [0x66, 0x6C, 0x78, 0x70, 0x78, 0x6C, 0x66, 0x00],
    'L': [0x60, 0x60, 0x60, 0x60, 0x60, 0x60, 0x7E, 0x00],
    'M': [0x63, 0x77, 0x7F, 0x6B, 0x63, 0x63, 0x63, 0x00],
    'N': [0x66, 0x76, 0x7E, 0x7E, 0x6E, 0x66, 0x66, 0x00],
    'O': [0x3C, 0x66, 0x66, 0x66, 0x66, 0x66, 0x3C, 0x00],
    'P': [0x7C, 0x66, 0x66, 0x7C, 0x60, 0x60, 0x60, 0x00],
    'Q': [0x3C, 0x66, 0x66, 0x66, 0x6A, 0x6C, 0x36, 0x00],
    'R': [0x7C, 0x66, 0x66, 0x7C, 0x6C, 0x66, 0x66, 0x00],
    'S': [0x3C, 0x66, 0x60, 0x3C, 0x06, 0x66, 0x3C, 0x00],
    'T': [0x7E, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x00],
    'U': [0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x3C, 0x00],
    'V': [0x66, 0x66, 0x66, 0x66, 0x66, 0x3C, 0x18, 0x00],
    'W': [0x63, 0x63, 0x63, 0x6B, 0x7F, 0x77, 0x63, 0x00],
    'X': [0x66, 0x66, 0x3C, 0x18, 0x3C, 0x66, 0x66, 0x00],
    'Y': [0x66, 0x66, 0x66, 0x3C, 0x18, 0x18, 0x18, 0x00],
    'Z': [0x7E, 0x06, 0x0C, 0x18, 0x30, 0x60, 0x7E, 0x00],
}


def build_font_table() -> bytes:
    out = bytearray()
    for ch in range(0x20, 0x60):
        c = chr(ch)
        out.extend(FONT_8X8.get(c, [0] * 8))
    assert len(out) == 64 * 8
    return bytes(out)


def call_abs(addr: int) -> str:
    return f"    ldr ip, =0x{addr:08x}\n    blx ip\n"


def build_resident_asm() -> str:
    # Exact stock EG init_task calls (0x10053076..0x100531b4)
    early_init_calls = [
        0x100539CD, 0x10053885, 0x10059F67, 0x1019DFB7,
        0x10053985, 0x100531CD, 0x1005398D, 0x10218819,
        0x10053991, 0x1021882D, 0x1005399D, 0x101D412D,
        0x100539A1, 0x101D413D, 0x100539A5, 0x101D415B,
        0x100539AB, 0x101D4179, 0x100539B1, 0x101D419F,
        0x100539B7, 0x101D41C7, 0x100539BD, 0x101D41E7,
    ]
    pair_funcs = [
        0x10053205, 0x10053227, 0x10053249, 0x1005326B, 0x1005328D,
        0x100532AF, 0x100532D1, 0x100532F3, 0x10053315, 0x10053337,
    ]

    lines = []
    lines.append("""
resident_entry:
    @ Exact stock EG 0x1002bc88..0x1002bf94 sequence for Core 0
    mrc p15, 0, r0, c1, c0, 0
    bic r0, r0, #1
    bic r0, r0, #4
    bic r0, r0, #0x1000
    mcr p15, 0, r0, c1, c0, 0
    isb sy

    mrc p15, 0, r0, c1, c0, 1
    orr r0, r0, #0x40
    bic r0, r0, #0x6000
    mcr p15, 0, r0, c1, c0, 1
    isb sy

    ldr r0, =0x10030000
    mcr p15, 0, r0, c2, c0, 0
    ldr r0, =0x55555555
    mcr p15, 0, r0, c3, c0, 0

    mrc p15, 0, r0, c1, c0, 0
    orr r0, r0, #1
    bic r0, r0, #2
    orr r0, r0, #4
    orr r0, r0, #0x1000
    mcr p15, 0, r0, c1, c0, 0
    dsb sy
    isb sy

    ldr r0, =0x10034140
    mcr p15, 0, r0, c12, c0, 0
    isb sy

    @ Mode stacks for Core 0
    cpsid aif, #0x1b
    ldr sp, =0xc2b10000
    cpsid aif, #0x17
    ldr sp, =0xc2b08000
    cpsid aif, #0x11
    ldr sp, =0xc2b00000
    cpsid aif, #0x12
    ldr sp, =0xc2af8000
    cpsid aif, #0x1f
    ldr sp, =0xc2af0000
    cpsid if, #0x13
    ldr sp, =0xc2ae8000

    ldr r0, =0x04264000
    mov r1, #0x21
    str r1, [r0]
    ldr r1, =0x153b0803
    str r1, [r0, #0x20]

    @ Stage indicator: LED OFF at resident_entry (after MMU on)
    ldr r0, =0x04282020
    ldr r1, =0x02000000
    str r1, [r0]

    @ NOTE: Skip 0x100202b8 and 0x10020394 (DDR DRAM init) because BootROM/LAPP
    @ already initialized DDR DRAM and we are executing from DRAM (0xCD800000)!
    @ Only configure the AXI/QoS window regs and call 0x1002c300.
    ldr r0, =0x20016020
    mov r1, #0x40000000
    str r1, [r0]
    mov r1, #0x80000000
    str r1, [r0, #4]
    mov r1, #0x40000000
    str r1, [r0, #8]
    mov r1, #0xc0000000
    str r1, [r0, #0xc]
    mov r1, #0x80000000
    str r1, [r0, #0x10]
    mov r1, #0
    str r1, [r0, #0x14]
    mov r1, #0x30000
    str r1, [r0, #0x18]
    mov r1, #0x80000000
    str r1, [r0, #0x1c]

    ldr r0, =0x20016d50
    mov r1, #0x40000000
    str r1, [r0]
    mov r1, #0x80000000
    str r1, [r0, #4]
    mov r1, #0x40000000
    str r1, [r0, #8]
    mov r1, #0xc0000000
    str r1, [r0, #0xc]

    ldr r0, =0x20016000
    mov r1, #1
    str r1, [r0]
    ldr r0, =0x20016d40
    str r1, [r0]
""")
    lines.append(call_abs(0x1002C300))
    lines.append("""
    ldr r0, =0xc18f8280
    ldr r1, =0x011c47c8
""")
    lines.append(call_abs(0x1002C234))
    lines.append("""
    @ Scatter copy .data: 0x11f81c94 -> 0xc1800000 (0x000f8258 bytes)
    ldr r0, =0x11f81c94
    ldr r1, =0xc1800000
    ldr r2, =0x000f8258
copy_data1:
    ldr r3, [r0], #4
    str r3, [r1], #4
    subs r2, r2, #4
    bne copy_data1

    @ Scatter copy 2: 0x12079f00 -> 0xc2b10000 (0x00000fb0 bytes)
    ldr r0, =0x12079f00
    ldr r1, =0xc2b10000
    ldr r2, =0x00000fb0
copy_data2:
    ldr r3, [r0], #4
    str r3, [r1], #4
    subs r2, r2, #4
    bne copy_data2
""")
    lines.append(call_abs(0x1002C2A0))
    lines.append("""
    @ Exact stock EG main (0x1027ebb4..0x1027ebbc)
""")
    lines.append(call_abs(0x1002D780))
    lines.append("    mov r1, r2\n")
    lines.append(call_abs(0x10053041))
    # Instead of calling 0x100200ac -> 0x10035708 blindly, run 0x100200ac's body
    # and 0x10035708's body with [0xc2a1cc3c + 0x14] = our_init_task!
    lines.append(call_abs(0x1002C0CC))  # D-cache clean
    lines.append(call_abs(0x1002D840))  # Wake Core 1 (0x04008FFC = 0xBABEBABE)
    lines.append(call_abs(0x10020270))  # Core 0 early GIC/timer setup
    lines.append("""
    @ Exact 0x10035708 (kernel_start) body for Core 0 with hooked init_task
    mrc p15, 0, r0, c1, c1, 2
    bic r0, r0, #0xc00
    mcr p15, 0, r0, c1, c1, 2
    mrc p15, 0, r0, c1, c0, 2
    bic r0, r0, #0xf00000
    orr r0, r0, #0xc0000000
    mcr p15, 0, r0, c1, c0, 2
    isb sy

    ldr r4, =0xc18eb070
    ldr r0, =0xc2a1cc3c
    mov r2, #0x30
    mov r1, #0
""")
    lines.append(call_abs(0x1003AC8C))
    lines.append("    ldr r0, =0xc2a1cc3c\n")
    lines.append(call_abs(0x100202F4))
    lines.append("""
    @ Hook init_task ([0xc2a1cc3c + 0x14]) to our_init_task!
    ldr r0, =0xc2a1cc3c
    ldr r1, =our_init_task
    str r1, [r0, #0x14]

    ldr r2, =0xc18eb0f4
    ldr r1, [r0, #0x18]
    str r1, [r4, #4]
    ldr r1, [r0, #0x1c]
    str r1, [r4, #8]
    ldr r1, [r0, #0x20]
    str r1, [r4, #0xc]
    ldr r1, [r0, #0x24]
    str r1, [r4, #0x10]
    ldr r1, [r0, #0x28]
    str r1, [r2]
    ldr r1, =0xc18eb0f8
    ldr r0, [r0, #0x2c]
    str r0, [r1]
""")
    lines.append(call_abs(0x100396B8))
    lines.append("    ldr r1, =0xc18eb0ec\n    str r0, [r1]\n")
    lines.append(call_abs(0x100396D8))
    lines.append("    ldr r1, =0xc18eb0f0\n    str r0, [r1]\n")
    lines.append(call_abs(0x10038808))
    lines.append("""
    mov r0, #1
    str r0, [r4]            @ Signal Core 1!
""")
    lines.append(call_abs(0x1003AA8C))
    lines.append("""
    ldr r0, =0x10052fb0
    ldr pc, =0x10036874     @ Launch RTOS -> calls our_init_task!
    .ltorg

our_init_task:
    push {r4, lr}
    @ Stage indicator: LED ON when RTOS invokes our_init_task!
    ldr r0, =0x04282020
    ldr r1, =0x02000200
    str r1, [r0]

    @ Exact 0x10020294 prologue: 0x10020180(0x2C090000, 0, 1)
    ldr r0, =0x2c090000
    mov r1, #0
    mov r2, #1
""")
    lines.append(call_abs(0x10020180))
    lines.append("    sub sp, sp, #0x18\n")

    for fn in early_init_calls:
        lines.append(call_abs(fn))

    lines.append("""
    mov r0, sp
    ldr r1, =0x114a32c4
    mov r2, #0x18
""")
    lines.append(call_abs(0x10199BDC))
    lines.append("    mov r0, sp\n")
    lines.append(call_abs(0x10211EF9))
    lines.append(call_abs(0x1021852D))

    lines.append("    ldr r4, =0xc2084bec\n")
    for idx, fn in enumerate(pair_funcs):
        lines.append("    mov r0, #0\n")
        lines.append(call_abs(fn))
        lines.append(f"    str r0, [r4, #0x{idx * 4:x}]\n")

    lines.append(call_abs(0x101F1099))
    lines.append(call_abs(0x100537FB))

    for idx, fn in enumerate(pair_funcs):
        if idx == 0:
            lines.append("    add r0, r4, #0x50\n")
            lines.append(call_abs(fn))
            lines.append("    add r4, r4, #0x28\n")
            lines.append("    str r0, [r4, #0]\n")
        else:
            lines.append(f"    add r0, r4, #0x{0x28 + idx * 4:x}\n")
            lines.append(call_abs(fn))
            lines.append(f"    str r0, [r4, #0x{idx * 4:x}]\n")

    lines.append("""
    mov r0, #0x90
""")
    lines.append(call_abs(0x1021881F))
    lines.append("""
    ldr r1, [r0, #4]
    mov r0, #0
""")
    lines.append(call_abs(0x10035E48))

    # Now EG RTOS is running! Wait safely in DRAM (NO 0x2014xxxx MMIO reads
    # while DISP clock is still gated off!) until EG finishes bringing up the UI/LCD.
    lines.append("""
    ldr r0, =3500
    ldr ip, =0x1021994b
    blx ip

wait_ui_ready:
    mov r0, #200
    ldr ip, =0x1021994b
    blx ip

    @ Poll UI_SERVICE_PHASE (0xC181F6FC, plain DRAM -- never bus-faults)
    ldr r0, =0xc181f6fc
    ldrb r1, [r0]
    cmp r1, #0
    beq wait_ui_ready

wait_lcd_on:
    mov r0, #200
    ldr ip, =0x1021994b
    blx ip

    ldr r0, =0x20146110
    ldr r1, [r0]
    cmp r1, #1
    bne wait_lcd_on

    ldr r0, =0x20146440
    ldr r1, [r0]
    ldr r2, =0xc0000000
    cmp r1, r2
    blo wait_lcd_on

    ldr r0, =0x201464c0
    ldr r1, [r0]
    cmp r1, r2
    blo wait_lcd_on

    @ Let backlight and LCD settle completely (0.5s)
    ldr r0, =500
    ldr ip, =0x1021994b
    blx ip

    @ Disable SP805 watchdog
    ldr r0, =0x0426cc00
    ldr r1, =0x1acce551
    str r1, [r0]
    ldr r0, =0x0426c008
    mov r1, #0
    str r1, [r0]

    @ Park Core 1 via SGI 1
    ldr r0, =0xc2a1c7f0
    ldr r1, =core1_park
    str r1, [r0]
    dsb sy
    ldr r0, =0x04301f00
    ldr r1, =0x00020001
    str r1, [r0]
    dsb sy

    @ Freeze Core 0 interrupts so EG stops overwriting framebuffer
    cpsid aif

    @ Read live color & alpha buffer addresses
    ldr r0, =0x20146440
    ldr r8, [r0]            @ r8 = col_buf (720x480 YUYV, stride 0x5A0)
    ldr r0, =0x201464c0
    ldr r9, [r0]            @ r9 = alp_buf (720x480 u8, stride 0x2D0)

    @ 1. Fill alpha plane (720 * 480 = 345600 bytes) with 0xFF (opaque)
    mov r0, r9
    ldr r1, =0xffffffff
    ldr r2, =345600
fill_alpha:
    str r1, [r0], #4
    subs r2, r2, #4
    bne fill_alpha

    @ 2. Draw 8 vertical SMPTE color bars on rows 0..99 (each 90 px = 45 YUYV words)
    mov r4, #0              @ y = 0
bar_row:
    ldr r0, =0x5a0
    mul r5, r4, r0
    add r5, r8, r5          @ row_ptr = col_buf + y * 0x5A0
    ldr r6, =color_bars
    mov r7, #8              @ 8 bars
bar_next:
    ldr r1, [r6], #4        @ YUYV color word
    mov r2, #45             @ 45 words = 90 pixels
bar_px:
    str r1, [r5], #4
    subs r2, r2, #1
    bne bar_px
    subs r7, r7, #1
    bne bar_next
    add r4, r4, #1
    cmp r4, #100
    blo bar_row

    @ 3. Fill rows 100..479 with dark navy (Y=28, U=160, V=116 -> 0x741CA01C)
    ldr r0, =0x5a0
    mov r1, #100
    mul r5, r1, r0
    add r5, r8, r5
    ldr r1, =0x741ca01c
    ldr r2, =547200         @ 380 * 1440 bytes
fill_bg:
    str r1, [r5], #4
    subs r2, r2, #4
    bne fill_bg

    @ 4. Draw cyan frame border (y=114..117 and y=462..465, x=24..695)
    mov r0, #24
    mov r1, #114
    mov r2, #672
    mov r3, #4
    ldr r4, =0x10aaa6aa     @ Cyan
    bl draw_rect

    mov r0, #24
    mov r1, #462
    mov r2, #672
    mov r3, #4
    ldr r4, =0x10aaa6aa
    bl draw_rect

    mov r0, #24
    mov r1, #114
    mov r2, #4
    mov r3, #352
    ldr r4, =0x10aaa6aa
    bl draw_rect

    mov r0, #692
    mov r1, #114
    mov r2, #4
    mov r3, #352
    ldr r4, =0x10aaa6aa
    bl draw_rect

    @ 5. Draw title (scale 4x4 = 32x32 px/char, yellow)
    ldr r0, =str_title
    mov r1, #56
    mov r2, #140
    ldr r3, =0x92d210d2     @ Yellow
    mov r4, #4
    bl draw_str

    @ 6. Draw status lines (scale 2x3 = 16x24 px/char)
    ldr r0, =str_line1
    mov r1, #56
    mov r2, #198
    ldr r3, =0x22913691     @ Bright green
    mov r4, #2
    bl draw_str

    ldr r0, =str_line2
    mov r1, #56
    mov r2, #240
    ldr r3, =0x80eb80eb     @ White
    mov r4, #2
    bl draw_str

    ldr r0, =str_line3
    mov r1, #56
    mov r2, #276
    ldr r3, =0x80eb80eb
    mov r4, #2
    bl draw_str

    ldr r0, =str_line4
    mov r1, #56
    mov r2, #312
    ldr r3, =0x10aaa6aa     @ Cyan
    mov r4, #2
    bl draw_str

    @ COL : 0xXXXXXXXX
    ldr r0, =str_col
    mov r1, #56
    mov r2, #356
    ldr r3, =0x80eb80eb
    mov r4, #2
    bl draw_str
    mov r0, r8
    mov r1, #184
    mov r2, #356
    ldr r3, =0x92d210d2
    bl draw_hex32

    @ ALP : 0xXXXXXXXX
    ldr r0, =str_alp
    mov r1, #56
    mov r2, #392
    ldr r3, =0x80eb80eb
    mov r4, #2
    bl draw_str
    mov r0, r9
    mov r1, #184
    mov r2, #392
    ldr r3, =0x92d210d2
    bl draw_hex32

    @ 7. Blink green SD card LED forever as live heartbeat
    ldr r4, =0x04282020
    ldr r5, =0x02000200
    ldr r6, =0x02000000
    ldr r7, =0x01800000
led_loop:
    str r5, [r4]
    dsb sy
    mov r2, r7
led_d1:
    subs r2, r2, #1
    bne led_d1
    str r6, [r4]
    dsb sy
    mov r2, r7
led_d2:
    subs r2, r2, #1
    bne led_d2
    b led_loop

core1_park:
    cpsid aif
core1_wfe:
    wfe
    b core1_wfe

@ draw_rect(r0=x_even, r1=y, r2=w_even, r3=h, r4=yuyv_color) using r8=col_buf
draw_rect:
    push {r4-r7, lr}
    lsr r2, r2, #1          @ width in YUYV u32 words
    lsl r0, r0, #1          @ x byte offset
    ldr r5, =0x5a0
dr_row:
    mul r6, r1, r5
    add r6, r8, r6
    add r6, r6, r0
    mov r7, r2
dr_col:
    str r4, [r6], #4
    subs r7, r7, #1
    bne dr_col
    add r1, r1, #1
    subs r3, r3, #1
    bne dr_row
    pop {r4-r7, pc}

@ draw_str(r0=cstr, r1=x_even, r2=y, r3=yuyv_color, r4=scale_2_or_4)
draw_str:
    push {r4-r7, r10, r11, lr}
    mov r5, r0              @ str ptr
    mov r6, r1              @ cur x
    mov r7, r2              @ y
    mov r10, r3             @ color
    mov r11, r4             @ scale (2 or 4)
ds_loop:
    ldrb r0, [r5], #1
    cmp r0, #0
    beq ds_done
    mov r1, r6
    mov r2, r7
    mov r3, r10
    mov r4, r11
    bl draw_char
    lsl r0, r11, #3         @ advance x by 8 * scale
    add r6, r6, r0
    b ds_loop
ds_done:
    pop {r4-r7, r10, r11, pc}

@ draw_char(r0=ascii, r1=x_even, r2=y, r3=color, r4=scale_2_or_4)
draw_char:
    push {r0-r7, r10-r12, lr}
    cmp r0, #0x61
    blt dc_upper
    cmp r0, #0x7a
    suble r0, r0, #0x20     @ lowercase -> uppercase
dc_upper:
    sub r0, r0, #0x20
    cmp r0, #64
    movhs r0, #0
    ldr r5, =font_table
    add r5, r5, r0, lsl #3  @ glyph ptr (8 bytes)
    mov r6, #0              @ gy = 0..7
    mov r10, r2             @ cur screen y
    mov r11, r4             @ scale_x (2 or 4)
    cmp r4, #2
    moveq r12, #3           @ scale_y = 3 when scale_x = 2, else 4
    movne r12, #4
dc_gy:
    ldrb r7, [r5, r6]       @ glyph row bits
    mov r0, #0              @ gx = 0..7
dc_gx:
    tst r7, #0x80
    beq dc_skip
    push {r0-r7}
    mul r2, r0, r11
    add r0, r1, r2          @ r0 = px
    mov r1, r10             @ r1 = py
    mov r2, r11             @ r2 = scale_x
    mov r4, r3              @ r4 = color
    mov r3, r12             @ r3 = scale_y
    bl draw_rect
    pop {r0-r7}
dc_skip:
    lsl r7, r7, #1
    add r0, r0, #1
    cmp r0, #8
    blo dc_gx
    add r10, r10, r12
    add r6, r6, #1
    cmp r6, #8
    blo dc_gy
    pop {r0-r7, r10-r12, pc}

@ draw_hex32(r0=val, r1=x_even, r2=y, r3=color) at scale 2x3
draw_hex32:
    push {r4-r7, r10, lr}
    mov r5, r0              @ val
    mov r6, r1              @ x
    mov r7, r2              @ y
    mov r10, r3             @ color
    mov r4, #28             @ shift = 28..0 step -4
dh_loop:
    lsr r0, r5, r4
    and r0, r0, #0xf
    cmp r0, #10
    addlo r0, r0, #0x30     @ '0'..'9'
    addhs r0, r0, #0x37     @ 'A'..'F'
    mov r1, r6
    mov r2, r7
    mov r3, r10
    push {r4}
    mov r4, #2
    bl draw_char
    pop {r4}
    add r6, r6, #16
    subs r4, r4, #4
    bge dh_loop
    pop {r4-r7, r10, pc}

    .align 4
color_bars:
    .word 0x80eb80eb        @ White
    .word 0x92d210d2        @ Yellow
    .word 0x10aaa6aa        @ Cyan
    .word 0x22913691        @ Green
    .word 0xde6aca6a        @ Magenta
    .word 0xf0515a51        @ Red
    .word 0x6e29f029        @ Blue
    .word 0x80108010        @ Black

str_title: .asciz "NIKON Z30 SAPP MODE"
str_line1: .asciz "BARE-METAL BOOT OK!"
str_line2: .asciz "KEY : PLAY + I + DELETE"
str_line3: .asciz "LOAD: 0X40100000"
str_line4: .asciz "DISP: 0X20144000 720X480"
str_col:   .asciz "COL : 0X"
str_alp:   .asciz "ALP : 0X"
    .align 4
    .ltorg
    .align 4
font_table:
""")
    return "".join(lines)


def main():
    ks = Ks(KS_ARCH_ARM, KS_MODE_ARM | KS_MODE_LITTLE_ENDIAN)

    # 1. Assemble resident block at RESIDENT_ADDR (0xCD800000)
    res_asm = build_resident_asm()
    res_code, _ = ks.asm(res_asm, RESIDENT_ADDR)
    res_bytes = bytes(res_code)
    # Pad resident code to 4-byte boundary so font_table is right at the end
    if len(res_bytes) % 4:
        res_bytes += b"\x00" * (4 - len(res_bytes) % 4)
    # Append 512-byte font table right where `font_table:` label sits
    resident = res_bytes + build_font_table()
    if len(resident) % 4:
        resident += b"\x00" * (4 - len(resident) % 4)

    # 2. Assemble tiny stage-0 loader at LOAD_ADDR (0x40100000)
    #    Core 1 -> jump to stock EG 0x10020000
    #    Core 0 -> copy resident block to 0xCD800000 and jump there
    stage0_asm = f"""
start:
    mrc p15, 0, r0, c0, c0, 5
    ands r0, r0, #0xf
    bne core1_eg

    adr r0, resident_blob
    ldr r1, =0x{RESIDENT_ADDR:08x}
    ldr r2, =0x{len(resident):08x}
copy_res:
    ldr r3, [r0], #4
    str r3, [r1]
    mcr p15, 0, r1, c7, c10, 1   @ DCCMVAC: ensure DRAM has the bytes even if D-cache is on
    add r1, r1, #4
    subs r2, r2, #4
    bne copy_res

    mov r0, #0
    mcr p15, 0, r0, c7, c5, 0    @ ICIALLU
    dsb sy
    isb sy
    ldr pc, =0x{RESIDENT_ADDR:08x}

core1_eg:
    ldr pc, =0x10020000

    .ltorg
    .align 4
resident_blob:
"""
    s0_code, _ = ks.asm(stage0_asm, LOAD_ADDR)
    s0_bytes = bytes(s0_code)
    if len(s0_bytes) % 4:
        s0_bytes += b"\x00" * (4 - len(s0_bytes) % 4)

    payload = s0_bytes + resident
    if len(payload) % 16:
        payload += b"\x00" * (16 - len(payload) % 16)

    trailer = b"SAPP" + struct.pack("<IBB", LOAD_ADDR, DEVICE_ID, MODEL_ID) + b"\x00" * 6
    assert len(trailer) == 16

    sapp = payload + trailer
    out = pathlib.Path("SAPP.BIN")
    out.write_bytes(sapp)
    print(f"Built {out} ({len(sapp)} bytes): stage0={len(s0_bytes)}B, resident={len(resident)}B, trailer=16B")
    print(f"Trailer: {trailer.hex()}")


if __name__ == "__main__":
    main()
