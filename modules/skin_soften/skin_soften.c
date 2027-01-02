/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 *
 * Portrait skin softening (F5) on the luma plane before the stock JPEG encoder
 * (Z30 C1.20).
 *
 * Algorithm ported bit-for-bit from WonderLantern Z5 skin_softening/f5_core.h
 * (B84). Reads human face boxes from Z30's AF subject table 0xC259EF18 (with
 * detection-hook latch fallback in state), applies 4x4 edge-preserving
 * smoothing + feathered ellipse + pixel gradient gate on each face region.
 * Host reference: z30_extensions.host.skin_soften.skin_soften_plane.
 */

#include <arm_acle.h>

typedef unsigned int u32;
typedef int s32;
typedef unsigned short u16;
typedef short s16;
typedef unsigned char u8;

struct call {
    const u32 *args;   /* stock encode argument block; args[0] = image descriptor */
    const u8 *ctx;     /* capture context (r4) */
    u32 site;          /* return address of the encode call (site + 5) */
    u32 *state;        /* this page's words in the extension menu state */
    /* features/photo/parallel.py par_for, 0 without it: runs fn(arg, begin, end, who) over
     * [0, count) in chunks of step on both cores (who 0 = this task, 1 = the worker task). */
    u32 (*par_for)(void (*fn)(void *, u32, u32, u32), void *arg, u32 count, u32 step);
};

/* State words (features/photo/skin_soften_ui.py lays them out; 160 bytes = 40 words). */
enum {
    ST_LEVEL = 0,       /* 0 OFF, 1 Low, 2 Mid, 3 Strong */
    ST_FD = 1,          /* settings fd */
    ST_UNUSED = 2,      /* reserved for settings_code enabled_offset */
    ST_CODE = 3,        /* last result code */
    ST_MS = 4,          /* last duration ms */
    ST_COUNT = 5,       /* applied shots count */
    ST_PAR = 6,         /* first page PAR */
    ST_CALLS = 7,       /* total capture calls */
    ST_SIZE = 8,        /* W | (H << 16) */
    ST_FACES = 9,       /* last faces softened */
    ST_CHANGED = 10,    /* last changed pixels */
    ST_SITE = 11,       /* last main site */
    /* Live detection latch written by skin_latch at 0x101944B0 */
    ST_LATCH_MS = 12,
    ST_LATCH_GRID = 13, /* gw | (gh << 16) */
    ST_LATCH_CNT = 14,
    ST_LATCH_BOX = 15,  /* 8 words: 4 faces x {cx | cy<<16, fw | fh<<16} (words 15..22) */
    /* Shot cache written by SITE_MAIN for matching previews */
    ST_SHOT_INFO = 24,  /* info pointer of last softened main shot */
    ST_SHOT_DIM = 25,   /* main W | (H << 16) */
    ST_SHOT_GRID = 26,  /* gw | (gh << 16) */
    ST_SHOT_CNT = 27,   /* face count (1..4) */
    ST_SHOT_BOX = 28,   /* 8 words: 4 faces x {cx | cy<<16, fw | fh<<16} (words 28..35) */
    ST_WORDS = 40
};

enum {
    R_OK = 1, R_POOL = 2, R_DESCRIPTOR = 3, R_MODE = 4,
    R_TRANSLATION = 5, R_MEMORY = 6, R_NO_FACE = 7, R_RATIO = 8
};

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

/* Z30 AF subject list (verified in 0x10073C76 and 3d-tracking boxes.py). */
#define AF_SUBJECTS        0xC259EF18u
#define AF_GRID_W_OFF      0x0Au
#define AF_GRID_H_OFF      0x0Cu
#define AF_COUNT_OFF       0x38u
#define AF_ENTRIES_OFF     0x3Cu
#define AF_ENTRY_STRIDE    0x40u
#define AF_KIND_FACE       1u
#define LATCH_MAX_AGE_MS   2000u

#define MS_CLOCK               (*(volatile u32 *)0xC18EB098u)
#define CACHE_CLEAN_INVALIDATE ((void (*)(void *, u32))0x10204B7Du)
#define CACHE_CLEAN            ((void (*)(void *, u32))0x10204B0Du)

/* Stock Z30 C1.20 image-pool manager. */
#define POOL_INACTIVE ((u32 (*)(u32))0x100CC4F3u)
#define POOL_ALLOC    ((u32 *(*)(u32, u32, u32))0x100CC513u)
#define POOL_FREE     ((u32 (*)(u32 *, u32))0x100CC589u)
#define POOL_AVAIL    ((u32 (*)(u32, u32))0x100CC63Du)
#define POOL_DRAM_LO  0x8A600000u
#define POOL_DRAM_HI  0xBF300000u

#define F5_BLOCK      4
/* A face box the height of the image (3712), at the smallest scale (75 %) and with its halo, still
 * fits: no face is too large. The camera ran at about 0.1 to 0.14 ms per 1000 pixels (Strong). */
#define F5_MAX_W      2848u
#define F5_MAX_PIXELS 8000000u  /* of all the faces of an image */
#define F5_OUTSIDE    4096      /* r2 from here on: alpha 0 */
#define F5_FULL       2007      /* r2 up to here: alpha 255 */
#define F5_ROW_STEP   32u       /* rows per par_for chunk */
#define F5_HALO       16
#define F5_MAX_FACES  4u
#define F5_MOD3(j)    ((j) - 3u * (((j) * 43691u) >> 17))
#define F5_DIV24(n)   (((u32)(n) * 43691u) >> 20)

typedef struct { s32 x0, x1, y0, y1, s, u0, t, v0; } f5_ell;
typedef struct { u32 left, top, w, h, scale, cost; f5_ell e; } f5_pick_t;

typedef struct {
    const u8 *img;       /* source rows: the cached copy of the region, or the plane itself */
    u8 *dst;             /* the region in the plane */
    u32 ipitch, dpitch, copied, cached;
    u32 w, h, sw, sh, cw, fw, passes, thr, k, no, changed;
    f5_ell e;
    u8 *orig, *stage[3], *raw, *edge, *out;
    s16 *delta;
    s32 *uu, *mix;
    s32 mid;             /* uu falls up to mid - 1 and rises from mid on */
    u32 weight[25];      /* op * k by gate where alpha is 255 */
    s32 otag[9], stag[3][3], dtag[2], rtag[4], etag[3];
} f5_ctx;

typedef struct { f5_ctx *core[2]; } f5_job;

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

static u32 f5_div(u32 n, u32 d)
{
    return n / d;   /* Cortex-A7 UDIV; callers reject zero dimensions. */
}

static u32 f5_same_ratio(u32 w, u32 h, u32 other_w, u32 other_h)
{
    u32 a = w * other_h, b = h * other_w;
    return 50u * (a > b ? a - b : b - a) < b;
}

/* One core's f5_ctx and row buffers, in whole cache lines. */
static u32 f5_scratch_bytes(u32 w, u32 passes)
{
    u32 cw = (((w + 3u) >> 2) + 3u) & ~3u, fw = (w + 3u) & ~3u;
    return (((sizeof(f5_ctx) + 3u) & ~3u) + (2u * passes + 3u) * cw + passes * 3u * cw + 2u * 2u * cw +
           4u * fw + 3u * fw + fw + 4u * fw + 4u * (cw + 2u) + 63u) & ~63u;
}

/* Whole words, eight per bus transfer (the plane is usually uncached). */
static void f5_copy(void *dst, const void *src, u32 words)
{
    u32 *d = (u32 *)dst;
    const u32 *s = (const u32 *)src;
    for (; words >= 8u; words -= 8u, d += 8, s += 8)
        __asm__ volatile ("ldmia %0, {r2-r6, r8, r9, r12}\n\tstmia %1, {r2-r6, r8, r9, r12}"
                          :: "r"(s), "r"(d) : "r2", "r3", "r4", "r5", "r6", "r8", "r9", "r12", "memory");
    for (; words; --words) *(volatile u32 *)d++ = *(const volatile u32 *)s++;
}

/* Per-byte maximum. */
static inline __attribute__((always_inline)) u32 f5_max4(u32 a, u32 b)
{
    u32 r;
    __asm__("usub8 %0, %1, %2\n\tsel %0, %1, %2" : "=&r"(r) : "r"(a), "r"(b) : "cc");
    return r;
}

/* Per-byte absolute difference. */
static inline __attribute__((always_inline)) u32 f5_diff4(u32 a, u32 b)
{
    return __uqsub8(a, b) | __uqsub8(b, a);
}

/* Repeat the last cell of a block row up to its word boundary. */
static void f5_pad(const f5_ctx *c, u8 *row)
{
    for (u32 x = c->sw; x < c->cw; ++x) row[x] = row[c->sw - 1u];
}

/* b where |b - m| <= thr, else m, per byte. */
static inline __attribute__((always_inline)) u32 f5_near4(u32 b, u32 m, u32 thr)
{
    u32 r, d = f5_diff4(b, m);
    __asm__("usub8 %0, %1, %2\n\tsel %0, %3, %4" : "=&r"(r) : "r"(thr), "r"(d), "r"(b), "r"(m) : "cc");
    return r;
}

/* Each selected neighbour differs from m by at most 27. The sums of
 * signed byte differences fit in [-108,108]. SADD8 sets GE for the sign of
 * each sum. Bias by 2 or 1 before two arithmetic halvings to round ties
 * away from zero. The final byte add returns a mean in [0,255]. */
static inline __attribute__((always_inline)) u32 f5_mean4(u32 m, u32 a, u32 b, u32 l, u32 r)
{
    u32 ab = __usub8(__uadd8(a, b), __uadd8(m, m));
    u32 lr = __usub8(__uadd8(l, r), __uadd8(m, m));
    u32 sum, bias;
    __asm__("sadd8 %0, %2, %3\n\tsel %1, %4, %5"
            : "=&r"(sum), "=r"(bias) : "r"(ab), "r"(lr), "r"(0x02020202u), "r"(0x01010101u) : "cc");
    s32 biased = __sadd8((s32)sum, (s32)bias);
    return __uadd8(m, (u32)__shadd8(__shadd8(biased, 0), 0));
}

static u8 *f5_orig(f5_ctx *c, s32 j)
{
    u32 slot = (u32)j % c->no;
    u8 *row = c->orig + slot * c->cw;
    if (c->otag[slot] != j) {
        const volatile u32 *src[4];
        for (u32 dy = 0u; dy < 4u; ++dy) {
            u32 yy = ((u32)j << 2) + dy;
            src[dy] = (const volatile u32 *)(c->img + (yy < c->h ? yy : c->h - 1u) * c->ipitch);
        }
        const volatile u32 *p0 = src[0], *p1 = src[1], *p2 = src[2], *p3 = src[3];
        for (u32 bx = 0u; bx < c->sw; ++bx) {
            u32 sum = __usad8(p0[bx], 0u);
            sum = __usada8(p1[bx], 0u, sum);
            sum = __usada8(p2[bx], 0u, sum);
            sum = __usada8(p3[bx], 0u, sum);
            row[bx] = (u8)((sum + 8u) >> 4);
        }
        f5_pad(c, row);
        c->otag[slot] = j;
    }
    return row;
}

static u8 *f5_stage(f5_ctx *c, u32 s, s32 j);

static u8 *f5_prev(f5_ctx *c, u32 s, s32 j)
{
    return s ? f5_stage(c, s, j) : f5_orig(c, j);
}

static u8 *f5_stage(f5_ctx *c, u32 s, s32 j)
{
    u32 slot = F5_MOD3((u32)j);
    u8 *row = c->stage[s - 1u] + slot * c->cw;
    if (c->stag[s - 1u][slot] != j) {
        const u8 *top = f5_prev(c, s - 1u, j > 0 ? j - 1 : 0);
        const u8 *mid = f5_prev(c, s - 1u, j);
        const u8 *bot = f5_prev(c, s - 1u, j + 1 < (s32)c->sh ? j + 1 : (s32)c->sh - 1);
        /* Four cells at a time. With t = each neighbour within thr of m, else m, and s their sum:
         * m + round((s - 4 m) / 4), halves away from zero, is (s + 2) >> 2 for s >= 4 m and
         * (s + 1) >> 2 below. */
        const u32 *tw = (const u32 *)top, *mw = (const u32 *)mid, *bw = (const u32 *)bot;
        u32 *o = (u32 *)row, n = c->cw >> 2, thr = c->thr * 0x01010101u;
        u32 m = mw[0], left = m & 255u;
        for (u32 i = 0u; i < n; ++i) {
            u32 next = i + 1u < n ? mw[i + 1u] : m >> 24;
            u32 a = f5_near4(tw[i], m, thr), b = f5_near4(bw[i], m, thr);
            u32 l = f5_near4((m << 8) | left, m, thr), r = f5_near4((m >> 8) | (next << 24), m, thr);
            o[i] = f5_mean4(m, a, b, l, r);
            left = m >> 24;
            m = next;
        }
        f5_pad(c, row);
        c->stag[s - 1u][slot] = j;
    }
    return row;
}

static s16 *f5_delta(f5_ctx *c, s32 j)
{
    u32 slot = (u32)j & 1u;
    s16 *row = c->delta + slot * c->cw;
    if (c->dtag[slot] != j) {
        const u8 *fin = f5_prev(c, c->passes, j);
        const u8 *org = f5_orig(c, j);
        for (u32 x = 0u; x < c->sw; ++x) row[x] = (s16)(fin[x] - org[x]);
        c->dtag[slot] = j;
    }
    return row;
}

static const u8 *f5_raw(f5_ctx *c, s32 j)
{
    if (c->copied) return c->img + (u32)j * c->ipitch;
    u32 slot = (u32)j & 3u;
    u8 *row = c->raw + slot * c->fw;
    if (c->rtag[slot] != j) {
        f5_copy(row, c->img + (u32)j * c->ipitch, c->w >> 2);
        c->rtag[slot] = j;
    }
    return row;
}

/* Between rows j and j + 1: the larger of the vertical and the horizontal step of each pixel,
 * then the maximum over the pixel and its two neighbours. Each result serves three rows. */
static const u8 *f5_edge(f5_ctx *c, s32 j)
{
    u32 slot = F5_MOD3((u32)j), n = c->w >> 2;
    u8 *row = c->edge + slot * c->fw;
    if (c->etag[slot] != j) {
        const u32 *a = (const u32 *)f5_raw(c, j);
        const u32 *b = (const u32 *)f5_raw(c, j + 1 < (s32)c->h ? j + 1 : (s32)c->h - 1);
        u32 *o = (u32 *)row, prev = 0u, wd = a[0];
        u32 next = n > 1u ? a[1] : wd >> 24;
        u32 g = f5_max4(f5_diff4(b[0], wd), f5_diff4((wd >> 8) | (next << 24), wd));
        /* Keep both boundaries out of the loop; never read across the row. */
        for (u32 i = 1u; i + 1u < n; ++i) {
            wd = next;
            next = a[i + 1u];
            u32 cur = f5_max4(f5_diff4(b[i], wd), f5_diff4((wd >> 8) | (next << 24), wd));
            o[i - 1u] = f5_max4(f5_max4(g, (g << 8) | (prev >> 24)), (g >> 8) | (cur << 24));
            prev = g;
            g = cur;
        }
        if (n > 1u) {
            wd = next;
            u32 cur = f5_max4(f5_diff4(b[n - 1u], wd), f5_diff4((wd >> 8) | (wd & 0xFF000000u), wd));
            o[n - 2u] = f5_max4(f5_max4(g, (g << 8) | (prev >> 24)), (g >> 8) | (cur << 24));
            prev = g;
            g = cur;
        }
        o[n - 1u] = f5_max4(f5_max4(g, (g << 8) | (prev >> 24)), g >> 8);
        c->etag[slot] = j;
    }
    return row;
}

/* One core's context at scr; the rows are independent once the source is a copy. */
static f5_ctx *f5_setup(u8 *scr, const u8 *img, u32 ipitch, u32 copied, u8 *dst, u32 dpitch, u32 cached,
                        const f5_pick_t *pk, u32 passes, u32 thr, u32 k)
{
    f5_ctx *c = (f5_ctx *)scr;
    u32 w = pk->w;
    c->img = img; c->ipitch = ipitch; c->copied = copied; c->dst = dst; c->dpitch = dpitch; c->cached = cached;
    c->w = w; c->h = pk->h; c->passes = passes; c->thr = thr; c->k = k; c->changed = 0u;
    c->sw = (w + 3u) >> 2; c->sh = (pk->h + 3u) >> 2;
    c->cw = (c->sw + 3u) & ~3u; c->fw = (w + 3u) & ~3u; c->no = 2u * passes + 3u;
    c->e.x0 = pk->e.x0; c->e.x1 = pk->e.x1; c->e.y0 = pk->e.y0; c->e.y1 = pk->e.y1;
    c->e.s = pk->e.s; c->e.u0 = pk->e.u0; c->e.t = pk->e.t; c->e.v0 = pk->e.v0;
    u8 *p = scr + ((sizeof(f5_ctx) + 3u) & ~3u);
    c->orig = p; p += c->no * c->cw;
    for (u32 s = 0u; s < 3u; ++s) { c->stage[s] = p; if (s < passes) p += 3u * c->cw; }
    c->delta = (s16 *)p; p += 2u * 2u * c->cw;
    c->raw = p; p += 4u * c->fw;
    c->edge = p; p += 3u * c->fw;
    c->out = p; p += c->fw;
    c->uu = (s32 *)p; p += 4u * c->fw;
    c->mix = (s32 *)p;
    for (u32 i = 0u; i < 9u; ++i) c->otag[i] = -1;
    for (u32 s = 0u; s < 3u; ++s) for (u32 i = 0u; i < 3u; ++i) c->stag[s][i] = -1;
    c->dtag[0] = c->dtag[1] = -1;
    for (u32 i = 0u; i < 4u; ++i) c->rtag[i] = -1;
    for (u32 i = 0u; i < 3u; ++i) c->etag[i] = -1;
    c->mid = (s32)w;
    for (s32 x = (s32)w - 1; x >= 0; --x) {
        s32 u = (c->e.u0 + (x - c->e.x0) * c->e.s) >> 12;
        if (x >= c->e.x0 && u >= 0) c->mid = x;
        /* Outside the ellipse's box and on the region's border columns: never softened. */
        c->uu[x] = x < 1 || x + 1 >= (s32)w || x < c->e.x0 || x >= c->e.x1 ? F5_OUTSIDE << 12 : u * u;
    }
    for (u32 g = 0u; g < 25u; ++g) c->weight[g] = F5_DIV24(255u * g + 12u) * k;
    return c;
}

/* op * k of one pixel from its u * u + v * v and gate (0..24). */
static inline __attribute__((always_inline)) u32 f5_weight(s32 sum, u32 gate, u32 k)
{
    u32 a = __usat(((F5_OUTSIDE - (sum >> 12)) * 8000) >> 16, 8);
    return F5_DIV24((u32)a * gate + 12u) * k;
}

/* Round halves away from zero with the sign bit folded into the bias.
 * GCC can use a shifted ADD for the correction and MLA for the weight. */
static inline __attribute__((always_inline)) s32 f5_round(s32 lin)
{
    return (lin + 32 + (lin >> 31)) >> 6;
}

static inline __attribute__((always_inline)) u32 f5_adj(s32 delta, u32 weight)
{
    s32 product = delta * (s32)weight;
    return (u8)((product + 32768 + (product >> 31)) >> 16);
}

static void f5_row(f5_ctx *c, s32 r)
{
    const f5_ell *e = &c->e;
    s32 last = (s32)c->sh - 1, x0 = e->x0 > 1 ? e->x0 : 1, x1 = e->x1 < (s32)c->w - 1 ? e->x1 : (s32)c->w - 1;
    if (r <= 0 || r + 1 >= (s32)c->h || r < e->y0 || r >= e->y1 || x0 >= x1) return;
    s32 v = (e->v0 + (r - e->y0) * e->t) >> 12, vv = v * v;
    s32 t = 2 * r + 1 - F5_BLOCK + 8, j = (t >> 3) - 1, fy = t & 7;
    const s16 *a = f5_delta(c, j > 0 ? j : 0);
    const s16 *b = f5_delta(c, j + 1 < last ? j + 1 : last);
    /* Pack neighbouring vertical blends into signed halfword pairs.
     * Each is bounded by 8*81. Duplicate the two edge blocks. */
    s32 *mix = c->mix;
    u32 prev = (u16)(a[0] * (8 - fy) + b[0] * fy);
    mix[0] = (s32)(prev * 0x10001u);
    for (u32 i = 1u; i < c->sw; ++i) {
        u32 cur = (u16)(a[i] * (8 - fy) + b[i] * fy);
        mix[i] = (s32)(prev | (cur << 16));
        prev = cur;
    }
    mix[c->sw] = (s32)(prev * 0x10001u);
    const u8 *g0 = f5_edge(c, r - 1), *g1 = f5_edge(c, r), *g2 = f5_edge(c, r + 1);
    const u8 *cur = f5_raw(c, r);
    const s32 *uu = c->uu;
    u8 *out = c->out;
    u32 changed = 0u, k = c->k;
    s32 lo = x0 & ~3, hi = (x1 + 3) & ~3;
    /* uu is a valley, so whole words left and right of the ellipse's chord drop out by one test. */
    while (lo + 4 <= c->mid && lo < hi && (uu[lo + 3] + vv) >> 12 >= F5_OUTSIDE) lo += 4;
    while (hi - 4 >= c->mid && lo < hi && (uu[hi - 4] + vv) >> 12 >= F5_OUTSIDE) hi -= 4;
    for (s32 x = lo; x < hi; x += 4) {
        u32 px = *(const u32 *)(cur + x);
        u32 edge = f5_max4(f5_max4(*(const u32 *)(g0 + x), *(const u32 *)(g1 + x)), *(const u32 *)(g2 + x));
        u32 gate = __uqsub8(0x2C2C2C2Cu, edge);         /* 44 - edge, at least 0 */
        if (!gate) { *(u32 *)(out + x) = px; continue; }
        /* Eighths between block centres: 5, 7 of this block pair, then 1, 3 of the next. */
        const s32 *m = mix + (x >> 2);
        s32 q0 = f5_round(__smuad(m[0], 0x00050003)), q1 = f5_round(__smuad(m[0], 0x00070001));
        s32 q2 = f5_round(__smuadx(m[1], 0x00070001)), q3 = f5_round(__smuadx(m[1], 0x00050003));
        if (!(q0 | q1 | q2 | q3)) { *(u32 *)(out + x) = px; continue; }   /* All weights give zero. */
        gate -= __uqsub8(gate, 0x18181818u);            /* at most 24 */
        u32 full = (uu[x] + vv) >> 12 <= F5_FULL && (uu[x + 3] + vv) >> 12 <= F5_FULL;
        u32 adj;
        /* At most three passes move a cell by <= 3*27. At full strength
         * and opacity, rounding q*255/256 therefore returns q exactly. */
        if (full && k == 256u && gate == 0x18181818u) {
            adj = (u8)q0 | ((u32)(u8)q1 << 8) | ((u32)(u8)q2 << 16) | ((u32)q3 << 24);
        } else {
            u32 w0, w1, w2, w3;
            if (full) {
                const u32 *weight = c->weight;
                w0 = weight[gate & 255u];
                w1 = weight[(gate >> 8) & 255u];
                w2 = weight[(gate >> 16) & 255u];
                w3 = weight[gate >> 24];
            } else {
                w0 = f5_weight(uu[x] + vv, gate & 255u, k);
                w1 = f5_weight(uu[x + 1] + vv, (gate >> 8) & 255u, k);
                w2 = f5_weight(uu[x + 2] + vv, (gate >> 16) & 255u, k);
                w3 = f5_weight(uu[x + 3] + vv, gate >> 24, k);
            }
            adj = f5_adj(q0, w0) | (f5_adj(q1, w1) << 8) |
                  (f5_adj(q2, w2) << 16) | (f5_adj(q3, w3) << 24);
        }
        u32 result = (u32)__qadd8((int)(px ^ 0x80808080u), (int)adj) ^ 0x80808080u;
        *(u32 *)(out + x) = result;
        /* Count changes after saturation. Equal lanes leave a one. */
        u32 equal = __uqsub8(0x01010101u, px ^ result);
        changed = __usada8(equal, 0x01010101u, changed);
    }
    if (changed) {
        u8 *dst = c->dst + (u32)r * c->dpitch + lo;
        f5_copy(dst, out + lo, (u32)(hi - lo) >> 2);
        if (c->cached) CACHE_CLEAN(dst, (u32)(hi - lo));
        c->changed += changed;
    }
}

/* par_for chunk: rows [r0, r1) with this core's context (its row tags stay valid across chunks). */
static void f5_part(void *arg, u32 r0, u32 r1, u32 who)
{
    f5_ctx *c = ((f5_job *)arg)->core[who];
    for (u32 r = r0; r < r1; ++r) f5_row(c, (s32)r);
}

/* Snapshot large regions on both cores before any row can be replaced.
 * 32 rows of any word-aligned width are a multiple of a cache line. */
typedef struct { u8 *copy; const u8 *plane; u32 w, pitch; } f5_snapshot;

static void f5_copy_part(void *arg, u32 r0, u32 r1, u32 who)
{
    const f5_snapshot *s = (const f5_snapshot *)arg;
    (void)who;
    const u8 *src = s->plane + r0 * s->pitch;
    u8 *dst = s->copy + r0 * s->w;
    for (u32 r = r0; r < r1; ++r, src += s->pitch, dst += s->w)
        f5_copy(dst, src, s->w >> 2);
}

/* One face. scr: with copy_bytes, two core scratches (core_bytes each) and then room for a cached copy of the
 * region; else one scratch, and the rows are read from the plane as they are replaced: in order
 * on this core, each source row being buffered before its own result is written. */
static u32 f5_region(u8 *plane, u32 pitch, const f5_pick_t *pk, u32 passes, u32 thr, u32 k, u8 *scr,
                     u32 core_bytes, u32 copy_bytes, u32 cached,
                     u32 (*par)(void (*)(void *, u32, u32, u32), void *, u32, u32))
{
    f5_job job;
    u32 w = pk->w, h = pk->h;
    if (w < 4u || h < 4u || w > F5_MAX_W || ((w | pitch | (u32)plane | (u32)scr) & 3u) ||
        passes < 1u || passes > 3u || f5_scratch_bytes(w, passes) > core_bytes)
        return 0u;
    if (w * h > copy_bytes) {
        job.core[0] = f5_setup(scr, plane, pitch, 0u, plane, pitch, cached, pk, passes, thr, k);
        f5_part(&job, 0u, h, 0u);
        return job.core[0]->changed;
    }
    u8 *copy = scr + 2u * core_bytes;
    f5_snapshot snapshot = {copy, plane, w, pitch};
    if (par && h >= 128u && w * h >= 128u * 1024u && !((u32)copy & 63u))
        par(f5_copy_part, &snapshot, h, F5_ROW_STEP);
    else
        f5_copy_part(&snapshot, 0u, h, 0u);
    for (u32 i = 0u; i < 2u; ++i)
        job.core[i] = f5_setup(scr + i * core_bytes, copy, w, 1u, plane, pitch, cached, pk, passes, thr, k);
    /* Each handoff between cores rewarms edge rows and the block blur
     * halo. Grow strips on tall faces, retaining at least eight jobs. */
    u32 step = h >= 1024u ? 128u : h >= 512u ? 64u : F5_ROW_STEP;
    if (par) par(f5_part, &job, h, step);
    else f5_part(&job, 0u, h, 0u);
    return job.core[0]->changed + job.core[1]->changed;
}

static u32 f5_pick(u32 W, u32 H, s32 x0, s32 x1, s32 y0, s32 y1, u32 budget, f5_pick_t *o)
{
    if (x0 < 0 || y0 < 0 || x1 <= x0 || y1 <= y0 || x1 > (s32)W || y1 > (s32)H || (W & 3u)) return 0u;
    for (u32 scale = 100u; scale >= 75u; --scale) {
        s32 bw = (s32)f5_div((u32)(x1 - x0) * scale, 100u);
        s32 bh = (s32)f5_div((u32)(y1 - y0) * scale, 100u);
        s32 x = (x0 + x1 - bw) >> 1, y = (y0 + y1 - bh) >> 1;
        s32 left = x - F5_HALO > 0 ? (x - F5_HALO) & ~3 : 0;
        s32 top = y - F5_HALO > 0 ? y - F5_HALO : 0;
        s32 right = (x + bw + F5_HALO + 3) & ~3;
        s32 bottom = y + bh + F5_HALO;
        if (right > (s32)W) right = (s32)W;
        if (bottom > (s32)H) bottom = (s32)H;
        u32 w = (u32)(right - left), h = (u32)(bottom - top);
        if (w > F5_MAX_W || w < 4u || h < 4u || bw < 4 || bh < 4) continue;
        u32 cost = w * h;
        if (cost > budget) continue;
        u32 s = f5_div(1u << 25, (u32)bw), t = f5_div(1u << 25, (u32)bh);
        o->left = (u32)left; o->top = (u32)top; o->w = w; o->h = h; o->scale = scale; o->cost = cost;
        o->e.x0 = x - left; o->e.x1 = x - left + bw; o->e.y0 = y - top; o->e.y1 = y - top + bh;
        o->e.s = (s32)s; o->e.u0 = -(s32)(((u32)(bw - 1) * s) >> 1);
        o->e.t = (s32)t; o->e.v0 = -(s32)(((u32)(bh - 1) * t) >> 1);
        return 1u;
    }
    return 0u;
}

/* Read up to 4 human faces from Z30's AF subject table 0xC259EF18 into packed words. */
static u32 read_live_faces(u32 *out_gw, u32 *out_gh, u32 *packed)
{
    const volatile u8 *tbl = (const volatile u8 *)AF_SUBJECTS;
    u32 gw = *(const volatile u16 *)(tbl + AF_GRID_W_OFF);
    u32 gh = *(const volatile u16 *)(tbl + AF_GRID_H_OFF);
    u32 cnt = *(const volatile u32 *)(tbl + AF_COUNT_OFF);
    if (!gw || !gh || gw > 4096u || gh > 4096u || !cnt || cnt > 16u) return 0u;
    u32 n = 0u;
    for (u32 i = 0u; i < cnt && n < F5_MAX_FACES; ++i) {
        const volatile u8 *e = tbl + AF_ENTRIES_OFF + i * AF_ENTRY_STRIDE;
        if (e[4] != AF_KIND_FACE) continue;
        s32 cx = *(const volatile s16 *)(e + 6);
        s32 cy = *(const volatile s16 *)(e + 8);
        s32 fw = *(const volatile s16 *)(e + 10);
        s32 fh = *(const volatile s16 *)(e + 12);
        if (fw <= 0 || fh <= 0 || cx < 0 || cy < 0 || cx >= (s32)gw || cy >= (s32)gh) continue;
        packed[2u * n] = ((u32)(u16)cx) | (((u32)(u16)cy) << 16);
        packed[2u * n + 1u] = ((u32)(u16)fw) | (((u32)(u16)fh) << 16);
        ++n;
    }
    if (n) { *out_gw = gw; *out_gh = gh; }
    return n;
}

/* Map packed detector-grid faces to image coordinates [x0, x1, y0, y1]. */
static u32 map_boxes(u32 gw, u32 gh, const u32 *packed, u32 cnt, u32 W, u32 H, s32 (*b)[4])
{
    u32 n = 0u;
    if (cnt > F5_MAX_FACES) cnt = F5_MAX_FACES;
    for (u32 i = 0u; i < cnt; ++i) {
        u32 p = packed[2u * i], q = packed[2u * i + 1u];
        s32 cx = (s16)(p & 0xFFFFu), cy = (s16)(p >> 16);
        s32 fw = (s16)(q & 0xFFFFu), fh = (s16)(q >> 16);
        if (fw <= 0 || fh <= 0 || cx < 0 || cy < 0 || cx >= (s32)gw || cy >= (s32)gh) continue;
        s32 x0 = cx - (fw >> 1), y0 = cy - (fh >> 1), x1 = x0 + fw, y1 = y0 + fh;
        if (x0 < 0) x0 = 0;
        if (y0 < 0) y0 = 0;
        if (x1 > (s32)gw) x1 = (s32)gw;
        if (y1 > (s32)gh) y1 = (s32)gh;
        x0 = (s32)f5_div((u32)x0 * W, gw);
        x1 = (s32)f5_div((u32)x1 * W + gw - 1u, gw);
        y0 = (s32)f5_div((u32)y0 * H, gh);
        y1 = (s32)f5_div((u32)y1 * H + gh - 1u, gh);
        if (x1 > (s32)W) x1 = (s32)W;
        if (y1 > (s32)H) y1 = (s32)H;
        if (x1 - x0 < 4 || y1 - y0 < 4) continue;
        b[n][0] = x0; b[n][1] = x1; b[n][2] = y0; b[n][3] = y1;
        ++n;
    }
    return n;
}

static void cache_region(u32 base, u32 pitch, u32 w, u32 h, void (*fn)(void *, u32))
{
    for (u32 y = 0u; y < h; ++y)
        fn((void *)(base + y * pitch), w);
}

__attribute__((section(".text.entry"))) u32 skin_soften(const struct call *c)
{
    u32 *st = c->state;
    u32 level = st[ST_LEVEL];
    if (level < 1u || level > 3u) return 0u;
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

    /* A new main plane can reuse the preceding shot's info pointer. Retire
       its boxes even when the descriptor, face lookup or allocation fails. */
    if (!preview && !secondary_full) st[ST_SHOT_CNT] = 0u;
    u32 begin = MS_CLOCK;
    st[ST_CALLS] += 1u;
    const volatile u8 *d = (const volatile u8 *)c->args[0];
    u32 result = R_DESCRIPTOR, par = 0u, done = 0u, changed = 0u;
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
            width <= 8192u && rows <= 8192u && pitch >= width && yb &&
            !((yb | pitch | width) & 3u) && end > yb && !(cb > yb && end > cb)) {
            u32 gw = 0u, gh = 0u, n_raw = 0u;
            u32 packed[8];
            if (preview || secondary_full) {
                u32 main_dim = st[ST_SHOT_DIM];
                if (st[ST_SHOT_INFO] == (u32)info && st[ST_SHOT_CNT] &&
                    f5_same_ratio(width, rows, main_dim & 0xFFFFu, main_dim >> 16)) {
                    gw = st[ST_SHOT_GRID] & 0xFFFFu;
                    gh = st[ST_SHOT_GRID] >> 16;
                    n_raw = st[ST_SHOT_CNT];
                    for (u32 i = 0u; i < 8u; ++i) packed[i] = st[ST_SHOT_BOX + i];
                }
            } else {
                n_raw = read_live_faces(&gw, &gh, packed);
                if (!n_raw && st[ST_LATCH_CNT] && (begin - st[ST_LATCH_MS]) <= LATCH_MAX_AGE_MS) {
                    gw = st[ST_LATCH_GRID] & 0xFFFFu;
                    gh = st[ST_LATCH_GRID] >> 16;
                    n_raw = st[ST_LATCH_CNT];
                    for (u32 i = 0u; i < 8u; ++i) packed[i] = st[ST_LATCH_BOX + i];
                }
            }

            if (!n_raw || !gw || !gh) {
                result = R_NO_FACE;
            } else if (!f5_same_ratio(width, rows, gw, gh)) {
                result = R_RATIO;
            } else {
                s32 boxes[4][4];
                u32 n_boxes = map_boxes(gw, gh, packed, n_raw, width, rows, boxes);
                if (!n_boxes) {
                    result = R_NO_FACE;
                } else {
                    u32 pages = check_pages(yb, end, &par);
                    if (!pages) {
                        result = R_MODE;
                    } else if (pages == 0x100u) {
                        result = R_TRANSLATION;
                    } else if (pages == 0x200u) {
                        result = R_MEMORY;
                    } else {
                        u32 passes = level == 3u ? 3u : 2u;
                        u32 thr = level == 1u ? 18u : level == 2u ? 23u : 27u;
                        u32 k = level == 1u ? 160u : level == 2u ? 216u : 256u;
                        u32 cached = pages == 2u, budget = F5_MAX_PIXELS, n_picks = 0u, area = 0u, core = 0u;
                        f5_pick_t pk[F5_MAX_FACES];
                        for (u32 i = 0u; i < n_boxes; ++i) {
                            f5_pick_t *o = &pk[n_picks];
                            if (!f5_pick(width, rows, boxes[i][0], boxes[i][1],
                                         boxes[i][2], boxes[i][3], budget, o))
                                continue;
                            budget -= o->cost;
                            if (o->w * o->h > area) area = o->w * o->h;
                            u32 need = f5_scratch_bytes(o->w, passes);
                            if (need > core) core = need;
                            ++n_picks;
                        }
                        u32 *wrap = (u32 *)0;
                        u32 pool_idx = 0u;
                        u8 *scr = n_picks ? pool_acquire(2u * core + area, &wrap, &pool_idx) : (u8 *)0;
                        if (n_picks && !scr) {
                            area = 0u;      /* no room for the copy: one core, from the plane */
                            scr = pool_acquire(core, &wrap, &pool_idx);
                        }
                        if (!n_picks) {
                            result = R_NO_FACE;
                        } else if (!scr) {
                            result = R_POOL;
                        } else {
                            result = R_OK;
                            for (u32 i = 0u; i < n_picks; ++i) {
                                u32 base = yb + pk[i].top * pitch + pk[i].left;
                                if (cached) cache_region(base, pitch, pk[i].w, pk[i].h, CACHE_CLEAN_INVALIDATE);
                                changed += f5_region((u8 *)base, pitch, &pk[i], passes, thr, k, scr,
                                                     core, area, cached, c->par_for);
                                ++done;
                            }
                            __asm__ volatile ("dsb sy" ::: "memory");
                            POOL_FREE(wrap, pool_idx);
                            if (!preview && !secondary_full && done) {
                                st[ST_SHOT_INFO] = (u32)info;
                                st[ST_SHOT_DIM] = width | (rows << 16);
                                st[ST_SHOT_GRID] = gw | (gh << 16);
                                for (u32 i = 0u; i < 8u; ++i) st[ST_SHOT_BOX + i] = packed[i];
                                st[ST_SHOT_CNT] = n_raw;
                            }
                        }
                    }
                }
            }
        }
    }
    if (!preview && !secondary_full) {
        st[ST_PAR] = par;
        st[ST_CODE] = result;
        st[ST_FACES] = done;
        st[ST_CHANGED] = changed;
        if (result == R_OK) {
            st[ST_MS] = MS_CLOCK - begin;
            st[ST_COUNT] += 1u;
        }
    }
    return result;
}
