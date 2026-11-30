#!/usr/bin/env python3
"""
Pure bare-metal SAPP.BIN for Nikon Z30 driven by exact live hardware capture
(build/z30-hw-capture/LCDDUMP.BIN):
  1. Parks Core 1 (MPIDR & 0xF != 0)
  2. Applies live CRG display clocks (0x04281028..0x04281068)
  3. Initializes SyncGen ch 10 (0x20060000 / 0x20063290..0x200632F8)
  4. Configures 16-bit RGB + sync pinmux (0x04282008/0x0C/0x10)
  5. Draws 720x480 YUYV422 8-color bars + white text banner into 0x40200000 / 0x40300000
  6. Replays ALL live DISP1 registers (0x20144000, 0x20145000 RGB output, 0x20146000 overlay)
  7. Pulses LCD_RST (0x0428201C bit 3) and sends the COMPLETE 36-word 9-bit SPI init
     (brightness level 10 = max) from LCDDUMP.BIN on both SCLK/MOSI orientations
  8. Blinks green SD card LED (0x04282020 bit 9) continuously.
"""

import struct
from pathlib import Path
from keystone import Ks, KS_ARCH_ARM, KS_MODE_ARM

LOAD_ADDR = 0x40100000
DEVICE_ID = 3
MODEL_ID  = 10

FB_COL = 0x40200000
FB_ALP = 0x40300000

# Minimal 8x8 ASCII bitmap font (only characters we render: space, !, -, 0-9, A-Z, x)
FONT_8X8 = {
    ' ': [0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00],
    '!': [0x18,0x3c,0x3c,0x18,0x18,0x00,0x18,0x00],
    '-': [0x00,0x00,0x00,0x7e,0x00,0x00,0x00,0x00],
    '0': [0x3c,0x66,0x6e,0x76,0x66,0x66,0x3c,0x00],
    '1': [0x18,0x38,0x18,0x18,0x18,0x18,0x7e,0x00],
    '2': [0x3c,0x66,0x06,0x1c,0x30,0x60,0x7e,0x00],
    '3': [0x3c,0x66,0x06,0x1c,0x06,0x66,0x3c,0x00],
    '4': [0x0c,0x1c,0x3c,0x6c,0x7e,0x0c,0x0c,0x00],
    '7': [0x7e,0x06,0x0c,0x18,0x30,0x30,0x30,0x00],
    '8': [0x3c,0x66,0x66,0x3c,0x66,0x66,0x3c,0x00],
    'A': [0x18,0x3c,0x66,0x66,0x7e,0x66,0x66,0x00],
    'B': [0x7c,0x66,0x66,0x7c,0x66,0x66,0x7c,0x00],
    'D': [0x78,0x6c,0x66,0x66,0x66,0x6c,0x78,0x00],
    'E': [0x7e,0x60,0x60,0x78,0x60,0x60,0x7e,0x00],
    'I': [0x3c,0x18,0x18,0x18,0x18,0x18,0x3c,0x00],
    'K': [0x66,0x6c,0x78,0x70,0x78,0x6c,0x66,0x00],
    'L': [0x60,0x60,0x60,0x60,0x60,0x60,0x7e,0x00],
    'M': [0x63,0x77,0x7f,0x6b,0x63,0x63,0x63,0x00],
    'N': [0x66,0x76,0x7e,0x7e,0x6e,0x66,0x66,0x00],
    'O': [0x3c,0x66,0x66,0x66,0x66,0x66,0x3c,0x00],
    'P': [0x7c,0x66,0x66,0x7c,0x60,0x60,0x60,0x00],
    'R': [0x7c,0x66,0x66,0x7c,0x6c,0x66,0x66,0x00],
    'S': [0x3c,0x66,0x60,0x3c,0x06,0x66,0x3c,0x00],
    'T': [0x7e,0x18,0x18,0x18,0x18,0x18,0x18,0x00],
    'Z': [0x7e,0x06,0x0c,0x18,0x30,0x60,0x7e,0x00],
    'x': [0x00,0x00,0x66,0x3c,0x18,0x3c,0x66,0x00],
}


def load_dump_tables():
    b = Path("build/z30-hw-capture/LCDDUMP.BIN").read_bytes()
    def u32(o): return int.from_bytes(b[o:o+4], "little")
    def u16(o): return int.from_bytes(b[o:o+2], "little")

    reg_writes = []

    # 1. System bus + CRG reset release + AXI fabric (0x20010/12/13/15000) + PWM global enable
    #    Verbatim from z30-qemu (build/z30-disp-bridge.txt & build/z30-axi-fabric.txt)
    reg_writes.append((0x04264000, 0x00000021))
    reg_writes.append((0x04264020, 0x153B0803))
    reg_writes.append((0x04281058, 0x00000000))
    reg_writes.append((0x0428105C, 0x00000000))
    axi_path = Path("build/z30-axi-fabric.txt")
    if axi_path.exists():
        for ln in axi_path.read_text().splitlines():
            p = ln.split()
            if len(p) >= 5 and p[0] == "Z30_MMIO" and p[1] == "W":
                a = int(p[2], 16)
                v = int(p[4].split("=")[1], 16)
                reg_writes.append((a, v))
    reg_writes.append((0x2C010000, 0x00000001))
    reg_writes.append((0x2C010000, 0x00000000))
    reg_writes.append((0x2C010004, 0x00000001))
    #    EXACT live Z30 PERSEL (0x04280030/34/38/44) + COMPLETE 12-bank GPIO (0x00..0x2C:
    #    DATA, DIR, MUX, PULL, +0x400) verbatim from live LCDDUMP.BIN + 0x100539CC!
    reg_writes.append((0x04280030, 0x00000410))
    reg_writes.append((0x04280034, 0x50000000))
    reg_writes.append((0x04280038, 0x00620000))
    reg_writes.append((0x04280044, 0x00000040))
    gpio_400 = {
        0x00: 0x0018, 0x04: 0x8000, 0x08: 0x0003, 0x0c: 0x0000,
        0x10: 0x0123, 0x14: 0x0001, 0x18: 0x0060, 0x1c: 0x0200,
        0x20: 0x0000, 0x24: 0x0200, 0x28: 0x001c, 0x2c: 0x03b0,
    }
    for bank in range(0, 0x30, 4):
        d  = u32(0x0440 + bank) & 0xFFFF
        dr = u32(0x0440 + 0x100 + bank) & 0xFFFF
        mx = u32(0x0440 + 0x200 + bank) & 0xFFFF
        pl = u32(0x0440 + 0x300 + bank) & 0xFFFF
        # Write DATA with full 0xFFFF0000 mask, then DIR, MUX, +0x400, PULL (exact 0x100539E0 order!)
        reg_writes.append((0x04282000 + bank, 0xFFFF0000 | d))
        reg_writes.append((0x04282100 + bank, dr))
        reg_writes.append((0x04282200 + bank, mx))
        reg_writes.append((0x04282400 + bank, gpio_400[bank]))
        reg_writes.append((0x04282300 + bank, pl))
    #    EXACT live Z30 DISPEX.BIN values (replaces old Z5 values & releases 0x04280078/0x04280084!)
    reg_writes.append((0x04280024, 0x00000001))
    reg_writes.append((0x04280064, 0x00000312))
    reg_writes.append((0x0428006C, 0x00000000))
    reg_writes.append((0x04280078, 0x00000000))
    reg_writes.append((0x0428007C, 0x00B1C000))
    reg_writes.append((0x04280080, 0x00F0C1C0))
    reg_writes.append((0x04280084, 0x11FFFFC3))
    reg_writes.append((0x04280088, 0x000000EE))
    #    0x04281038..0x0428104C are CLKSTOP status regs (0 = running, 1 = stopped).
    #    Enable clocks by writing (~v) to the CLEAR-STOP regs 0x04281238..0x0428124C!
    for r in (0x2c, 0x34, 0x60, 0x68):
        v = u32(0x0340 + r)
        if v:
            reg_writes.append((0x04281000 + r, v))
    for r in range(0x38, 0x50, 4):
        v = u32(0x0340 + r)
        en_mask = (~v) & 0xFFFFFFFF
        if en_mask:
            reg_writes.append((0x04281200 + r, en_mask))

    # 2. Exact SyncGen clock gate (0x04287000/08 from 0x101229E0) + ch 10 reset/program/release/start
    #    Verbatim from z30-qemu (build/z30-crg-syncgen-disp.txt)!
    reg_writes.append((0x04287000, 0x00003100))
    reg_writes.append((0x04287000, 0x00003110))
    reg_writes.append((0x04287008, 0x00000001))
    reg_writes.append((0x20060034, 0x00000101))
    reg_writes.append((0x20060034, 0x00000119))
    reg_writes.append((0x20060000, 0x00000000))
    reg_writes.append((0x20060008, 0x00000800))  # hold SyncGen ch 10 in reset
    for r in range(0, 0x100, 4):
        v = u32(0x0840 + r)
        if v and r not in (0x00, 0x04, 0x08, 0x0c, 0x10, 0x18, 0x20, 0x24, 0x34):
            reg_writes.append((0x20060000 + r, v))
    reg_writes.append((0x20063290, 0x0323029b))
    reg_writes.append((0x20063294, 0x00000705))
    reg_writes.append((0x20063298, 0x0000ffff))
    reg_writes.append((0x2006329c, 0x029b0000))
    reg_writes.append((0x200632a0, 0x00000000))
    reg_writes.append((0x200632a4, 0x00000004))
    reg_writes.append((0x200632a8, 0x00000000))
    reg_writes.append((0x200632ac, 0x00011002))
    reg_writes.append((0x200632b0, 0x00000001))
    reg_writes.append((0x2006009c, 0x00000003))
    reg_writes.append((0x20060004, 0x00000000))
    reg_writes.append((0x2006000c, 0x00000800))  # release SyncGen ch 10 reset
    reg_writes.append((0x200632b0, 0x00000001))
    reg_writes.append((0x20060010, 0x00000000))
    reg_writes.append((0x20060018, 0x00000000))
    reg_writes.append((0x20060020, 0x00000400))  # start SyncGen ch 10!
    reg_writes.append((0x200632d0, 0x00000400))
    reg_writes.append((0x200632d4, 0x00000001))
    reg_writes.append((0x200632f8, 0x00000004))
    reg_writes.append((0x20060020, 0x00000503))
    reg_writes.append((0x20060024, 0x00000503))

    # 3. DISP1 route & block reset (verbatim from stock 0x1028848C -> 0x10288E36 -> 0x10288120!)
    #    Assert reset=1 on all 6 DISP1/global blocks, set 0x20145100=1 WHILE in reset,
    #    then release reset=0 on all 6 including 0x2014E000!
    reg_writes.append((0x20144000, 0x00000001))
    reg_writes.append((0x20146000, 0x00000001))
    reg_writes.append((0x20147000, 0x00000001))
    reg_writes.append((0x20145000, 0x00000001))
    reg_writes.append((0x2014D100, 0x00000001))
    reg_writes.append((0x2014E000, 0x00000001))
    reg_writes.append((0x20141100, 0x00000002))
    reg_writes.append((0x20145100, 0x00000001))
    reg_writes.append((0x20144000, 0x00000000))
    reg_writes.append((0x20146000, 0x00000000))
    reg_writes.append((0x20147000, 0x00000000))
    reg_writes.append((0x20145000, 0x00000000))
    reg_writes.append((0x2014E000, 0x00000000))
    reg_writes.append((0x2014D100, 0x00000000))

    # 4. DISP1 0x20144000, 0x20145000 (RGB output), 0x20146000 (overlay)
    #    Skip framebuffer address regs (patched at runtime with DMA alias offset)
    #    and trigger/enable regs (written last).
    fb_regs = {0x20144210, 0x20144220, 0x20146440, 0x201464c0}
    triggers = {0x20144100, 0x20145100, 0x20145200, 0x20146100, 0x20145300}
    for idx, base_va in enumerate([0x20144000, 0x20145000, 0x20146000]):
        bo = 0x09C0 + idx * 0x700
        for r in range(0, 0x700, 4):
            va = base_va + r
            v = u32(bo + r)
            if v and va not in triggers and va not in fb_regs:
                reg_writes.append((va, v))

    # 4. Complete 9-bit SPI sequence from EG 0x1029fe40 with level 10 (max brightness)
    off = 0x0040
    lvl = 10
    def s16(r): return u16(off + r)
    spi_pre = [
        0x0b0, 0x104,
        0x090, s16(0x20 + lvl*4),
        0x091, s16(0x4c + lvl*4), s16(0x78 + lvl*4), s16(0xa4 + lvl*4), s16(0xd0 + lvl*4),
        0x092, s16(0xfc + lvl*4), s16(0x128 + lvl*4), 0x100, 0x1a2, 0x120,
        0x093, s16(0x160 + lvl*4), s16(0x18c), s16(0x190), s16(0x194),
        0x094, 0x1c4, 0x180, s16(0x198), s16(0x19c),
        0x095, s16(0x1a0), s16(0x1a4), s16(0x1a8), s16(0x1ac), s16(0x1b0),
        0x0d9, s16(0x1b4 + lvl*4), s16(0x1e0 + lvl*4), s16(0x20c + lvl*4), s16(0x238 + lvl*4),
        0x036, 0x100,
        0x029,
        0x011,
    ]
    spi_post = [
        0x0c4, 0x130, s16(0x268),
        0x0b0, 0x103,
    ]
    return reg_writes, spi_pre, spi_post


def build_exmcu_frame(ch, wire_q, payload):
    """Build a 256-byte EXMCUSRV SPI0 wire frame (128 x u16 LE)."""
    buf = bytearray(256)
    buf[0] = ch & 0xFF
    buf[1] = wire_q & 0xFF
    buf[2] = len(payload) & 0xFF
    buf[3] = (len(payload) >> 8) & 0xFF
    buf[8 : 8 + len(payload)] = payload
    buf[0xFC] = 1  # total_frags (word 126 low byte, exact z30-qemu 0101,e200!)
    buf[0xFD] = 1  # frag_index  (word 126 high byte)
    chk = sum(buf[:0xFF]) & 0xFF
    buf[0xFF] = (0xFF - chk) & 0xFF
    return [int.from_bytes(buf[i : i + 2], "little") for i in range(0, 256, 2)]


def emit_asm(reg_writes, spi_pre, spi_post):
    # Pack reg_writes as (addr, val) pairs terminated by 0
    reg_words = []
    for a, v in reg_writes:
        reg_words.append(f"    .word 0x{a:08x}, 0x{v:08x}")
    reg_words.append("    .word 0x00000000, 0x00000000")

    pre_str  = ", ".join(f"0x{w:03x}" for w in spi_pre)
    post_str = ", ".join(f"0x{w:03x}" for w in spi_post)

    # Complete ExMCU cold-boot sequence captured verbatim from z30-qemu devices.log (L31..L138):
    #   Frame 1 (L31):  CH 0x01 seq=1 cmd=0x01 (Boot Hello with "01.20.a0" & "Z 30", 28 B)
    #   Frame 2 (L83):  CH 0x02 seq=2 cmd=0x02 (Body/Power init, 124 B)
    #   Frame 3 (L102): CH 0x11 seq=1 cmd=0x03 (System/Power init 03 00 00 00 01 00 00 00, 8 B)
    #   Frame 4 (L120): CH 0x07 seq=2 cmd=0x05 (05 00 00 00 16 00 00 00 00 00, 10 B)
    #   Frame 5 (L129): CH 0x01 seq=2 cmd=0x08 (Power Mode = 0x09, 5 B)
    #   Frame 6 (L138): CH 0x01 seq=3 cmd=0x0A (Power/LCD Rail ON = 01 0a 0a 01, 8 B)
    p_hello = bytearray(0x1C)
    p_hello[0:4] = bytes([0x01, 0x02, 0x00, 0x00])
    p_hello[4:12] = b"01.20.a0"
    p_hello[16:20] = b"Z 30"
    p_hello[24] = 0x6D
    p_ch2 = bytearray(0x7C)
    p_ch2[0] = 0x02
    mcu_f1 = build_exmcu_frame(0x01, 1, p_hello)
    mcu_f2 = build_exmcu_frame(0x02, 2, p_ch2)
    mcu_f3 = build_exmcu_frame(0x11, 2, bytes([0x03, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00]))
    p_ch10 = bytearray(151)
    p_ch10[0:17] = bytes.fromhex("01000000000005011200010000000000a1")
    mcu_f3b = build_exmcu_frame(0x0A, 2, p_ch10)
    mcu_f4 = build_exmcu_frame(0x07, 2, bytes([0x05, 0x00, 0x00, 0x00, 0x16, 0x00, 0x00, 0x00, 0x00, 0x00]))
    mcu_f5 = build_exmcu_frame(0x01, 2, bytes([0x08, 0x00, 0x00, 0x00, 0x09]))
    mcu_f6 = build_exmcu_frame(0x01, 3, bytes([0x0A, 0x00, 0x00, 0x00, 0x01, 0x0A, 0x0A, 0x01]))
    mcu_f1_str = ", ".join(f"0x{w:04x}" for w in mcu_f1)
    mcu_f2_str = ", ".join(f"0x{w:04x}" for w in mcu_f2)
    mcu_f3_str = ", ".join(f"0x{w:04x}" for w in mcu_f3)
    mcu_f3b_str = ", ".join(f"0x{w:04x}" for w in mcu_f3b)
    mcu_f4_str = ", ".join(f"0x{w:04x}" for w in mcu_f4)
    mcu_f5_str = ", ".join(f"0x{w:04x}" for w in mcu_f5)
    mcu_f6_str = ", ".join(f"0x{w:04x}" for w in mcu_f6)

    # Pre-render 2 lines of text bitmaps as a small 1-bit bitmap? Even simpler:
    # draw a clean centered dark box with white border + 2 lines of 8x8 chars!
    line1 = "NIKON Z30 SAPP BARE-METAL"
    line2 = "720x480 DISP1 OK!"
    chars_used = sorted(set(line1 + line2))
    char_idx = {ch: i for i, ch in enumerate(chars_used)}
    font_bytes = []
    for ch in chars_used:
        font_bytes.extend(FONT_8X8[ch])
    l1_indices = [char_idx[ch] for ch in line1]
    l2_indices = [char_idx[ch] for ch in line2]

    asm = r"""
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
    cpsid   if
    ldr     sp, =0x40110000

    /* 0a. Enable 48 MHz Generic Timer (CNTPCT) via 0x04266000 |= 3 (proven on EXPEED6 Z5!) */
    ldr     r0, =0x04266000
    ldr     r1, [r0]
    orr     r1, r1, #3
    str     r1, [r0]
    dsb
    isb

    /* 0a2. Skip 0x20016000 DRAM remapper (proven to hang AXI bus even from Boot SRAM) */

    /* 0b. DRAM DMA alias probe (cache-safe: clean r0, invalidate r1 before reading!)
     *     Result in r11: 0x40000000 (alias8), 0x80000000 (aliasC), or 0 (none)
     */
    mov     r11, #0
    ldr     r0, =0x40180000
    ldr     r1, =0x80180000
    ldr     r2, =0x5a5a1234
    str     r2, [r0]
    mcr     p15, 0, r0, c7, c10, 1
    mcr     p15, 0, r1, c7, c6, 1
    dsb
    ldr     r3, [r1]
    cmp     r3, r2
    bne     probe_alias_c
    ldr     r2, =0xa5a5ed0b
    str     r2, [r0]
    mcr     p15, 0, r0, c7, c10, 1
    mcr     p15, 0, r1, c7, c6, 1
    dsb
    ldr     r3, [r1]
    cmp     r3, r2
    ldreq   r11, =0x40000000
    beq     probe_alias_done
probe_alias_c:
    ldr     r1, =0xc0180000
    ldr     r2, =0x5a5a1234
    str     r2, [r0]
    mcr     p15, 0, r0, c7, c10, 1
    mcr     p15, 0, r1, c7, c6, 1
    dsb
    ldr     r3, [r1]
    cmp     r3, r2
    bne     probe_alias_done
    ldr     r2, =0xa5a5ed0b
    str     r2, [r0]
    mcr     p15, 0, r0, c7, c10, 1
    mcr     p15, 0, r1, c7, c6, 1
    dsb
    ldr     r3, [r1]
    cmp     r3, r2
    ldreq   r11, =0x80000000
probe_alias_done:

    /* 1. Draw 720x480 YUYV422 8-color bars into 0x40200000 + alpha 0xFF into 0x40300000 */
    ldr     r5, =0x40200000
    mov     r6, #480
row_loop:
    ldr     r7, =color_bars
    mov     r8, #8
bar_loop:
    ldr     r0, [r7], #4
    mov     r9, #45
px_loop:
    str     r0, [r5], #4
    subs    r9, r9, #1
    bne     px_loop
    subs    r8, r8, #1
    bne     bar_loop
    subs    r6, r6, #1
    bne     row_loop

    /* Draw dark center banner box: x=48..671 (624px), y=180..299 (120px) */
    mov     r6, #180
box_y:
    ldr     r5, =0x40200000
    ldr     r0, =1440
    mul     r1, r6, r0
    add     r5, r5, r1
    add     r5, r5, #(48 * 2)
    ldr     r0, =0x80188018     /* dark gray Y=24, U=128, V=128 */
    mov     r7, #(624 / 2)
box_x:
    str     r0, [r5], #4
    subs    r7, r7, #1
    bne     box_x
    add     r6, r6, #1
    cmp     r6, #300
    blo     box_y

    /* Draw Line 1 (25 chars * 24px = 600px, x=60, y=200, scale=3) */
    ldr     r0, =str_line1
    mov     r1, #__LEN_L1__
    mov     r2, #60
    mov     r3, #200
    bl      draw_text_3x

    /* Draw Line 2 (17 chars * 24px = 408px, x=156, y=250, scale=3) */
    ldr     r0, =str_line2
    mov     r1, #__LEN_L2__
    mov     r2, #156
    mov     r3, #250
    bl      draw_text_3x

    /* Fill alpha buffer 0x40300000 with 0xFF (opaque) */
    ldr     r5, =0x40300000
    ldr     r6, =(720 * 480 / 4)
    mvn     r0, #0
alpha_loop:
    str     r0, [r5], #4
    subs    r6, r6, #1
    bne     alpha_loop

    /* Clean D-cache over FB_COL + FB_ALP (0x40200000..0x40360000) so DISP1 DMA sees all pixels */
    ldr     r0, =0x40200000
    ldr     r1, =0x40360000
dc_clean_loop:
    mcr     p15, 0, r0, c7, c10, 1
    add     r0, r0, #64
    cmp     r0, r1
    blo     dc_clean_loop
    dsb

    /* 2. Configure EPCR/PERSEL (0x04280030..0x04280044, exact from EG 0x100539cc!)
     *    and 16-bit RGB + Sync + SPI9 Pinmux (0x04282008/0x0C/0x10) including +0x300/+0x400 drive/pull!
     */
    ldr     r4, =0x04280000
    ldr     r0, =0x00000410
    str     r0, [r4, #0x30]
    ldr     r0, [r4, #0x34]
    bic     r0, r0, #0xf0000000
    orr     r0, r0, #0x50000000
    str     r0, [r4, #0x34]
    ldr     r0, [r4, #0x38]
    bic     r0, r0, #0x00f00000
    bic     r0, r0, #0x00030000
    orr     r0, r0, #0x00600000
    orr     r0, r0, #0x00020000
    str     r0, [r4, #0x38]
    ldr     r0, [r4, #0x44]
    bic     r0, r0, #0x000000c0
    orr     r0, r0, #0x00000040
    str     r0, [r4, #0x44]

    ldr     r4, =0x04282000

    /* Bank 0x08: RGB [7:0] (bits 8..15) */
    ldr     r1, =0xff00
    ldr     r0, [r4, #0x108]
    orr     r0, r0, r1
    str     r0, [r4, #0x108]
    ldr     r0, =0xff000000
    str     r0, [r4, #0x008]
    ldr     r0, [r4, #0x208]
    orr     r0, r0, r1
    str     r0, [r4, #0x208]
    ldr     r0, [r4, #0x408]
    bic     r0, r0, r1
    str     r0, [r4, #0x408]
    ldr     r0, [r4, #0x308]
    orr     r0, r0, r1
    str     r0, [r4, #0x308]

    /* Bank 0x0C: RGB [15:8] (bits 0..7) */
    ldr     r1, =0x00ff
    ldr     r0, [r4, #0x10c]
    orr     r0, r0, r1
    str     r0, [r4, #0x10c]
    ldr     r0, =0x00ff0000
    str     r0, [r4, #0x00c]
    ldr     r0, [r4, #0x20c]
    orr     r0, r0, r1
    str     r0, [r4, #0x20c]
    ldr     r0, [r4, #0x40c]
    bic     r0, r0, r1
    str     r0, [r4, #0x40c]
    ldr     r0, [r4, #0x30c]
    orr     r0, r0, r1
    str     r0, [r4, #0x30c]

    /* Bank 0x10: Sync/CLK (0,1,3) + SIO9 CLK/MOSI (5,7) + SIO9 CS (8, GPIO HIGH) */
    ldr     r0, [r4, #0x110]
    ldr     r1, =0x01ab
    orr     r0, r0, r1
    bic     r0, r0, #0x0040
    str     r0, [r4, #0x110]
    ldr     r0, =0x01ab0100
    str     r0, [r4, #0x010]
    ldr     r0, [r4, #0x210]
    ldr     r1, =0x00ab
    orr     r0, r0, r1
    ldr     r1, =0x0140
    bic     r0, r0, r1
    str     r0, [r4, #0x210]
    ldr     r0, [r4, #0x410]
    ldr     r1, =0x0123
    orr     r0, r0, r1
    ldr     r1, =0x00c8
    bic     r0, r0, r1
    str     r0, [r4, #0x410]
    ldr     r0, [r4, #0x310]
    ldr     r1, =0x01eb
    orr     r0, r0, r1
    str     r0, [r4, #0x310]

    /* 3. Exact Z30 early PLL power-up (0x1002D700 + 0x100538AE..0x100538E2) +
     *    clock-tree + 0x04287000 clock-switch commits before locking PLL8 and replaying DISP1!
     */
    ldr     r5, =0x04281000
    ldr     r4, =0x04280000

    /* 3a. Stock 0x1002D700: power up PLL on 0x0428102C (M=0x163) & 0x04281028 b10/b11 */
    ldr     r0, [r5, #0x2c]
    ldr     r1, =0x01ff0000
    bic     r0, r0, r1
    ldr     r1, =0x01630000
    orr     r0, r0, r1
    bic     r0, r0, #1
    str     r0, [r5, #0x2c]
    ldr     r0, [r5, #0x28]
    bic     r0, r0, #0x400
    str     r0, [r5, #0x28]
    ldr     r0, =1000
    bl      delay_us
    ldr     r0, [r5, #0x2c]
    bic     r0, r0, #2
    str     r0, [r5, #0x2c]
    ldr     r0, [r5, #0x28]
    bic     r0, r0, #0x800
    str     r0, [r5, #0x28]
    ldr     r0, [r5, #0x2c]
    bic     r0, r0, #0x70
    str     r0, [r5, #0x2c]
    ldr     r0, =200
    bl      delay_us

    /* 3b. Stock 0x100538AE..0x100538E2 + ROM PLL table 0x11F88910..0x11F88960:
     *     Power up PLL[0] (b2,3), PLL[1] (b5,1), PLL[3] (b6,7) on 0x04281028!
     *     (Matches live LCDDUMP.BIN 0x04281028 = 0x31004110!)
     */
    ldr     r0, [r5, #0x28]
    ldr     r1, =0xfffcfffd     /* clear b1, b16, b17 */
    and     r0, r0, r1
    str     r0, [r5, #0x28]
    ldr     r0, [r5, #0x28]
    bic     r0, r0, #0x04       /* PLL[0] PD (b2) */
    str     r0, [r5, #0x28]
    ldr     r0, =200
    bl      delay_us
    ldr     r0, [r5, #0x28]
    bic     r0, r0, #0x08       /* PLL[0] RST (b3) */
    str     r0, [r5, #0x28]
    ldr     r0, =200
    bl      delay_us
    /* PLL[1]: clear b5 (0x20) -> 1ms -> clear b1 (0x02) */
    ldr     r0, [r5, #0x28]
    bic     r0, r0, #0x20
    str     r0, [r5, #0x28]
    ldr     r0, =1000
    bl      delay_us
    ldr     r0, [r5, #0x28]
    bic     r0, r0, #0x02
    str     r0, [r5, #0x28]
    /* PLL[3]: clear b6 (0x40) -> 1ms -> clear b7 (0x80) */
    ldr     r0, [r5, #0x28]
    bic     r0, r0, #0x40
    str     r0, [r5, #0x28]
    ldr     r0, =1000
    bl      delay_us
    ldr     r0, [r5, #0x28]
    bic     r0, r0, #0x80
    str     r0, [r5, #0x28]
    ldr     r0, =200
    bl      delay_us

    ldr     r0, =0x00508880
    str     r0, [r5, #0x00]
    ldr     r0, =0x80808888
    str     r0, [r5, #0x04]
    ldr     r0, =0x80300000
    str     r0, [r5, #0x08]
    ldr     r0, =0x00008008
    str     r0, [r5, #0x0c]
    ldr     r0, =0xb0100010
    str     r0, [r5, #0x10]
    ldr     r0, =0x00980009
    str     r0, [r5, #0x14]
    mov     r0, #1
    str     r0, [r5, #0x24]
    /* Commit live DISPEX.BIN 0x04280078..0x04280088 BEFORE clk_commit! */
    mov     r0, #0
    str     r0, [r4, #0x78]
    ldr     r0, =0x00b1c000
    str     r0, [r4, #0x7c]
    ldr     r0, =0x00f0c1c0
    str     r0, [r4, #0x80]
    ldr     r0, =0x11ffffc3
    str     r0, [r4, #0x84]
    ldr     r0, =0x000000ee
    str     r0, [r4, #0x88]

    /* Commit clock-switch modes 0, 1, 3 via 0x04287000; r6 = 0 if all 3 ACKed */
    mov     r6, #0
    mov     r0, #0
    bl      clk_commit
    orr     r6, r6, r0
    mov     r0, #1
    bl      clk_commit
    orr     r6, r6, r0
    mov     r0, #3
    bl      clk_commit
    orr     r6, r6, r0

    /* Release CRG soft-resets (0x04281058 = 0, 0x0428105C = 0x00800000 -> 0) */
    mov     r0, #0
    str     r0, [r5, #0x58]
    ldr     r0, =0x00800000
    str     r0, [r5, #0x5c]
    mov     r0, #0
    str     r0, [r5, #0x5c]

    /* Apply live Z30 LCDDUMP.BIN display clock dividers WITH 0x8 nibble write-enable strobes!
     * (Proven by pc=0x101ff5d8: 0x04281010 = 0xBA100010 -> reads back 0x32000000!)
     */
    ldr     r0, =0x00900000     /* -> 0x00100000 */
    str     r0, [r5, #0x08]
    ldr     r0, =0x000c0000     /* -> 0x00040000 */
    str     r0, [r5, #0x0c]
    ldr     r0, =0xba100010     /* -> 0x32000000 (nibble 6 = 2 with 0x8 strobe!) */
    str     r0, [r5, #0x10]
    ldr     r0, =0x00900009     /* -> 0x00100001 */
    str     r0, [r5, #0x14]
    ldr     r0, =0x07030101
    str     r0, [r5, #0x1c]
    ldr     r0, =0x00010101
    str     r0, [r5, #0x20]

    /* Proper 2-step PLL8 lock sequence (from EG 0x1027f63e & 0x101ff83c)
     * BEFORE committing display clock switches and replaying CRG CLKSTOP/SyncGen/DISP1!
     */
    /* PLL8 (0x04281030): program M=0x2C, N=3 while PD=1 & RST=1 */
    ldr     r0, =0x00032c03
    str     r0, [r5, #0x30]
    ldr     r0, =200
    bl      delay_us
    /* Clear PD (bit 0) -> wait 2ms for lock */
    ldr     r0, =0x00032c02
    str     r0, [r5, #0x30]
    ldr     r0, =2000
    bl      delay_us
    /* Clear RST (bit 1) -> set divider = 9 */
    ldr     r0, =0x00032c00
    str     r0, [r5, #0x30]
    ldr     r0, =200
    bl      delay_us
    ldr     r0, =0x09032c00
    str     r0, [r5, #0x30]
    /* Apply live LCDDUMP.BIN PLL/display clock muxes (0x2c, 0x34, 0x60, 0x68) then commit! */
    ldr     r0, =0x01630000
    str     r0, [r5, #0x2c]
    ldr     r0, =0x20000000
    str     r0, [r5, #0x34]
    ldr     r0, =0x00000008
    str     r0, [r5, #0x60]
    ldr     r0, =0x00080009
    str     r0, [r5, #0x68]
    mov     r0, #0
    bl      clk_commit
    mov     r0, #1
    bl      clk_commit
    mov     r0, #3
    bl      clk_commit

    /* Restore r4 = GPIO base 0x04282000 */
    ldr     r4, =0x04282000

    /* Replay all live CRG + SyncGen + DISP1 (0x20144000/5000/6000) writes */
    ldr     r5, =reg_write_table
reg_loop:
    ldr     r0, [r5], #4
    ldr     r1, [r5], #4
    cmp     r0, #0
    beq     reg_done
    str     r1, [r0]
    b       reg_loop
reg_done:

    /* Program DISP1 DMA framebuffer addresses using probed alias offset r11 */
    ldr     r0, =0x40200000
    add     r0, r0, r11
    ldr     r1, =0x40300000
    add     r1, r1, r11
    ldr     r2, =0x20144210
    str     r0, [r2]
    ldr     r2, =0x20144220
    str     r0, [r2]
    ldr     r2, =0x20146440
    str     r0, [r2]
    ldr     r2, =0x201464c0
    str     r1, [r2]

    /* Final DISP1 global + layer + raster triggers (exact EXPEED6 order: NEVER write bit 1 = STOP!)
     *   0x2014D100=1 -> 0x2014D200=0 -> delay 1ms -> 0x2014D100=0 -> 0x2014D004=1 -> 0x2014C0A0=1
     *   0x20145300 = 0x11 (timing ctrl), 0x20145100 = 1, 0x20144100 = 1 (video start),
     *   0x20146100 = 1 (overlay start), 0x20145200 = 0x11 (output start LAST!)
     */
    ldr     r2, =0x2014d100
    mov     r0, #1
    str     r0, [r2]
    ldr     r2, =0x2014d200
    mov     r0, #0
    str     r0, [r2]
    ldr     r0, =1000
    bl      delay_us
    ldr     r2, =0x2014d100
    mov     r0, #0
    str     r0, [r2]
    ldr     r2, =0x2014d004
    mov     r0, #1
    str     r0, [r2]
    ldr     r2, =0x2014c0a0
    mov     r0, #1
    str     r0, [r2]
    /* ZERO-DMA BRIGHT WHITE TEST: disable video/overlay DMA so DISP1 outputs pure bright white
     * background (0x20145618 = 0x03EBEBEB) with ZERO DRAM DMA dependency!
     */
    ldr     r2, =0x20144110
    mov     r0, #0
    str     r0, [r2]
    ldr     r2, =0x20146110
    str     r0, [r2]
    ldr     r2, =0x20145618
    ldr     r0, =0x03ebebeb
    str     r0, [r2]
    ldr     r2, =0x20145300
    mov     r0, #0x11
    str     r0, [r2]
    ldr     r2, =0x20145100
    mov     r0, #1
    str     r0, [r2]
    ldr     r2, =0x20145200
    mov     r0, #0x11
    str     r0, [r2]

    ldr     r0, =20000
    bl      delay_us

    /* 3b. ExMCU SPI0 (0x2C0A0000) cold-boot handshake matching z30-qemu verbatim:
     *     Bank 0x14: DIR=0x4037, MUX=0x0040, +0x414=0x0001, PULL/DRIVE=0x1E89
     *     Bank 0x18: DIR=0x1780, MUX=0x2680 (bits 7,9,10,13!), PULL/DRIVE=0x8C80, +0x418=0x0060
     *     Bank 0x18: bits 8 & 12 LOW; SPI0 +0x34 = 0x00000990, +0x08 = 0x10 (safe slower clock)
     */
    ldr     r0, =0x00004037
    str     r0, [r4, #0x114]
    ldr     r0, =0x00000040
    str     r0, [r4, #0x214]
    ldr     r0, =0x00000001
    str     r0, [r4, #0x414]
    ldr     r0, =0x00001e89
    str     r0, [r4, #0x314]

    ldr     r0, =0x00001780
    str     r0, [r4, #0x118]
    ldr     r0, =0x00002680
    str     r0, [r4, #0x218]
    ldr     r0, =0x00000060
    str     r0, [r4, #0x418]
    ldr     r0, =0x00008c80
    str     r0, [r4, #0x318]
    ldr     r0, =0x11000000     /* bits 8 & 12 LOW (exact z30-qemu!) */
    str     r0, [r4, #0x018]

    ldr     r8, =0x2c0a0000
    mov     r0, #1
    str     r0, [r8, #0x60]     /* soft reset assert */
    mov     r0, #0
    str     r0, [r8, #0x60]     /* soft reset release */
    str     r0, [r8, #0x3c]
    mov     r0, #0x2b           /* exact Z30 SPI0 mode (master, CPOL=1, CPHA=0, TX/RX en) */
    str     r0, [r8, #0x0c]
    ldr     r0, =0x00000f00     /* 16-bit word */
    str     r0, [r8, #0x10]
    mov     r0, #0x10           /* safe slower SPI0 clock divider (~3 MHz) */
    str     r0, [r8, #0x08]
    mov     r0, #0
    str     r0, [r8, #0x38]
    str     r0, [r8, #0x18]
    str     r0, [r8, #0x1c]
    ldr     r0, =0x00000990     /* exact z30-qemu SPI0 +0x34! */
    str     r0, [r8, #0x34]
    mov     r0, #0
    str     r0, [r8, #0x3c]
    ldr     r0, =0x00000808
    str     r0, [r8, #0x4c]

    /* Also init SPI1 (0x2C0A0100) for ExMCU RX draining whenever RX_RDY (0x04282014 b10) == 1 */
    ldr     r8, =0x2c0a0100
    mov     r0, #1
    str     r0, [r8, #0x60]
    mov     r0, #0
    str     r0, [r8, #0x60]
    str     r0, [r8, #0x3c]
    mov     r0, #0x2b
    str     r0, [r8, #0x0c]
    ldr     r0, =0x00000f00
    str     r0, [r8, #0x10]
    mov     r0, #0x10
    str     r0, [r8, #0x08]
    mov     r0, #0
    str     r0, [r8, #0x38]
    str     r0, [r8, #0x18]
    str     r0, [r8, #0x1c]
    ldr     r0, =0x00000990
    str     r0, [r8, #0x34]
    mov     r0, #0
    str     r0, [r8, #0x3c]
    ldr     r0, =0x00000808
    str     r0, [r8, #0x4c]

    ldr     r8, =0x2c0a0000

    /* r6 accumulates per-frame TX_ACK bits for all 6 cold-boot frames */
    mov     r6, #0

    mov     r7, #0
    ldr     r0, =exmcu_frame1
    bl      exmcu_send_256
    tst     r7, #1
    orrne   r6, r6, #(1 << 0)
    bl      exmcu_drain_rx
    ldr     r0, =40000
    bl      delay_us

    mov     r7, #0
    ldr     r0, =exmcu_frame2
    bl      exmcu_send_256
    tst     r7, #1
    orrne   r6, r6, #(1 << 1)
    bl      exmcu_drain_rx
    ldr     r0, =40000
    bl      delay_us

    mov     r7, #0
    ldr     r0, =exmcu_frame3
    bl      exmcu_send_256
    tst     r7, #1
    orrne   r6, r6, #(1 << 2)
    bl      exmcu_drain_rx
    ldr     r0, =40000
    bl      delay_us

    /* Frame 3b: CH 0x0A cmd 1 (151 B, devices.log line 111!) */
    mov     r7, #0
    ldr     r0, =exmcu_frame3b
    bl      exmcu_send_256
    bl      exmcu_drain_rx
    ldr     r0, =40000
    bl      delay_us

    mov     r7, #0
    ldr     r0, =exmcu_frame4
    bl      exmcu_send_256
    tst     r7, #1
    orrne   r6, r6, #(1 << 3)
    bl      exmcu_drain_rx
    ldr     r0, =40000
    bl      delay_us

    mov     r7, #0
    ldr     r0, =exmcu_frame5
    bl      exmcu_send_256
    tst     r7, #1
    orrne   r6, r6, #(1 << 4)
    bl      exmcu_drain_rx
    ldr     r0, =40000
    bl      delay_us

    mov     r7, #0
    ldr     r0, =exmcu_frame6
    bl      exmcu_send_256
    tst     r7, #1
    orrne   r6, r6, #(1 << 5)
    bl      exmcu_drain_rx
    ldr     r0, =250000         /* 250ms settle for ExMCU LCD power rail! */
    bl      delay_us

    /* 3c. Match exact z30-qemu GPIO states before LCD_RST & SPI9:
     *     ONLY bank 0x14 b0 and bank 0x20 b15 are driven HIGH (NOT 0x24 b12/14/15 which z30-qemu drives LOW!).
     */
    ldr     r0, =0x00010001     /* bank 0x14 bit 0 HIGH */
    str     r0, [r4, #0x14]
    ldr     r0, [r4, #0x220]
    bic     r0, r0, #(1 << 15)
    str     r0, [r4, #0x220]
    ldr     r0, [r4, #0x120]
    orr     r0, r0, #(1 << 15)
    str     r0, [r4, #0x120]
    ldr     r0, =0x80008000     /* bank 0x20 bit 15 HIGH */
    str     r0, [r4, #0x20]
    ldr     r0, =20000
    bl      delay_us

    /* 4. LCD_RST (0x0428201C bit 3) + CS (0x04282010 bit 8) + Hardware SIO9 (0x2C0A0900) */
    ldr     r0, [r4, #0x21c]
    bic     r0, r0, #(1 << 3)
    str     r0, [r4, #0x21c]
    ldr     r0, [r4, #0x11c]
    orr     r0, r0, #(1 << 3)
    str     r0, [r4, #0x11c]
    ldr     r0, [r4, #0x31c]
    orr     r0, r0, #(1 << 3)
    str     r0, [r4, #0x31c]

    /* Init hardware SIO9 at 0x2C0A0900 (EXACT EXPEED6 Z5/Z30 sequence, 9-bit +0x10 = 0x0800!) */
    ldr     r8, =0x2c0a0900
    mov     r0, #1
    str     r0, [r8, #0x60]     /* soft reset assert */
    mov     r0, #0
    str     r0, [r8, #0x60]     /* soft reset release */
    str     r0, [r8, #0x3c]
    mov     r0, #0x3f           /* EXACT EXPEED6 SIO9 mode (0x3F = TX/RX enabled!) */
    str     r0, [r8, #0x0c]
    ldr     r0, =0x00000800     /* 9-bit word length = (9-1)<<8 */
    str     r0, [r8, #0x10]
    mov     r0, #0x31           /* ~1 MHz clock divider */
    str     r0, [r8, #0x08]
    mov     r0, #0
    str     r0, [r8, #0x38]
    str     r0, [r8, #0x18]
    str     r0, [r8, #0x1c]
    ldr     r0, =0x00006798     /* exact Z30 SPI9 +0x34 from z30-qemu! */
    str     r0, [r8, #0x34]
    mov     r0, #0
    str     r0, [r8, #0x3c]
    ldr     r0, =0x00000808
    str     r0, [r8, #0x4c]

    /* LCD_RST: HIGH 5ms -> LOW 2ms -> HIGH 20ms */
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

    /* Send complete 45-word 9-bit SPI init over hardware SIO9; r9 counts TX timeouts */
    mov     r9, #0
    bl      lcd_spi_full_init

    /* 5. Collect 5-bit VSYNC + DISPEX/PERSEL silicon readback mask into r10:
     *    bit 0: 0x20145214 != 0 after clear + 50ms (DISP1 VSYNC TICKING!)
     *    bit 1: *(0x04280078) == 0 && *(0x04280084) == 0x11FFFFC3 (DISPEX resets released!)
     *    bit 2: *(0x04287000) == 0x00003110 (Clock-Switch stuck!)
     *    bit 3: *(0x04280030) == 0x410 && *(0x04280034) == 0x50000000 (PERSEL stuck!)
     *    bit 4: *(0x20145200) == 0x13 (DISP1 RUNNING!)
     */
    mov     r10, #0

    ldr     r5, =0x20145214
    ldr     r0, =0x0011f1f1
    str     r0, [r5]
    ldr     r0, =50000
    bl      delay_us
    ldr     r0, [r5]
    cmp     r0, #0
    orrne   r10, r10, #(1 << 0)

    /* bit 1: *(0x04281010) == 0x32000000 (CRG DISP clock divider actually committed!) */
    ldr     r0, =0x04281010
    ldr     r0, [r0]
    ldr     r1, =0x32000000
    cmp     r0, r1
    orreq   r10, r10, #(1 << 1)

    ldr     r0, =0x04287000
    ldr     r0, [r0]
    ldr     r1, =0x00003110
    cmp     r0, r1
    orreq   r10, r10, #(1 << 2)

    ldr     r0, =0x04280030
    ldr     r0, [r0]
    ldr     r1, =0x00000410
    cmp     r0, r1
    bne     skip_b3
    ldr     r0, =0x04280034
    ldr     r0, [r0]
    ldr     r1, =0x50000000
    cmp     r0, r1
    orreq   r10, r10, #(1 << 3)
skip_b3:

    ldr     r0, =0x20145200
    ldr     r0, [r0]
    cmp     r0, #0x13
    orreq   r10, r10, #(1 << 4)

    /* Blink 5-bit diagnostic pattern forever:
     * 1.5s OFF separator, then 5 bits (short 100ms = 0, long 600ms = 1)
     */
led_loop:
    ldr     r0, =0x02000000
    str     r0, [r4, #0x20]
    ldr     r0, =1500000
    bl      delay_us

    mov     r6, #0
diag_bit_loop:
    /* LED ON */
    ldr     r0, =0x02000200
    str     r0, [r4, #0x20]
    mov     r1, #1
    tst     r10, r1, lsl r6
    ldreq   r0, =100000         /* short = 0 */
    ldrne   r0, =600000         /* long  = 1 */
    bl      delay_us
    /* LED OFF */
    ldr     r0, =0x02000000
    str     r0, [r4, #0x20]
    ldr     r0, =300000
    bl      delay_us

    add     r6, r6, #1
    cmp     r6, #5
    blo     diag_bit_loop
    b       led_loop

lcd_spi_full_init:
    push    {r5, r6, lr}
    ldr     r5, =spi_seq_pre
    mov     r6, #__LEN_PRE__
pre_loop:
    ldrh    r0, [r5], #2
    bl      spi_send9
    subs    r6, r6, #1
    bne     pre_loop

    /* 90ms after SLPOUT (EG uses 85ms) */
    ldr     r0, =90000
    bl      delay_us

    ldr     r5, =spi_seq_post
    mov     r6, #__LEN_POST__
post_loop:
    ldrh    r0, [r5], #2
    bl      spi_send9
    subs    r6, r6, #1
    bne     post_loop
    pop     {r5, r6, pc}

/* exmcu_send_256(r0 = ptr to 128 u16 words, r8 = 0x2C0A0000, r4 = 0x04282000, r7 = HW ACK flag)
 * Continuous 128-word SPI0 transfer with +0x3C = 1 held active for the entire 256-byte frame,
 * draining RX FIFO (+0x04) so FIFO never stalls, then sampling real ExMCU HW ACK (0x04282018 b15).
 */
exmcu_send_256:
    push    {r1, r2, r3, r5, r6, lr}
    mov     r5, r0
    /* Wait up to 20ms for ExMCU ready (0x04282014 bit 9 == 1) */
    mrrc    p15, 0, r1, r2, c14
    ldr     r3, =960000
mcu_wait_rdy:
    ldr     r0, [r4, #0x14]
    tst     r0, #(1 << 9)
    bne     mcu_rdy_ok
    mrrc    p15, 0, r2, lr, c14
    sub     r2, r2, r1
    cmp     r2, r3
    blo     mcu_wait_rdy
mcu_rdy_ok:
    mov     r0, #0
    str     r0, [r8, #0x20]
    str     r0, [r8, #0x3c]
    ldr     r0, =0x000001ff
    str     r0, [r8, #0x28]
    mov     r0, #0x2b
    str     r0, [r8, #0x0c]
    ldr     r0, =0x00000808
    str     r0, [r8, #0x4c]
    mov     r0, #1
    str     r0, [r8, #0x3c]     /* hold +0x3C = 1 for entire 128-word frame! */

    mov     r6, #128
mcu_tx_loop:
    /* Drain RX FIFO while not empty (+0x14 bit 5 == 0) and wait while TX full (bit 4 == 1) */
    mrrc    p15, 0, r1, r2, c14
    ldr     r3, =48000          /* 1ms per word safety timeout */
mcu_fifo_wait:
    ldr     r0, [r8, #0x14]
    tst     r0, #(1 << 5)
    ldreq   r2, [r8, #0x04]     /* discard RX word */
    tst     r0, #(1 << 4)
    beq     mcu_fifo_ok
    mrrc    p15, 0, r2, lr, c14
    sub     r2, r2, r1
    cmp     r2, r3
    blo     mcu_fifo_wait
    orr     r7, r7, #2
mcu_fifo_ok:
    ldrh    r0, [r5], #2
    str     r0, [r8, #0x00]
    subs    r6, r6, #1
    bne     mcu_tx_loop

    /* Wait for TX idle (+0x14 bit 2 == 1) and drain remaining RX FIFO */
    mrrc    p15, 0, r1, r2, c14
    ldr     r3, =240000         /* 5ms */
mcu_idle_wait:
    ldr     r0, [r8, #0x14]
    tst     r0, #(1 << 5)
    ldreq   r2, [r8, #0x04]
    tst     r0, #(1 << 2)
    bne     mcu_idle_ok
    mrrc    p15, 0, r2, lr, c14
    sub     r2, r2, r1
    cmp     r2, r3
    blo     mcu_idle_wait
    orr     r7, r7, #2
mcu_idle_ok:
    /* Wait 500 us so the last 16-bit word (checksum byte 0xFF!) fully shifts out
     * of the SPI0 shift register before disabling +0x3C!
     */
    ldr     r0, =500
    bl      delay_us
    mov     r0, #0
    str     r0, [r8, #0x3c]     /* end of 256-byte frame */

    /* Sample ExMCU response pins over 100ms:
     *   0x04282014 b9  == 0 -> r7 |= 4 (TX_RDY dropped!)
     *   0x04282014 b10 == 1 -> r7 |= 8 (RX_RDY raised!)
     *   0x04282018 b15 == 1 -> r7 |= 1 (TX_ACK raised!)
     */
    mrrc    p15, 0, r1, r2, c14
    ldr     r3, =4800000        /* 100ms */
mcu_ack_wait:
    ldr     r0, [r4, #0x14]
    tst     r0, #(1 << 9)
    orreq   r7, r7, #4
    tst     r0, #(1 << 10)
    orrne   r7, r7, #8
    ldr     r0, [r4, #0x18]
    tst     r0, #(1 << 15)
    orrne   r7, r7, #1
    mrrc    p15, 0, r2, lr, c14
    sub     r2, r2, r1
    cmp     r2, r3
    blo     mcu_ack_wait
mcu_ack_done:
    pop     {r1, r2, r3, r5, r6, pc}

/* exmcu_drain_rx(r4 = 0x04282000): drain up to 4 pending ExMCU RX frames on SPI1 (0x2C0A0100)
 * whenever 0x04282014 bit 10 (RX_RDY) == 1, and pulse 0x04282018 bit 12 (RX_ACK) HIGH -> 1ms -> LOW!
 */
exmcu_drain_rx:
    push    {r0, r1, r2, r3, r5, r6, r8, lr}
    ldr     r8, =0x2c0a0100
    mov     r5, #4
rx_frame_loop:
    ldr     r0, [r4, #0x14]
    tst     r0, #(1 << 10)
    beq     rx_drain_done

    mov     r0, #0
    str     r0, [r8, #0x20]
    str     r0, [r8, #0x3c]
    ldr     r0, =0x000001ff
    str     r0, [r8, #0x28]
    mov     r0, #0x2b
    str     r0, [r8, #0x0c]
    ldr     r0, =0x00000808
    str     r0, [r8, #0x4c]
    mov     r0, #1
    str     r0, [r8, #0x3c]

    mov     r6, #128
rx_word_loop:
    mrrc    p15, 0, r1, r2, c14
    ldr     r3, =48000
rx_wait:
    ldr     r0, [r8, #0x14]
    tst     r0, #(1 << 5)
    ldreq   r2, [r8, #0x04]
    tst     r0, #(1 << 4)
    beq     rx_push
    mrrc    p15, 0, r2, lr, c14
    sub     r2, r2, r1
    cmp     r2, r3
    blo     rx_wait
rx_push:
    mov     r0, #0
    str     r0, [r8, #0x00]
    subs    r6, r6, #1
    bne     rx_word_loop

    ldr     r0, =500
    bl      delay_us
    mov     r0, #0
    str     r0, [r8, #0x3c]

    /* Pulse RX_ACK (0x04282018 bit 12) HIGH 2ms -> LOW 5ms */
    ldr     r0, =0x10001000
    str     r0, [r4, #0x18]
    ldr     r0, =2000
    bl      delay_us
    ldr     r0, =0x10000000
    str     r0, [r4, #0x18]
    ldr     r0, =5000
    bl      delay_us

    subs    r5, r5, #1
    bne     rx_frame_loop
rx_drain_done:
    pop     {r0, r1, r2, r3, r5, r6, r8, pc}

/* Hardware SIO9 send (r0 = 9-bit word, r8 = 0x2C0A0900, r4 = 0x04282000, r9 = timeout count)
 * Exact EXPEED6 Z5/Z30 sequence from MAIN ISR 0x100672F4 / c8_hello_z5.c!
 */
spi_send9:
    push    {r1, r2, r3, r5, lr}
    mov     r5, r0

    /* CS LOW (GPIO 0x47, bank 0x10 bit 8 = 0) */
    ldr     r0, =0x01000000
    str     r0, [r4, #0x10]

    mov     r0, #0
    str     r0, [r8, #0x20]
    str     r0, [r8, #0x3c]
    mov     r0, #0x3f
    str     r0, [r8, #0x0c]
    ldr     r0, =0x000001ff
    str     r0, [r8, #0x28]
    mov     r0, #0x3f
    str     r0, [r8, #0x0c]
    ldr     r0, =0x00000801
    str     r0, [r8, #0x4c]
    mov     r0, #0x84
    str     r0, [r8, #0x20]
    mov     r0, #1
    str     r0, [r8, #0x3c]
    str     r5, [r8, #0x00]

    /* Poll TX complete (+0x24 & 0x84) with 500 us CNTPCT timeout (24000 ticks) */
    mrrc    p15, 0, r1, r2, c14
    ldr     r3, =24000
sio9_poll:
    ldr     r0, [r8, #0x24]
    tst     r0, #0x84
    bne     sio9_acked
    mrrc    p15, 0, r2, r5, c14
    sub     r2, r2, r1
    cmp     r2, r3
    blo     sio9_poll
    add     r9, r9, #1          /* timeout! */
    b       sio9_finish
sio9_acked:
    str     r0, [r8, #0x28]     /* W1C IRQ status */
sio9_finish:
    mov     r0, #7
    str     r0, [r8, #0x28]
    mov     r0, #0x84
    str     r0, [r8, #0x20]
    mov     r0, #0
    str     r0, [r8, #0x20]
    str     r0, [r8, #0x64]
    str     r0, [r8, #0x3c]
    ldr     r0, =0x00000800     /* 9-bit */
    str     r0, [r8, #0x10]

    /* CS HIGH (GPIO 0x47, bank 0x10 bit 8 = 1) */
    ldr     r0, =0x01000100
    str     r0, [r4, #0x10]
    pop     {r1, r2, r3, r5, pc}

/* draw_text_3x(r0=char_idx_ptr, r1=len, r2=x0, r3=y0) -> draws white 24x24 glyphs */
draw_text_3x:
    push    {r4-r11, lr}
    mov     r4, r0
    mov     r5, r1
    mov     r6, r2
    mov     r7, r3
dt_char:
    cmp     r5, #0
    beq     dt_done
    ldrb    r8, [r4], #1
    ldr     r9, =font_data
    add     r9, r9, r8, lsl #3
    mov     r10, #0
dt_gy:
    ldrb    r11, [r9, r10]
    mov     r12, #0
dt_gx:
    mov     r0, #0x80
    tst     r11, r0, lsr r12
    beq     dt_next_gx
    add     r0, r6, r12
    add     r0, r0, r12, lsl #1
    add     r1, r7, r10
    add     r1, r1, r10, lsl #1
    bl      plot_white_3x3
dt_next_gx:
    add     r12, r12, #1
    cmp     r12, #8
    blo     dt_gx
    add     r10, r10, #1
    cmp     r10, #8
    blo     dt_gy
    add     r6, r6, #24
    sub     r5, r5, #1
    b       dt_char
dt_done:
    pop     {r4-r11, pc}

plot_white_3x3:
    push    {r2, r3, r4, lr}
    ldr     r2, =0x40200000
    ldr     r3, =1440
    mul     r4, r1, r3
    add     r2, r2, r4
    add     r2, r2, r0, lsl #1
    mov     r4, #3
pw_row:
    mov     r3, #0xeb
    strb    r3, [r2, #0]
    mov     r3, #0x80
    strb    r3, [r2, #1]
    mov     r3, #0xeb
    strb    r3, [r2, #2]
    mov     r3, #0x80
    strb    r3, [r2, #3]
    mov     r3, #0xeb
    strb    r3, [r2, #4]
    mov     r3, #0x80
    strb    r3, [r2, #5]
    add     r2, r2, #1440
    subs    r4, r4, #1
    bne     pw_row
    pop     {r2, r3, r4, pc}

/* clk_commit(r0 = mode 0/1/3) -> returns 0 on ACK, 1 on timeout (100ms) */
clk_commit:
    push    {r1, r2, r3, lr}
    ldr     r1, =0x04287000
    lsl     r2, r0, #12
    str     r2, [r1, #0x00]
    mov     r2, #0xa1
    str     r2, [r1, #0x10]
    mrrc    p15, 0, r2, r3, c14
    ldr     r3, =4800000        /* 100ms at 48 MHz */
clk_wait:
    ldr     r0, [r1, #0x04]
    tst     r0, #1
    bne     clk_acked
    mrrc    p15, 0, r0, lr, c14
    sub     r0, r0, r2
    cmp     r0, r3
    blo     clk_wait
    mov     r0, #1
    pop     {r1, r2, r3, pc}
clk_acked:
    mov     r0, #1
    str     r0, [r1, #0x04]
    mov     r0, #0
    pop     {r1, r2, r3, pc}

/* Exact 48 MHz CNTPCT delay_us (r0 = microseconds, up to ~89s) */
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
    .align 4
/* Position-independent SRAM trampoline (copied to 0x04008000 and executed from Boot SRAM)
 * Configures 0x20016000..0x20016D5C safely, verifies 0x40100000 is still readable (if not,
 * disables 0x20016000 so CPU never crashes!), and returns to lr.
 */
sram_bus_trampoline:
    mov     r6, lr
    adr     r5, sram_bus_tbl
sram_bw_loop:
    ldr     r0, [r5], #4
    ldr     r1, [r5], #4
    cmp     r0, #0
    beq     sram_bw_done
    str     r1, [r0]
    b       sram_bw_loop
sram_bw_done:
    dsb
    isb
    /* Brief settle loop in SRAM */
    mov     r2, #1000
sram_settle:
    subs    r2, r2, #1
    bne     sram_settle
    /* Check if 0x40100000 still holds _start (0xee100fb5); if not, revert 0x20016000 & 0x20016d40 = 0! */
    ldr     r0, =0x40100000
    ldr     r1, [r0]
    ldr     r2, =0xee100fb5
    cmp     r1, r2
    beq     sram_bw_ok
    ldr     r0, =0x20016000
    mov     r1, #0
    str     r1, [r0]
    ldr     r0, =0x20016d40
    str     r1, [r0]
    dsb
    isb
sram_bw_ok:
    bx      r6
    .ltorg
    .align 4
sram_bus_tbl:
    .word   0x20016020, 0x40000000
    .word   0x20016024, 0x80000000
    .word   0x20016028, 0x40000000
    .word   0x2001602c, 0xc0000000
    .word   0x20016030, 0x80000000
    .word   0x20016034, 0x00000000
    .word   0x20016038, 0x00030000
    .word   0x2001603c, 0x80000000
    .word   0x20016d50, 0x40000000
    .word   0x20016d54, 0x80000000
    .word   0x20016d58, 0x40000000
    .word   0x20016d5c, 0xc0000000
    .word   0x20016000, 0x00000001
    .word   0x20016d40, 0x00000001
    .word   0x00000000, 0x00000000
sram_bus_trampoline_end:

bus_window_table:
    .word   0x20016020, 0x40000000
    .word   0x20016024, 0x80000000
    .word   0x20016028, 0x40000000
    .word   0x2001602c, 0xc0000000
    .word   0x20016030, 0x80000000
    .word   0x20016034, 0x00000000
    .word   0x20016038, 0x00030000
    .word   0x2001603c, 0x80000000
    .word   0x20016d50, 0x40000000
    .word   0x20016d54, 0x80000000
    .word   0x20016d58, 0x40000000
    .word   0x20016d5c, 0xc0000000
    .word   0x20016000, 0x00000001
    .word   0x20016d40, 0x00000001
    .word   0x00000000, 0x00000000

power_gpio_table:
    .word   0x00, 0x0800        /* bank 0x00 bit 11 */
    .word   0x04, 0x0818        /* bank 0x04 bits 3, 4, 11 (from LCDDUMP.BIN!) */
    .word   0x14, 0x0001        /* bank 0x14 bit 0 */
    .word   0x18, 0x1000        /* bank 0x18 bit 12 */
    .word   0x1c, 0x4000        /* bank 0x1C bit 14 (from LCDDUMP.BIN!) */
    .word   0x20, 0x8000        /* bank 0x20 bit 15 */
    .word   0x24, 0xd000        /* bank 0x24 bits 12, 14, 15 */
    .word   0x28, 0x8233        /* bank 0x28 bits 0, 1, 4, 5, 9, 15 (from LCDDUMP.BIN!) */
    .word   0x2c, 0x0003        /* bank 0x2C bits 0, 1 */
    .word   0xffffffff, 0

color_bars:
    .word   0x80eb80eb  /* White   */
    .word   0x92d210d2  /* Yellow  */
    .word   0x10aaa6aa  /* Cyan    */
    .word   0x22913691  /* Green   */
    .word   0xde6aca6a  /* Magenta */
    .word   0xf0515a51  /* Red     */
    .word   0x6e29f029  /* Blue    */
    .word   0x80eb80eb  /* White   */

reg_write_table:
__REG_WORDS__

    .align 2
spi_seq_pre:
    .hword __PRE_STR__
spi_seq_post:
    .hword __POST_STR__

    .align 2
exmcu_frame1:
    .hword __MCU_F1__
exmcu_frame2:
    .hword __MCU_F2__
exmcu_frame3:
    .hword __MCU_F3__
exmcu_frame3b:
    .hword __MCU_F3B__
exmcu_frame4:
    .hword __MCU_F4__
exmcu_frame5:
    .hword __MCU_F5__
exmcu_frame6:
    .hword __MCU_F6__

    .align 2
str_line1:
    .byte __L1_BYTES__
str_line2:
    .byte __L2_BYTES__
    .align 2
font_data:
    .byte __FONT_BYTES__
"""
    return (
        asm.replace("__LEN_L1__", str(len(line1)))
           .replace("__LEN_L2__", str(len(line2)))
           .replace("__LEN_PRE__", str(len(spi_pre)))
           .replace("__LEN_POST__", str(len(spi_post)))
           .replace("__REG_WORDS__", "\n".join(reg_words))
           .replace("__PRE_STR__", pre_str)
           .replace("__POST_STR__", post_str)
           .replace("__MCU_F1__", mcu_f1_str)
           .replace("__MCU_F2__", mcu_f2_str)
           .replace("__MCU_F3__", mcu_f3_str)
           .replace("__MCU_F3B__", mcu_f3b_str)
           .replace("__MCU_F4__", mcu_f4_str)
           .replace("__MCU_F5__", mcu_f5_str)
           .replace("__MCU_F6__", mcu_f6_str)
           .replace("__L1_BYTES__", ", ".join(str(i) for i in l1_indices))
           .replace("__L2_BYTES__", ", ".join(str(i) for i in l2_indices))
           .replace("__FONT_BYTES__", ", ".join(f"0x{x:02x}" for x in font_bytes))
    )


def main():
    reg_writes, spi_pre, spi_post = load_dump_tables()
    asm = emit_asm(reg_writes, spi_pre, spi_post)
    ks = Ks(KS_ARCH_ARM, KS_MODE_ARM)
    encoding, _ = ks.asm(asm, LOAD_ADDR)
    code = bytes(encoding)
    pad = (-len(code)) % 16
    code += b"\x00" * pad
    trailer = struct.pack("<4sIBB6s", b"SAPP", LOAD_ADDR, DEVICE_ID, MODEL_ID, b"\x00" * 6)
    blob = code + trailer
    with open("SAPP.BIN", "wb") as f:
        f.write(blob)
    print(f"Wrote SAPP.BIN: {len(blob)} bytes (code={len(code)} B, {len(reg_writes)} MMIO writes, {len(spi_pre)+len(spi_post)} SPI words)")


if __name__ == "__main__":
    main()
