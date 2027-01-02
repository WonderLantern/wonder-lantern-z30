/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 *
 * Soft focus (White Mist / Black Mist) on the luma plane before the stock JPEG
 * encoder (Z30 C1.20).
 *
 * Algorithm ported bit-for-bit from WonderLantern Z5 soft_focus/soft_core.h
 * (B109-B110). Host reference: z30_extensions.host.soft_focus.soft_plane.
 * Built position-independent with no relocations or GOT/PLT.
 */

#include <arm_acle.h>

typedef unsigned int u32;
typedef int s32;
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

struct call {
    const u32 *args;   /* stock encode argument block; args[0] = image descriptor */
    const u8 *ctx;     /* capture context (r4) */
    u32 site;          /* return address of the encode call (site + 5) */
    u32 *state;        /* this page's words in the extension menu state */
    /* features/photo/parallel.py par_for, 0 without it: runs fn(arg, begin, end, who) over
     * [0, count) in chunks of step on both cores (who 0 = this task, 1 = the worker task). */
    u32 (*par_for)(void (*fn)(void *, u32, u32, u32), void *arg, u32 count, u32 step);
    /* features/photo/pipeline.py pipe_stage, 0 without it: queue the second pass as a stage of
     * the fused strip pass (soft focus -> LUT -> grain, one read and write of the plane). */
    u32 (*pipe_stage)(void (*fn)(void *, const struct strip *, u32), void *arg,
                      const volatile u8 *desc, u32 flags);
};

/* State words (features/photo/soft_focus_ui.py lays them out). */
enum {
    ST_STYLE = 0,      /* 0 OFF, 1 White Mist, 2 Black Mist */
    ST_FD = 1,         /* settings fd */
    ST_LEVEL = 2,      /* 0 Low, 1 Mid, 2 Strong */
    ST_CODE = 3,       /* last result code */
    ST_MS = 4,         /* last duration ms */
    ST_COUNT = 5,      /* applied count */
    ST_PAR = 6,        /* first page PAR */
    ST_CALLS = 7,      /* total capture calls */
    ST_SIZE = 8,       /* W | (H << 16) */
    ST_SITE = 9,       /* last main site */
    ST_WORDS = 16
};

enum { R_OK = 1, R_POOL = 2, R_DESCRIPTOR = 3, R_MODE = 4, R_TRANSLATION = 5, R_MEMORY = 6 };

#define SITE_MAIN    0x100A619Du
#define SITE_SECOND  0x100A6309u
#define SITE_PREV_A  0x100A6545u
#define SITE_PREV_B  0x100A66B3u
#define SITE_PREV_C  0x100A684Fu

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

#define MS_CLOCK               (*(volatile u32 *)0xC18EB098u)
#define RTOS_SLEEP             ((void (*)(u32))0x1021994Bu)
#define CACHE_CLEAN_INVALIDATE ((void (*)(void *, u32))0x10204B7Du)
#define CACHE_CLEAN            ((void (*)(void *, u32))0x10204B0Du)

/* Stock Z30 C1.20 image-pool manager (0x8A600000..0xBF2FFFFF). */
#define POOL_INACTIVE ((u32 (*)(u32))0x100CC4F3u)
#define POOL_ALLOC    ((u32 *(*)(u32, u32, u32))0x100CC513u)
#define POOL_FREE     ((u32 (*)(u32 *, u32))0x100CC589u)
#define POOL_AVAIL    ((u32 (*)(u32, u32))0x100CC63Du)
#define POOL_DRAM_LO  0x8A600000u
#define POOL_DRAM_HI  0xBF300000u

#define SOFT_T_HI     176
#define SOFT_GRID_MAX 76800u    /* 320 x 240 u16 */
#define SOFT_SIDE_MAX 512u
#define SOFT_W_MAX    6144u
#define SOFT_MEM      0x31000u  /* 196 KiB: one row buffer, rv and accumulator per core */
#define SOFT_GRID_STEP 2u       /* grid rows per par_for chunk of the first pass */
#define SOFT_YIELD     127u     /* the caller sleeps 1 ms every 128 rows (it idles the core meanwhile) */
#define PIPE_ANY_SHAPE 12u      /* pipeline.py FLAG_TALL | FLAG_RECT: strips of any height, and rectangles */
#define SOFT_ROW_STEP  16u      /* image rows per par_for chunk of the second pass */

typedef struct {
    u16 *grid, *tmp, *rv[2];
    u32 *acc[2], *xt;
    u8 *row[2];
    u32 lb, passes, s, n, gw, gh, mode, k;
    u32 yb, pitch, W, H, words, cached, yield_en;
} soft_ctx;

typedef u32 (*par_for_fn)(void (*fn)(void *, u32, u32, u32), void *arg, u32 count, u32 step);

static inline u32 pool_candidate(u32 i)
{
    if (i == 0u) return 0x10u;
    if (i == 1u) return 0x00u;
    if (i == 2u) return 0x11u;
    return 0x2Cu;
}

static u8 *pool_acquire(u32 bytes, u32 **out_wrapper, u32 *out_idx)
{
    for (u32 i = 0u; i < 4u; ++i) {
        u32 idx = pool_candidate(i);
        if (POOL_INACTIVE(idx) != 0u) continue;
        if (POOL_AVAIL(idx, bytes) == 0u) continue;
        u32 *wrap = POOL_ALLOC(0u, idx, bytes);
        if (!wrap) continue;
        u32 *desc = (u32 *)wrap[1];
        if (!desc) { POOL_FREE(wrap, idx); continue; }
        u32 base = desc[0], sz = desc[1];
        if (base < POOL_DRAM_LO || base >= POOL_DRAM_HI || sz < bytes || base + bytes > POOL_DRAM_HI) {
            POOL_FREE(wrap, idx);
            continue;
        }
        *out_wrapper = wrap;
        *out_idx = idx;
        return (u8 *)base;
    }
    return (u8 *)0;
}

static inline void copy_words_in(u32 *dst, const volatile u32 *src, u32 words)
{
    u32 i = 0u;
    for (; i + 8u <= words; i += 8u) {
        const volatile u32 *s = src + i;
        u32 *d = dst + i;
        __asm__ volatile ("ldmia %0, {r2-r8, r12}\n\tstmia %1, {r2-r8, r12}"
                          :: "r"(s), "r"(d) : "r2", "r3", "r4", "r5", "r6", "r7", "r8", "r12", "memory");
    }
    for (; i < words; ++i) dst[i] = src[i];
}

static inline void copy_words_out(volatile u32 *dst, const u32 *src, u32 words)
{
    u32 i = 0u;
    for (; i + 8u <= words; i += 8u) {
        const u32 *s = src + i;
        volatile u32 *d = dst + i;
        __asm__ volatile ("ldmia %0, {r2-r8, r12}\n\tstmia %1, {r2-r8, r12}"
                          :: "r"(s), "r"(d) : "r2", "r3", "r4", "r5", "r6", "r7", "r8", "r12", "memory");
    }
    for (; i < words; ++i) dst[i] = src[i];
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

/* 0 = refuse, 1 = uncached normal memory, 2 = cacheable; 0x100 = bad trans; 0x200 = device/SO. */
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
    u32 va = begin & ~0xFFFu;
    while (va < end) {
        u32 par = translate(va);
        if (va == (begin & ~0xFFFu))
            *first = par;
        u32 pa = (par & 2u) ? (par & 0xFF000000u) | (va & 0x00FFF000u) : par & 0xFFFFF000u;
        if ((par & 1u) || pa != va)
            return 0x100u;
        u32 inner = (par >> 4) & 7u, outer = (par >> 2) & 3u;
        if (inner == 1u || inner == 3u)
            return 0x200u;
        if (inner || outer)
            kind = 2u;
        if (par & 2u)
            va = (va & 0xFF000000u) + 0x01000000u;
        else
            va += 0x1000u;
    }
    return kind;
}

static void soft_plan(u32 W, u32 *lb, u32 *passes, u32 *s, u32 *n)
{
    u32 l = 5u;
    while (l && (W >> l) < 150u) --l;
    u32 gw = W >> l, p = (gw * gw * 118u + (1u << 19)) >> 20;
    u32 B = 1u << l, st = B >> 3;
    if (!st) st = 1u;
    *lb = l; *passes = p ? p : 1u; *s = st; *n = B >= 8u ? 8u : B;
}

/* A main-image cell samples byte 2 of each of eight consecutive words.
 * Keep the 32-byte LDM burst from the uncached plane, but consume the words
 * in registers instead of copying a full row and reading the samples back.
 * Called only for complete 32-pixel cells, with a nonzero count. */
static __attribute__((naked, noinline)) void soft_acc32(
    u32 *acc __attribute__((unused)), const u8 *src __attribute__((unused)),
    u32 count __attribute__((unused)), u32 black __attribute__((unused)))
{
    __asm__ volatile (
        "push {r4-r11, lr}\n\t"
        "cmp r3, #0\n\tbeq 2f\n\t"
        "mvn r3, #175\n\t"
        "movw r12, #826\n"
        "1: ldmia r1!, {r4-r11}\n\t"
        "ldr lr, [r0]\n\t"
        ".irp v,r4,r5,r6,r7,r8,r9,r10,r11\n\t"
        "uxtab \\v, r3, \\v, ror #16\n\t"
        ".endr\n\t"
        ".irp v,r4,r5,r6,r7,r8,r9,r10,r11\n\t"
        "mul \\v, \\v, r12\n\t"
        ".endr\n\t"
        ".irp v,r4,r5,r6,r7,r8,r9,r10,r11\n\t"
        "usat \\v, #8, \\v, asr #8\n\t"
        "add lr, lr, \\v\n\t"
        ".endr\n\t"
        "str lr, [r0], #4\n\t"
        "subs r2, #1\n\t"
        "bne 1b\n\t"
        "pop {r4-r11, pc}\n"
        "2: ldmia r1!, {r4-r11}\n\t"
        "ldr lr, [r0]\n\t"
        ".irp v,r4,r5,r6,r7,r8,r9,r10,r11\n\t"
        "uxtab lr, lr, \\v, ror #16\n\t"
        ".endr\n\t"
        "str lr, [r0], #4\n\t"
        "subs r2, #1\n\t"
        "bne 2b\n\t"
        "pop {r4-r11, pc}");
}

/* Four contiguous preview samples. After the threshold, each product
 * is at most 79*826 = 65254, so the two halfwords never carry. */
static inline u32 soft_highlights(u32 v)
{
    u32 d = __uqsub8(v, 0xb0b0b0b0u);
    u32 even = __uxtb16(d) * 826u, odd = __uxtb16(d >> 8) * 826u;
    return __uxtb16(even >> 8) | (odd & 0xff00ff00u);
}

static void soft_acc(u32 *acc, const u8 *row, u32 W, u32 lb, u32 s, u32 n, u32 black)
{
    u32 gw = (W + (1u << lb) - 1u) >> lb;
    u32 g = 0;
    /* The 1620-pixel preview uses eight adjacent samples per cell.
     * Smaller previews can use four. Leave partial cells to edge replication. */
    if (lb == 3u || lb == 2u) {
        const u32 *words = (const u32 *)row;
        for (; g < (W >> lb); ++g) {
            u32 a = *words++;
            u32 b = lb == 3u ? *words++ : 0u;
            if (black) { a = soft_highlights(a); b = soft_highlights(b); }
            acc[g] = __usada8(a, 0, __usada8(b, 0, acc[g]));
        }
    }
    for (; g < gw; ++g) {
        u32 x = (g << lb) + (s >> 1), sum = 0u;
        if (x + (n - 1u) * s < W) {
            const u8 *px = row + x;
            if (black) for (u32 j = 0u; j < n; ++j, px += s) sum += (u32)__usat((((s32)*px - SOFT_T_HI) * 826) >> 8, 8);
            else for (u32 j = 0u; j < n; ++j, px += s) sum += *px;
            acc[g] += sum;
            continue;
        }
        for (u32 j = 0u; j < n; ++j, x += s) {
            s32 v = row[x < W ? x : W - 1u];
            if (black) {
                v = ((v - SOFT_T_HI) * 826) >> 8;
                if (v < 0) v = 0;
                if (v > 255) v = 255;
            }
            sum += (u32)v;
        }
        acc[g] += sum;
    }
}

static void soft_cell(u32 *acc, u16 *grow, u32 gw, u32 n)
{
    u32 sh = 0u;
    while ((1u << sh) < n) ++sh;
    sh <<= 1;
    for (u32 g = 0u; g < gw; ++g) { grow[g] = (u16)((acc[g] << 4) >> sh); acc[g] = 0u; }
}

static void soft_blur(u16 *g, u32 gw, u32 gh, u32 passes, u16 *tmp)
{
    /* Keep each pass's rounding and replicated borders. Only one old
     * sample (horizontal) or one old row (vertical) needs saving. */
    for (u32 y = 0u; y < gh; ++y) {
        u16 *r = g + y * gw;
        for (u32 p = 0u; p < passes; ++p) {
            u32 a = r[0], b = a;
            for (u32 x = 1u; x < gw; ++x) {
                u32 c = r[x];
                r[x - 1u] = (u16)((a + 2u * b + c + 2u) >> 2);
                a = b;
                b = c;
            }
            r[gw - 1u] = (u16)((a + 3u * b + 2u) >> 2);
        }
    }
    for (u32 p = 0u; p < passes; ++p) {
        for (u32 x = 0u; x < gw; ++x) tmp[x] = g[x];
        for (u32 y = 0u; y < gh; ++y) {
            u16 *r = g + y * gw;
            const u16 *next = y + 1u < gh ? r + gw : r;
            for (u32 x = 0u; x < gw; ++x) {
                u32 b = r[x];
                r[x] = (u16)((tmp[x] + 2u * b + next[x] + 2u) >> 2);
                tmp[x] = (u16)b;
            }
        }
    }
}

static u32 soft_coord(u32 v, u32 lb, u32 gn)
{
    s32 c = (s32)((((2u * v + 1u) << 7) >> lb)) - 128;
    if (c < 0) c = 0;
    u32 i = (u32)c >> 8, f = (u32)c & 255u;
    if (i >= gn - 1u) { i = gn - 1u; f = 0u; }
    return i | (f << 16);
}

/* Grid columns [g0, g1) interpolated down to image row y. */
static void soft_rowv(const u16 *g, u32 gw, u32 gh, u32 lb, u32 y, u16 *rv, u32 g0, u32 g1)
{
    u32 c = soft_coord(y, lb, gh), i = c & 0xFFFFu, f = c >> 16, j = i + 1u < gh ? i + 1u : gh - 1u;
    const u16 *a = g + i * gw, *b = g + j * gw;
    for (u32 x = g0; x < g1; ++x) rv[x] = (u16)((a[x] * (256u - f) + b[x] * f) >> 8);
}

static inline __attribute__((always_inline)) u32 soft_usat8(s32 v)
{
    u32 r;
    __asm__("usat %0, #8, %1" : "=r"(r) : "r"(v));
    return r;
}

/* One pixel of the blend; mode 1 pulls y toward the glow G (= 16 * luma), mode 2 screens it. */
static inline __attribute__((always_inline)) u32 soft_px(u32 y, s32 G, u32 mode, s32 k)
{
    if (mode == 1u) return soft_usat8((s32)y + ((k * (G - 16 * (s32)y) + 2048) >> 12));
    return soft_usat8((s32)y + ((k * G * (255 - (s32)y)) >> 20));
}

/* Bytes 1 and 3 as halfwords (gcc does not fold the rotation into UXTB16). */
static inline __attribute__((always_inline)) u32 uxtb16_ror8(u32 v)
{
    u32 r;
    __asm__("uxtb16 %0, %1, ror #8" : "=r"(r) : "r"(v));
    return r;
}

/* r2 << 12 in the top half, r0 >> 4 in the bottom half. */
static inline __attribute__((always_inline)) u32 soft_pair(u32 r0, u32 r2)
{
    u32 q;
    __asm__("pkhtb %0, %1, %2, asr #4" : "=r"(q) : "r"(r2 << 12), "r"(r0));
    return q;
}

/* k * (A >> 16) + c: the glow G sits in the top half of A = acc << 8. */
static inline __attribute__((always_inline)) u32 soft_glow(u32 A, u32 k, u32 c)
{
    u32 r;
    __asm__("smlatb %0, %1, %2, %3" : "=r"(r) : "r"(A), "r"(k), "r"(c));
    return r;
}

/* n words of White Mist, the same bytes as soft_px. With k * G + 2048 = 16 q + r (r < 16):
 * y + ((k (G - 16 y) + 2048) >> 12) = (q + (256 - k) y) >> 8, and q + (256 - k) y is at most
 * 32768 + 128 * 255 (k <= 128, G <= 4080) and 255 * 256 + 128 for any k, so two pixels share a
 * word without a carry and nothing saturates. */
static inline __attribute__((always_inline)) void soft_white4(u32 *p, u32 n, u32 A, u32 dA, u32 k)
{
    u32 m = 256u - k;
    do {
        u32 r0 = soft_glow(A, k, 2048u); A += dA;
        u32 r1 = soft_glow(A, k, 2048u); A += dA;
        u32 r2 = soft_glow(A, k, 2048u); A += dA;
        u32 r3 = soft_glow(A, k, 2048u); A += dA;
        u32 w = *p;
        u32 even = __uxtb16(w) * m + soft_pair(r0, r2);
        u32 odd = uxtb16_ror8(w) * m + soft_pair(r1, r3);
        *p++ = uxtb16_ror8(even) | (odd & 0xFF00FF00u);
    } while (--n);
}

/* n words of Black Mist: y + ((k G (255 - y)) >> 20) never passes 255 (k G < 2^20), so the four
 * terms add into the word without a carry. */
static inline __attribute__((always_inline)) void soft_black4(u32 *p, u32 n, u32 A, u32 dA, u32 k)
{
    do {
        u32 w = *p, z = ~w;
        u32 g0 = soft_glow(A, k, 0u); A += dA;
        u32 g1 = soft_glow(A, k, 0u); A += dA;
        u32 g2 = soft_glow(A, k, 0u); A += dA;
        u32 g3 = soft_glow(A, k, 0u); A += dA;
        w += (g0 * (z & 255u)) >> 20;
        w += ((g1 * ((z >> 8) & 255u)) >> 20) << 8;
        w += ((g2 * ((z >> 16) & 255u)) >> 20) << 16;
        w += ((g3 * (z >> 24)) >> 20) << 24;
        *p++ = w;
    } while (--n);
}

/* The run's pixels, four per word load / store once the pointer is aligned. */
static void soft_run(u8 *p, u32 cnt, s32 acc, s32 dacc, u32 mode, s32 k)
{
    while (cnt && ((u32)p & 3u)) { *p = (u8)soft_px(*p, acc >> 8, mode, k); ++p; --cnt; acc += dacc; }
    u32 n = cnt >> 2;
    if (n) {
        __builtin_prefetch(p + 128);
        if (mode == 1u) soft_white4((u32 *)p, n, (u32)acc << 8, (u32)dacc << 8, (u32)k);
        else soft_black4((u32 *)p, n, (u32)acc << 8, (u32)dacc << 8, (u32)k);
        p += n << 2; cnt &= 3u; acc += dacc * (s32)(n << 2);
    }
    for (; cnt; --cnt, ++p, acc += dacc) *p = (u8)soft_px(*p, acc >> 8, mode, k);
}

/* Complete cells, 8 pixels at a time. r2 is the interpolant A in Q16,
 * r3 its increment. Compare the advancing grid pointer with a fixed end
 * instead of spilling a counter on every cell. half and pairs are adjacent
 * stack arguments for LDRD. GE=1010 selects odd bytes in the white loop. */
#define SOFT_WORD(w) \
        "smlawt r9, r4, r2, r6\n\t" \
        "add r2, r2, r3\n\t" \
        "smlawt r10, r4, r2, r6\n\t" \
        "add r2, r2, r3\n\t" \
        "smlawt r11, r4, r2, r6\n\t" \
        "add r2, r2, r3\n\t" \
        "smlawt r12, r4, r2, r6\n\t" \
        "add r2, r2, r3\n\t" \
        "pkhbt r9, r9, r11, lsl #16\n\t" \
        "uxtb16 r11, " w "\n\t" \
        "pkhbt r10, r10, r12, lsl #16\n\t" \
        "uxtb16 r12, " w ", ror #8\n\t" \
        "mla r9, r11, r5, r9\n\t" \
        "mla r10, r12, r5, r10\n\t" \
        "ror r9, r9, #8\n\t" \
        "sel " w ", r10, r9\n\t"

/* k=128 simplifies to (G + 16*(Y+1)) >> 5. Pack G directly from A;
 * neither halfword can reach 8192. */
#define STRONG_WORD(w) \
        "add r9, r2, r3, lsl #1\n\t" \
        "add r10, r2, r3\n\t" \
        "pkhtb r11, r9, r2, asr #16\n\t" \
        "add r9, r9, r3\n\t" \
        "uxtab16 r12, r6, " w "\n\t" \
        "pkhtb r10, r9, r10, asr #16\n\t" \
        "uxtab16 r9, r6, " w ", ror #8\n\t" \
        "add r11, r11, r12, lsl #4\n\t" \
        "add r10, r10, r9, lsl #4\n\t" \
        "ror r11, r11, #5\n\t" \
        "ror r10, r10, #29\n\t" \
        "add r2, r2, r3, lsl #2\n\t" \
        "sel " w ", r10, r11\n\t"

/* Black Mist: (255-Y)*(k/16) <= 3570 fits a signed halfword. Multiply
 * by G with SMULTB/SMULTT, then add the high halfwords to the luma bytes.
 * Both complements are formed in pairs; the subtraction cannot borrow. */
#define BLACK_WORD(w) \
        "uxtb16 r9, " w "\n\t" \
        "uxtb16 r10, " w ", ror #8\n\t" \
        "mls r9, r9, r4, r5\n\t" \
        "mls r10, r10, r4, r5\n\t" \
        "smultb r11, r2, r9\n\t" \
        "add r2, r2, r3\n\t" \
        "smultb r12, r2, r10\n\t" \
        "add r2, r2, r3\n\t" \
        "smultt r9, r2, r9\n\t" \
        "add r2, r2, r3\n\t" \
        "smultt r10, r2, r10\n\t" \
        "add r2, r2, r3\n\t" \
        "pkhtb r11, r9, r11, asr #16\n\t" \
        "pkhtb r12, r10, r12, asr #16\n\t" \
        "uxtab16 " w ", " w ", r11\n\t" \
        "uxtb16 r12, r12\n\t" \
        "add " w ", " w ", r12, lsl #8\n\t"

#define CELL_LOOP(word, skip) \
        "1: ldrh r9, [r1], #2\n\t" \
        "ldrh r10, [r1]\n\t" \
        "ldrd r3, lr, [sp, #44]\n\t" \
        skip \
        "sub r10, r10, r9\n\t" \
        "pld [r0, #128]\n\t" \
        "mul r3, r10, r3\n\t" \
        "add r2, r3, r9, lsl #16\n\t" \
        "add r2, r2, #0x8000\n\t" \
        "lsl r3, r3, #1\n" \
        "2: ldrd r7, r8, [r0]\n\t" \
        word("r7") \
        word("r8") \
        "strd r7, r8, [r0], #8\n\t" \
        "subs lr, lr, #1\n\t" \
        "bne 2b\n" \
        "3: ldr r9, [sp]\n\t" \
        "cmp r1, r9\n\t" \
        "bne 1b\n\t" \
        "pop {r2-r11, pc}\n\t"

static __attribute__((naked, noinline)) void soft_white_cells(
    u32 *p __attribute__((unused)), const u16 *rv __attribute__((unused)), const u16 *end __attribute__((unused)),
    u32 k __attribute__((unused)), u32 half __attribute__((unused)), u32 pairs __attribute__((unused)))
{
    __asm__ volatile (
        "push {r2-r11, lr}\n\t"
        "mov r9, #0x00ff00ff\n\t"
        "mov r10, #0\n\t"
        "usub8 r9, r10, r9\n\t"
        "mov r4, r3\n\t"
        "cmp r4, #128\n\t"
        "beq 4f\n\t"
        "rsb r5, r4, #256\n\t"
        "lsl r4, r4, #12\n\t"   /* SMLAWT gives floor(k*G/16) + 128 directly */
        "mov r6, #128\n\t"
        CELL_LOOP(SOFT_WORD, "")
        "4: mov r6, #0x00010001\n\t"
        CELL_LOOP(STRONG_WORD, ""));
}

/* Skip cells if even the brightest glow cannot change a black pixel. */
static __attribute__((naked, noinline)) void soft_black_cells(
    u32 *p __attribute__((unused)), const u16 *rv __attribute__((unused)), const u16 *end __attribute__((unused)),
    u32 k __attribute__((unused)), u32 half __attribute__((unused)), u32 pairs __attribute__((unused)))
{
    __asm__ volatile (
        "push {r2-r11, lr}\n\t"
        "lsr r4, r3, #4\n\t"
        "rsb r5, r4, r4, lsl #8\n\t"
        "movw r6, #65535\n\t"
        "udiv r6, r6, r5\n\t"
        "orr r5, r5, r5, lsl #16\n\t"
        CELL_LOOP(BLACK_WORD,
            "cmp r9, r6\n\t"
            "bhi 4f\n\t"
            "cmp r10, r6\n\t"
            "bhi 4f\n\t"
            "add r0, r0, lr, lsl #3\n\t"
            "b 3f\n"
            "4: "));
}
#undef CELL_LOOP
#undef BLACK_WORD
#undef STRONG_WORD
#undef SOFT_WORD

/* Columns [x0, W) of an image row; row is the pixel at x0. */
static void soft_row(u8 *row, u32 x0, u32 W, const u16 *rv, const u32 *xt, u32 gw, u32 mode, u32 k, u32 lb)
{
    u32 st = 256u >> lb, sh = 8u - lb, x = x0, half = (1u << lb) >> 1;
    u32 whole = lb >= 3u && !(((u32)row | x0) & 3u);
    row -= x0;
    while (x < W) {
        /* At a cell's first pixel: the cells that fit go in one loop. */
        u32 g = x >> lb, cells = whole && (x & (2u * half - 1u)) == half ? (W - x) >> lb : 0u;
        if (cells > gw - 1u - g) cells = gw - 1u - g;
        if (cells) {
            const u16 *start = rv + g;
            if (mode == 1u) soft_white_cells((u32 *)(row + x), start, start + cells, k, st << 7, 1u << (lb - 3u));
            else soft_black_cells((u32 *)(row + x), start, start + cells, k, st << 7, 1u << (lb - 3u));
            x += cells << lb;
            continue;
        }
        u32 c = xt[x], i = c & 0xFFFFu, f = c >> 16, j = i + 1u < gw ? i + 1u : gw - 1u;
        s32 a = rv[i], d = (s32)rv[j] - a;
        u32 cnt;
        if (i + 1u >= gw) { cnt = W - x; d = 0; }
        else if (!f && (x + 1u >= W || xt[x + 1u] == c)) {
            cnt = 1u;
            while (x + cnt < W && xt[x + cnt] == c) ++cnt;
            d = 0;
        } else {
            cnt = (256u - f + st - 1u) >> sh;
            if (cnt > W - x) cnt = W - x;
        }
        /* Black Mist where the glow is too weak to change any pixel (most of a photo without
         * highlights): G <= max(rv[i], rv[j]) and 255 k G < 2^20 give a zero term. */
        u32 top = rv[i] > rv[j] ? rv[i] : rv[j];
        if (mode != 2u || top * k * 255u >= 1u << 20)
            soft_run(row + x, cnt, a * 256 + d * (s32)f + 128, d * (s32)st, mode, (s32)k);
        x += cnt;
    }
}

static u32 soft_k(u32 style, u32 level)
{
    if (style == 1u) {
        if (level == 0u) return 51u;
        if (level == 1u) return 90u;
        return 128u;
    }
    if (level == 0u) return 96u;
    if (level == 1u) return 160u;
    return 224u;
}

static void soft_layout(u8 *m, soft_ctx *x)
{
    x->grid = (u16 *)m;
    x->acc[0] = (u32 *)(m + SOFT_GRID_MAX * 2u);
    x->acc[1] = x->acc[0] + SOFT_SIDE_MAX;
    x->tmp = (u16 *)(x->acc[1] + SOFT_SIDE_MAX);
    x->rv[0] = x->tmp + SOFT_SIDE_MAX;
    x->rv[1] = x->rv[0] + SOFT_SIDE_MAX;
    x->xt = (u32 *)(x->rv[1] + SOFT_SIDE_MAX);
    x->row[0] = (u8 *)(((u32)(x->xt + SOFT_W_MAX) + 31u) & ~31u);
    x->row[1] = x->row[0] + ((SOFT_W_MAX + 31u) & ~31u);
}

/* First pass, grid rows [g0, g1): sample the rows of each cell into this core's accumulator.
 * The caller (who 0) yields every SOFT_YIELD + 1 sampled rows, counted over the whole image as before. */
static void soft_pass1(void *arg, u32 g0, u32 g1, u32 who)
{
    soft_ctx *x = (soft_ctx *)arg;
    u32 *acc = x->acc[who];
    u8 *row = x->row[who];
    u32 row_bytes = x->words << 2;
    for (u32 gy = g0; gy < g1; ++gy) {
        for (u32 j = 0u; j < x->n; ++j) {
            u32 y = (gy << x->lb) + (x->s >> 1) + j * x->s;
            if (y >= x->H) y = x->H - 1u;
            u8 *plane_row = (u8 *)(x->yb + y * x->pitch);
            if (x->cached) CACHE_CLEAN_INVALIDATE(plane_row, row_bytes);
            u32 complete = x->lb == 5u ? x->W >> 5 : 0u;
            if (complete) soft_acc32(acc, plane_row, complete, x->mode == 2u);
            u32 left = x->W - (complete << 5);
            if (left) {
                copy_words_in((u32 *)row, (const volatile u32 *)(plane_row + (complete << 5)), left >> 2);
                soft_acc(acc + complete, row, left, x->lb, x->s, x->n, x->mode == 2u);
            }
            if (!who && x->yield_en && ((gy * x->n + j + 1u) & SOFT_YIELD) == 0u) RTOS_SLEEP(1u);
        }
        soft_cell(acc, x->grid + gy * x->gw, x->gw, x->n);
    }
}

/* Second pass, image rows [y0, y1): blend each row with the blurred grid. */
static void soft_pass2(void *arg, u32 y0, u32 y1, u32 who)
{
    soft_ctx *x = (soft_ctx *)arg;
    u8 *row = x->row[who];
    u16 *rv = x->rv[who];
    u32 row_bytes = x->words << 2;
    for (u32 y = y0; y < y1; ++y) {
        u8 *plane_row = (u8 *)(x->yb + y * x->pitch);
        if (x->cached) CACHE_CLEAN_INVALIDATE(plane_row, row_bytes);
        copy_words_in((u32 *)row, (const volatile u32 *)plane_row, x->words);
        soft_rowv(x->grid, x->gw, x->gh, x->lb, y, rv, 0u, x->gw);
        soft_row(row, 0u, x->W, rv, x->xt, x->gw, x->mode, x->k, x->lb);
        copy_words_out((volatile u32 *)plane_row, (const u32 *)row, x->words);
        if (x->cached) CACHE_CLEAN(plane_row, row_bytes);
        if (!who && x->yield_en && (y & SOFT_YIELD) == SOFT_YIELD) RTOS_SLEEP(1u);
    }
}

/* Second pass as a pipeline stage: the strip's rows, already in this core's buffer. */
static void soft_stage(void *arg, const struct strip *s, u32 who)
{
    soft_ctx *x = (soft_ctx *)arg;
    u16 *rv = x->rv[who];
    u32 end = s->x0 + s->width < x->W ? s->x0 + s->width : x->W;
    /* The grid columns that the pixels [x0, end) lie between. */
    u32 g0 = s->x0 >> x->lb, g1 = ((end - 1u) >> x->lb) + 2u;
    if (g0) --g0;
    if (g1 > x->gw) g1 = x->gw;
    for (u32 k = 0u; k < s->rows; ++k) {
        u32 y = s->y0 + k;
        soft_rowv(x->grid, x->gw, x->gh, x->lb, y, rv, g0, g1);
        soft_row(s->y + k * s->ys, s->x0, end, rv, x->xt, x->gw, x->mode, x->k, x->lb);
        if (!who && !s->x0 && x->yield_en && (y & SOFT_YIELD) == SOFT_YIELD) RTOS_SLEEP(1u);
    }
}

static u32 soft_run_rows(par_for_fn par, void (*fn)(void *, u32, u32, u32), soft_ctx *x, u32 count, u32 step)
{
    if (par)
        return par(fn, x, count, step);
    fn(x, 0u, count, 0u);
    return 0u;
}

static u32 apply_soft(u8 *mem, u32 yb, u32 pitch, u32 W, u32 H, u32 style, u32 level, u32 cached,
                      par_for_fn par, pipe_stage_fn pipe, const volatile u8 *desc)
{
    if (W > SOFT_W_MAX || !W || !H) return 0u;
    soft_ctx x;
    soft_layout(mem, &x);
    soft_plan(W, &x.lb, &x.passes, &x.s, &x.n);
    u32 B = 1u << x.lb;
    x.gw = (W + B - 1u) >> x.lb;
    x.gh = (H + B - 1u) >> x.lb;
    if (x.gw > SOFT_SIDE_MAX || x.gh > SOFT_SIDE_MAX || x.gw * x.gh > SOFT_GRID_MAX) return 0u;
    x.mode = style;
    x.k = soft_k(style, level);
    x.yb = yb;
    x.pitch = pitch;
    x.W = W;
    x.H = H;
    x.words = ((W + 3u) & ~3u) >> 2;
    x.cached = cached;
    x.yield_en = H >= 512u;

    for (u32 g = 0u; g < x.gw; ++g) { x.acc[0][g] = 0u; x.acc[1][g] = 0u; }
    soft_run_rows(par, soft_pass1, &x, x.gh, SOFT_GRID_STEP);

    soft_blur(x.grid, x.gw, x.gh, x.passes, x.tmp);
    for (u32 col = 0u; col < W; ++col) x.xt[col] = soft_coord(col, x.lb, x.gw);

    if (pipe)
        pipe(soft_stage, &x, desc, PIPE_ANY_SHAPE | (cached ? 2u : 0u));
    else
        soft_run_rows(par, soft_pass2, &x, H, SOFT_ROW_STEP);
    __asm__ volatile ("dsb sy" ::: "memory");
    return 1u;
}

__attribute__((section(".text.entry"))) u32 soft_focus(const struct call *c)
{
    u32 *st = c->state;
    u32 style = st[ST_STYLE];
    if (style < 1u || style > 2u) return 0u;
    u32 level = st[ST_LEVEL];
    if (level > 2u) level = 1u;
    const u8 *info = *(const u8 *const *)(c->ctx + INFO_FIELD);
    if (!info) return 0u;
    u32 kind = info[KIND_OFFSET], site = c->site, preview = 0u, secondary_full = 0u;
    if (site == SITE_MAIN) {
        if (kind != KIND_JPEG && kind != KIND_RAW_JPEG) return 0u;
    } else if (site == SITE_SECOND) {
        if (kind == KIND_RAW_JPEG) {
            u32 second_p = *(const u32 *)(c->ctx + SECOND_PLANE_FIELD);
            u32 main_p = *(const u32 *)(c->ctx + MAIN_PLANE_FIELD);
            if (!second_p || second_p == main_p) return 0u;
            secondary_full = 1u;
        } else if (kind != KIND_RAW) {
            return 0u;
        }
    } else if (site == SITE_PREV_A) {
        if (kind != KIND_JPEG && kind != KIND_RAW_JPEG) return 0u;
        preview = 1u;
    } else if (site == SITE_PREV_B || site == SITE_PREV_C) {
        if (kind != KIND_JPEG && kind != KIND_RAW_JPEG && kind != KIND_RAW) return 0u;
        if (kind == KIND_RAW_JPEG) {
            const u8 *out = *(const u8 *const *)(c->ctx + OUT_BLOCK_FIELD);
            u32 done_off = (site == SITE_PREV_B) ? PREV_B_DONE_OFFSET : PREV_C_DONE_OFFSET;
            if (out && *(const u32 *)(out + done_off)) return 0u;
        }
        preview = 1u;
    } else {
        return 0u;
    }

    u32 begin = MS_CLOCK;
    st[ST_CALLS] += 1u;
    const volatile u8 *d = (const volatile u8 *)c->args[0];
    u32 result = R_DESCRIPTOR, par = 0u;
    if (d) {
        u32 format = d[0];
        u32 pitch = d[2] | ((u32)d[3] << 8);
        u32 width = d[10] | ((u32)d[11] << 8);
        u32 rows = d[12] | ((u32)d[13] << 8);
        u32 yb = d[20] | ((u32)d[21] << 8) | ((u32)d[22] << 16) | ((u32)d[23] << 24);
        u32 cb = d[24] | ((u32)d[25] << 8) | ((u32)d[26] << 16) | ((u32)d[27] << 24);
        u32 end = yb + (rows - 1u) * pitch + width;
        if (!preview && !secondary_full) {
            st[ST_SIZE] = width | (rows << 16);
            st[ST_SITE] = site;
        }
        if ((format == 1u || format == 2u) && width >= 16u && rows >= 8u &&
            width <= SOFT_W_MAX && rows <= 8192u && pitch >= width && yb &&
            !((yb | pitch | width) & 3u) && end > yb && !(cb > yb && end > cb)) {
            u32 pages = check_pages(yb, end, &par);
            if (!pages) {
                result = R_MODE;
            } else if (pages == 0x100u) {
                result = R_TRANSLATION;
            } else if (pages == 0x200u) {
                result = R_MEMORY;
            } else {
                u32 *wrap = (u32 *)0;
                u32 pool_idx = 0u;
                u8 *mem = pool_acquire(SOFT_MEM, &wrap, &pool_idx);
                if (!mem) {
                    result = R_POOL;
                } else {
                    if (apply_soft(mem, yb, pitch, width, rows, style, level, pages == 2u, c->par_for, c->pipe_stage, d))
                        result = R_OK;
                    POOL_FREE(wrap, pool_idx);
                }
            }
        }
    }
    if (!preview && !secondary_full) {
        st[ST_PAR] = par;
        st[ST_CODE] = result;
        if (result == R_OK) {
            st[ST_MS] = MS_CLOCK - begin;
            st[ST_COUNT] += 1u;
        }
    }
    return result;
}
