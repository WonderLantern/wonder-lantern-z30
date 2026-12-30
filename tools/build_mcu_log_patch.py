#!/usr/bin/env python3
# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Build a read-only ExMCU TX sniffer WL.PATCH (hooks 0x100594A8 for 6 seconds
and dumps all captured ExMCU TX frames to A:\\Z30\\MCULOG.BIN).

File format of A:\\Z30\\MCULOG.BIN:
  0x0000: 16-byte header: magic 'MCUL', version (1), data_bytes, record_count
  0x0010: sequence of variable-length 4-byte-aligned records:
            +0x00 u32 cntpct_lo (48 MHz tick)
            +0x04 u32 (channel_id) | (queue_id << 8) | (copy_len << 16)
            +0x08 u32 orig_len
            +0x0C u32 payload_ptr
            +0x10 copy_len bytes (padded to 4-byte boundary; max 64 B/record)
"""

import argparse
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from z30_extensions.assembly import assemble, constant as c, invoke as n
from z30_extensions import card
from z30_extensions.features.card import loader as cl

MAGIC = 0x4C55434D  # 'MCUL'
VERSION = 1
LOG_CAP = 0x4000
MAX_COPY = 64
MAX_CODE = 1024
DUMP_PATH = "A:\\Z30\\MCULOG.BIN"
CACHE_CLEAN = 0x10204B0C
SLEEP_MS = 0x1021994A

HOOK_VA = 0x100594A8
HOOK_EXPECTED = bytes.fromhex("2de9f0474b68f022")  # push.w {r4-r10,lr}; ldr r3,[r1,#4]; movs r2,#0xf0
HOOK_RESUME = 0x100594B1  # Thumb address of 0x100594B0 (sub sp, #0x18)


def source():
    # Layout in tail:
    #   offset 0: on_load(info, tail_base, tail_size)
    #   label hook_entry: ExMCU TX hook called from 0x100594A8
    #   label state_block (16 B): [buf_ptr, pos, count, active]
    return f"""
        // on_load(info, tail_base, tail_size)
        push {{r4-r11,lr}};
        sub sp,#64;
        mov r11,sp;
        movs r0,#0;
        str r0,[r11,#52];               // open_flag = 0
        movs r4,#0;

        // Allocate LOG_CAP + 16 bytes from stock pool
        {c('r0', LOG_CAP + 16)} movs r1,#0; {n(cl.POOL_ALLOC)}
        cmp r0,#0; beq.w fail;
        mov r4,r0;

        // Zero header
        mov r0,r4; movs r1,#16; {n(cl.MEMSET)}

        // Arm state_block: buf = r4 + 16, pos = 0, count = 0, active = 1
        adr.w r5,state_block;
        add r0,r4,#16;
        str r0,[r5,#0];                 // buf_ptr
        movs r0,#0;
        str r0,[r5,#4];                 // pos = 0
        str r0,[r5,#8];                 // count = 0
        dmb sy;
        movs r0,#1;
        str r0,[r5,#12];                // active = 1

        // Sleep 6 seconds (60 x 100ms) while hook captures ExMCU TX frames
        movs r6,#60;
    wait_loop:
        movs r0,#100; {n(SLEEP_MS)}
        subs r6,#1;
        bne wait_loop;

        // Disarm hook and wait 100ms for any in-flight call to exit
        adr.w r5,state_block;
        movs r0,#0;
        str r0,[r5,#12];                // active = 0
        dmb sy;
        movs r0,#100; {n(SLEEP_MS)}

        // Fill 16-byte file header at r4
        {c('r0', MAGIC)} str r0,[r4,#0];
        movs r0,#{VERSION}; str r0,[r4,#4];
        ldr r6,[r5,#4]; str r6,[r4,#8]; // data_bytes = pos
        ldr r0,[r5,#8]; str r0,[r4,#12];// record_count

        // Open A:\\Z30\\MCULOG.BIN
        mov r0,r11; movs r1,#48; {n(cl.MEMSET)}
        mvn r0,#0; str r0,[r11,#8];
        mov r0,r11; adr.w r1,dump_path; {n(cl.SET_PATH)}
        mov r0,r11; {c('r1', cl.CREATE)} movs r2,#0; {n(cl.OPEN)}
        mov r7,r0;
        ldr r0,[r11,#8]; cmp r0,#0; blt check_open;
        movs r0,#1; str r0,[r11,#52];
    check_open:
        {c('r1', cl.SUCCESS)} cmp r7,r1; bne.w fail;
        ldr r0,[r11,#8]; cmp r0,#0; blt.w fail;

        // Write 16 + pos bytes
        mov r0,r4; add r1,r6,#16; bl write_buf;
        cmp r0,#1; bne.w fail;

        // Close & free
        mov r0,r11; {n(cl.CLOSE)}
        movs r1,#0; str r1,[r11,#52];
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne fail;
        mov r0,r4; {n(cl.POOL_FREE)}
        movs r0,#1;
        add sp,#64; pop {{r4-r11,pc}};

    fail:
        adr.w r5,state_block;
        movs r0,#0; str r0,[r5,#12];
        ldr r0,[r11,#52]; cmp r0,#0; beq fail_free;
        mov r0,r11; {n(cl.CLOSE)}
    fail_free:
        cmp r4,#0; beq fail_ret;
        mov r0,r4; {n(cl.POOL_FREE)}
    fail_ret:
        movs r0,#0;
        add sp,#64; pop {{r4-r11,pc}};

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
    hook_entry:
        push {{r0-r7,r12,lr}};
        adr.w r4,state_block;
        ldr r5,[r4,#12];                // active?
        cmp r5,#0; beq hook_done;

        // r0 = channel_id, r1 = encoded_desc ([0]=ptr, [4]=len, [8]=queue_id)
        ldr r6,[r1,#0];                 // payload_ptr
        ldr r7,[r1,#4];                 // orig_len
        ldrb r2,[r1,#8];                // queue_id
        mov r3,r7;
        cmp r3,#{MAX_COPY}; bls len_ok;
        movs r3,#{MAX_COPY};
    len_ok:
        // padded = (copy_len + 3) & ~3
        adds r5,r3,#3;
        bic r5,r5,#3;
        adds r5,r5,#16;                 // record total size

        // Reserve space in buffer (single-writer under ExMCU mutex, disable IRQ briefly)
        mrs r12,cpsr;
        cpsid i;
        ldr r2,[r4,#4];                 // old pos
        add r5,r2,r5;                   // new pos
        {c('lr', LOG_CAP)}
        cmp r5,lr; bhi hook_full;
        str r5,[r4,#4];                 // update pos
        ldr r5,[r4,#8];
        adds r5,#1;
        str r5,[r4,#8];                 // count++
        msr cpsr_c,r12;

        // Write record at buf + old_pos
        ldr r5,[r4,#0];
        add r5,r5,r2;                   // dst = buf + old_pos
        mrrc p15,#0,r2,lr,c14;          // r2 = cntpct_lo
        str r2,[r5,#0];
        ldrb r2,[r1,#8];                // queue_id
        uxtb r0,r0;
        orr r0,r0,r2,lsl #8;
        orr r0,r0,r3,lsl #16;
        str r0,[r5,#4];                 // ch | (q<<8) | (copy_len<<16)
        str r7,[r5,#8];                 // orig_len
        str r6,[r5,#12];                // payload_ptr
        add r5,r5,#16;
        cmp r3,#0; beq hook_done;
        cmp r6,#0; beq hook_done;
    cp_bytes:
        ldrb r2,[r6],#1;
        strb r2,[r5],#1;
        subs r3,#1;
        bne cp_bytes;
        b hook_done;

    hook_full:
        msr cpsr_c,r12;
    hook_done:
        pop {{r0-r7,r12,lr}};
        // Replay overwritten instructions from 0x100594A8..0x100594AF
        push.w {{r4-r10,lr}};
        ldr r3,[r1,#4];
        movs r2,#0xf0;
        .balign 4;
        ldr.w pc,[pc,#0];
        .word {HOOK_RESUME};

        .balign 4;
    state_block:
        .word 0, 0, 0, 0;
    dump_path:
        .byte {','.join(str(b) for b in (DUMP_PATH.encode('ascii') + bytes(1)))};
        .balign 4;
    """


def clean_source():
    lines = []
    for line in source().splitlines():
        code = line.split("//", 1)[0].strip()
        if code:
            lines.append(code)
    return "\n".join(lines)


def find_hook_offset(blob):
    # Locate push {r0-r7,r12,lr} (2d e9 ff 50) — our hook_entry prologue
    sig = bytes.fromhex("2de9ff50")
    idx = blob.find(sig)
    if idx < 0:
        raise ValueError("hook_entry signature not found")
    return idx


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
    relocs = card.find_relocs(first, second, delta, "mcu_log")
    if card.relocate(first, relocs, moved) != third:
        raise ValueError("mcu_log relocations do not reproduce the third link")

    hook_off = find_hook_offset(first)
    # Build 8-byte Thumb-2 trampoline at 0x100594A8:
    #   ldr.w pc, [pc, #0]  -> df f8 00 f0
    #   .word (LINK_BASE + hook_off) | 1
    hook_target = (card.LINK_BASE + hook_off) | 1
    tramp = bytes.fromhex("dff800f0") + struct.pack("<I", hook_target)
    # Reloc at offset 4 inside the edit (ABS32 -> type 0)
    edit = card.CardEdit(
        address=HOOK_VA,
        expected=HOOK_EXPECTED,
        replacement=tramp,
        relocs=[(4, 0)],
    )
    return card.CardPatch(
        resident_id=resident_id,
        tail=first,
        relocs=relocs,
        edits=[edit],
        init=[0],
    )


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--resident-id", default="0xfb4015b4")
    p.add_argument("--output", type=Path, default=Path("output/mcu-log"))
    a = p.parse_args()
    rid = int(a.resident_id, 0)
    patch = build_patch(rid)
    blob = card.pack(patch)
    out = a.output / "Z30" / "WL.PATCH"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(blob)
    print(f"Built {out}: {len(blob)} bytes, tail={len(patch.tail)} B, edits={len(patch.edits)}, resident_id={rid:#010x}")


if __name__ == "__main__":
    main()
