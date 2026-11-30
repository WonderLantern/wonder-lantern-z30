#!/usr/bin/env python3
"""Build a read-only zero-edit WL.PATCH that dumps live Z30 LCD hardware state
to A:\\Z30\\LCDDUMP.BIN once the LCD overlay is active (~1-3 s after normal boot).

Captures:
  0x0000 (0x0040 B) Header (magic 'LCDD', ptrs, wait count)
  0x0040 (0x0300 B) Real 9-bit SPI panel parameter table (*(u32*)0xC180854C)
  0x0340 (0x0100 B) CRG   0x04281000..0x042810FF
  0x0440 (0x0400 B) GPIO  0x04282000..0x042823FF (data, dir, pinmux, pull)
  0x0840 (0x0100 B) SyncGen global 0x20060000..0x200600FF
  0x0940 (0x0080 B) SyncGen ch 10  0x20063280..0x200632FF
  0x09C0 (0x0700 B) DISP1 0x20144000..0x201446FF
  0x10C0 (0x0700 B) DISP1 0x20145000..0x201456FF
  0x17C0 (0x0700 B) DISP1 0x20146000..0x201466FF
  0x1EC0 (0x0700 B) DISP1 0x20147000..0x201476FF
  0x25C0 (0x0080 B) SPI0 struct 0xC1808914..0xC1808993
  0x2640 (0x0080 B) SPI0 MMIO   (if spi0_mmio_base readable)
Total = 0x26C0 bytes (9,920 bytes). Zero stock code/RAM/MMIO writes.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from z30_extensions.assembly import assemble, constant as c, invoke as n
from z30_extensions import card
from z30_extensions.features.card import loader as cl

MAGIC = 0x4444434C  # 'LCDD'
VERSION = 1
TOTAL_BYTES = 0x26C0
BUF_SIZE = 0x2800
MAX_CODE = 1024
DUMP_PATH = "A:\\Z30\\LCDDUMP.BIN"
CACHE_CLEAN = 0x10204B0C
SLEEP_MS = 0x1021994A


def source():
    return f"""
        push {{r4-r11,lr}};
        sub sp,#64;
        mov r11,sp;
        movs r0,#0;
        str r0,[r11,#52];               // open_flag = 0
        movs r4,#0;

        // Wait up to 3.0s (30 x 100ms) for LCD overlay (0x20146110) and SPI tbl (0xC180854C)
        movs r6,#0;
    wait_lcd:
        {c('r0', 0x20146110)} ldr r1,[r0];
        cmp r1,#0; beq do_sleep;
        {c('r0', 0xC180854C)} ldr r1,[r0];
        cmp r1,#0; bne lcd_ready;
    do_sleep:
        movs r0,#100; {n(SLEEP_MS)}
        adds r6,#1;
        cmp r6,#30; blo wait_lcd;
    lcd_ready:
        // Extra 300ms settle so all DISP1/SPI writes finish
        movw r0,#300; {n(SLEEP_MS)}

        // Allocate bounce buffer from stock pool
        {c('r0', BUF_SIZE)} movs r1,#0; {n(cl.POOL_ALLOC)}
        cmp r0,#0; beq.w fail;
        mov r4,r0;

        // Zero entire buffer
        mov r0,r4; {c('r1', TOTAL_BYTES)} {n(cl.MEMSET)}

        // Header (0x0000..0x003F)
        {c('r0', MAGIC)} str r0,[r4,#0x00];
        movs r0,#{VERSION}; str r0,[r4,#0x04];
        {c('r0', TOTAL_BYTES)} str r0,[r4,#0x08];
        str r6,[r4,#0x0C];              // wait_iters

        {c('r0', 0xC180854C)} ldr r5,[r0]; str r5,[r4,#0x10];   // spi_tbl_ptr
        {c('r0', 0xC1808550)} ldr r0,[r0]; str r0,[r4,#0x14];   // tftback_ptr
        {c('r0', 0xC1808544)} ldr r0,[r0]; str r0,[r4,#0x18];   // spi_ch_word
        {c('r0', 0xC1D637C8)} ldr r0,[r0]; str r0,[r4,#0x1C];   // tftback_state
        {c('r0', 0x20146110)} ldr r0,[r0]; str r0,[r4,#0x28];   // lcd_ovl_en

        // Copy 0x300 bytes from spi_tbl_ptr -> +0x0040 (guarded by ATS1CPR)
        cmp r5,#0; beq skip_spi_tbl;
        mov r0,r5;
        mcr p15,#0,r0,c7,c8,#0;
        isb sy;
        mrc p15,#0,r0,c7,c4,#0;
        str r0,[r4,#0x2C];              // spi_tbl_par
        tst r0,#1; bne skip_spi_tbl;
        add r0,r4,#0x0040;
        mov r1,r5;
        movw r2,#(0x300/4);
        bl copy_words;
    skip_spi_tbl:

        // CRG 0x04281000..0x042810FF -> +0x0340
        add r0,r4,#0x0340;
        {c('r1', 0x04281000)}
        movw r2,#(0x100/4);
        bl copy_words;

        // GPIO 0x04282000..0x042823FF -> +0x0440
        add r0,r4,#0x0440;
        {c('r1', 0x04282000)}
        movw r2,#(0x400/4);
        bl copy_words;

        // SyncGen global 0x20060000..0x200600FF -> +0x0840
        add r0,r4,#0x0840;
        {c('r1', 0x20060000)}
        movw r2,#(0x100/4);
        bl copy_words;

        // SyncGen ch 10 0x20063280..0x200632FF -> +0x0940
        add r0,r4,#0x0940;
        {c('r1', 0x20063280)}
        movw r2,#(0x80/4);
        bl copy_words;

        // DISP1 0x20144000..0x201446FF -> +0x09C0
        add r0,r4,#0x09C0;
        {c('r1', 0x20144000)}
        movw r2,#(0x700/4);
        bl copy_words;

        // DISP1 0x20145000..0x201456FF -> +0x10C0
        add r0,r4,#0x10C0;
        {c('r1', 0x20145000)}
        movw r2,#(0x700/4);
        bl copy_words;

        // DISP1 0x20146000..0x201466FF -> +0x17C0
        add r0,r4,#0x17C0;
        {c('r1', 0x20146000)}
        movw r2,#(0x700/4);
        bl copy_words;

        // DISP1 0x20147000..0x201476FF -> +0x1EC0
        add r0,r4,#0x1EC0;
        {c('r1', 0x20147000)}
        movw r2,#(0x700/4);
        bl copy_words;

        // SPI0 struct 0xC1808914..0xC1808993 -> +0x25C0
        {c('r0', 0x25C0)} add r0,r4,r0;
        {c('r1', 0xC1808914)}
        movw r2,#(0x80/4);
        bl copy_words;

        // SPI0 sub -> mmio -> +0x2640
        {c('r0', 0xC1808920)} ldr r5,[r0]; str r5,[r4,#0x20];
        cmp r5,#0; beq skip_spi_mmio;
        mov r0,r5;
        mcr p15,#0,r0,c7,c8,#0;
        isb sy;
        mrc p15,#0,r0,c7,c4,#0;
        tst r0,#1; bne skip_spi_mmio;
        ldr r5,[r5,#0x1C]; str r5,[r4,#0x24];
        cmp r5,#0; beq skip_spi_mmio;
        mov r0,r5;
        mcr p15,#0,r0,c7,c8,#0;
        isb sy;
        mrc p15,#0,r0,c7,c4,#0;
        tst r0,#1; bne skip_spi_mmio;
        {c('r0', 0x2640)} add r0,r4,r0;
        mov r1,r5;
        movw r2,#(0x80/4);
        bl copy_words;
    skip_spi_mmio:

        // Open A:\\Z30\\LCDDUMP.BIN for creation
        mov r0,r11; movs r1,#48; {n(cl.MEMSET)}
        mvn r0,#0; str r0,[r11,#8];
        mov r0,r11; adr.w r1,dump_path; {n(cl.SET_PATH)}
        mov r0,r11; {c('r1', cl.CREATE)} movs r2,#0; {n(cl.OPEN)}
        mov r6,r0;
        ldr r0,[r11,#8]; cmp r0,#0; blt check_open;
        movs r0,#1; str r0,[r11,#52];
    check_open:
        {c('r1', cl.SUCCESS)} cmp r6,r1; bne.w fail;
        ldr r0,[r11,#8]; cmp r0,#0; blt.w fail;

        // Write TOTAL_BYTES
        mov r0,r4; {c('r1', TOTAL_BYTES)} bl write_buf;
        cmp r0,#1; bne.w fail;

        // Close & free
        mov r0,r11; {n(cl.CLOSE)}
        movs r1,#0; str r1,[r11,#52];
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne fail;
        mov r0,r4; {n(cl.POOL_FREE)}
        movs r0,#1;
        add sp,#64; pop {{r4-r11,pc}};

    fail:
        ldr r0,[r11,#52]; cmp r0,#0; beq fail_free;
        mov r0,r11; {n(cl.CLOSE)}
    fail_free:
        cmp r4,#0; beq fail_ret;
        mov r0,r4; {n(cl.POOL_FREE)}
    fail_ret:
        movs r0,#0;
        add sp,#64; pop {{r4-r11,pc}};

    copy_words:
        ldr r3,[r1],#4;
        str r3,[r0],#4;
        subs r2,#1;
        bne copy_words;
        bx lr;

    write_buf:
        push {{r4-r6,lr}};
        mov r4,r0; mov r5,r1;
        mov r0,r4; mov r1,r5; {n(CACHE_CLEAN)}
        movs r0,#0; str r0,[r11,#48];
        ldr r0,[r11,#8]; mov r1,r4; mov r2,r5; add r3,r11,#48; {n(cl.FD_WRITE)}
        cmp r0,#0; bne wb_fail;
        ldr r0,[r11,#48]; cmp r0,r5; bne wb_fail;
        movs r0,#1; pop {{r4-r6,pc}};
    wb_fail:
        movs r0,#0; pop {{r4-r6,pc}};

        .balign 4;
    dump_path:
        .byte {','.join(str(b) for b in (DUMP_PATH.encode('ascii') + b'\x00'))};
        .balign 4;
    """


def clean_source():
    lines = []
    for line in source().splitlines():
        code = line.split("//", 1)[0].strip()
        if code:
            lines.append(code)
    return "\n".join(lines)


def build_patch(resident_id):
    asm = clean_source()
    links = {}
    for base in (card.LINK_BASE,) + card.CHECK_BASES:
        blob = assemble(asm, base, MAX_CODE)
        pad = (-len(blob)) % 4
        links[base] = blob + bytes(pad)
    first, second, third = (links[b] for b in (card.LINK_BASE,) + card.CHECK_BASES)
    delta = card.CHECK_BASES[0] - card.LINK_BASE
    moved = card.CHECK_BASES[1] - card.LINK_BASE
    relocs = card.find_relocs(first, second, delta, "lcd_dump")
    if card.relocate(first, relocs, moved) != third:
        raise ValueError("lcd_dump relocations do not reproduce the third link")
    return card.CardPatch(resident_id=resident_id, tail=first, relocs=relocs, edits=[], init=[0])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--resident-id", default="0xfb4015b4")
    p.add_argument("--output", type=Path, default=Path("output/lcd-dump"))
    a = p.parse_args()
    rid = int(a.resident_id, 0)
    patch = build_patch(rid)
    blob = card.pack(patch)
    out = a.output / "Z30" / "WL.PATCH"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    print(f"Built {out}: {len(blob)} bytes, tail={len(patch.tail)} B, relocs={len(patch.relocs)}, resident_id={rid:#010x}")


if __name__ == "__main__":
    main()
