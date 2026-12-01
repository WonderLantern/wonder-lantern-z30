#!/usr/bin/env python3
"""Build a read-only zero-edit WL.PATCH (v2.2 loader) to test SAPP.BIN's EXACT DISP1 reset + re-init
on top of stock PLL8/CRG/SyncGen:
  1. Waits 2.0s after normal boot (LCD is ON).
  2. Enters pure bare-metal mode (cpsid if).
  3. Stops DISP1 (0x20145200 = 2), asserts & releases all 6 DISP1 resets, replays ALL live
     LCDDUMP.BIN 0x20144000/5000/6000 registers, sets zero-DMA bright white background
     (0x20145618 = 0x03EBEBEB), and starts DISP1 (0x20145300=0x11, 0x20145100=1, 0x20145200=0x11).
  4. Pulls LCD_RST LOW 1.5s -> HIGH 20ms -> sends exact 45-word SPI9 init.
  5. Blinks green SD LED continuously.
"""

import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))

from z30_extensions.assembly import assemble, constant as c, invoke as n
from z30_extensions import card
# The bare-metal SAPP builder moved to the sibling repo z30-sapp (sapp/build.py).
sys.path.insert(0, str(ROOT.parent / "z30-sapp"))
from sapp import build as bsd

MAX_CODE = 4096
SLEEP_MS = 0x1021994A


def build_disp1_writes():
    b = Path("build/z30-hw-capture/LCDDUMP.BIN").read_bytes()
    def u32(o): return int.from_bytes(b[o:o+4], "little")
    writes = [
        # SyncGen ch 10 full reset + re-init (verbatim from SAPP.BIN!)
        (0x20145200, 0x00000002),
        (0x20060034, 0x00000101),
        (0x20060034, 0x00000119),
        (0x20060000, 0x00000000),
        (0x20060008, 0x00000800),
    ]
    for r in range(0, 0x100, 4):
        v = u32(0x0840 + r)
        if v and r not in (0x00, 0x04, 0x08, 0x0c, 0x10, 0x14, 0x18, 0x1c, 0x20, 0x24, 0x34):
            writes.append((0x20060000 + r, v))
    writes.extend([
        (0x20063290, 0x0323029b),
        (0x20063294, 0x00000705),
        (0x20063298, 0x0000ffff),
        (0x2006329c, 0x029b0000),
        (0x200632a0, 0x00000000),
        (0x200632a4, 0x00000004),
        (0x200632a8, 0x00000000),
        (0x200632ac, 0x00011002),
        (0x200632b0, 0x00000001),
        (0x2006009c, 0x00000003),
        (0x20060004, 0x00000000),
        (0x2006000c, 0x00000800),
        (0x200632b0, 0x00000001),
        (0x20060010, 0x00000001),
        (0x20060018, 0x00000000),
        (0x20060020, 0x00000400),
        (0x200632d0, 0x00000400),
        (0x200632d4, 0x00000001),
        (0x200632f8, 0x00000004),
        (0x20060020, 0x00000503),
        # DISP1 6-block reset + re-init
        (0x20144000, 0x00000001),
        (0x20146000, 0x00000001),
        (0x20147000, 0x00000001),
        (0x20145000, 0x00000001),
        (0x2014D100, 0x00000001),
        (0x2014E000, 0x00000001),
        (0x20141100, 0x00000002),
        (0x20145100, 0x00000001),
        (0x20144000, 0x00000000),
        (0x20146000, 0x00000000),
        (0x20147000, 0x00000000),
        (0x20145000, 0x00000000),
        (0x2014E000, 0x00000000),
        (0x2014D100, 0x00000000),
    ])
    fb_regs = {0x20144210, 0x20144220, 0x20146440, 0x201464c0}
    triggers = {0x20144100, 0x20145100, 0x20145200, 0x20146100, 0x20145300}
    for idx, base_va in enumerate([0x20144000, 0x20145000, 0x20146000]):
        bo = 0x09C0 + idx * 0x700
        for r in range(0, 0x700, 4):
            va = base_va + r
            v = u32(bo + r)
            if v and va not in triggers and va not in fb_regs:
                writes.append((va, v))
    writes.extend([
        (0x2014D000, 0x00000001),
        (0x2014D004, 0x00000002),
        (0x2014C0A0, 0x00000001),
        (0x20144110, 0x00000000),
        (0x20146110, 0x00000000),
        (0x20145618, 0x03EBEBEB),
        (0x20145300, 0x00000011),
        (0x20145100, 0x00000001),
        (0x20145200, 0x00000011),
        (0x00000000, 0x00000000),
    ])
    return writes


def source(writes, spi_pre, spi_post):
    pre_bytes = ",".join(f"{w & 0xFF},{(w >> 8) & 0xFF}" for w in spi_pre)
    post_bytes = ",".join(f"{w & 0xFF},{(w >> 8) & 0xFF}" for w in spi_post)
    reg_words = "\n".join(f"        .word 0x{a:08x}, 0x{v:08x};" for a, v in writes)
    return f"""
        push {{r4-r11,lr}};

        movw r0,#2000; {n(SLEEP_MS)}
        cpsid if;

        // 0. Run SAPP.BIN's EXACT DISP1 reset + re-init + zero-DMA white background!
        adr.w r5,disp_tbl;
    disp_lp:
        ldr r0,[r5],#4;
        ldr r1,[r5],#4;
        cmp r0,#0; beq disp_done;
        str r1,[r0];
        b disp_lp;
    disp_done:
        {c('r0', 20000)}
        bl delay_us;

        // 1. Pull LCD_RST (0x0428201C bit 3) LOW 1.5s -> HIGH 20ms
        {c('r4', 0x04282000)}
        {c('r0', (1 << 3) << 16)}
        str r0,[r4,#0x1c];
        {c('r0', 1500000)}
        bl delay_us;

        {c('r0', ((1 << 3) << 16) | (1 << 3))}
        str r0,[r4,#0x1c];
        {c('r0', 20000)}
        bl delay_us;

        // 2. Full SPI9 soft-reset & init IDENTICAL to SAPP.BIN
        {c('r8', 0x2C0A0900)}
        movs r0,#1; str r0,[r8,#0x60];
        movs r0,#0; str r0,[r8,#0x60];
        str r0,[r8,#0x3c];
        movs r0,#0x3f; str r0,[r8,#0x0c];
        movw r0,#0x0800; str r0,[r8,#0x10];
        movs r0,#0x31; str r0,[r8,#0x08];
        movs r0,#0; str r0,[r8,#0x38]; str r0,[r8,#0x18]; str r0,[r8,#0x1c];
        movw r0,#0x6798; str r0,[r8,#0x34];
        movs r0,#0x10; str r0,[r8,#0x48];
        movs r0,#0; str r0,[r8,#0x3c];
        movw r0,#0x0808; str r0,[r8,#0x4c];

        // 3. Send exact 40-word spi_pre + 95ms + 5-word spi_post
        adr.w r5,spi_pre_tbl;
        movs r6,#{len(spi_pre)};
    pre_lp:
        ldrh r0,[r5],#2;
        bl spi9_send_bare;
        subs r6,#1; bne pre_lp;

        {c('r0', 95000)}
        bl delay_us;

        adr.w r5,spi_post_tbl;
        movs r6,#{len(spi_post)};
    post_lp:
        ldrh r0,[r5],#2;
        bl spi9_send_bare;
        subs r6,#1; bne post_lp;

    led_lp:
        {c('r0', 0x02000200)} str r0,[r4,#0x20];
        {c('r0', 250000)} bl delay_us;
        {c('r0', 0x02000000)} str r0,[r4,#0x20];
        {c('r0', 250000)} bl delay_us;
        b led_lp;

    delay_us:
        push {{r1-r3,lr}};
        movs r3,#48;
        mul r3,r0,r3;
        mrrc p15,#0,r1,r2,c14;
    du_lp:
        mrrc p15,#0,r0,r2,c14;
        subs r0,r0,r1;
        cmp r0,r3;
        blo du_lp;
        pop {{r1-r3,pc}};

    spi9_send_bare:
        push {{r1-r3,r5,lr}};
        mov r5,r0;
        {c('r0', 0x01000000)} str r0,[r4,#0x10];
        movs r0,#5; bl delay_us;
        movs r0,#0; str r0,[r8,#0x20]; str r0,[r8,#0x3c];
        movs r0,#0x3f; str r0,[r8,#0x0c];
        movw r0,#0x1ff; str r0,[r8,#0x28];
        movs r0,#0x3f; str r0,[r8,#0x0c];
        movw r0,#0x801; str r0,[r8,#0x4c];
        movs r0,#0x84; str r0,[r8,#0x20];
        movs r0,#1; str r0,[r8,#0x3c];
        str r5,[r8,#0x00];
        movw r2,#60000;
    s9_poll:
        ldr r0,[r8,#0x14];
        tst r0,#(1 << 5);
        beq s9_done;
        subs r2,#1; bne s9_poll;
    s9_done:
        ldr r0,[r8,#0x04];
        movs r0,#25; bl delay_us;
        ldr r0,[r8,#0x24];
        str r0,[r8,#0x28];
        movs r0,#7; str r0,[r8,#0x28];
        movs r0,#0x84; str r0,[r8,#0x20];
        movs r0,#0; str r0,[r8,#0x20]; str r0,[r8,#0x64]; str r0,[r8,#0x3c];
        movw r0,#0x800; str r0,[r8,#0x10];
        {c('r0', 0x01000100)} str r0,[r4,#0x10];
        movs r0,#10; bl delay_us;
        pop {{r1-r3,r5,pc}};

        .balign 4;
    spi_pre_tbl:
        .byte {pre_bytes};
        .balign 4;
    spi_post_tbl:
        .byte {post_bytes};
        .balign 4;
    disp_tbl:
{reg_words}
    """


def clean_source(writes, spi_pre, spi_post):
    return "\n".join(
        ln.split("//", 1)[0].strip()
        for ln in source(writes, spi_pre, spi_post).splitlines()
        if ln.split("//", 1)[0].strip()
    )


def build_patch(resident_id):
    _, spi_pre, spi_post = bsd.load_dump_tables()
    writes = build_disp1_writes()
    asm = clean_source(writes, spi_pre, spi_post)
    links = {}
    for base in (card.LINK_BASE,) + card.CHECK_BASES:
        blob = assemble(asm, base, MAX_CODE)
        pad = (-len(blob)) % 4
        links[base] = blob + bytes(pad)
    first, second, third = (links[b] for b in (card.LINK_BASE,) + card.CHECK_BASES)
    delta = card.CHECK_BASES[0] - card.LINK_BASE
    moved = card.CHECK_BASES[1] - card.LINK_BASE
    relocs = card.find_relocs(first, second, delta, "lcd_reinit")
    if card.relocate(first, relocs, moved) != third:
        raise ValueError("lcd_reinit relocations failed")
    return card.CardPatch(resident_id=resident_id, tail=first, relocs=relocs, edits=[], init=[0])


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--resident-id", default="0xf9eb127c")
    p.add_argument("--output", type=Path, default=Path("output/lcd-reinit"))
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
