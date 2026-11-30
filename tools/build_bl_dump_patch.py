#!/usr/bin/env python3
"""Build a read-only zero-edit WL.PATCH that dumps Z30's 128 KB NOR BootLoader
(0x10000000..0x1001FFFF) to A:\\Z30\\BLDUMP.BIN on normal boot.

- Zero edits to stock firmware (edits=[]).
- Zero NOR writes.
- Uses ATS1CPR translation check before reading 0x10000000.
- Copies 128 KB in 8 x 16 KB chunks through a 16 KB pool bounce buffer.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from z30_extensions.assembly import assemble, constant as c, invoke as n
from z30_extensions import card
from z30_extensions.features.card import loader as cl

BL_BASE = 0x10000000
CHUNK_SIZE = 0x4000   # 16 KB
NUM_CHUNKS = 8        # 8 * 16 KB = 128 KB (0x20000)
MAX_CODE = 1024
DUMP_PATH = "A:\\Z30\\BLDUMP.BIN"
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

        // Wait 1.0s after boot so SD filesystem is fully ready
        movw r0,#1000; {n(SLEEP_MS)}

        // Guard 0x10000000 with ATS1CPR before reading
        {c('r0', BL_BASE)}
        mcr p15,#0,r0,c7,c8,#0;
        isb sy;
        mrc p15,#0,r0,c7,c4,#0;
        tst r0,#1; bne.w fail;

        // Allocate 16 KB bounce buffer from stock pool
        {c('r0', CHUNK_SIZE)} movs r1,#0; {n(cl.POOL_ALLOC)}
        cmp r0,#0; beq.w fail;
        mov r4,r0;

        // Open A:\\Z30\\BLDUMP.BIN for creation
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

        // Copy & write 8 x 16 KB = 128 KB (0x10000000..0x1001FFFF)
        {c('r5', BL_BASE)}
        movs r7,#{NUM_CHUNKS};
    chunk_loop:
        mov r0,r4;
        mov r1,r5;
        {c('r2', CHUNK_SIZE // 4)}
        bl copy_words;

        mov r0,r4;
        {c('r1', CHUNK_SIZE)}
        bl write_buf;
        cmp r0,#1; bne.w fail;

        {c('r0', CHUNK_SIZE)}
        add r5,r5,r0;
        subs r7,#1;
        bne chunk_loop;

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
    relocs = card.find_relocs(first, second, delta, "bl_dump")
    if card.relocate(first, relocs, moved) != third:
        raise ValueError("bl_dump relocations do not reproduce the third link")
    return card.CardPatch(resident_id=resident_id, tail=first, relocs=relocs, edits=[], init=[0])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--resident-id", default="0xfb4015b4")
    p.add_argument("--output", type=Path, default=Path("output/bl-dump"))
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
