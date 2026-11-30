#!/usr/bin/env python3
"""Build a read-only zero-edit WL.PATCH that dumps PWM timer channels 2 & 3
(0x2C011200..0x2C0113FF, 512 bytes — the SAPP->MAIN surviving mailbox!)
to A:\\Z30\\MBOX.BIN on normal boot.
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from z30_extensions.assembly import assemble, constant as c, invoke as n
from z30_extensions import card
from z30_extensions.features.card import loader as cl

MBOX_BASE = 0x2C011200
MBOX_SIZE = 0x0200    # 512 bytes (ch 2 + ch 3)
MAX_CODE = 1024
DUMP_PATH = "A:\\Z30\\MBOX.BIN"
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

        // Wait 1.0s after boot so SD filesystem is ready
        movw r0,#1000; {n(SLEEP_MS)}

        // Allocate 512 B bounce buffer
        {c('r0', MBOX_SIZE)} movs r1,#0; {n(cl.POOL_ALLOC)}
        cmp r0,#0; beq.w fail;
        mov r4,r0;

        // Copy 0x2C011200..0x2C0113FF (128 words)
        mov r0,r4;
        {c('r1', MBOX_BASE)}
        movs r2,#{MBOX_SIZE // 4};
        bl copy_words;

        // Bonus probe: under cpsid if for ~50ms while LCD is ON, does 0x20145214 actually set?
        // Store pre-clear, post-50ms 0x20145214, and 0x20145210 at MBOX.BIN+0x1F0..0x1FB!
        cpsid if;
        {c('r1', 0x20145214)}
        ldr r2,[r1];
        str r2,[r4,#0x1F0];             // pre-clear 0x20145214
        {c('r2', 0x0011F1F1)}
        str r2,[r1];                    // W1C clear
        {c('r3', 2400000)}              // ~50ms spin loop
    vsync_spin:
        subs r3,#1;
        bne vsync_spin;
        ldr r2,[r1];
        str r2,[r4,#0x1F4];             // post-50ms 0x20145214!
        {c('r1', 0x20145210)}
        ldr r2,[r1];
        str r2,[r4,#0x1F8];             // live 0x20145210
        cpsie if;

        // Open A:\\Z30\\MBOX.BIN for creation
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

        mov r0,r4; {c('r1', MBOX_SIZE)} bl write_buf;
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
    relocs = card.find_relocs(first, second, card.CHECK_BASES[0] - card.LINK_BASE, "mbox_dump")
    if card.relocate(first, relocs, card.CHECK_BASES[1] - card.LINK_BASE) != third:
        raise ValueError("mbox_dump relocations failed")
    return card.CardPatch(resident_id=resident_id, tail=first, relocs=relocs, edits=[], init=[0])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--resident-id", default="0xfb4015b4")
    p.add_argument("--output", type=Path, default=Path("output/mbox-dump"))
    a = p.parse_args()
    rid = int(a.resident_id, 0)
    patch = build_patch(rid)
    blob = card.pack(patch)
    out = a.output / "Z30" / "WL.PATCH"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    print(f"Built {out}: {len(blob)} bytes, tail={len(patch.tail)} B, relocs={len(patch.relocs)}")


if __name__ == "__main__":
    main()
