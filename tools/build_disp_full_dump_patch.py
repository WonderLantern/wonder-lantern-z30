#!/usr/bin/env python3
"""Build a read-only zero-edit WL.PATCH (v2.2 loader) that dumps the COMPLETE live DISP1
register space once stock MAIN has the LCD overlay up. This is the ground truth the cold-boot
SAPP.BIN needs to fix its color cast: LCDDUMP.BIN only covered +0x000..+0x6FC of each block
and skipped everything past it (overlay CSC 0x20146840.., 0x20145700.., 0x20145800..0xC08 ...).

File 1  A:\\Z30\\DISPFULL.BIN (0x4540 B), written first:
  0x0000 (0x0040) header: 'DSPF', version, size, wait iters, 0x20146110
  0x0040 (0x4000) DISP1 0x20144000..0x20147FFF (video / output / overlay1 / overlay2)
  0x4040 (0x0100) 0x2014C000..0x2014C0FF
  0x4140 (0x0300) 0x2014D000..0x2014D2FF
  0x4440 (0x0100) 0x2014E000..0x2014E0FF
File 2  A:\\Z30\\DISPLUT.BIN (0x2000 B), written second (only if the first succeeded):
  0x0000 (0x1000) 0x24045000..0x24045FFF  gamma LUT SRAM window seen in stock 0x1028a18a
  0x1000 (0x1000) 0x24049000..0x24049FFF  (DISP1 copy at +0x4000, if it exists)
  The LUT reads come last on purpose: if that window faults, DISPFULL.BIN is already on the card.

Zero stock code/RAM/MMIO writes. Remove Z30/WL.PATCH afterwards (restore your normal one).
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from z30_extensions.assembly import assemble, constant as c, invoke as n
from z30_extensions import card
from z30_extensions.features.card import loader as cl

MAGIC = 0x46505344  # 'DSPF'
VERSION = 1
FULL_BYTES = 0x4540
LUT_BYTES = 0x2000
MAX_CODE = 1024
FULL_PATH = "A:\\Z30\\DISPFULL.BIN"
LUT_PATH = "A:\\Z30\\DISPLUT.BIN"
CACHE_CLEAN = 0x10204B0C
SLEEP_MS = 0x1021994A


# --wide: one file with every DISP block (0x20140000..0x2014FFFF) plus the clock/PERSEL windows,
# to diff against what the cold-boot SAPP.BIN programs.
WIDE_MAGIC = 0x57505344  # 'DSPW'
WIDE_PATH = r"A:\Z30\DISPWIDE.BIN"
WIDE_RANGES = [            # (src, bytes); laid out back to back after the 0x40 header
    (0x04280000, 0x100),   # SysCtl / PERSEL
    (0x04281000, 0x300),   # CRG incl. 0x04281200 enable masks
    (0x04287000, 0x40),    # display clock switch
    (0x20140000, 0x10000), # all DISP blocks (DISP0 0x20140000.., DISP1 0x20144000.., 0x20148000.., 0x2014C000..)
]
WIDE_BYTES = 0x40 + sum(n for _, n in WIDE_RANGES)


def _path_bytes(p):
    return ",".join(str(b) for b in (p.encode("ascii") + b"\x00"))


def source():
    return f"""
        push {{r4-r11,lr}};
        sub sp,#64;
        mov r11,sp;
        movs r0,#0;
        str r0,[r11,#52];
        movs r4,#0;

        // Wait up to 3.0 s for the LCD overlay (0x20146110 != 0), then 1.5 s more so the
        // stock UI has finished every DISP1 write (CSC, LUT, layer setup).
        movs r6,#0;
    wait_lcd:
        {c('r0', 0x20146110)} ldr r1,[r0];
        cmp r1,#0; bne lcd_ready;
        movs r0,#100; {n(SLEEP_MS)}
        adds r6,#1;
        cmp r6,#30; blo wait_lcd;
    lcd_ready:
        movw r0,#1500; {n(SLEEP_MS)}

        {c('r0', FULL_BYTES)} movs r1,#0; {n(cl.POOL_ALLOC)}
        cmp r0,#0; beq.w fail;
        mov r4,r0;
        mov r0,r4; {c('r1', FULL_BYTES)} {n(cl.MEMSET)}

        {c('r0', MAGIC)} str r0,[r4,#0x00];
        movs r0,#{VERSION}; str r0,[r4,#0x04];
        {c('r0', FULL_BYTES)} str r0,[r4,#0x08];
        str r6,[r4,#0x0C];
        {c('r0', 0x20146110)} ldr r0,[r0]; str r0,[r4,#0x10];

        add r0,r4,#0x0040; {c('r1', 0x20144000)} movw r2,#(0x4000/4); bl copy_words;
        {c('r0', 0x4040)} add r0,r4,r0; {c('r1', 0x2014C000)} movw r2,#(0x100/4); bl copy_words;
        {c('r0', 0x4140)} add r0,r4,r0; {c('r1', 0x2014D000)} movw r2,#(0x300/4); bl copy_words;
        {c('r0', 0x4440)} add r0,r4,r0; {c('r1', 0x2014E000)} movw r2,#(0x100/4); bl copy_words;

        mov r0,r4; {c('r1', FULL_BYTES)} adr.w r2,full_path; bl save_file;
        cmp r0,#1; bne.w fail;

        // Second file: gamma LUT SRAM windows (reuse the buffer, it is larger than 0x2000)
        mov r0,r4; {c('r1', LUT_BYTES)} {n(cl.MEMSET)}
        {c('r0', 0x24045000)} bl probe_va; cmp r0,#0; bne skip_lut0;
        mov r0,r4; {c('r1', 0x24045000)} movw r2,#(0x1000/4); bl copy_words;
    skip_lut0:
        {c('r0', 0x24049000)} bl probe_va; cmp r0,#0; bne skip_lut1;
        {c('r0', 0x1000)} add r0,r4,r0; {c('r1', 0x24049000)} movw r2,#(0x1000/4); bl copy_words;
    skip_lut1:
        mov r0,r4; {c('r1', LUT_BYTES)} adr.w r2,lut_path; bl save_file;

        mov r0,r4; {n(cl.POOL_FREE)}
        movs r0,#1;
        add sp,#64; pop {{r4-r11,pc}};

    fail:
        cmp r4,#0; beq fail_ret;
        mov r0,r4; {n(cl.POOL_FREE)}
    fail_ret:
        movs r0,#0;
        add sp,#64; pop {{r4-r11,pc}};

    // r0 = VA -> r0 = PAR bit 0 (0 = translation OK)
    probe_va:
        mcr p15,#0,r0,c7,c8,#0;
        isb sy;
        mrc p15,#0,r0,c7,c4,#0;
        and r0,r0,#1;
        bx lr;

    copy_words:
        ldr r3,[r1],#4;
        str r3,[r0],#4;
        subs r2,#1;
        bne copy_words;
        bx lr;

    // save_file(r0 = buf, r1 = len, r2 = path) -> r0 = 1 on success
    save_file:
        push {{r4-r7,lr}};
        mov r4,r0; mov r5,r1; mov r7,r2;
        mov r0,r11; movs r1,#48; {n(cl.MEMSET)}
        mvn r0,#0; str r0,[r11,#8];
        mov r0,r11; mov r1,r7; {n(cl.SET_PATH)}
        mov r0,r11; {c('r1', cl.CREATE)} movs r2,#0; {n(cl.OPEN)}
        mov r6,r0;
        {c('r1', cl.SUCCESS)} cmp r6,r1; bne sf_fail;
        ldr r0,[r11,#8]; cmp r0,#0; blt sf_fail;
        mov r0,r4; mov r1,r5; {n(CACHE_CLEAN)}
        movs r0,#0; str r0,[r11,#48];
        ldr r0,[r11,#8]; mov r1,r4; mov r2,r5; add r3,r11,#48; {n(cl.FD_WRITE)}
        mov r6,r0;
        mov r0,r11; {n(cl.CLOSE)}
        cmp r6,#0; bne sf_fail;
        ldr r0,[r11,#48]; cmp r0,r5; bne sf_fail;
        movs r0,#1; pop {{r4-r7,pc}};
    sf_fail:
        movs r0,#0; pop {{r4-r7,pc}};

        .balign 4;
    full_path:
        .byte {_path_bytes(FULL_PATH)};
        .balign 4;
    lut_path:
        .byte {_path_bytes(LUT_PATH)};
        .balign 4;
    """


def wide_source():
    copies, off = [], 0x40
    for src, size in WIDE_RANGES:
        copies.append(f"{c('r0', off)} add r0,r4,r0; {c('r1', src)} movw r2,#{size // 4}; bl copy_words;")
        off += size
    body = "\n        ".join(copies)
    return f"""
        push {{r4-r11,lr}};
        sub sp,#64;
        mov r11,sp;
        movs r4,#0;
        movs r6,#0;
    wait_lcd:
        {c('r0', 0x20146110)} ldr r1,[r0];
        cmp r1,#0; bne lcd_ready;
        movs r0,#100; {n(SLEEP_MS)}
        adds r6,#1;
        cmp r6,#30; blo wait_lcd;
    lcd_ready:
        movw r0,#1500; {n(SLEEP_MS)}
        {c('r0', WIDE_BYTES)} movs r1,#0; {n(cl.POOL_ALLOC)}
        cmp r0,#0; beq.w fail;
        mov r4,r0;
        mov r0,r4; {c('r1', WIDE_BYTES)} {n(cl.MEMSET)}
        {c('r0', WIDE_MAGIC)} str r0,[r4,#0x00];
        movs r0,#{VERSION}; str r0,[r4,#0x04];
        {c('r0', WIDE_BYTES)} str r0,[r4,#0x08];
        str r6,[r4,#0x0C];
        {body}
        mov r0,r4; {c('r1', WIDE_BYTES)} adr.w r2,wide_path; bl save_file;
        mov r0,r4; {n(cl.POOL_FREE)}
        movs r0,#1;
        add sp,#64; pop {{r4-r11,pc}};
    fail:
        movs r0,#0;
        add sp,#64; pop {{r4-r11,pc}};

    copy_words:
        ldr r3,[r1],#4;
        str r3,[r0],#4;
        subs r2,#1;
        bne copy_words;
        bx lr;

    save_file:
        push {{r4-r7,lr}};
        mov r4,r0; mov r5,r1; mov r7,r2;
        mov r0,r11; movs r1,#48; {n(cl.MEMSET)}
        mvn r0,#0; str r0,[r11,#8];
        mov r0,r11; mov r1,r7; {n(cl.SET_PATH)}
        mov r0,r11; {c('r1', cl.CREATE)} movs r2,#0; {n(cl.OPEN)}
        mov r6,r0;
        {c('r1', cl.SUCCESS)} cmp r6,r1; bne sf_fail;
        ldr r0,[r11,#8]; cmp r0,#0; blt sf_fail;
        mov r0,r4; mov r1,r5; {n(CACHE_CLEAN)}
        movs r0,#0; str r0,[r11,#48];
        ldr r0,[r11,#8]; mov r1,r4; mov r2,r5; add r3,r11,#48; {n(cl.FD_WRITE)}
        mov r6,r0;
        mov r0,r11; {n(cl.CLOSE)}
        cmp r6,#0; bne sf_fail;
        ldr r0,[r11,#48]; cmp r0,r5; bne sf_fail;
        movs r0,#1; pop {{r4-r7,pc}};
    sf_fail:
        movs r0,#0; pop {{r4-r7,pc}};

        .balign 4;
    wide_path:
        .byte {_path_bytes(WIDE_PATH)};
        .balign 4;
    """


def clean_source(wide=False):
    lines = []
    for line in (wide_source() if wide else source()).splitlines():
        code = line.split("//", 1)[0].strip()
        if code:
            lines.append(code)
    return "\n".join(lines)


def build_patch(resident_id, wide=False):
    asm = clean_source(wide)
    links = {}
    for base in (card.LINK_BASE,) + card.CHECK_BASES:
        blob = assemble(asm, base, MAX_CODE)
        pad = (-len(blob)) % 4
        links[base] = blob + bytes(pad)
    first, second, third = (links[b] for b in (card.LINK_BASE,) + card.CHECK_BASES)
    delta = card.CHECK_BASES[0] - card.LINK_BASE
    moved = card.CHECK_BASES[1] - card.LINK_BASE
    relocs = card.find_relocs(first, second, delta, "disp_full_dump")
    if card.relocate(first, relocs, moved) != third:
        raise ValueError("disp_full_dump relocations do not reproduce the third link")
    return card.CardPatch(resident_id=resident_id, tail=first, relocs=relocs, edits=[], init=[0])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--resident-id", default="0xf9eb127c")  # v2.2 loader on camera (see Z30/WL-LOADER.JSON on the card)
    p.add_argument("--output", type=Path, default=Path("output/disp-full-dump"))
    p.add_argument("--wide", action="store_true", help="dump 0x20140000..0x2014FFFF + clocks to DISPWIDE.BIN")
    a = p.parse_args()
    rid = int(a.resident_id, 0)
    if a.wide and a.output == Path("output/disp-full-dump"):
        a.output = Path("output/disp-wide-dump")
    patch = build_patch(rid, a.wide)
    blob = card.pack(patch)
    out = a.output / "Z30" / "WL.PATCH"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    print(f"Built {out}: {len(blob)} bytes, tail={len(patch.tail)} B, relocs={len(patch.relocs)}, resident_id={rid:#010x}")


if __name__ == "__main__":
    main()
