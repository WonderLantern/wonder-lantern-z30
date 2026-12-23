# SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community
# Copyright (c) 2026 Wonder Lantern Z30 contributors
# https://github.com/WonderLantern/wonder-lantern-z30
"""Fused strip pipeline for the pre-JPEG effects (soft focus, photo LUT, film grain).

The plane the encoder reads is uncached, so each effect's full pass costs a slow read and
write of the whole plane. With the pipeline the gate calls chain_run(args, ctx, site), which
calls the effect hooks in order (CHAIN table). An effect that is ready to touch pixels calls
pipe_stage(fn, arg, desc, flags) instead: the stage is queued and pipe_stage runs the rest of
the chain (later effects queue their stages the same way), then the fused pass, and returns;
the effect then finishes (frees its memory, records times) as before, innermost first.

The fused pass (pipe_runner, timed as 'fused strips') goes over the image in PIPE_ROWS-row
strips through par_for (both cores): it copies a strip of the luma plane (and of the chroma
plane when a stage needs it) into a cached buffer of its core, runs every queued stage on it
in queue order, and writes it back once. Stages get fn(arg, strip, who) with
strip = {+0 y, +4 c, +8 y pitch, +12 c pitch, +16 first row y0, +20 rows, +24 width, +28 fmt}
and S_CACHED, S_X0 (fmt 1 = 4:2:2 chroma rows = luma rows, 2 = 4:2:0 chroma rows = half, from c row y0 / 2).
Without the buffers (the pool refused) the strip points at the plane itself: same bytes,
just no saving. On a cacheable plane each row is cleaned + invalidated before it is read and
cleaned after it is written, so stages do no cache maintenance of their own.

Rules for stages: queue (never process in place) whenever pipe_stage exists, so that queue
order is chain order; touch only columns below the width (bytes past it are copied back as
read); flags bit 0 = needs the chroma plane, bit 1 = the plane is cacheable. Outside a chain
(a gate without chain_run) pipe_stage runs its stage alone at once.

State (photo LUT menu state + PIPE_OFFSET): +0 active, +4 next hook, +8 stages, +12 ran,
+16 args, +20 ctx, +24 site, +28 image descriptor, +32 flags, +36/+40 buffers, +44 pool
wrapper, +48 pool index, +52 buffered, +56 par_for result, +60 luma bytes per row,
+64 chroma bytes per row, +68 chroma offset in a buffer, +72 stages {fn, arg} x MAX_STAGES,
+104 top of the chain stack, +108 lowest sp seen in the chain (diagnostics), +112/+116 the chain
stack's pool wrapper and index, +120 bytes of it the last chain used, +392 rows a strip of the
last pass.

Tall strips (#82): a pass whose stages all set FLAG_TALL (the photo LUT, alone or with soft focus
and grain) over an image of
MAIN_ROWS rows or more, not through the per-core buffers (they hold PIPE_ROWS rows), goes in
PIPE_ROWS_TALL-row strips: fewer, larger tasks, and the LUT's 2D tiles reuse more table lines.
Several luma-only stages (soft focus and grain without the LUT) go in PIPE_ROWS_LUMA-row strips:
8 rows of a main image are 44 KiB, so each stage would miss every line again.
For eligible full-size LUT passes (every stage also sets FLAG_RECT; 4:2:2 or 4:2:0), each 64 rows are
divided into three rectangles instead. In that case A_STRIP is a step of one task, not a height in
rows.
"""

from ...assembly import assemble, constant as c, invoke as n
from . import encode_timing, parallel

PIPE_OFFSET = parallel.PAR_OFFSET + parallel.PAR_BYTES
PIPE_BYTES = 400
(A_ACTIVE, A_NEXT, A_NST, A_RAN, A_ARGS, A_CTX, A_SITE, A_DESC, A_FLAGS, A_BUF0, A_BUF1, A_WRAP, A_IDX,
 A_BUFFERED, A_RESULT, A_YLEN, A_CLEN, A_COFF) = range(0, 72, 4)
A_STAGES = 72
A_SP_ENTRY, A_SP_LOW = 104, 108   # diagnostics: top of the chain stack, lowest sp seen in the chain
A_SWRAP, A_SIDX = 112, 116        # pool wrapper and index of the chain stack
A_DEPTH = 120                     # bytes of the chain stack the last chain wrote (zeroed first, then scanned)
A_PAR_BUF, A_PAR_STACK, A_PAR_PLANE = 124, 128, 132   # diagnostics: PAR (ATS1CPR) of buffer 0, sp, luma plane
A_PAR_STAGE_CODE, A_PAR_PIPE_CODE = 136, 140          # PAR of stage 0's code and of the pipeline code
# Strip time per core (who 0, who 1; 32 bytes each), ms summed over the strips of the last pass:
# +0 copy in, +4..+16 stage 0..3, +20 copy out, +24 strips, +28 the last clock reading.
A_TIMES = 144
A_TIMES_MAIN = 208          # A_TIMES of the last pass over an image of MAIN_ROWS rows or more
MAIN_ROWS = 2048
# Diagnostics of the calling core: SCTLR, ACTLR, PMCR (as found), PMCCNTR and ms clock at the start of
# the last pass, then the cycles and ms of the last main pass (PMCCNTR switched on here).
A_SCTLR, A_ACTLR, A_PMCR, A_CYC0, A_MS0, A_CYC_MAIN, A_MS_MAIN = range(272, 300, 4)
# The caller's PMU event counters 0..3 over the pass (PMU_EVENTS): readings at the start, then the
# counts of the last main pass.
PMU_EVENTS = (0x08, 0x03, 0x05, 0x09)   # instructions, L1D refills, L1D TLB refills, exceptions taken
A_EV0, A_EV_MAIN = 300, 316
# The worker core's PMU over its own strips (stages only): cycles, then PMU_EVENTS; readings at
# the strip's start, the sums of this pass, the sums of the last main pass.
A_W0, A_WSUM, A_WMAIN = 332, 352, 372
A_STRIP = 392               # step in rows (PIPE_ROWS or PIPE_ROWS_TALL), or 1 for rectangles
MS_CLOCK = 0xC18EB098
CHAIN_STACK = 32768               # the chain runs on this much image-pool memory, not the capture task's stack
MAX_STAGES = 4
MAX_HOOKS = 8
PIPE_ROWS = 8
PIPE_ROWS_TALL = 32
PIPE_ROWS_LUMA = 2      # several luma-only stages: 11 KiB a strip stays in the 32 KiB L1 between them
# #82: rectangles for an eligible main image (_rect_dispatch); False = strips only.
LUT_RECT = True
FLAG_RECT = 8           # stage flag: the stage also takes rectangles (S_X0, S_W, any S_ROWS)
FLAG_TALL = 4           # stage flag: the stage takes strips of any height (see the module doc)
BUFFERED = True
CHAIN_ENABLED = True    # False = the gate calls the hooks itself (each stage alone, no nesting)
CHAIN_STACK_ENABLED = False   # True = the chain runs on CHAIN_STACK bytes of image pool (not needed)

CACHE_CLEAN_INVALIDATE = 0x10204B7C
CACHE_CLEAN = 0x10204B0C
# The stock function first looks the address up in its region table (0x102185C2) and returns without
# doing anything for one it does not list as cached RAM: that is so for the on-demand aliases at
# 0x40000000..0x6D6FFFFF. Over 0x45000 bytes it then cleans + invalidates both cores' whole caches and
# never uses the address, so the alias passes hand it a word of stock cached RAM (the ms clock).
CACHE_ALL_ADDRESS, CACHE_ALL_BYTES = MS_CLOCK, 0x50000
POOL_INACTIVE, POOL_ALLOC, POOL_FREE, POOL_AVAIL = 0x100CC4F2, 0x100CC512, 0x100CC588, 0x100CC63C
POOL_CANDIDATES = (0x10, 0x00, 0x11, 0x2C)
POOL_DRAM_LO, POOL_DRAM_HI = 0x8A600000, 0xBF300000
CODE_BYTES = 4096  # rect1 with the optional chain stack needs 4086 bytes
TABLE_BYTES = 4 * (2 + MAX_HOOKS)
# Strip fields
S_Y, S_C, S_YS, S_CS, S_Y0, S_ROWS, S_W, S_FMT = range(0, 32, 4)
S_CACHED = 84   # strip word: nonzero when its rows are in cacheable memory (this core's buffer,
                # or a cacheable plane): a stage may then work on them in place
S_X0 = 88       # strip word: image column of the strip's first pixel (nonzero only for rectangles)


def _pool_alloc():
    """r6 = bytes -> r0 = base (0 when every candidate refuses); r4 = wrapper, r5 = index."""
    out = 'pipe_alloc:push {r7,lr};'
    for k, idx in enumerate(POOL_CANDIDATES):
        nxt = f'pa_{k + 1}'
        out += (f'pa_{k}:movs r5,#{idx};mov r0,r5;{n(POOL_INACTIVE)}cmp r0,#0;bne {nxt};'
                f'mov r0,r5;mov r1,r6;{n(POOL_AVAIL)}cmp r0,#0;beq {nxt};'
                f'movs r0,#0;mov r1,r5;mov r2,r6;{n(POOL_ALLOC)}movs r4,r0;beq {nxt};'
                f'ldr r1,[r4,#4];cmp r1,#0;beq pa_free{k};ldr r0,[r1];ldr r2,[r1,#4];cmp r2,r6;blo pa_free{k};'
                f'{c("r3", POOL_DRAM_LO)}cmp r0,r3;blo pa_free{k};add r2,r0,r6;{c("r3", POOL_DRAM_HI)}cmp r2,r3;'
                f'bhi pa_free{k};pop {{r7,pc}};'
                f'pa_free{k}:mov r0,r4;mov r1,r5;{n(POOL_FREE)}b {nxt};')
    return out + f'pa_{len(POOL_CANDIDATES)}:movs r0,#0;pop {{r7,pc}};'


def _xfer(dst, dpitch, src, spitch, nbytes, rows, pre, post):
    """Fill pipe_strip's pipe_rows argument block at [sp,#32] from operand strings, then call it.
    Each operand is 'r<n>', '[sp,#k]' (a frame word), '[r7,#k]' (a state word) or '#k'."""
    out = ''
    for k, v in enumerate((dst, dpitch, src, spitch, nbytes, rows, pre, post)):
        if v.startswith('r'):
            out += f'str {v},[sp,#{32 + 4 * k}];'
        elif v.startswith('#'):
            out += f'movs r0,{v};str r0,[sp,#{32 + 4 * k}];'
        elif v.startswith('h['):                 # halfword of the image descriptor (r8)
            out += f'ldrh r0,[r8,#{v[2:-1]}];str r0,[sp,#{32 + 4 * k}];'
        else:
            out += f'ldr r0,{v};str r0,[sp,#{32 + 4 * k}];'
    return out + 'add r0,sp,#32;bl pipe_rows;'


def section_asm(name):
    """name(r0 = va, r1 = its PAR, translated without a fault) -> r0 = 1 when va's first-level
    descriptor is a 1 MiB section, else 0 (r1 kept; r2, r3, r12 used).

    All pages of a section share one descriptor: contiguous addresses, one set of attributes and
    permissions, so the PAR of one page stands for the rest. The PAR alone cannot tell a section
    from a 4 KiB page, so the descriptor is read, and whatever is not surely a section gives 0 (the
    caller then goes on page by page): TTBCR other than 0 (long descriptors, or a table split with
    TTBR1), a table the core cannot read at VA = PA (translated first, so the read never faults),
    a fault or second-level entry (bit 1 clear), a supersection (bit 18), another base than the PAR's.
    Bit 0 of a section is PXN.
    """
    return (
        f'{name}:mrc p15,#0,r2,c2,c0,#2;cbnz r2,{name}_no;'
        f'mrc p15,#0,r2,c2,c0,#0;lsrs r0,r0,#20;lsls r0,r0,#2;bfi r2,r0,#0,#14;'
        'mrs r12,cpsr;cpsid i;mcr p15,#0,r2,c7,c8,#0;isb sy;mrc p15,#0,r3,c7,c4,#0;'
        f'tst r12,#0x80;bne {name}_pi;cpsie i;{name}_pi:'
        f'lsls r0,r3,#31;bmi {name}_no;eors r3,r2;lsrs r3,r3,#12;bne {name}_no;'
        f'ldr r2,[r2];lsls r0,r2,#30;bpl {name}_no;lsls r0,r2,#13;bmi {name}_no;'
        f'eors r2,r1;lsrs r2,r2,#20;bne {name}_no;movs r0,#1;bx lr;{name}_no:movs r0,#0;bx lr;'
    )


def _rect_dispatch():
    """After the single tall stage checks. Only the on-demand 1 MiB section aliases
    fall in 0x40000000..0x6D6FFFFF. Keep 32-row strips for stock aliases and direct IO.
    r2/r3 = par_for count/step. Step 1 denotes a rectangle index, never a row count.
    """
    return (
        f'tst r0,#{FLAG_RECT};beq pr_rows;ldr r0,[r7,#{A_BUFFERED}];cmp r0,#2;bne pr_rows;'
        'ldrb r0,[r8];subs r0,#1;cmp r0,#1;bhi pr_rows;cmp r2,#3712;bne pr_rows;'
        'ldrh r0,[r8,#10];cmp r0,#5568;bne pr_rows;'
        'ldrh r1,[r8,#2];cmp r1,r0;bne pr_rows;ldrh r1,[r8,#4];cmp r1,r0;bne pr_rows;'
        + ''.join(f'ldr r1,[r7,#{off}];tst r1,#63;bne pr_rows;cmp r1,#0x40000000;blo pr_rows;'
                  'lsrs r1,#20;movw r0,#0x6D7;cmp r1,r0;bhs pr_rows;' for off in (A_BUF0, A_BUF1))
        + 'movs r2,#174;movs r3,#1;'
    )


def _rect_strip():
    """Map task i to y=64*(i//3), x=1856*(i%3). pipe_strip already splits a single-worker
    handoff into individual tasks. Both planes have pitch 5568; NV12 (r11 = 2) has half the chroma
    rows.
    """
    return (
        f'ldr r0,[r7,#{A_STRIP}];cmp r0,#1;bne st_regular;ldr r1,[sp,#{S_Y0}];'
        'movs r0,#3;udiv r2,r1,r0;mls r1,r2,r0,r1;movw r0,#1856;mul r1,r0,r1;'
        f'lsls r2,#6;str r2,[sp,#{S_Y0}];movs r9,#64;str r9,[sp,#{S_ROWS}];'
        f'str r0,[sp,#{S_W}];str r1,[sp,#{S_X0}];movw r0,#5568;mla r1,r0,r2,r1;'
        f'str r0,[sp,#{S_YS}];str r0,[sp,#{S_CS}];'
        f'ldr r2,[r7,#{A_BUF0}];add r2,r1;str r2,[sp,#{S_Y}];'
        f'cmp r11,#2;ittt eq;ldreq r2,[sp,#{S_Y0}];lsreq r2,r2,#1;mlseq r1,r0,r2,r1;'
        f'ldr r2,[r7,#{A_BUF1}];add r2,r1;str r2,[sp,#{S_C}];b st_run;st_regular:'
    )


def _strip_asm():
    """pipe_strip(state, begin, end, who): slice [begin, end) into at most PIPE_ROWS-row sub-strips
    (guards the single-core pf_one fallback where end - begin can be the full image height) and run
    each sub-strip through every queued stage.

    pipe_strip_one frame: [0..31] strip, [32..63] pipe_rows arguments, [64] plane luma row,
    [68] plane chroma row, [72] chroma rows, [76] maintenance before, [80] maintenance after,
    [84] S_CACHED. r7 state, r8 image descriptor, r9 rows, r10 who, r11 format.
    """
    y, cpl, ys, cs, w = f'[sp,#{S_Y}]', f'[sp,#{S_C}]', f'[sp,#{S_YS}]', f'[sp,#{S_CS}]', f'[sp,#{S_W}]'
    return (
        'pipe_strip:push {r4-r7,lr};mov r4,r0;mov r5,r1;mov r6,r2;mov r7,r3;'
        f'ps_sub:cmp r5,r6;bhs ps_sub_done;ldr r2,[r4,#{A_STRIP}];adds r2,r2,r5;cmp r2,r6;it hi;movhi r2,r6;'
        'mov r0,r4;mov r1,r5;mov r3,r7;bl pipe_strip_one;'
        f'ldr r0,[r4,#{A_STRIP}];adds r5,r5,r0;b ps_sub;ps_sub_done:pop {{r4-r7,pc}};'

        'pipe_strip_one:push {r4-r11,lr};sub sp,#92;mov r7,r0;mov r10,r3;sub r9,r2,r1;'
        f'movs r0,#0;str r0,[sp,#{S_X0}];'
        f'ldr r8,[r7,#{A_DESC}];str r1,[sp,#{S_Y0}];str r9,[sp,#{S_ROWS}];ldrh r0,[r8,#10];str r0,[sp,#{S_W}];'
        f'ldrb r11,[r8];str r11,[sp,#{S_FMT}];'
        'ldrh r2,[r8,#2];ldr r0,[r8,#20];mla r0,r1,r2,r0;str r0,[sp,#64];'
        'mov r3,r9;cmp r11,#2;itt eq;lsreq r1,r1,#1;lsreq r3,r3,#1;str r3,[sp,#72];'
        'ldrh r2,[r8,#4];ldr r0,[r8,#24];mla r0,r1,r2,r0;str r0,[sp,#68];'
        f'bl pipe_mark;movs r4,#0;movs r5,#0;ldr r0,[r7,#{A_FLAGS}];tst r0,#2;beq st_nm;'
        f'{c("r4", CACHE_CLEAN_INVALIDATE | 1)}{c("r5", CACHE_CLEAN | 1)}st_nm:str r4,[sp,#76];str r5,[sp,#80];'
        f'ldr r0,[r7,#{A_BUFFERED}];cmp r0,#2;beq st_alias;cmp r0,#0;beq st_direct;'
        # Buffered: this core's buffer, luma rows then chroma rows (copy effective width only).
        f'cmp r10,#0;ite eq;ldreq r4,[r7,#{A_BUF0}];ldrne r4,[r7,#{A_BUF1}];str r4,[sp,#{S_Y}];'
        f'ldr r0,[r7,#{A_YLEN}];str r0,[sp,#{S_YS}];ldr r0,[r7,#{A_COFF}];add r0,r0,r4;str r0,[sp,#{S_C}];'
        f'ldr r0,[r7,#{A_CLEN}];str r0,[sp,#{S_CS}];'
        + _xfer(y, ys, '[sp,#64]', 'h[2]', w, 'r9', '[sp,#76]', '#0') +
        f'ldr r0,[r7,#{A_FLAGS}];tst r0,#1;beq st_run;'
        + _xfer(cpl, cs, '[sp,#68]', 'h[4]', w, '[sp,#72]', '[sp,#76]', '#0') +
        'b st_run;'
        # Cached alias (zero-copy): strip points at the stock WBWA VA alias; pipe_runner does
        # whole-cache clean+invalidate once before and once after par_for (0 per-strip overhead).
        'st_alias:' + (_rect_strip() if LUT_RECT else '') +
        f'ldr r0,[r7,#{A_BUF0}];ldrh r2,[r8,#2];ldr r1,[sp,#{S_Y0}];mla r0,r1,r2,r0;'
        f'str r0,[sp,#{S_Y}];str r2,[sp,#{S_YS}];'
        f'ldr r0,[r7,#{A_FLAGS}];tst r0,#1;beq st_run;'
        f'ldr r0,[r7,#{A_BUF1}];ldrh r2,[r8,#4];ldr r1,[sp,#{S_Y0}];cmp r11,#2;it eq;lsreq r1,r1,#1;'
        f'mla r0,r1,r2,r0;str r0,[sp,#{S_C}];str r2,[sp,#{S_CS}];b st_run;'
        # Direct (no buffers): the strip is the plane; pipe_rows skips copy when dst == src.
        'st_direct:ldr r0,[sp,#64];str r0,[sp,#0];ldrh r0,[r8,#2];str r0,[sp,#8];'
        'ldr r0,[sp,#68];str r0,[sp,#4];ldrh r0,[r8,#4];str r0,[sp,#12];'
        'ldr r0,[sp,#76];cmp r0,#0;beq st_run;'
        + _xfer(y, ys, y, ys, w, 'r9', '[sp,#76]', '#0') +
        f'ldr r0,[r7,#{A_FLAGS}];tst r0,#1;beq st_run;'
        + _xfer(cpl, cs, cpl, cs, w, '[sp,#72]', '[sp,#76]', '#0') +
        # Every queued stage, in queue order.
        f'st_run:ldr r0,[r7,#{A_BUFFERED}];ldr r1,[r7,#{A_FLAGS}];and r1,r1,#2;orrs r0,r0,r1;str r0,[sp,#{S_CACHED}];'
        'movs r0,#0;bl pipe_tick;cmp r10,#1;bne st_np0;bl pipe_wpmu0;st_np0:movs r6,#0;'
        f'st_lp:ldr r0,[r7,#{A_NST}];cmp r6,r0;bhs st_back;add r1,r7,#{A_STAGES};add r1,r1,r6,lsl #3;'
        'ldr r3,[r1];ldr r0,[r1,#4];mov r1,sp;mov r2,r10;blx r3;lsls r0,r6,#2;adds r0,#4;bl pipe_tick;adds r6,#1;b st_lp;'
        # Write back (buffered), skip per-strip flush for alias (flushed once after par_for), or clean direct.
        f'st_back:cmp r10,#1;bne st_np1;bl pipe_wpmu1;st_np1:ldr r0,[r7,#{A_BUFFERED}];cmp r0,#2;beq st_out;cmp r0,#0;beq st_dback;'
        + _xfer('[sp,#64]', 'h[2]', y, ys, w, 'r9', '#0', '[sp,#80]') +
        f'ldr r0,[r7,#{A_FLAGS}];tst r0,#1;beq st_out;'
        + _xfer('[sp,#68]', 'h[4]', cpl, cs, w, '[sp,#72]', '#0', '[sp,#80]') +
        'b st_out;'
        'st_dback:ldr r0,[sp,#80];cmp r0,#0;beq st_out;'
        + _xfer(y, ys, y, ys, w, 'r9', '#0', '[sp,#80]') +
        f'ldr r0,[r7,#{A_FLAGS}];tst r0,#1;beq st_out;'
        + _xfer(cpl, cs, cpl, cs, w, '[sp,#72]', '#0', '[sp,#80]') +
        'st_out:movs r0,#20;bl pipe_tick;add sp,#92;pop {r4-r11,pc};'
    )


def pipe_asm(get, state_offset, table, par_for, buffered=BUFFERED, chain_stack=None):
    """Entry table: +0 chain_run, +4 pipe_stage, +8 pipe_runner; then the code."""
    state = state_offset + PIPE_OFFSET
    if chain_stack is None:
        chain_stack = CHAIN_STACK_ENABLED
    # Without the chain stack: as if the pool always gave CHAIN_STACK bytes at the current sp
    # (no switch, no zero fill or depth scan).
    direct = '' if chain_stack else (
        'chain_run:push {r4-r9,lr};sub sp,#4;mov r4,r0;mov r5,r1;mov r6,r2;bl pipe_state;movs r7,r0;beq cr_plain;'
        f'ldr r0,[r7,#{A_ACTIVE}];cmp r0,#0;bne cr_plain;'
        f'str r4,[r7,#{A_ARGS}];str r5,[r7,#{A_CTX}];str r6,[r7,#{A_SITE}];'
        f'movs r0,#0;str r0,[r7,#{A_NEXT}];str r0,[r7,#{A_NST}];str r0,[r7,#{A_RAN}];str r0,[r7,#{A_DEPTH}];'
        f'mov r1,sp;str r1,[r7,#{A_SP_ENTRY}];str r1,[r7,#{A_SP_LOW}];movs r0,#1;str r0,[r7,#{A_ACTIVE}];'
        f'bl pipe_next;movs r0,#0;str r0,[r7,#{A_ACTIVE}];str r0,[r7,#{A_NST}];add sp,#4;pop {{r4-r9,pc}};')
    return (
        'b.w chain_run;b.w pipe_stage;b.w pipe_runner;' + direct + (
        # chain_run(args, ctx, site): the hooks nest (each pipe_stage runs the rest of the chain), so
        # the chain runs on CHAIN_STACK bytes of image pool, not on the capture task's stack; when the
        # pool refuses, the hooks run one after the other (each stage alone, as before the pipeline).
        'chain_run:push {r4-r9,lr};sub sp,#4;mov r4,r0;mov r5,r1;mov r6,r2;bl pipe_state;movs r7,r0;beq cr_plain;'
        f'ldr r0,[r7,#{A_ACTIVE}];cmp r0,#0;bne cr_plain;'
        f'str r4,[r7,#{A_ARGS}];str r5,[r7,#{A_CTX}];str r6,[r7,#{A_SITE}];'
        f'{c("r6", CHAIN_STACK)}bl pipe_alloc;'
        f'ldr r6,[r7,#{A_SITE}];cmp r0,#0;bne cr_stack;ldr r4,[r7,#{A_ARGS}];ldr r5,[r7,#{A_CTX}];b cr_plain;'
        f'cr_stack:{c("r1", CHAIN_STACK)}add r1,r1,r0;bic r9,r1,#7;str r4,[r7,#{A_SWRAP}];str r5,[r7,#{A_SIDX}];'
        f'{c("r1", CHAIN_STACK - 8)}sub r0,r9,r1;{n(parallel.ZERO_FILL)}mov r1,r9;'
        f'movs r0,#0;str r0,[r7,#{A_NEXT}];str r0,[r7,#{A_NST}];str r0,[r7,#{A_RAN}];'
        f'str r1,[r7,#{A_SP_ENTRY}];str r1,[r7,#{A_SP_LOW}];movs r0,#1;str r0,[r7,#{A_ACTIVE}];'
        # Switch: the old sp is kept on the new stack (two words, 8-aligned).
        'mov r8,sp;mov sp,r1;push {r8,r9};bl pipe_next;pop {r8,r9};mov sp,r8;'
        # Depth: the lowest word written (stacks store zeros too, so at worst a little short).
        f'{c("r1", CHAIN_STACK - 8)}sub r0,r9,r1;'
        'cr_scan:cmp r0,r9;bhs cr_depth;ldr r2,[r0];cmp r2,#0;bne cr_depth;adds r0,#4;b cr_scan;'
        f'cr_depth:sub r0,r9,r0;str r0,[r7,#{A_DEPTH}];'
        f'movs r0,#0;str r0,[r7,#{A_ACTIVE}];str r0,[r7,#{A_NST}];'
        f'ldr r0,[r7,#{A_SWRAP}];ldr r1,[r7,#{A_SIDX}];{n(POOL_FREE)}'
        'add sp,#4;pop {r4-r9,pc};' if chain_stack else '') +
        # No state: the hooks one after the other (their pipe_stage calls run alone).
        f'cr_plain:{c("r8", table)}movs r7,#0;'
        'cr_lp:ldr r0,[r8];cmp r7,r0;bhs cr_out;add r0,r8,r7,lsl #2;ldr r3,[r0,#4];adds r7,#1;'
        'mov r0,r4;mov r1,r5;mov r2,r6;blx r3;b cr_lp;cr_out:add sp,#4;pop {r4-r9,pc};'

        # pipe_state() -> state block, 0 before the menu state exists
        f'pipe_state:push {{r4,lr}};{n(get)}cmp r0,#0;beq pst_out;{c("r1", state)}add r0,r0,r1;pst_out:pop {{r4,pc}};'

        # pipe_next(): the remaining hooks, then (once) the fused pass when a stage is queued.
        f'pipe_next:push {{r4-r8,lr}};bl pipe_state;mov r7,r0;mov r0,sp;ldr r1,[r7,#108];cmp r0,r1;it lo;strlo r0,[r7,#108];{c("r8", table)}'
        f'pn_lp:ldr r0,[r7,#{A_NEXT}];ldr r1,[r8];cmp r0,r1;bhs pn_end;add r2,r8,r0,lsl #2;ldr r4,[r2,#4];'
        f'adds r0,#1;str r0,[r7,#{A_NEXT}];ldr r0,[r7,#{A_ARGS}];ldr r1,[r7,#{A_CTX}];ldr r2,[r7,#{A_SITE}];'
        'blx r4;b pn_lp;'
        f'pn_end:ldr r0,[r7,#{A_NST}];cmp r0,#0;beq pn_out;ldr r0,[r7,#{A_RAN}];cmp r0,#0;bne pn_out;'
        f'movs r0,#1;str r0,[r7,#{A_RAN}];ldr r4,[r8,#{4 + 4 * MAX_HOOKS}];'
        f'ldr r0,[r7,#{A_ARGS}];ldr r1,[r7,#{A_CTX}];ldr r2,[r7,#{A_SITE}];blx r4;pn_out:pop {{r4-r8,pc}};'

        # pipe_stage(fn, arg, desc, flags) -> par_for's result of the fused pass
        'pipe_stage:push {r4-r8,lr};mov r4,r0;mov r5,r1;mov r6,r2;mov r8,r3;bl pipe_state;movs r7,r0;beq ps_bare;mov r0,sp;ldr r1,[r7,#108];cmp r0,r1;it lo;strlo r0,[r7,#108];'
        f'ldr r0,[r7,#{A_NST}];cmp r0,#{MAX_STAGES};bhs ps_bare;cmp r0,#0;bne ps_more;'
        f'str r6,[r7,#{A_DESC}];str r8,[r7,#{A_FLAGS}];b ps_add;'
        f'ps_more:ldr r1,[r7,#{A_FLAGS}];and r2,r1,r8;orr r1,r1,r8;bic r1,r1,#{FLAG_TALL | FLAG_RECT};'
        # Needs add up; the strip shapes are those every stage takes.
        f'and r2,r2,#{FLAG_TALL | FLAG_RECT};orr r1,r1,r2;str r1,[r7,#{A_FLAGS}];'
        f'ps_add:add r1,r7,#{A_STAGES};add r1,r1,r0,lsl #3;str r4,[r1];str r5,[r1,#4];adds r0,#1;str r0,[r7,#{A_NST}];'
        f'ldr r0,[r7,#{A_ACTIVE}];cmp r0,#0;beq ps_alone;bl pipe_next;ldr r0,[r7,#{A_RESULT}];pop {{r4-r8,pc}};'
        # Outside a chain: this stage alone, now.
        f'ps_alone:bl pipe_runner;movs r0,#0;str r0,[r7,#{A_NST}];ldr r0,[r7,#{A_RESULT}];pop {{r4-r8,pc}};'
        # No state block at all: the whole plane as one strip (full 96-byte frame with S_CACHED).
        f'ps_bare:sub sp,#96;movs r0,#0;add r1,sp,#32;movs r2,#16;ps_z:str r0,[r1],#4;subs r2,#1;bne ps_z;'
        f'ldr r0,[r6,#20];str r0,[sp,#{S_Y}];ldr r0,[r6,#24];str r0,[sp,#{S_C}];'
        f'ldrh r0,[r6,#2];str r0,[sp,#{S_YS}];ldrh r0,[r6,#4];str r0,[sp,#{S_CS}];movs r0,#0;str r0,[sp,#{S_Y0}];'
        f'ldrh r0,[r6,#12];str r0,[sp,#{S_ROWS}];ldrh r0,[r6,#10];str r0,[sp,#{S_W}];ldrb r0,[r6];str r0,[sp,#{S_FMT}];'
        f'and r0,r8,#2;str r0,[sp,#{S_CACHED}];'
        'mov r0,r5;mov r1,sp;movs r2,#0;blx r4;add sp,#96;movs r0,#0;pop {r4-r8,pc};'

        # pipe_runner(args, ctx, site): the fused pass over the queued stages (a chain 'hook').
        'pipe_runner:push {r4-r8,lr};bl pipe_state;movs r7,r0;beq pr_out;mov r0,sp;ldr r1,[r7,#108];cmp r0,r1;it lo;strlo r0,[r7,#108];'
        f'movs r0,#0;str r0,[r7,#{A_BUFFERED}];str r0,[r7,#{A_RESULT}];ldr r8,[r7,#{A_DESC}];'
        f'add r1,r7,#{A_TIMES};movs r2,#16;pr_zt:str r0,[r1],#4;subs r2,#1;bne pr_zt;'
        # Buffer row pitch: width rounded up to words (pipe_rows copies only the effective width).
        'ldrh r0,[r8,#10];adds r0,#3;bic r0,r0,#3;'
        f'str r0,[r7,#{A_YLEN}];str r0,[r7,#{A_CLEN}];'
        # Zero-copy cached-alias fast path: if the non-cacheable plane sits inside a stock WBWA VA
        # alias window (verified via ATS1CPR) and strip boundaries are 64-byte aligned, work directly
        # on the alias with per-strip cache maintenance (A_BUFFERED = 2, no pool alloc or copy).
        f'ldr r0,[r7,#{A_FLAGS}];tst r0,#2;bne pr_try_buf;'
        f'ldrh r1,[r8,#2];movs r2,#{PIPE_ROWS};mul r2,r1,r2;tst r2,#63;bne pr_try_buf;'
        'ldrh r2,[r8,#12];mul r1,r1,r2;ldr r0,[r8,#20];bl pipe_alias;cmp r0,#0;beq pr_try_buf;mov r4,r0;'
        f'movs r5,#0;ldr r0,[r7,#{A_FLAGS}];tst r0,#1;beq pr_alias_ok;'
        f'ldrh r1,[r8,#4];movs r2,#{PIPE_ROWS};ldrb r0,[r8];cmp r0,#2;it eq;lsreq r2,r2,#1;'
        'mul r2,r1,r2;tst r2,#63;bne pr_try_buf;'
        'ldrh r2,[r8,#12];ldrb r0,[r8];cmp r0,#2;it eq;lsreq r2,r2,#1;'
        'mul r1,r1,r2;ldr r0,[r8,#24];bl pipe_alias;cmp r0,#0;beq pr_try_buf;mov r5,r0;'
        f'pr_alias_ok:str r4,[r7,#{A_BUF0}];str r5,[r7,#{A_BUF1}];movs r0,#2;str r0,[r7,#{A_BUFFERED}];'
        f'{c("r0", CACHE_ALL_ADDRESS)}{c("r1", CACHE_ALL_BYTES)}{n(CACHE_CLEAN_INVALIDATE)}b pr_go;'
        'pr_try_buf:'
        + (
            # Buffer per core: PIPE_ROWS luma rows, then (when needed) PIPE_ROWS chroma rows, 32-aligned.
            f'ldr r0,[r7,#{A_YLEN}];movs r1,#{PIPE_ROWS};mul r0,r0,r1;adds r0,#31;bic r0,r0,#31;'
            f'str r0,[r7,#{A_COFF}];mov r6,r0;ldr r0,[r7,#{A_FLAGS}];tst r0,#1;beq pr_size;'
            f'ldr r0,[r7,#{A_CLEN}];movs r1,#{PIPE_ROWS};mul r0,r0,r1;adds r0,#31;bic r0,r0,#31;add r6,r6,r0;'
            'pr_size:lsls r6,r6,#1;adds r6,#32;push {r6};bl pipe_alloc;pop {r6};cmp r0,#0;beq pr_go;'
            f'str r4,[r7,#{A_WRAP}];str r5,[r7,#{A_IDX}];adds r0,#31;bic r0,r0,#31;str r0,[r7,#{A_BUF0}];'
            f'subs r6,#32;lsrs r6,r6,#1;add r0,r0,r6;str r0,[r7,#{A_BUF1}];movs r0,#1;str r0,[r7,#{A_BUFFERED}];'
            if buffered else '') +
        f'pr_go:mrc p15,#0,r0,c1,c0,#0;str r0,[r7,#{A_SCTLR}];mrc p15,#0,r0,c1,c0,#1;str r0,[r7,#{A_ACTLR}];'
        f'mrc p15,#0,r0,c9,c12,#0;str r0,[r7,#{A_PMCR}];orr r0,r0,#1;mcr p15,#0,r0,c9,c12,#0;'
        + ''.join(f'movs r0,#{k};mcr p15,#0,r0,c9,c12,#5;movs r0,#{e};mcr p15,#0,r0,c9,c13,#1;'
          for k, e in enumerate(PMU_EVENTS)) +
        f'{c("r0", 0x8000000F)}mcr p15,#0,r0,c9,c12,#1;isb sy;'
        + ''.join(f'movs r0,#{k};mcr p15,#0,r0,c9,c12,#5;isb sy;mrc p15,#0,r0,c9,c13,#2;str r0,[r7,#{A_EV0 + 4 * k}];'
                  for k in range(4)) +
        f'movs r0,#0;' + ''.join(f'str r0,[r7,#{A_WSUM + 4 * k}];' for k in range(5)) +
        f'mrc p15,#0,r0,c9,c13,#0;str r0,[r7,#{A_CYC0}];'
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];str r0,[r7,#{A_MS0}];'
        f'ldr r0,[r7,#36];mcr p15,#0,r0,c7,c8,#0;isb sy;mrc p15,#0,r0,c7,c4,#0;str r0,[r7,#124];mov r0,sp;mcr p15,#0,r0,c7,c8,#0;isb sy;mrc p15,#0,r0,c7,c4,#0;str r0,[r7,#128];ldr r0,[r8,#20];mcr p15,#0,r0,c7,c8,#0;isb sy;mrc p15,#0,r0,c7,c4,#0;str r0,[r7,#132];ldr r0,[r7,#72];mcr p15,#0,r0,c7,c8,#0;isb sy;mrc p15,#0,r0,c7,c4,#0;str r0,[r7,#136];adr.w r0,pipe_strip;mcr p15,#0,r0,c7,c8,#0;isb sy;mrc p15,#0,r0,c7,c4,#0;str r0,[r7,#140];'
        # Strip height: PIPE_ROWS_TALL for one FLAG_TALL stage over a main image, not buffered.
        # PIPE_ROWS_LUMA for several luma-only stages over a main image, buffered or not.
        f'ldrh r2,[r8,#12];movs r3,#{PIPE_ROWS};ldr r0,[r7,#{A_NST}];cmp r0,#1;beq pr_single;'
        f'ldr r0,[r7,#{A_FLAGS}];tst r0,#1;bne pr_single;{c("r0", MAIN_ROWS)}cmp r2,r0;it hs;movhs r3,#{PIPE_ROWS_LUMA};b pr_rows;'
        f'pr_single:ldr r0,[r7,#{A_BUFFERED}];cmp r0,#1;beq pr_rows;ldr r0,[r7,#{A_FLAGS}];tst r0,#{FLAG_TALL};beq pr_rows;'
        f'cmp r2,#{MAIN_ROWS};it hs;movhs r3,#{PIPE_ROWS_TALL};'
        + (_rect_dispatch() if LUT_RECT else '') +
        f'pr_rows:str r3,[r7,#{A_STRIP}];adr.w r0,pipe_strip;adds r0,#1;mov r1,r7;'
        f'{n(par_for)}'
        f'str r0,[r7,#{A_RESULT}];'
        f'ldrh r0,[r8,#12];cmp r0,#{MAIN_ROWS};blo pr_keep;'
        f'mrc p15,#0,r0,c9,c13,#0;ldr r1,[r7,#{A_CYC0}];subs r0,r0,r1;str r0,[r7,#{A_CYC_MAIN}];'
        + ''.join(f'movs r0,#{k};mcr p15,#0,r0,c9,c12,#5;isb sy;mrc p15,#0,r0,c9,c13,#2;ldr r1,[r7,#{A_EV0 + 4 * k}];'
                  f'subs r0,r0,r1;str r0,[r7,#{A_EV_MAIN + 4 * k}];' for k in range(4)) +
        f'{c("r0", MS_CLOCK)}ldr r0,[r0];ldr r1,[r7,#{A_MS0}];subs r0,r0,r1;str r0,[r7,#{A_MS_MAIN}];'
        + ''.join(f'ldr r0,[r7,#{A_WSUM + 4 * k}];str r0,[r7,#{A_WMAIN + 4 * k}];' for k in range(5)) +
        f'add r1,r7,#{A_TIMES};add r2,r7,#{A_TIMES_MAIN};movs r3,#16;'
        'pr_cp:ldr r0,[r1],#4;str r0,[r2],#4;subs r3,#1;bne pr_cp;'
        f'pr_keep:ldr r0,[r7,#{A_BUFFERED}];cmp r0,#2;bne pr_free_chk;'
        f'{c("r0", CACHE_ALL_ADDRESS)}{c("r1", CACHE_ALL_BYTES)}{n(CACHE_CLEAN_INVALIDATE)}b pr_out;'
        f'pr_free_chk:cmp r0,#1;bne pr_out;'
        f'ldr r0,[r7,#{A_WRAP}];ldr r1,[r7,#{A_IDX}];{n(POOL_FREE)}'
        'pr_out:pop {r4-r8,pc};'
        # pipe_alias(r0=va, r1=bytes) -> stock or on-demand WBWA cached alias VA, or 0.
        'pipe_alias:push {r4-r7,lr};cmp r1,#0;beq pal_no;tst r0,#63;bne pal_no;'
        'add r4,r0,r1;cmp r4,r0;bls pal_no;'
        f'{c("r2", 0xCEA00000)}cmp r0,r2;blo pal_w2;{c("r2", 0xD4E00000)}cmp r4,r2;bhi pal_w2;{c("r5", 0x9AA00000)}b pal_chk;'
        f'pal_w2:{c("r2", 0xCD900000)}cmp r0,r2;blo pal_w3;{c("r2", 0xCEA00000)}cmp r4,r2;bhi pal_w3;{c("r5", 0xB4F00000)}b pal_chk;'
        f'pal_w3:{c("r2", 0xC7A00000)}cmp r0,r2;blo pal_w4;{c("r2", 0xCC400000)}cmp r4,r2;bhi pal_w4;{c("r5", 0xB3A00000)}b pal_chk;'
        # Unaliased Normal Non-Cacheable (0x14422) DRAM: map on demand into unused VA 0x40000000..0x6D6FFFFF.
        f'pal_w4:{c("r2", 0xD4E00000)}cmp r0,r2;blo pal_w5;{c("r2", 0xFFF00000)}cmp r4,r2;bhi pal_w5;{c("r5", 0x94E00000)}b pal_map;'
        f'pal_w5:{c("r2", 0xBF300000)}cmp r0,r2;blo pal_no;{c("r2", 0xC1800000)}cmp r4,r2;bhi pal_no;{c("r5", 0x54100000)}'
        'pal_map:mrc p15,#0,r6,c2,c0,#0;bic r6,r6,#0x3f00;bic r6,r6,#0x00ff;'
        'lsrs r1,r0,#20;sub r2,r4,#1;lsrs r2,r2,#20;lsrs r3,r5,#20;push {r0,r1,r2,r3};movs r7,#0;'
        # Pass 1: validate every section in the plane before writing any L1 entry.
        'pal_mlp:cmp r1,r2;bhi pal_mdone;ldr r12,[r6,r1,lsl #2];sub r0,r12,r1,lsl #20;'
        f'{c("lr", 0x14422)}cmp r0,lr;bne pal_mfail;sub r0,r1,r3;ldr lr,[r6,r0,lsl #2];'
        'orr r12,r12,#4;tst lr,#3;bne pal_mchk;movs r7,#1;b pal_mnxt;'
        'pal_mchk:cmp lr,r12;bne pal_mfail;pal_mnxt:adds r1,#1;b pal_mlp;'
        'pal_mdone:pop {r0,r1,r2,r3};cmp r7,#0;beq pal_chk;mov r7,r1;'
        # Pass 2: all sections verified; populate unmapped alias slots, clean L1, flush TLB.
        'pal_wlp:cmp r7,r2;bhi pal_wdone;sub r12,r7,r3;ldr lr,[r6,r12,lsl #2];tst lr,#3;bne pal_wnxt;'
        'ldr lr,[r6,r7,lsl #2];orr lr,lr,#4;str lr,[r6,r12,lsl #2];pal_wnxt:adds r7,#1;b pal_wlp;'
        'pal_wdone:push {r0,r4,r5};'
        f'sub r0,r1,r3;add r0,r6,r0,lsl #2;sub r1,r2,r1;adds r1,#1;lsls r1,r1,#2;{n(CACHE_CLEAN)}'
        'dsb sy;movs r0,#0;mcr p15,#0,r0,c8,c3,#0;dsb sy;isb sy;pop {r0,r4,r5};'
        # Verify every 4 KiB page via ATS1CPW: writable, identical PA, and Inner WBWA (PAR[6:4] == 5).
        # One page stands for the rest of its MiB when both sides are sections (section_asm).
        'pal_chk:sub r6,r0,r5;lsrs r7,r0,#12;lsls r7,r7,#12;sub r4,r4,#1;lsrs r4,r4,#12;lsls r4,r4,#12;'
        'pal_plp:sub r0,r7,r5;mrs r3,cpsr;cpsid i;'
        'mcr p15,#0,r7,c7,c8,#1;isb sy;mrc p15,#0,r1,c7,c4,#0;'
        'mcr p15,#0,r0,c7,c8,#1;isb sy;mrc p15,#0,r2,c7,c4,#0;'
        'tst r3,#0x80;bne pal_pi;cpsie i;pal_pi:'
        'tst r1,#1;bne pal_no;tst r2,#1;bne pal_no;'
        'ubfx r3,r2,#4,#3;cmp r3,#5;bne pal_no;'
        'eors r2,r1;lsrs r2,r2,#12;bne pal_no;'
        # The same PA on both sides: r1 serves both calls. r7 = the last page checked.
        'mov r0,r7;bl pal_sec;cbz r0,pal_nxt;sub r0,r7,r5;bl pal_sec;cbz r0,pal_nxt;orr r7,r7,#0xff000;'
        'pal_nxt:cmp r7,r4;bhs pal_ok;add r7,r7,#0x1000;b pal_plp;'
        'pal_ok:mov r0,r6;pop {r4-r7,pc};pal_mfail:pop {r0,r1,r2,r3};pal_no:movs r0,#0;pop {r4-r7,pc};'
        + section_asm('pal_sec') + _pool_alloc() +

        # pipe_rows(r0=args {+0 dst, +4 dst pitch, +8 src, +12 src pitch, +16 bytes, +20 rows,
        # +24 maintenance before (on src), +28 maintenance after (on dst); 0 = none}): copy rows,
        # unrolled 8x32-byte LDM/STM bursts, with 4-byte / 1-byte tail and dst==src skip.
        # Frame: [0] dst row, [4] dst pitch, [8] src row, [12] src pitch, [16] rows left.
        'pipe_rows:push {r4-r11,lr};sub sp,#28;mov r11,r0;ldmia r11,{r0-r3};stmia sp,{r0-r3};'
        'ldr r0,[r11,#20];str r0,[sp,#16];'
        'prw_lp:ldr r0,[sp,#16];cmp r0,#0;beq prw_out;'
        'ldr r3,[r11,#24];cbz r3,prw_copy;ldr r0,[sp,#8];ldr r1,[r11,#16];blx r3;'
        'prw_copy:ldr r0,[sp];ldr r1,[sp,#8];cmp r0,r1;beq prw_after;'
        'ldr r2,[r11,#16];orr r3,r0,r1;tst r3,#3;bne prw_1;'
        'prw_256:cmp r2,#256;blo prw_32;'
        + 'ldmia r1!,{r3-r10};stmia r0!,{r3-r10};' * 8 +
        'subs r2,#256;b prw_256;'
        'prw_32:cmp r2,#32;blo prw_4;ldmia r1!,{r3-r10};stmia r0!,{r3-r10};subs r2,#32;b prw_32;'
        'prw_4:cmp r2,#4;blo prw_1;ldr r3,[r1],#4;str r3,[r0],#4;subs r2,#4;b prw_4;'
        'prw_1:cbz r2,prw_after;ldrb r3,[r1],#1;strb r3,[r0],#1;subs r2,#1;b prw_1;'
        'prw_after:ldr r3,[r11,#28];cbz r3,prw_next;ldr r0,[sp];ldr r1,[r11,#16];blx r3;'
        'prw_next:ldr r0,[sp];ldr r1,[sp,#4];add r0,r0,r1;str r0,[sp];'
        'ldr r0,[sp,#8];ldr r1,[sp,#12];add r0,r0,r1;str r0,[sp,#8];'
        'ldr r0,[sp,#16];subs r0,#1;str r0,[sp,#16];b prw_lp;'
        'prw_out:add sp,#28;pop {r4-r11,pc};'
        # pipe_wpmu0 / pipe_wpmu1 (r7 state, on the worker): its PMU before / after a strip's stages.
        'pipe_wpmu0:mrc p15,#0,r0,c9,c12,#0;orr r0,r0,#1;mcr p15,#0,r0,c9,c12,#0;'
        + ''.join(f'movs r0,#{k};mcr p15,#0,r0,c9,c12,#5;movs r0,#{e};mcr p15,#0,r0,c9,c13,#1;'
                  for k, e in enumerate(PMU_EVENTS)) +
        f'{c("r0", 0x8000000F)}mcr p15,#0,r0,c9,c12,#1;isb sy;mrc p15,#0,r0,c9,c13,#0;str r0,[r7,#{A_W0}];'
        + ''.join(f'movs r0,#{k};mcr p15,#0,r0,c9,c12,#5;isb sy;mrc p15,#0,r0,c9,c13,#2;str r0,[r7,#{A_W0 + 4 + 4 * k}];'
                  for k in range(4)) + 'bx lr;'
        f'pipe_wpmu1:mrc p15,#0,r0,c9,c13,#0;ldr r1,[r7,#{A_W0}];subs r0,r0,r1;ldr r1,[r7,#{A_WSUM}];add r0,r0,r1;str r0,[r7,#{A_WSUM}];'
        + ''.join(f'movs r0,#{k};mcr p15,#0,r0,c9,c12,#5;isb sy;mrc p15,#0,r0,c9,c13,#2;ldr r1,[r7,#{A_W0 + 4 + 4 * k}];'
                  f'subs r0,r0,r1;ldr r1,[r7,#{A_WSUM + 4 + 4 * k}];add r0,r0,r1;str r0,[r7,#{A_WSUM + 4 + 4 * k}];'
                  for k in range(4)) + 'bx lr;'
        # pipe_mark / pipe_tick(r0=slot offset): strip timing of this core (r7 state, r10 who).
        f'pipe_mark:add r1,r7,#{A_TIMES};add r1,r1,r10,lsl #5;{c("r2", MS_CLOCK)}ldr r2,[r2];str r2,[r1,#28];'
        'ldr r2,[r1,#24];adds r2,#1;str r2,[r1,#24];bx lr;'
        f'pipe_tick:add r1,r7,#{A_TIMES};add r1,r1,r10,lsl #5;{c("r2", MS_CLOCK)}ldr r2,[r2];ldr r3,[r1,#28];'
        'str r2,[r1,#28];subs r2,r2,r3;ldr r3,[r1,r0];add r3,r3,r2;str r3,[r1,r0];bx lr;'
        + _strip_asm()
    )


ENTRY_CHAIN, ENTRY_STAGE, ENTRY_RUNNER = 0, 4, 8


def ensure(plan):
    """pipe_stage's address (even), assembled once per build; 0 without the photo LUT menu
    state (which holds the pipeline state): effects then process as before."""
    if 'photo_pipeline' in plan.features:
        return int(plan.features['photo_pipeline']['code'], 16) + ENTRY_STAGE
    control = plan.features.get('photo_lut_control')
    par_for = parallel.ensure(plan)
    if control is None or not par_for:
        return 0
    get = int(plan.features['menu_framework']['functions']['get'], 16)
    table = plan.alloc(bytes(TABLE_BYTES))
    code = plan.alloc(bytes(CODE_BYTES))
    plan.put(code, assemble(pipe_asm(get, control['state_offset'], table, par_for), code, CODE_BYTES))
    # The runner's timing thunk is allocated here, not in gate_hooks: a gate builder may take
    # plan.address as its own entry before calling gate_hooks.
    runner = encode_timing.wrap(plan, code + ENTRY_RUNNER, 'fused strips') | 1
    plan.features['photo_pipeline'] = dict(code=hex(code), table=hex(table), strip_rows=PIPE_ROWS,
                                           buffered=BUFFERED, state=f'photo LUT state + {PIPE_OFFSET}',
                                           runner=hex(runner))
    return code + ENTRY_STAGE


def gate_hooks(plan, hooks):
    """What a gate calls for the encode hooks: [chain_run] with the hooks in its table when the
    pipeline is in the build, else the hooks themselves. The last gate built fills the table.
    Allocates nothing, so a gate may take plan.address before or after calling it."""
    info = plan.features.get('photo_pipeline')
    if info is None or not CHAIN_ENABLED:
        return list(hooks)
    if len(hooks) > MAX_HOOKS:
        raise ValueError(f'{len(hooks)} encode hooks, the chain holds {MAX_HOOKS}')
    import struct
    code, table = int(info['code'], 16), int(info['table'], 16)
    runner = int(info['runner'], 16) | 1      # allocates nothing (see ensure)
    words = [len(hooks)] + [h | 1 for h in hooks] + [0] * (MAX_HOOKS - len(hooks)) + [runner]
    plan.put(table, struct.pack(f'<{len(words)}I', *words))
    info['chain'] = [hex(h | 1) for h in hooks]
    return [code + ENTRY_CHAIN]
