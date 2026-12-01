#!/usr/bin/env python3
"""Build a read-only zero-edit WL.PATCH for Nikon Z30 (v2.2 loader):
  1. Waits 1.5s after boot (LCD ON) and snapshots:
       +0x000 (0x080 B): SPI9  0x2C0A0900..0x2C0A097F
       +0x080 (0x500 B): GPIO  0x04282000..0x042824FF (DATA/DIR/MUX/PULL/+0x400)
  2. Waits 4.5s (user closes flip screen -> LCD OFF) and takes Snapshot 2:
       +0x580 (0x080 B): SPI9  0x2C0A0900..0x2C0A097F
       +0x600 (0x500 B): GPIO  0x04282000..0x042824FF
  3. Writes 2,816 B (0xB00 B) to A:\\Z30\\LCDDIFF.BIN.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from z30_extensions.assembly import assemble, constant as c, invoke as n
from z30_extensions import card
from z30_extensions.features.card import loader as cl

SNAP_SIZE = 0x0580    # 0x80 (SPI9) + 0x500 (GPIO)
TOTAL_SIZE = SNAP_SIZE * 2  # 0x0B00 = 2,816 B
MAX_CODE = 1024
DUMP_PATH = "A:\\Z30\\LCDDIFF.BIN"
CACHE_CLEAN = 0x10204B0C
SLEEP_MS = 0x1021994A


def source():
    return f"""
        push {{r4-r11,lr}};
        sub sp,#64;
        mov r11,sp;
        movs r4,#0;

        {c('r0', TOTAL_SIZE)} movs r1,#0; {n(cl.POOL_ALLOC)}
        cmp r0,#0; beq.w fail;
        mov r4,r0;

        // Wait 1.5s so LCD is fully ON
        movw r0,#1500; {n(SLEEP_MS)}

        // Snapshot 1 (LCD ON) at r4 + 0x000
        mov r0,r4;
        bl take_snapshot;

        // Wait 4.5s while user closes flip screen (LCD OFF)
        movw r0,#4500; {n(SLEEP_MS)}

        // Snapshot 2 (LCD OFF) at r4 + 0x580
        add r0,r4,#{SNAP_SIZE};
        bl take_snapshot;

        // Write A:\\Z30\\LCDDIFF.BIN
        mov r0,r11; movs r1,#48; {n(cl.MEMSET)}
        mvn r0,#0; str r0,[r11,#8];
        mov r0,r11; adr.w r1,dump_path; {n(cl.SET_PATH)}
        mov r0,r11; {c('r1', cl.CREATE)} movs r2,#0; {n(cl.OPEN)}
        mov r7,r0;
        {c('r1', cl.SUCCESS)} cmp r7,r1; bne fail;
        ldr r0,[r11,#8]; cmp r0,#0; blt fail;

        mov r0,r4; {c('r1', TOTAL_SIZE)} {n(CACHE_CLEAN)}
        movs r0,#0; str r0,[r11,#48];
        ldr r0,[r11,#8]; mov r1,r4; {c('r2', TOTAL_SIZE)} add r3,r11,#48; {n(cl.FD_WRITE)}
        mov r6,r0;
        mov r0,r11; {n(cl.CLOSE)}
        cmp r6,#0; bne fail;

        mov r0,r4; {n(cl.POOL_FREE)}
        movs r0,#1;
        add sp,#64; pop {{r4-r11,pc}};

    fail:
        cmp r4,#0; beq fail_ret;
        mov r0,r4; {n(cl.POOL_FREE)}
    fail_ret:
        movs r0,#0;
        add sp,#64; pop {{r4-r11,pc}};

    // take_snapshot(r0 = dst) -> copies 0x80 B SPI9 + 0x500 B GPIO
    take_snapshot:
        push {{r1-r3,lr}};
        {c('r1', 0x2C0A0900)}
        movs r2,#0x20;
        bl copy_words;
        {c('r1', 0x04282000)}
        {c('r2', 0x140)}
        bl copy_words;
        pop {{r1-r3,pc}};

    copy_words:
        ldr r3,[r1],#4;
        str r3,[r0],#4;
        subs r2,#1;
        bne copy_words;
        bx lr;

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
        pad = (-len(blob)) % 4
        links[base] = blob + bytes(pad)
    first, second, third = (links[b] for b in (card.LINK_BASE,) + card.CHECK_BASES)
    delta = card.CHECK_BASES[0] - card.LINK_BASE
    moved = card.CHECK_BASES[1] - card.LINK_BASE
    relocs = card.find_relocs(first, second, delta, "lcd_diff")
    if card.relocate(first, relocs, moved) != third:
        raise ValueError("lcd_diff relocations failed")
    return card.CardPatch(resident_id=resident_id, tail=first, relocs=relocs, edits=[], init=[0])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--resident-id", default="0xf9eb127c")
    p.add_argument("--output", type=Path, default=Path("output/lcd-diff"))
    a = p.parse_args()
    rid = int(a.resident_id, 0)
    patch = build_patch(rid)
    blob = card.pack(patch)
    out = a.output / "Z30" / "WL.PATCH"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    print(f"Built {out}: {len(blob)} bytes, tail={len(patch.tail)} B, resident_id={rid:#010x}")


if __name__ == "__main__":
    main()
