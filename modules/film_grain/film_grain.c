/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0 AND MIT
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 *
 * Film grain on the luma plane just before the stock JPEG encoder (Z30 C1.20).
 *
 * The algorithm, fields and curves are ported from the Wonder Lantern Z5 FILM
 * feature (A52, MIT licence, Z5 Extensions contributors). The pixel contract is
 * z30_extensions.host.film_grain.grain_plane; tools/verify_film_grain.py runs
 * this payload in Unicorn and compares every byte.
 *
 * Built position independent with no data or relocations (build.sh): the
 * tables arrive through the call block, the state block is the extension
 * menu's RAM. Only stock addresses are absolute.
 */
#include <arm_acle.h>

typedef unsigned int u32;
typedef unsigned short u16;
typedef unsigned char u8;

/* features/photo/pipeline.py strip: rows [y0, y0 + rows) of the image at y (pitch ys) and
 * their chroma at c (pitch cs); a cached buffer of this core or the plane itself. */
struct strip {
    u8 *y, *c;
    u32 ys, cs, y0, rows, width, fmt;
    u32 private_[13];    /* pipeline.py's own frame words */
    u32 cached;          /* S_CACHED: nonzero when the rows are in cacheable memory */
    u32 x0;              /* S_X0: image column of y and c; a strip may be a rectangle */
};
typedef u32 (*pipe_stage_fn)(void (*fn)(void *, const struct strip *, u32), void *arg,
                             const volatile u8 *desc, u32 flags);

/* The call block the encode gate builds on its stack. */
struct call {
    const u32 *args;     /* stock encode argument block; args[0] = image descriptor */
    const u8 *ctx;       /* capture context (r4 of the step family) */
    u32 site;            /* return address of the encode call (site + 5) */
    u32 *state;          /* this page's words in the extension menu state */
    const u8 *data;      /* host.film_grain.payload_data() */
    /* features/photo/parallel.py par_for, 0 without it: runs fn(arg, begin, end, who) over
     * [0, count) in chunks of step on both cores (who 0 = this task, 1 = the worker task). */
    u32 (*par_for)(void (*fn)(void *, u32, u32, u32), void *arg, u32 count, u32 step);
    /* features/photo/pipeline.py pipe_stage, 0 without it: queue the grain as a stage of the
     * fused strip pass. */
    u32 (*pipe_stage)(void (*fn)(void *, const struct strip *, u32), void *arg,
                      const volatile u8 *desc, u32 flags);
};

#define PIPE_ANY_SHAPE  12u  /* pipeline.py FLAG_TALL | FLAG_RECT: strips of any height, and rectangles */
#define GRAIN_ROW_STEP 32u   /* rows per par_for chunk */

/* State words (features/photo/film_grain_ui.py lays them out). */
enum { ST_STYLE = 0, ST_FD = 1, ST_STRENGTH = 2, ST_CODE = 3, ST_MS = 4, ST_COUNT = 5,
       ST_PAR = 6, ST_CALLS = 7, ST_SIZE = 8, ST_SITE = 9, ST_TEXT = 10, ST_WORDS = 16 };
/* Result codes, also shown as "skip N" on the menu page. */
enum { R_OK = 1, R_DESCRIPTOR = 3, R_MODE = 4, R_TRANSLATION = 5, R_MEMORY = 6 };

/* Return addresses of the five capture-context encode calls (features/photo/date_stamp.CALL_SITES). */
#define SITE_MAIN    0x100A619Du   /* JPEG main image */
#define SITE_SECOND  0x100A6309u   /* full-size image embedded in the NEF */
#define SITE_PREV_A  0x100A6545u
#define SITE_PREV_B  0x100A66B3u
#define SITE_PREV_C  0x100A684Fu
/* Capture info [ctx + 0x3A4], recording kind at +0x228 (stock 0x101D5AD0 / 0x101D5AE0). */
#define INFO_FIELD         0x3A4u
#define MAIN_PLANE_FIELD   0x30Cu
#define SECOND_PLANE_FIELD 0x310u
#define OUT_BLOCK_FIELD    0x320u
#define PREV_B_DONE_OFFSET 0x14u
#define PREV_C_DONE_OFFSET 0x18u
#define KIND_OFFSET        0x228u
#define KIND_RAW_JPEG 0u
#define KIND_RAW      1u
#define KIND_JPEG     3u
#define MS_CLOCK     (*(volatile u32 *)0xC18EB098u)
/* Stock line maintenance (r0 address, r1 length); each row stays below 0x45000 bytes. */
#define CACHE_CLEAN_INVALIDATE ((void (*)(void *, u32))0x10204B7Du)
#define CACHE_CLEAN            ((void (*)(void *, u32))0x10204B0Du)

#define STRENGTHS     6u
#define FIELD_BYTES   65536u
#define LUT_BYTES     1024u
#define LUTS_OFFSET   (2u * FIELD_BYTES)
#define SEED_ROW      0x9E3779B1u
#define SEED_COLUMN   0x85EBCA6Bu

static inline __attribute__((always_inline)) u32 hash32(u32 v)
{
    v ^= v >> 16;
    v *= 0x7FEB352Du;
    v ^= v >> 15;
    v *= 0x846CA68Bu;
    return v ^ (v >> 16);
}

/* SXTB16 makes a packed signed pair 4*(lo + hi*65536), with the sign extension
 * already compensated by the table generator. Multiply by 4*step and round. A
 * borrow from the low lane can only change the high lane's low nibble (8 to 7).
 * The upper byte of each halfword is exactly ((level-32)*step + 8) >> 4. */
static inline __attribute__((always_inline)) u32 grain_word(u32 v, u32 n, const u8 *lut)
{
    u32 scale = lut[__usad8(v, 0u)];
    u32 even = (u32)__sxtb16(n) * scale + 0x00880088u;
    u32 odd = (u32)__sxtb16(n >> 8) * scale + 0x00880088u;
    u32 delta = __uxtb16(even >> 8) | (odd & 0xFF00FF00u);
    return (u32)__qadd8((int)(v ^ 0x80808080u), (int)delta) ^ 0x80808080u;
}

/* Two independent words in flight. USUB8 sets GE=1010 once; neither USAD8 nor
 * QADD8 changes it. SEL merges the odd and even product bytes without a mask.
 * runs = (words before wrap << 8) - words after wrap. Both lengths are
 * multiples of eight and at most 64. Wrapping the field inside the loop
 * saves a second call and a second save/restore of nine registers. */
static __attribute__((naked, noinline)) void grain_groups(
    u32 *p __attribute__((unused)), const u32 *noise __attribute__((unused)),
    const u8 *lut __attribute__((unused)), u32 runs __attribute__((unused)))
{
    __asm__ volatile (
        "push {r4-r11, lr}\n\t"
        "mov r4, #0x00ff00ff\n\t"
        "mov r5, #0x00880088\n\t"
        "mov r6, #0\n\t"
        "usub8 r4, r6, r4\n"
        "1: pld [r0, #160]\n\t"
        "pld [r1, #256]\n\t"
        ".rept 4\n\t"
        "ldrd r8, r9, [r0]\n\t"
        "ldrd r10, r11, [r1], #8\n\t"
        "usad8 r4, r8, r6\n\t"
        "usad8 r7, r9, r6\n\t"
        "ldrb r4, [r2, r4]\n\t"
        "ldrb r7, [r2, r7]\n\t"
        "sxtb16 r12, r10, ror #8\n\t"
        "sxtb16 r10, r10\n\t"
        "mla r10, r10, r4, r5\n\t"
        "sxtb16 lr, r11, ror #8\n\t"
        "mla r12, r12, r4, r5\n\t"
        "sxtb16 r11, r11\n\t"
        "mla r11, r11, r7, r5\n\t"
        "ror r10, r10, #8\n\t"
        "mla lr, lr, r7, r5\n\t"
        "eor r8, r8, #0x80808080\n\t"
        "sel r10, r12, r10\n\t"
        "ror r11, r11, #8\n\t"
        "qadd8 r8, r8, r10\n\t"
        "sel r11, lr, r11\n\t"
        "eor r9, r9, #0x80808080\n\t"
        "eor r8, r8, #0x80808080\n\t"
        "qadd8 r9, r9, r11\n\t"
        "eor r9, r9, #0x80808080\n\t"
        "strd r8, r9, [r0], #8\n\t"
        ".endr\n\t"
        "subs r3, r3, #2048\n\t"
        "bgt 1b\n\t"
        "beq 2f\n\t"
        "rsb r3, r3, #0\n\t"
        "lsl r3, r3, #8\n\t"
        "sub r1, r1, #256\n\t"
        "b 1b\n"
        "2: pop {r4-r11, pc}");
}

/* In cached strips the phase and both horizontal wrap points are the
 * same on adjacent rows. Walk each 256-pixel region down the strip so
 * the field prefetch lands on the next iteration. Bound each tile to
 * 4 KiB of luma + 4 KiB of field. Aligned 16-row bands never cross a
 * 256-row phase change. Keep the original order for uncached bursts. */
static void grain_cached(u8 *base, u32 pitch, u32 first, u32 end, u32 y0, u32 y1,
                         u32 seed, const u8 *field, const u8 *lut)
{
    while (y0 < y1) {
        u32 stop = (y0 | 15u) + 1u;
        if (stop > y1) stop = y1;
        u32 band = seed ^ ((y0 >> 8) * SEED_ROW);
        for (u32 x = first; x < end;) {
            u32 start = x & ~63u, phase = hash32(band ^ (start * SEED_COLUMN));
            u32 count = start + 64u - x;
            if (count > end - x) count = end - x;
            u32 off = (x + (phase & 56u)) & 63u;
            u32 left = count < 64u - off ? count : 64u - off;
            u32 runs = (left << 8) - (count - left);
            u8 *p = base + 4u * (x - first);
            for (u32 y = y0; y < stop; ++y, p += pitch) {
                const u32 *tile = (const u32 *)(field + (((y + (phase >> 8)) & 255u) << 8));
                grain_groups((u32 *)p, tile + off, lut, runs);
            }
            x += count;
        }
        base += (stop - y0) * pitch;
        y0 = stop;
    }
}

/* Words [first, words) of rows [y0, y1) of the plane at luma (first is a multiple of 8): each
 * word depends only on its position and the seed. in_place: the
 * rows are in cacheable memory, so words are read and written directly, with preloads (the
 * plane and the 64 KiB field both miss the 32 KiB L1 once a line, and there is no L2). */
static inline __attribute__((always_inline)) void grain_rows(
    u8 *luma, u32 pitch, u32 first, u32 words, u32 y0, u32 y1, u32 seed,
    const u8 *field, const u8 *lut, u32 maintain, u32 in_place)
{
    u32 block[8];
    for (u32 y = y0; y < y1; ++y) {
        u32 *row = (u32 *)(luma + y * pitch);
        const u32 *tile = (const u32 *)field;
        u32 offset = 0u;
        if (maintain)
            CACHE_CLEAN_INVALIDATE(row, 4u * words);
        for (u32 x = first; x < words; x += 8u) {
            if (!(x & 63u) || x == first) {
                /* One phase per 256x256 region; neighbours differ, which hides the tile. */
                u32 phase = hash32(seed ^ ((y >> 8) * SEED_ROW) ^ ((x & ~63u) * SEED_COLUMN));
                tile = (const u32 *)(field + (((y + (phase >> 8)) & 255u) << 8));
                offset = phase & 56u;
            }
            /* x and offset are multiples of 8, so a group never wraps inside the field row. */
            const u32 *noise = tile + ((x + offset) & 63u);
            u32 *p = row + x;
            if (x + 8u <= words) {
                if (in_place) {
                    /* Up to the end of this region, of the field row or of the image row. */
                    u32 run = 64u - (x & 63u), wrap = 64u - ((x + offset) & 63u), left = (words - x) & ~7u;
                    if (wrap < run) run = wrap;
                    if (left < run) run = left;
                    grain_groups(p, noise, lut, run << 8);
                    x += run - 8u;
                    continue;
                }
                /* Eight words per bus transfer: the plane may be uncached (Z5 measured
                 * 309 ms word by word for 512 rows, 41 ms with LDM/STM). */
                __asm__ volatile ("ldmia %0, {r2-r8, r12}\n\tstmia %1, {r2-r8, r12}"
                                  :: "r"(p), "r"(block) : "r2", "r3", "r4", "r5", "r6", "r7", "r8", "r12", "memory");
                grain_groups(block, noise, lut, 8u << 8);
                __asm__ volatile ("ldmia %1, {r2-r8, r12}\n\tstmia %0, {r2-r8, r12}"
                                  :: "r"(p), "r"(block) : "r2", "r3", "r4", "r5", "r6", "r7", "r8", "r12", "memory");
            } else {
                for (u32 i = 0; x + i < words; ++i)
                    p[i] = grain_word(p[i], noise[i], lut);
            }
        }
        if (maintain)
            CACHE_CLEAN(row, 4u * words);
    }
}

struct grain_job {
    u8 *luma;
    u32 pitch, words, seed, maintain;
    const u8 *field, *lut;
};

static void grain_part(void *arg, u32 y0, u32 y1, u32 who)
{
    const struct grain_job *j = (const struct grain_job *)arg;
    (void)who;
    grain_rows(j->luma, j->pitch, 0u, j->words, y0, y1, j->seed, j->field, j->lut, j->maintain, 0u);
}

/* As a pipeline stage: the strip's rows in this core's buffer, with their image row numbers
 * (the phase of each 256x256 region depends on them). */
static void grain_stage(void *arg, const struct strip *s, u32 who)
{
    const struct grain_job *j = (const struct grain_job *)arg;
    (void)who;
    u8 *luma = s->y - s->y0 * s->ys - s->x0;
    u32 first = s->x0 >> 2, end = (s->x0 + s->width) >> 2;
    if (end > j->words) end = j->words;
    if (s->cached && !((first | end) & 7u))
        grain_cached(s->y, s->ys, first, end, s->y0, s->y0 + s->rows, j->seed, j->field, j->lut);
    else if (s->cached)
        grain_rows(luma, s->ys, first, end, s->y0, s->y0 + s->rows, j->seed, j->field, j->lut, 0u, 1u);
    else
        grain_rows(luma, s->ys, first, end, s->y0, s->y0 + s->rows, j->seed, j->field, j->lut, 0u, 0u);
}

static u32 translate(u32 va)
{
    u32 cpsr, par = va;
    __asm__ volatile ("mrs %0, cpsr" : "=r"(cpsr));
    __asm__ volatile ("cpsid i" ::: "memory");
    __asm__ volatile ("mcr p15, 0, %0, c7, c8, 1\n\tisb\n\tmrc p15, 0, %0, c7, c4, 0" : "+r"(par) :: "memory");
    if (!(cpsr & 0x80u))
        __asm__ volatile ("cpsie i" ::: "memory");
    return par;
}

/* 0 = refuse, 1 = uncached normal memory, 2 = cacheable; *first = PAR of the first page. */
static u32 check_pages(u32 begin, u32 end, u32 *first)
{
    u32 cpsr, sctlr, ttbcr, kind = 1u;
    __asm__ volatile ("mrs %0, cpsr" : "=r"(cpsr));
    if ((cpsr & 31u) != 0x13u && (cpsr & 31u) != 0x1Fu)
        return 0u;
    __asm__ volatile ("mrc p15, 0, %0, c1, c0, 0" : "=r"(sctlr));
    __asm__ volatile ("mrc p15, 0, %0, c2, c0, 2" : "=r"(ttbcr));
    if (!(sctlr & 1u) || (ttbcr & 0x80000000u))
        return 0u;
    for (u32 va = begin & ~0xFFFu; va < end; va += 0x1000u) {
        u32 par = translate(va);
        if (va == (begin & ~0xFFFu))
            *first = par;
        /* Fault, or the CPU address is not the address the encoder hardware reads. */
        u32 pa = (par & 2u) ? (par & 0xFF000000u) | (va & 0x00FFF000u) : par & 0xFFFFF000u;
        if ((par & 1u) || pa != va)
            return 0x100u;
        u32 inner = (par >> 4) & 7u, outer = (par >> 2) & 3u;
        if (inner == 1u || inner == 3u)
            return 0x200u;                       /* strongly ordered or device */
        if (inner || outer)
            kind = 2u;
    }
    return kind;
}

static char *put_number(char *out, u32 value)
{
    char digits[10];
    u32 n = 0;
    do {
        digits[n++] = (char)('0' + value % 10u);
        value /= 10u;
    } while (value && n < 10u);
    while (n)
        *out++ = digits[--n];
    return out;
}

static void report(u32 *st, u32 code, u32 ms, u32 cached)
{
    char *text = (char *)(st + ST_TEXT), *out = text;
    st[ST_CODE] = code;
    if (code == R_OK) {
        st[ST_MS] = ms;
        st[ST_COUNT] += 1u;
        out = put_number(out, ms);
        *out++ = ' '; *out++ = 'm'; *out++ = 's'; *out++ = ' ';
        *out++ = cached ? 'c' : 'n';
        *out++ = ' '; *out++ = '#';
        out = put_number(out, st[ST_COUNT]);
    } else {
        *out++ = 's'; *out++ = 'k'; *out++ = 'i'; *out++ = 'p'; *out++ = ' ';
        out = put_number(out, code);
    }
    *out = 0;
}

__attribute__((section(".text.entry"))) u32 film_grain(const struct call *c)
{
    u32 *st = c->state;
    u32 style = st[ST_STYLE];
    if (style < 1u || style > 2u)
        return 0u;
    u32 code = st[ST_STRENGTH];
    u32 strength = (code < STRENGTHS ? code + 2u : 2u) % STRENGTHS + 1u;   /* 3, 4, 5, 6, 1, 2 */
    const u8 *info = *(const u8 *const *)(c->ctx + INFO_FIELD);
    if (!info)
        return 0u;
    u32 kind = info[KIND_OFFSET], site = c->site, preview = 0u, secondary_full = 0u;
    /* Z30 C1.20 capture pipeline:
     * - SITE_MAIN (0x100A60F2): JPEG main image ([ctx+0x30C]).
     * - SITE_SECOND (0x100A6260): NEF full-size preview ([ctx+0x310], or [ctx+0x30C] when 0).
     *   In RAW+JPEG, apply only when +0x310 is a distinct plane from +0x30C.
     * - SITE_PREV_A: JPEG / RAW+JPEG preview (once).
     * - SITE_PREV_B/C: JPEG, RAW+JPEG (twice on the same plane: r5=0 sets [out+0x14/0x18]=1,
     *   then r5=1 for NEF), and RAW-only. Skip r5=1 in RAW+JPEG to avoid double-grain. */
    if (site == SITE_MAIN) {
        if (kind != KIND_JPEG && kind != KIND_RAW_JPEG)
            return 0u;
    } else if (site == SITE_SECOND) {
        if (kind == KIND_RAW_JPEG) {
            u32 second_p = *(const u32 *)(c->ctx + SECOND_PLANE_FIELD);
            u32 main_p = *(const u32 *)(c->ctx + MAIN_PLANE_FIELD);
            if (!second_p || second_p == main_p)
                return 0u;
            secondary_full = 1u;
        } else if (kind != KIND_RAW) {
            return 0u;
        }
    } else if (site == SITE_PREV_A) {
        if (kind != KIND_JPEG && kind != KIND_RAW_JPEG)
            return 0u;
        preview = 1u;
    } else if (site == SITE_PREV_B || site == SITE_PREV_C) {
        if (kind != KIND_JPEG && kind != KIND_RAW_JPEG && kind != KIND_RAW)
            return 0u;
        if (kind == KIND_RAW_JPEG) {
            const u8 *out = *(const u8 *const *)(c->ctx + OUT_BLOCK_FIELD);
            u32 done_off = (site == SITE_PREV_B) ? PREV_B_DONE_OFFSET : PREV_C_DONE_OFFSET;
            if (out && *(const u32 *)(out + done_off))
                return 0u;
        }
        preview = 1u;
    } else {
        return 0u;
    }
    u32 begin = MS_CLOCK;
    u32 calls = st[ST_CALLS] += 1u;
    const volatile u8 *d = (const volatile u8 *)c->args[0];
    u32 result = R_DESCRIPTOR, cached = 0u, par = 0u;
    if (d) {
        u32 format = d[0];
        u32 pitch = d[2] | (u32)d[3] << 8;
        u32 width = d[10] | (u32)d[11] << 8;
        u32 rows = d[12] | (u32)d[13] << 8;
        u32 yb = d[20] | (u32)d[21] << 8 | (u32)d[22] << 16 | (u32)d[23] << 24;
        u32 cb = d[24] | (u32)d[25] << 8 | (u32)d[26] << 16 | (u32)d[27] << 24;
        u32 end = yb + (rows - 1u) * pitch + width;
        if (!preview && !secondary_full) {
            st[ST_SIZE] = width | rows << 16;
            st[ST_SITE] = site;
        }
        if ((format == 1u || format == 2u) && width >= 16u && rows >= 8u && width <= 8192u && rows <= 8192u &&
            pitch >= width && yb && !((yb | pitch) & 3u) && end > yb && !(cb > yb && end > cb)) {
            u32 pages = check_pages(yb, end, &par);
            if (!pages) {
                result = R_MODE;
            } else if (pages == 0x100u) {
                result = R_TRANSLATION;
            } else if (pages == 0x200u) {
                result = R_MEMORY;
            } else {
                cached = pages == 2u;
                u32 lut = LUTS_OFFSET + (((style - 1u) * STRENGTHS + strength - 1u) * 2u + preview) * LUT_BYTES;
                u32 seed = (MS_CLOCK ^ yb ^ (calls * SEED_ROW)) | 1u;
                struct grain_job job = { (u8 *)yb, pitch, width / 4u, seed, cached,
                                         c->data + (style - 1u) * FIELD_BYTES, c->data + lut };
                if (c->pipe_stage)
                    c->pipe_stage(grain_stage, &job, d, PIPE_ANY_SHAPE | (cached ? 2u : 0u));
                else if (c->par_for)
                    c->par_for(grain_part, &job, rows, GRAIN_ROW_STEP);
                else
                    grain_part(&job, 0u, rows, 0u);
                result = R_OK;
            }
        }
    }
    if (!preview && !secondary_full) {
        st[ST_PAR] = par;
        report(st, result, MS_CLOCK - begin, cached);
    }
    return result;
}
