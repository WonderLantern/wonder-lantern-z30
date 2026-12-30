# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Read-only SD-card load-time probe that dumps the runtime ARMv7-A L1 page table.

Runs as a zero-edit Z30/WL.PATCH loaded by the resident card loader (format 2,
INIT section). On load, it reads CPU/MMU CP15 registers, snapshots the 16 KiB
runtime L1 short-descriptor table pointed to by TTBR0 (verified readable via
ATS1CPR first), optionally snapshots up to 64 L2 coarse page tables referenced
by L1 type-1 entries, and writes the result to A:\\Z30\\L1DUMP.BIN.

Nothing in stock code, RAM, MMIO, or camera settings is modified.

File format (little-endian):
  0x0000  96-byte header (24 x uint32):
            magic ('WLL1'), version (1), header_bytes (96), flags,
            cpsr, midr, ctr, mpidr, id_mmfr0, sctlr, actlr,
            ttbr0, ttbr1, ttbcr, dacr, prrr, nmrr, vbar, contextidr, cbar,
            tail_base, ttbr0_par, l2_dumped, l2_total
          flags:
            bit 0 (0x1): 16384-byte runtime L1 table follows the header
            bit 1 (0x2): CBAR was read (ARM Cortex-A5/A7/A9/A15/A53 MIDR)
            bit 2 (0x4): L2 tables truncated (l2_total > MAX_L2)
  0x0060  16384-byte runtime L1 table (4096 x uint32), if flags & 1
  0x4060  l2_dumped records, each 1040 bytes:
            16-byte header (l1_index, l1_desc, l2_pa, l2_par)
            1024-byte L2 table (256 x uint32; zeroed if l2_par & 1 != 0)
"""
import struct

from ...assembly import assemble, constant as c, invoke as n
from ... import card
from ..card import loader as cl

MAGIC = 0x314C4C57  # 'WLL1'
VERSION = 1
HEADER_BYTES = 96
L1_ENTRIES = 4096
L1_BYTES = L1_ENTRIES * 4
L2_ENTRIES = 256
L2_BYTES = L2_ENTRIES * 4
L2_REC_HEADER = 16
L2_REC_BYTES = L2_REC_HEADER + L2_BYTES
MAX_L2 = 64
BUF_SIZE = 0x4800  # 0x0000 header, 0x0060 L2 scratch (1040B), 0x0800 L1 snapshot (16384B)
L2_SCRATCH_OFF = 0x0060
L1_SNAP_OFF = 0x0800
MAX_CODE = 1024
DUMP_PATH = 'A:\\Z30\\L1DUMP.BIN'
CACHE_CLEAN = 0x10204B0C  # stock d-cache clean to PoC by region, then DSB SY

FLAG_HAS_L1 = 1 << 0
FLAG_HAS_CBAR = 1 << 1
FLAG_L2_TRUNCATED = 1 << 2

HEADER_FIELDS = (
    'magic', 'version', 'header_bytes', 'flags',
    'cpsr', 'midr', 'ctr', 'mpidr', 'id_mmfr0', 'sctlr', 'actlr',
    'ttbr0', 'ttbr1', 'ttbcr', 'dacr', 'prrr', 'nmrr', 'vbar', 'contextidr', 'cbar',
    'tail_base', 'ttbr0_par', 'l2_dumped', 'l2_total',
)
HEADER_STRUCT = struct.Struct('<24I')
L2_HDR_STRUCT = struct.Struct('<4I')
assert HEADER_STRUCT.size == HEADER_BYTES


def source():
    """Thumb-2 source for the on_load(info, tail_base, tail_size) dumper."""
    return f'''
        push {{r4-r11,lr}};
        sub sp,#76;
        mov r11,sp;
        str r1,[r11,#56];               // tail_base
        movs r0,#0;
        str r0,[r11,#52];               // open_flag = 0
        str r0,[r11,#60];               // l2_dumped = 0
        str r0,[r11,#64];               // l2_total = 0
        str r0,[r11,#68];               // flags = 0
        movs r4,#0;

        // Allocate bounce buffer from stock pool
        {c('r0', BUF_SIZE)} movs r1,#0; {n(cl.POOL_ALLOC)}
        cmp r0,#0; beq.w fail;
        mov r4,r0;

        // Zero header
        mov r0,r4; movs r1,#{HEADER_BYTES}; {n(cl.MEMSET)}

        // Fixed header fields
        {c('r0', MAGIC)} str r0,[r4,#0x00];
        movs r0,#{VERSION}; str r0,[r4,#0x04];
        movs r0,#{HEADER_BYTES}; str r0,[r4,#0x08];
        ldr r0,[r11,#56]; str r0,[r4,#0x50];

        // CPU & MMU CP15 registers (read-only)
        mrs r0,cpsr;                    str r0,[r4,#0x10];
        mrc p15,#0,r0,c0,c0,#0;         str r0,[r4,#0x14];   // MIDR
        mrc p15,#0,r0,c0,c0,#1;         str r0,[r4,#0x18];   // CTR
        mrc p15,#0,r0,c0,c0,#5;         str r0,[r4,#0x1C];   // MPIDR
        mrc p15,#0,r0,c0,c1,#4;         str r0,[r4,#0x20];   // ID_MMFR0
        mrc p15,#0,r0,c1,c0,#0;         str r0,[r4,#0x24];   // SCTLR
        mrc p15,#0,r0,c1,c0,#1;         str r0,[r4,#0x28];   // ACTLR
        mrc p15,#0,r0,c2,c0,#0;         str r0,[r4,#0x2C];   // TTBR0
        mrc p15,#0,r0,c2,c0,#1;         str r0,[r4,#0x30];   // TTBR1
        mrc p15,#0,r0,c2,c0,#2;         str r0,[r4,#0x34];   // TTBCR
        mrc p15,#0,r0,c3,c0,#0;         str r0,[r4,#0x38];   // DACR
        mrc p15,#0,r0,c10,c2,#0;        str r0,[r4,#0x3C];   // PRRR
        mrc p15,#0,r0,c10,c2,#1;        str r0,[r4,#0x40];   // NMRR
        mrc p15,#0,r0,c12,c0,#0;        str r0,[r4,#0x44];   // VBAR
        mrc p15,#0,r0,c13,c0,#1;        str r0,[r4,#0x48];   // CONTEXTIDR

        // Guarded CBAR read (only on ARM Cortex-A5/A7/A9/A15/A53)
        mvn r0,#0; str r0,[r4,#0x4C];
        ldr r0,[r4,#0x14];
        lsrs r1,r0,#24; cmp r1,#0x41; bne no_cbar;
        ubfx r1,r0,#4,#12;
        movw r2,#0xC05; cmp r1,r2; beq read_cbar;
        movw r2,#0xC07; cmp r1,r2; beq read_cbar;
        movw r2,#0xC09; cmp r1,r2; beq read_cbar;
        movw r2,#0xC0F; cmp r1,r2; beq read_cbar;
        movw r2,#0xD03; cmp r1,r2; bne no_cbar;
    read_cbar:
        mrc p15,#4,r0,c15,c0,#0;        str r0,[r4,#0x4C];
        ldr r0,[r11,#68]; orr r0,r0,#{FLAG_HAS_CBAR}; str r0,[r11,#68];
    no_cbar:

        // Check TTBR0 base readability via ATS1CPR before copying L1 table
        ldr r5,[r4,#0x2C];
        bic r5,r5,#0x3F00;
        bic r5,r5,#0xFF;
        mov r0,r5;
        mcr p15,#0,r0,c7,c8,#0;
        isb sy;
        mrc p15,#0,r0,c7,c4,#0;
        str r0,[r4,#0x54];              // ttbr0_par
        tst r0,#1; bne skip_l1;

        // Snapshot 16 KiB L1 table to r4 + L1_SNAP_OFF
        add r0,r4,#{L1_SNAP_OFF};
        mov r1,r5;
        movw r2,#{L1_ENTRIES};
        bl copy_words;
        ldr r0,[r11,#68]; orr r0,r0,#{FLAG_HAS_L1}; str r0,[r11,#68];

        // Count L2 page tables in snapshot
        add r1,r4,#{L1_SNAP_OFF};
        movs r2,#0;                     // total
        movs r3,#0;                     // dumped
        movs r6,#0;
    count_l2:
        ldr r0,[r1,r6,lsl #2];
        and r0,r0,#3;
        cmp r0,#1; bne count_next;
        adds r2,#1;
        cmp r3,#{MAX_L2}; bhs count_next;
        adds r3,#1;
    count_next:
        adds r6,#1;
        cmp r6,#{L1_ENTRIES}; blo count_l2;
        str r3,[r11,#60];               // l2_dumped
        str r2,[r11,#64];               // l2_total
        cmp r2,#{MAX_L2}; bls skip_l1;
        ldr r0,[r11,#68]; orr r0,r0,#{FLAG_L2_TRUNCATED}; str r0,[r11,#68];
    skip_l1:
        ldr r0,[r11,#68]; str r0,[r4,#0x0C];
        ldr r0,[r11,#60]; str r0,[r4,#0x58];
        ldr r0,[r11,#64]; str r0,[r4,#0x5C];

        // Open A:\\Z30\\L1DUMP.BIN for creation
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

        // Write 96-byte header
        mov r0,r4; movs r1,#{HEADER_BYTES}; bl write_buf;
        cmp r0,#1; bne.w fail;

        // Write 16 KiB L1 table if present
        ldr r0,[r11,#68]; tst r0,#{FLAG_HAS_L1}; beq.w close_ok;
        add r0,r4,#{L1_SNAP_OFF}; movw r1,#{L1_BYTES}; bl write_buf;
        cmp r0,#1; bne.w fail;

        // Dump up to MAX_L2 L2 page tables
        ldr r0,[r11,#60]; cmp r0,#0; beq.w close_ok;
        movs r6,#0;                     // l1_index
        movs r7,#0;                     // written count
    l2_loop:
        add r0,r4,#{L1_SNAP_OFF};
        ldr r8,[r0,r6,lsl #2];          // l1_desc
        and r0,r8,#3;
        cmp r0,#1; bne l2_next;
        bfc r9,r8,#0,#0;                // placeholder? no, copy r8 -> r9
        mov r9,r8;
        bic r9,r9,#0x300;
        bic r9,r9,#0xFF;                // l2_pa = l1_desc & 0xFFFFFC00

        // Translate l2_pa via ATS1CPR
        mov r0,r9;
        mcr p15,#0,r0,c7,c8,#0;
        isb sy;
        mrc p15,#0,r0,c7,c4,#0;
        mov r10,r0;                     // l2_par

        // Fill 16-byte record header at r4 + L2_SCRATCH_OFF
        add r0,r4,#{L2_SCRATCH_OFF};
        str r6,[r0,#0];
        str r8,[r0,#4];
        str r9,[r0,#8];
        str r10,[r0,#12];

        // Copy 1024-byte L2 table if readable, else zero
        add r0,r4,#{L2_SCRATCH_OFF + L2_REC_HEADER};
        tst r10,#1; bne l2_unreadable;
        mov r1,r9;
        movw r2,#{L2_ENTRIES};
        bl copy_words;
        b l2_write;
    l2_unreadable:
        movw r1,#{L2_BYTES}; {n(cl.MEMSET)}
    l2_write:
        add r0,r4,#{L2_SCRATCH_OFF};
        movw r1,#{L2_REC_BYTES};
        bl write_buf;
        cmp r0,#1; bne.w fail;
        adds r7,#1;
        ldr r0,[r11,#60]; cmp r7,r0; bhs close_ok;
    l2_next:
        adds r6,#1;
        cmp r6,#{L1_ENTRIES}; blo l2_loop;

    close_ok:
        mov r0,r11; {n(cl.CLOSE)}
        movs r1,#0; str r1,[r11,#52];
        {c('r1', cl.SUCCESS)} cmp r0,r1; bne fail;
        mov r0,r4; {n(cl.POOL_FREE)}
        movs r0,#1;
        add sp,#76; pop {{r4-r11,pc}};

    fail:
        ldr r0,[r11,#52]; cmp r0,#0; beq fail_free;
        mov r0,r11; {n(cl.CLOSE)}
        b fail_free;
    fail_free:
        cmp r4,#0; beq fail_ret;
        mov r0,r4; {n(cl.POOL_FREE)}
    fail_ret:
        movs r0,#0;
        add sp,#76; pop {{r4-r11,pc}};

    // r0 dst, r1 src, r2 word_count
    copy_words:
        ldr r3,[r1],#4;
        str r3,[r0],#4;
        subs r2,#1;
        bne copy_words;
        bx lr;

    // r0 buf, r1 size -> 1 on full write, 0 on error (uses r11 as frame)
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
        .byte {','.join(str(b) for b in (DUMP_PATH.encode('ascii') + bytes(1)))};
        .balign 4;
    '''


def _clean_source():
    lines = []
    for line in source().splitlines():
        if 'bfc r9,r8,#0,#0' in line:
            continue
        code = line.split('//', 1)[0].strip()
        if code:
            lines.append(code)
    return '\n'.join(lines)


def build_patch(resident_id):
    """Build a standalone zero-edit WL.PATCH CardPatch for `resident_id`."""
    asm = _clean_source()
    links = {}
    for base in (card.LINK_BASE,) + card.CHECK_BASES:
        blob = assemble(asm, base, MAX_CODE)
        pad = (-len(blob)) % 4
        links[base] = blob + bytes(pad)
    first, second, third = (links[b] for b in (card.LINK_BASE,) + card.CHECK_BASES)
    delta = card.CHECK_BASES[0] - card.LINK_BASE
    moved = card.CHECK_BASES[1] - card.LINK_BASE
    relocs = card.find_relocs(first, second, delta, 'l1_dump')
    if card.relocate(first, relocs, moved) != third:
        raise ValueError('l1_dump relocations do not reproduce the third link')
    return card.CardPatch(resident_id=resident_id, tail=first, relocs=relocs, edits=[], init=[0])


def decode_l1_entry(index, desc, tre=False):
    """Decode one ARMv7-A short-descriptor L1 entry."""
    va = index << 20
    kind = desc & 3
    if kind == 0:
        return dict(index=index, va=va, size=0x100000, kind='fault', pa=None,
                    domain=None, ap=None, xn=None, mem_type='fault', desc=desc)
    if kind == 1:
        return dict(index=index, va=va, size=0x100000, kind='page_table',
                    pa=desc & 0xFFFFFC00, domain=(desc >> 5) & 0xF,
                    ap=None, xn=None, mem_type='page_table', desc=desc)
    if kind == 3:
        return dict(index=index, va=va, size=0x100000, kind='reserved', pa=None,
                    domain=None, ap=None, xn=None, mem_type='reserved', desc=desc)
    # kind == 2: Section or Supersection
    supersection = bool((desc >> 18) & 1)
    pa = (desc & 0xFF000000) if supersection else (desc & 0xFFF00000)
    b = (desc >> 2) & 1
    c_bit = (desc >> 3) & 1
    xn = (desc >> 4) & 1
    domain = 0 if supersection else ((desc >> 5) & 0xF)
    ap_lo = (desc >> 10) & 3
    tex = (desc >> 12) & 7
    ap2 = (desc >> 15) & 1
    s = (desc >> 16) & 1
    ng = (desc >> 17) & 1
    ap = (ap2 << 2) | ap_lo
    mem_type = _mem_type(tex, c_bit, b, tre)
    return dict(
        index=index, va=va, size=0x100000,
        kind='supersection' if supersection else 'section',
        pa=pa, domain=domain, ap=ap, ap_str=_ap_str(ap),
        xn=xn, s=s, ng=ng, tex=tex, c=c_bit, b=b,
        mem_type=mem_type, desc=desc,
    )


def _ap_str(ap):
    return {
        0b000: 'NoAccess',
        0b001: 'PrivRW',
        0b010: 'PrivRW/UsrRO',
        0b011: 'FullRW',
        0b101: 'PrivRO',
        0b110: 'AllRO(dep)',
        0b111: 'AllRO',
    }.get(ap, f'AP={ap:03b}')


def _mem_type(tex, c_bit, b, tre=False):
    if tre:
        return f'TRE(TEX0={tex & 1},C={c_bit},B={b})'
    if tex == 0:
        return {
            (0, 0): 'Strongly-ordered',
            (0, 1): 'Shareable-Device',
            (1, 0): 'Normal-WT-NoWA',
            (1, 1): 'Normal-WB-NoWA',
        }[(c_bit, b)]
    if tex == 1:
        return {
            (0, 0): 'Normal-NonCacheable',
            (0, 1): 'Reserved(TEX=1,C=0,B=1)',
            (1, 0): 'ImplDef(TEX=1,C=1,B=0)',
            (1, 1): 'Normal-WB-WA',
        }[(c_bit, b)]
    if tex == 2 and c_bit == 0 and b == 0:
        return 'NonShareable-Device'
    if tex & 4:
        pol = {0: 'NC', 1: 'WB-WA', 2: 'WT-NoWA', 3: 'WB-NoWA'}
        outer = pol[tex & 3]
        inner = pol[(c_bit << 1) | b]
        return f'Normal(O:{outer},I:{inner})'
    return f'TEX={tex},C={c_bit},B={b}'


def merge_l1_regions(entries):
    """Merge adjacent 1 MiB L1 entries with contiguous PA and identical attributes."""
    regions = []
    for e in entries:
        if e['kind'] == 'fault':
            continue
        if regions:
            prev = regions[-1]
            same_attrs = (
                prev['kind'] == e['kind'] == 'section'
                and prev['domain'] == e['domain']
                and prev['ap'] == e['ap']
                and prev['xn'] == e['xn']
                and prev['s'] == e['s']
                and prev['ng'] == e['ng']
                and prev['mem_type'] == e['mem_type']
                and prev['pa'] + prev['size'] == e['pa']
                and prev['va'] + prev['size'] == e['va']
            )
            if same_attrs:
                prev['size'] += e['size']
                prev['va_end'] = prev['va'] + prev['size']
                prev['pa_end'] = prev['pa'] + prev['size']
                continue
        r = dict(e)
        r['va_end'] = r['va'] + r['size']
        r['pa_end'] = (r['pa'] + r['size']) if r['pa'] is not None else None
        regions.append(r)
    return regions


def parse_dump(blob):
    """Parse A:\\Z30\\L1DUMP.BIN into header dict, L1 entries, merged regions, and L2 records."""
    if len(blob) < HEADER_BYTES:
        raise ValueError(f'Dump too short ({len(blob)} bytes, need at least {HEADER_BYTES})')
    vals = HEADER_STRUCT.unpack_from(blob, 0)
    header = dict(zip(HEADER_FIELDS, vals))
    if header['magic'] != MAGIC or header['version'] != VERSION or header['header_bytes'] != HEADER_BYTES:
        raise ValueError(f'Bad L1 dump header: magic={header["magic"]:#x}, version={header["version"]}')
    tre = bool((header['sctlr'] >> 28) & 1)
    offset = HEADER_BYTES
    l1_raw = ()
    l1_entries = []
    regions = []
    if header['flags'] & FLAG_HAS_L1:
        if len(blob) < offset + L1_BYTES:
            raise ValueError('Truncated L1 table in dump')
        l1_raw = struct.unpack_from(f'<{L1_ENTRIES}I', blob, offset)
        offset += L1_BYTES
        l1_entries = [decode_l1_entry(i, d, tre=tre) for i, d in enumerate(l1_raw)]
        regions = merge_l1_regions(l1_entries)
    l2_records = []
    for _ in range(header['l2_dumped']):
        if len(blob) < offset + L2_REC_BYTES:
            raise ValueError('Truncated L2 record in dump')
        idx, l1_desc, l2_pa, l2_par = L2_HDR_STRUCT.unpack_from(blob, offset)
        offset += L2_REC_HEADER
        l2_raw = struct.unpack_from(f'<{L2_ENTRIES}I', blob, offset)
        offset += L2_BYTES
        l2_records.append(dict(l1_index=idx, l1_desc=l1_desc, l2_pa=l2_pa,
                               l2_par=l2_par, entries=l2_raw))
    return dict(header=header, l1_raw=l1_raw, l1_entries=l1_entries,
                regions=regions, l2_records=l2_records, trailing_bytes=len(blob) - offset)
