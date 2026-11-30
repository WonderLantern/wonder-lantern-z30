#!/usr/bin/env python3
"""Build a read-only zero-edit WL.PATCH for Nikon Z30 (Route A: Stock-Init -> Bare-Metal LCD Takeover).

1. Lets stock Z30 MAIN complete normal hardware/ExMCU/CRG/DISP1/LCD power-on (~1.5 s).
2. Waits until DISP1 overlay (0x20146110) is active with valid color/alpha DMA buffers
   (0x20146440 / 0x201464C0, 720x480 YUYV422 + 8-bit alpha).
3. Verifies both buffers are CPU-mapped via ATS1CPR.
4. Enters 100% pure bare-metal mode (cpsid if), disables overlay2 (0x20147110 = 0),
   fills alpha = 0xFF (opaque), and renders live animated 8-color SMPTE bars + a
   smoothly moving white indicator bar directly into the Z30 LCD framebuffer with
   hardware D-cache clean (DCCMVAC) and green LED heartbeat!
Zero NOR writes, zero stock code edits.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from z30_extensions.assembly import assemble, constant as c, invoke as n
from z30_extensions import card

MAX_CODE = 1536
SLEEP_MS = 0x1021994A


def source():
    return f"""
        push {{r4-r11,lr}};

        // 1. Wait up to 4.0s (40 x 100ms) for stock MAIN to turn on LCD overlay
        movs r6,#0;
    wait_lcd:
        {c('r0', 0x20146110)} ldr r1,[r0];
        cmp r1,#0; beq do_sleep;
        {c('r0', 0x20146440)} ldr r4,[r0];
        cmp r4,#0; beq do_sleep;
        {c('r0', 0x201464C0)} ldr r5,[r0];
        cmp r5,#0; bne lcd_ready;
    do_sleep:
        movs r0,#100; {n(SLEEP_MS)}
        adds r6,#1;
        cmp r6,#40; blo wait_lcd;
        b fail;

    lcd_ready:
        // Extra 500ms settle so stock boot animation finishes
        movw r0,#500; {n(SLEEP_MS)}

        // Re-read current live overlay buffers (0x20146440 color, 0x201464C0 alpha)
        {c('r0', 0x20146440)} ldr r4,[r0];
        {c('r0', 0x201464C0)} ldr r5,[r0];
        cmp r4,#0; beq fail;
        cmp r5,#0; beq fail;

        // Verify both addresses are mapped via ATS1CPR before disabling IRQs
        mcr p15,#0,r4,c7,c8,#0;
        isb sy;
        mrc p15,#0,r0,c7,c4,#0;
        tst r0,#1; bne fail;
        mcr p15,#0,r5,c7,c8,#0;
        isb sy;
        mrc p15,#0,r0,c7,c4,#0;
        tst r0,#1; bne fail;

        // ============================================================
        // 2. ENTER 100% PURE BARE-METAL TAKEOVER!
        // ============================================================
        cpsid if;

        // Disable overlay2 (0x20147110 = 0) so stock icons don't sit on top
        {c('r0', 0x20147110)} movs r1,#0; str r1,[r0];

        // Fill 720x480 alpha buffer (345,600 B = 86,400 words) with 0xFFFFFFFF (opaque)
        mov r0,r5;
        mvn r1,#0;
        {c('r2', 86400)}
    alpha_loop:
        str r1,[r0],#4;
        subs r2,#1;
        bne alpha_loop;

        // Clean D-cache for alpha buffer (345,600 B, 64-byte stride)
        mov r0,r5;
        {c('r1', 345600)}
        bl dcache_clean;

        // r7 = animation X offset (0..359 in 2-pixel words), r8 = frame counter
        movs r7,#0;
        movs r8,#0;
        adr.w r9,color_bars;

    frame_loop:
        // Re-latch 0x20146440/C0 in case hardware flipped bank
        {c('r0', 0x20146440)} str r4,[r0];
        {c('r0', 0x201464C0)} str r5,[r0];

        // Draw 480 rows x 360 u32 YUYV422 words into r4
        mov r0,r4;              // dst ptr
        movs r1,#0;             // y = 0..479
    row_loop:
        // Check if y is inside the animated band (200 <= y < 280)
        cmp r1,#200; blo normal_row;
        cmp r1,#280; bhs normal_row;

        // Animated band row: draw color bars, with a 60-word (120px) moving white block at x=[r7..r7+60]
        movs r2,#0;             // x_word = 0..359
        movs r3,#0;             // bar_idx = 0..7
        movs r6,#45;            // bar_rem = 45 words per bar (90px)
    anim_col:
        subs r10,r2,r7;
        cmp r10,#60;
        blo anim_white;
        ldr r11,[r9,r3,lsl #2];
        b anim_store;
    anim_white:
        {c('r11', 0x80EB80EB)}
    anim_store:
        str r11,[r0],#4;
        adds r2,#1;
        subs r6,#1;
        bne anim_same_bar;
        movs r6,#45;
        adds r3,#1;
    anim_same_bar:
        cmp r2,#360;
        blo anim_col;
        b next_row;

    normal_row:
        // Fast 8-bar row: 8 bars x 45 u32 words = 360 words (1440 bytes)
        movs r3,#0;
    bar_loop:
        ldr r11,[r9,r3,lsl #2];
        movs r6,#45;
    bar_fill:
        str r11,[r0],#4;
        subs r6,#1;
        bne bar_fill;
        adds r3,#1;
        cmp r3,#8;
        blo bar_loop;

    next_row:
        adds r1,#1;
        cmp r1,#480;
        blo row_loop;

        // Clean D-cache for color buffer (720*480*2 = 691,200 B)
        mov r0,r4;
        {c('r1', 691200)}
        bl dcache_clean;

        // Advance white block by 4 words (8 px) per frame, wrap at 300
        adds r7,#4;
        cmp r7,#300;
        blo anim_ok;
        movs r7,#0;
    anim_ok:

        // Toggle green SD LED (0x04282020 bit 9) every 8 frames as live heartbeat
        adds r8,#1;
        // On frame 30 (~2s in): STOP DISP1 (0x20145200 = 2) for ~2s, then restart (0x11)!
        // Tells us immediately whether backlight stays glowing (independent of DCLK) or goes pitch black!
        cmp r8,#30;
        bne no_spi_test;
        {c('r3', 0x20145200)}
        movs r0,#2; str r0,[r3];
        {c('r0', 96000000)}     // ~2s spin
    off_wait:
        subs r0,#1; bne off_wait;
        movs r0,#0x11; str r0,[r3];
    no_spi_test:
        tst r8,#8;
        {c('r0', 0x04282020)}
        beq led_off;
        {c('r1', 0x02000200)}
        str r1,[r0];
        b frame_loop;
    led_off:
        {c('r1', 0x02000000)}
        str r1,[r0];
        b frame_loop;

    // Bare-metal SPI9 9-bit send (r0 = 9-bit word) — identical to SAPP.BIN!
    spi9_send_bare:
        push {{r1-r5,lr}};
        mov r5,r0;
        {c('r4', 0x04282010)}
        {c('r3', 0x2C0A0900)}
        // CS LOW (bank 0x10 bit 8 = 0)
        {c('r0', 0x01000000)} str r0,[r4];
        movs r0,#0; str r0,[r3,#0x20]; str r0,[r3,#0x3c];
        movs r0,#0x3f; str r0,[r3,#0x0c];
        movw r0,#0x1ff; str r0,[r3,#0x28];
        movs r0,#0x3f; str r0,[r3,#0x0c];
        movw r0,#0x801; str r0,[r3,#0x4c];
        movs r0,#0x84; str r0,[r3,#0x20];
        movs r0,#1; str r0,[r3,#0x3c];
        str r5,[r3,#0x00];
        movw r2,#60000;
    s9_poll:
        ldr r0,[r3,#0x24];
        tst r0,#0x84;
        bne s9_done;
        subs r2,#1; bne s9_poll;
    s9_done:
        str r0,[r3,#0x28];
        movs r0,#7; str r0,[r3,#0x28];
        movs r0,#0x84; str r0,[r3,#0x20];
        movs r0,#0; str r0,[r3,#0x20]; str r0,[r3,#0x64]; str r0,[r3,#0x3c];
        movw r0,#0x800; str r0,[r3,#0x10];
        movs r0,#0x3f; str r0,[r3,#0x0c];
        // CS HIGH (bank 0x10 bit 8 = 1)
        {c('r0', 0x01000100)} str r0,[r4];
        pop {{r1-r5,pc}};

    fail:
        movs r0,#0;
        pop {{r4-r11,pc}};

    // dcache_clean(r0 = start, r1 = bytes)
    dcache_clean:
        adds r1,r0,r1;
    dc_loop:
        mcr p15,#0,r0,c7,c10,#1;
        adds r0,#64;
        cmp r0,r1;
        blo dc_loop;
        dsb sy;
        bx lr;

        .balign 4;
    color_bars:
        .word 0x80eb80eb;       // White
        .word 0x92d210d2;       // Yellow
        .word 0x10aaa6aa;       // Cyan
        .word 0x22913691;       // Green
        .word 0xde6aca6a;       // Magenta
        .word 0xf0515a51;       // Red
        .word 0x6e29f029;       // Blue
        .word 0x80108010;       // Black
    """


def clean_source():
    return "\n".join(ln.split("//", 1)[0].strip() for ln in source().splitlines() if ln.split("//", 1)[0].strip())


def build_patch(resident_id):
    asm = clean_source()
    links = {}
    for base in (card.LINK_BASE,) + card.CHECK_BASES:
        blob = assemble(asm, base, MAX_CODE)
        links[base] = blob + bytes((-len(blob)) % 4)
    first, second, third = (links[b] for b in (card.LINK_BASE,) + card.CHECK_BASES)
    relocs = card.find_relocs(first, second, card.CHECK_BASES[0] - card.LINK_BASE, "baremetal_takeover")
    if card.relocate(first, relocs, card.CHECK_BASES[1] - card.LINK_BASE) != third:
        raise ValueError("baremetal_takeover relocations failed")
    return card.CardPatch(resident_id=resident_id, tail=first, relocs=relocs, edits=[], init=[0])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="output/takeover/Z30/WL.PATCH")
    ap.add_argument("--resident-id", type=lambda s: int(s, 0), default=0xFB4015B4)
    args = ap.parse_args()
    patch = build_patch(args.resident_id)
    blob = card.pack(patch)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    print(f"Built {out}: {len(blob)} bytes, tail={len(patch.tail)} B, relocs={len(patch.relocs)}")


if __name__ == "__main__":
    main()
