#!/usr/bin/env python3
"""Build a read-only combined diagnostic WL.PATCH for Nikon Z30 (v2.2 loader):
  1. Immediately snapshots PWM global (0x2C010000..0xFF) + all 12 PWM channels
     (0x2C011000..0x2C011BFF, including SAPP->MAIN mailbox ch 2/3 at 0x2C011200..0x3FF)
     to A:\\Z30\\PWMBOX.BIN (3,328 B).
  2. Hooks ExMCU TX (0x100594A8) for 8 seconds (e.g., close & open flip screen)
     and writes all captured TX frames to A:\\Z30\\MCULOG2.BIN.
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
PWMBOX_SIZE = 0x0D00  # 0x100 (0x2C010000) + 0xC00 (0x2C011000..0x2C011BFF)
LOG_CAP = 0x4000
MAX_COPY = 64
MAX_CODE = 1536
PWM_PATH = "A:\\Z30\\PWMBOX.BIN"
MCU_PATH = "A:\\Z30\\MCULOG2.BIN"
CACHE_CLEAN = 0x10204B0C
SLEEP_MS = 0x1021994A

HOOK_VA = 0x100594A8
HOOK_EXPECTED = bytes.fromhex("2de9f0474b68f022")
HOOK_RESUME = 0x100594B1


def source():
    return f"""
        // on_load(info, tail_base, tail_size)
        push {{r4-r11,lr}};
        sub sp,#64;
        mov r11,sp;
        movs r4,#0;

        // Allocate LOG_CAP + 16 bytes (reused first for PWMBOX snapshot, then MCULOG2)
        {c('r0', LOG_CAP + 16)} movs r1,#0; {n(cl.POOL_ALLOC)}
        cmp r0,#0; beq.w fail;
        mov r4,r0;

        // --- Part 1: Immediately snapshot PWM global + ch 0..11 (incl. SAPP mailbox ch 2/3) ---
        mov r0,r4;
        {c('r1', 0x2C010000)}
        movs r2,#0x40;
        bl copy_words;
        {c('r1', 0x2C011000)}
        {c('r2', 0x300)}
        bl copy_words;

        // Wait 1.0s so SD filesystem is ready, then write A:\\Z30\\PWMBOX.BIN
        movw r0,#1000; {n(SLEEP_MS)}
        adr.w r0,pwm_path;
        mov r1,r4;
        {c('r2', PWMBOX_SIZE)}
        bl write_file;

        // --- Part 2: Arm ExMCU TX sniffer for 8 seconds (80 x 100ms) ---
        mov r0,r4; movs r1,#16; {n(cl.MEMSET)}
        adr.w r5,state_block;
        add r0,r4,#16;
        str r0,[r5,#0];                 // buf_ptr
        movs r0,#0;
        str r0,[r5,#4];                 // pos = 0
        str r0,[r5,#8];                 // count = 0
        dmb sy;
        movs r0,#1;
        str r0,[r5,#12];                // active = 1

        movs r6,#80;
    wait_loop:
        movs r0,#100; {n(SLEEP_MS)}
        subs r6,#1;
        bne wait_loop;

        // Disarm hook and wait 100ms
        adr.w r5,state_block;
        movs r0,#0;
        str r0,[r5,#12];
        dmb sy;
        movs r0,#100; {n(SLEEP_MS)}

        // Fill 16-byte MCUL header at r4
        {c('r0', MAGIC)} str r0,[r4,#0];
        movs r0,#{VERSION}; str r0,[r4,#4];
        ldr r6,[r5,#4]; str r6,[r4,#8];
        ldr r0,[r5,#8]; str r0,[r4,#12];

        // Write A:\\Z30\\MCULOG2.BIN (16 + pos bytes)
        adr.w r0,mcu_path;
        mov r1,r4;
        add r2,r6,#16;
        bl write_file;

        mov r0,r4; {n(cl.POOL_FREE)}
        movs r0,#1;
        add sp,#64; pop {{r4-r11,pc}};

    fail:
        adr.w r5,state_block;
        movs r0,#0; str r0,[r5,#12];
        cmp r4,#0; beq fail_ret;
        mov r0,r4; {n(cl.POOL_FREE)}
    fail_ret:
        movs r0,#0;
        add sp,#64; pop {{r4-r11,pc}};

    // copy_words(r0 = dst, r1 = src, r2 = word_count) -> advances r0, r1
    copy_words:
        ldr r3,[r1],#4;
        str r3,[r0],#4;
        subs r2,#1;
        bne copy_words;
        bx lr;

    // write_file(r0 = path_ptr, r1 = buf, r2 = len) -> r0 = 1/0 (uses r11 as 64B fd scratch)
    write_file:
        push {{r4-r7,lr}};
        mov r4,r0; mov r5,r1; mov r6,r2;
        mov r0,r11; movs r1,#48; {n(cl.MEMSET)}
        mvn r0,#0; str r0,[r11,#8];
        mov r0,r11; mov r1,r4; {n(cl.SET_PATH)}
        mov r0,r11; {c('r1', cl.CREATE)} movs r2,#0; {n(cl.OPEN)}
        mov r7,r0;
        {c('r1', cl.SUCCESS)} cmp r7,r1; bne wf_fail;
        ldr r0,[r11,#8]; cmp r0,#0; blt wf_fail;
        mov r0,r5; mov r1,r6; {n(CACHE_CLEAN)}
        movs r0,#0; str r0,[r11,#48];
        ldr r0,[r11,#8]; mov r1,r5; mov r2,r6; add r3,r11,#48; {n(cl.FD_WRITE)}
        cmp r0,#0; bne wf_close_fail;
        mov r0,r11; {n(cl.CLOSE)}
        movs r0,#1;
        pop {{r4-r7,pc}};
    wf_close_fail:
        mov r0,r11; {n(cl.CLOSE)}
    wf_fail:
        movs r0,#0;
        pop {{r4-r7,pc}};

        .balign 4;
    // ExMCU TX hook at 0x100594A8(r0 = channel_id, r1 = encoded_desc)
    hook_entry:
        push {{r0-r7,r12,lr}};
        adr.w r4,state_block;
        ldr r2,[r4,#12];
        cmp r2,#0; beq hook_exit;

        mrs r7,cpsr;
        cpsid i;

        ldr r5,[r4,#4];
        ldr r2,[r1,#4];
        mov r3,r2;
        cmp r3,#{MAX_COPY}; it hi; movhi r3,#{MAX_COPY};
        add r6,r3,#3;
        bic r6,r6,#3;
        add r6,r6,#16;
        add r12,r5,r6;
        {c('r6', LOG_CAP)}
        cmp r12,r6; bhi hook_unlock;

        ldr r6,[r4,#0];
        add r6,r6,r5;
        str r12,[r4,#4];
        ldr r12,[r4,#8];
        adds r12,#1;
        str r12,[r4,#8];

        mrrc p15,#0,r12,r5,c14;
        str r12,[r6,#0];
        ldrb r5,[r1,#8];
        and r0,r0,#0xff;
        orr r0,r0,r5,lsl #8;
        orr r0,r0,r3,lsl #16;
        str r0,[r6,#4];
        str r2,[r6,#8];
        ldr r5,[r1,#0];
        str r5,[r6,#12];

        cmp r3,#0; beq hook_unlock;
        cmp r5,#0; beq hook_unlock;
        add r6,r6,#16;
    copy_loop:
        ldrb r0,[r5],#1;
        strb r0,[r6],#1;
        subs r3,#1;
        bne copy_loop;

    hook_unlock:
        msr cpsr_c,r7;

    hook_exit:
        pop {{r0-r7,r12,lr}};
        push.w {{r4-r10,lr}};
        ldr r3,[r1,#4];
        movs r2,#0xf0;
        .balign 4;
        ldr.w pc,[pc,#0];
        .word {HOOK_RESUME};

        .balign 4;
    state_block:
        .word 0, 0, 0, 0;
    pwm_path:
        .byte {','.join(str(b) for b in (PWM_PATH.encode('ascii') + b'\x00'))};
        .balign 4;
    mcu_path:
        .byte {','.join(str(b) for b in (MCU_PATH.encode('ascii') + b'\x00'))};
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
    relocs = card.find_relocs(first, second, delta, "sapp_diag")
    if card.relocate(first, relocs, moved) != third:
        raise ValueError("sapp_diag relocations do not reproduce the third link")

    hook_off = find_hook_offset(first)
    hook_target = (card.LINK_BASE + hook_off) | 1
    tramp = bytes.fromhex("dff800f0") + struct.pack("<I", hook_target)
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
    p.add_argument("--resident-id", default="0xf9eb127c")
    p.add_argument("--output", type=Path, default=Path("output/sapp-diag"))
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
