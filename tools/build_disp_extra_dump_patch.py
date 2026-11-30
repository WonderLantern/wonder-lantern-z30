#!/usr/bin/env python3
"""Build a read-only zero-edit WL.PATCH that dumps the 5 remaining live Z30
display/sysctl/clock-switch MMIO blocks (while LCD is ON) to A:\\Z30\\DISPEX.BIN:
  +0x000 (0x200 B): 0x04280000..0x042801FF  (SysCtl / Power Domains / Bus Mux)
  +0x200 (0x100 B): 0x04287000..0x042870FF  (Clock Switch / Display Clock Gate)
  +0x300 (0x300 B): 0x2014C000..0x2014C2FF  (DISP Output Bridge)
  +0x600 (0x300 B): 0x2014D000..0x2014D2FF  (DISP Global Master D004/D100/D200)
  +0x900 (0x100 B): 0x2014E000..0x2014E0FF  (DISP Global Control)
Total = 0x0A00 (2,560 bytes). Zero stock code/RAM/MMIO writes.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from z30_extensions.assembly import assemble, constant as c, invoke as n
from z30_extensions import card
from z30_extensions.features.card import loader as cl

TOTAL_SIZE = 0x0040
MAX_CODE = 1024
DUMP_PATH = "A:\\Z30\\DISPEX.BIN"
CACHE_CLEAN = 0x10204B0C
SLEEP_MS = 0x1021994A


def source():
    return f"""
        push {{r4-r11,lr}};
        sub sp,#64;
        mov r11,sp;
        movs r0,#0;
        str r0,[r11,#52];
        movs r4,#0;

        // Wait 1.0s after normal boot so LCD is fully ON
        movw r0,#1000; {n(SLEEP_MS)}

        // Allocate 64 B bounce buffer
        {c('r0', TOTAL_SIZE)} movs r1,#0; {n(cl.POOL_ALLOC)}
        cmp r0,#0; beq.w fail;
        mov r4,r0;

        mov r0,r4;
        // 8 SysCtl regs from 0x04280000
        {c('r1', 0x04280000)}
        ldr r3,[r1,#0x24]; str r3,[r0],#4;
        ldr r3,[r1,#0x64]; str r3,[r0],#4;
        ldr r3,[r1,#0x6c]; str r3,[r0],#4;
        ldr r3,[r1,#0x78]; str r3,[r0],#4;
        ldr r3,[r1,#0x7c]; str r3,[r0],#4;
        ldr r3,[r1,#0x80]; str r3,[r0],#4;
        ldr r3,[r1,#0x84]; str r3,[r0],#4;
        ldr r3,[r1,#0x88]; str r3,[r0],#4;
        // 3 Clock-Switch regs from 0x04287000
        {c('r1', 0x04287000)}
        ldr r3,[r1,#0x00]; str r3,[r0],#4;
        ldr r3,[r1,#0x04]; str r3,[r0],#4;
        ldr r3,[r1,#0x08]; str r3,[r0],#4;
        // 4 DISP global master regs from 0x2014D000
        {c('r1', 0x2014D000)}
        ldr r3,[r1,#0x00];  str r3,[r0],#4;
        ldr r3,[r1,#0x04];  str r3,[r0],#4;
        ldr r3,[r1,#0x100]; str r3,[r0],#4;
        ldr r3,[r1,#0x200]; str r3,[r0],#4;
        // 1 DISP global ctrl reg 0x2014E000
        {c('r1', 0x2014E000)}
        ldr r3,[r1,#0x00];  str r3,[r0],#4;

        // Open A:\\Z30\\DISPEX.BIN for creation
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

        mov r0,r4; {c('r1', TOTAL_SIZE)} bl write_buf;
        cmp r0,#1; bne.w fail;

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
    return "\n".join(ln.split("//", 1)[0].strip() for ln in source().splitlines() if ln.split("//", 1)[0].strip())


def build_patch(resident_id):
    asm = clean_source()
    links = {}
    for base in (card.LINK_BASE,) + card.CHECK_BASES:
        blob = assemble(asm, base, MAX_CODE)
        links[base] = blob + bytes((-len(blob)) % 4)
    first, second, third = (links[b] for b in (card.LINK_BASE,) + card.CHECK_BASES)
    relocs = card.find_relocs(first, second, card.CHECK_BASES[0] - card.LINK_BASE, "dispex_dump")
    if card.relocate(first, relocs, card.CHECK_BASES[1] - card.LINK_BASE) != third:
        raise ValueError("dispex_dump relocations failed")
    return card.CardPatch(resident_id=resident_id, tail=first, relocs=relocs, edits=[], init=[0])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="output/dispex-dump/Z30/WL.PATCH")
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
