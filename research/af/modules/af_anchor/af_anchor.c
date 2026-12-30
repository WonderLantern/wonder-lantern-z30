/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF-C region anchor (research SD module, 2026-11-17).
 *
 * User: "track" the region found at the first in-focus half-press (or the first
 * frame after it was lost and found again) and let the stock green zone group
 * search only around it, so the group stays on that region and moves with it
 * instead of jumping; no tracking box.
 *
 * Needs the research EG with afanchor_hook (tools/build_af_log.py --module
 * anchor): every AF cycle, before the selector window is built from the centre
 * at block 0xC21A23C0 +0x7E / +0x80 (the previous main point's cell on the
 * 25 x 11 phase-point grid), cb(block) runs here and may rewrite that centre.
 *
 * Only while half-pressed in auto-area AF-C (0xC237F680 = 1, 0xC237C7F9 = 2,
 * 0xC237C7F8 = 6):
 * - not anchored: the first valid main cell becomes the anchor;
 * - anchored: a main cell within RADIUS cells (Chebyshev) of the anchor pulls
 *   the anchor a quarter of the way towards it (1/16-cell fixed point); a cell
 *   further away is a jump and is ignored, and after LOST such cycles in a row
 *   the region counts as lost and the anchor restarts at the current main cell;
 * - the centre is replaced by the rounded anchor, so the window (and the zone
 *   group) stays on the region.
 * Releasing the half-press or leaving AF-C drops the anchor.
 * The IMU tick applies the default zone preset (window 7 x 5, group 5 x 5) in
 * AF-C and the stock values otherwise, as af_tune.
 *
 * Presets (Run): RADIUS / LOST = 2 / 6, 3 / 10, 1 / 4, then stock (hooks
 * released). Each Run saves A:\Z30\ANnnnnnn.BIN for the preset just used.
 * File: "AFANCH1\0", u32 count, u32 preset, u32 rec bytes, u32 0 x4, records.
 *
 * -DDIAG (v39, tools/build_af_log.py --module anchor-diag): v38 on a camera
 * saved no record at all. Same anchoring, but every callback is logged before
 * any check (raw half-press / AF mode / area bytes, block +0x7E/+0x80 and
 * +0x74/+0x76, window +0x92), and every IMU tick samples the selection block
 * 0xC21A23C0 directly whenever it changes, so the file shows whether the AF
 * task reaches 0x101AC5A4 at all and what the centre looks like. Run shows
 * the callback / gated / tick counts on screen.
 * File: "AFANCH2\0", u32 count, u32 preset, u32 rec bytes, u32 callbacks,
 * u32 gated callbacks, u32 ticks, u32 0, records (24 bytes).
 */
#include "z30_research.h"

typedef void *(*pool_alloc_fn)(uint32_t size, uint32_t flags);
#define POOL_ALLOC ((pool_alloc_fn)0x10211F4Du)
typedef int32_t (*fs_open_fn)(const char *path, uint32_t flags);
#define FS_OPEN   ((fs_open_fn)0x102C8AFDu)
typedef int32_t (*fs_write_fn)(int32_t fd, const void *buf, uint32_t len, uint32_t *done);
#define FS_WRITE  ((fs_write_fn)0x102C8A6Bu)
typedef int32_t (*fs_close_fn)(int32_t fd);
#define FS_CLOSE  ((fs_close_fn)0x102C89EFu)
typedef int32_t (*range_fn)(uint32_t addr, uint32_t len, uint32_t op, uint32_t scope);
#define RANGE_SERVICE ((range_fn)0x10035AACu)
#define IMU_HOOK_CELL ((volatile uint32_t *)0xC1832D48u)
#define ANCHOR_CELL ((volatile uint32_t *)0xC1832D40u)
#define ANCHOR_SITE 0x101AC5A4u            /* stock: add.w r0,r4,#0x7e = 0xF104 */
#define HALF 0xC237F680u
#define AREA 0xC237C7F8u
#define AFMODE 0xC237C7F9u
#define WIN4 ((volatile int16_t *)0xC18852E4u)
#define GROUP ((volatile int16_t *)0xC18851AAu)
#define RD8(a) (*(const volatile uint8_t *)(a))
#define RD32(a) (*(const volatile uint32_t *)(a))
#define GRID_W 25
#define GRID_H 11

#ifdef DIAG
#define BLOCK 0xC21A23C0u
struct rec {                         /* 24 bytes */
    uint32_t ms;
    uint8_t kind, half, afmode, area; /* kind: 1 callback, 2 tick sample of BLOCK */
    int16_t x, y;                    /* +0x7E / +0x80: centre */
    int16_t px, py;                  /* +0x74 / +0x76 */
    int16_t win[4];                  /* +0x92: window x0, y0, x1, y1 */
};
_Static_assert(sizeof(struct rec) == 24, "rec");
#define CAP 40000u
#else
struct rec {                         /* 16 bytes */
    uint32_t ms;
    int16_t x, y;                    /* centre the stock code would use (last main cell) */
    int16_t ax, ay;                  /* anchor, 1/16 cell */
    uint8_t miss, event, pad[2];     /* event: 1 anchored, 2 followed, 3 ignored jump, 4 lost -> re-anchored */
};
_Static_assert(sizeof(struct rec) == 16, "rec");
#define CAP 16000u
#endif
#define HDR 32u
#define NP 4u
#define STOCK (NP - 1u)

void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct {
    uint8_t *pool;
    volatile uint32_t on, sel, busy, count, ms, file_no;
    int32_t anchored, ax, ay, miss;
#ifdef DIAG
    volatile uint32_t calls, gated, ticks;
    struct rec last;
#endif
} G;
struct context { uint32_t runs, pad; char text[48]; };

static int32_t radius(void) { return G.sel == 0 ? 2 : G.sel == 1 ? 3 : 1; }
static int32_t lost(void) { return G.sel == 0 ? 6 : G.sel == 1 ? 10 : 4; }
static int32_t iabs(int32_t v) { return v < 0 ? -v : v; }

#ifdef DIAG
static void sample(struct rec *q, const uint8_t *block, uint8_t kind)
{
    const volatile int16_t *b = (const volatile int16_t *)block;
    q->ms = G.ms; q->kind = kind;
    q->half = (uint8_t)RD32(HALF); q->afmode = RD8(AFMODE); q->area = RD8(AREA);
    q->x = b[0x7E / 2]; q->y = b[0x80 / 2]; q->px = b[0x74 / 2]; q->py = b[0x76 / 2];
    for (int i = 0; i < 4; i++) q->win[i] = b[0x92 / 2 + i];
}

static void put(const struct rec *r)
{
    if (!G.pool) return;
    uint32_t i = __atomic_fetch_add(&G.count, 1u, __ATOMIC_RELAXED);
    if (i < CAP) ((struct rec *)(G.pool + HDR))[i] = *r;
}
#endif

static void anchor(uint8_t *block)
{
    if (!G.on) return;
#ifdef DIAG
    { struct rec r; sample(&r, block, 1); put(&r); G.calls++; }
#endif
    if (!RD32(HALF) || RD8(AFMODE) != 2u || RD8(AREA) != 6u) { G.anchored = 0; return; }
#ifdef DIAG
    G.gated++;
#endif
    volatile int16_t *c = (volatile int16_t *)(block + 0x7E), *r = (volatile int16_t *)(block + 0x80);
    int32_t x = *c, y = *r, ev = 0;
    int valid = x >= 0 && x < GRID_W && y >= 0 && y < GRID_H;
    if (!G.anchored) {
        if (!valid) return;
        G.ax = x * 16; G.ay = y * 16; G.miss = 0; G.anchored = 1; ev = 1;
    } else if (valid) {
        int32_t dx = x * 16 - G.ax, dy = y * 16 - G.ay;
        if (iabs(dx) <= radius() * 16 && iabs(dy) <= radius() * 16) {
            G.ax += dx / 4; G.ay += dy / 4; G.miss = 0; ev = 2;
        } else if (++G.miss >= lost()) {
            G.ax = x * 16; G.ay = y * 16; G.miss = 0; ev = 4;
        } else ev = 3;
    }
    *c = (int16_t)((G.ax + 8) >> 4);
    *r = (int16_t)((G.ay + 8) >> 4);
#ifndef DIAG
    if (G.pool && G.count < CAP) {
        struct rec *q = (struct rec *)(G.pool + HDR) + G.count;
        q->ms = G.ms; q->x = (int16_t)x; q->y = (int16_t)y; q->ax = (int16_t)G.ax; q->ay = (int16_t)G.ay;
        q->miss = (uint8_t)G.miss; q->event = (uint8_t)ev; q->pad[0] = q->pad[1] = 0;
        G.count++;
    }
#else
    (void)ev;
#endif
}

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    G.ms += 50u;
#ifdef DIAG
    G.ticks++;
    {
        struct rec r; sample(&r, (const uint8_t *)BLOCK, 2);
        r.ms = 0; G.last.ms = 0;
        const uint8_t *a = (const uint8_t *)&r, *b = (const uint8_t *)&G.last;
        int same = 1;
        for (uint32_t i = 0; i < sizeof r; i++) if (a[i] != b[i]) { same = 0; break; }
        if (!same) { G.last = r; r.ms = G.ms; put(&r); }
    }
#endif
    int afc = RD8(AFMODE) == 2u && RD8(AREA) == 6u;
    int16_t ww = afc ? 7 : 11, wh = afc ? 5 : 9, g = afc ? 5 : 3;
    if (WIN4[0] != ww || WIN4[1] != wh) { WIN4[0] = ww; WIN4[1] = wh; }
    if (GROUP[0] != g || GROUP[1] != g) { GROUP[0] = g; GROUP[1] = g; }
    barrier(); G.busy = 0;
}

static int shared_clean(const void *p, uint32_t n)
{
    volatile uint32_t *smp = (volatile uint32_t *)0xC2ABC8B8u;
    if (smp[0] != 1 || *(volatile uint32_t *)0xC18EB038u != 2 || smp[5] != 3 || smp[1] != 1 ||
        *(volatile uint32_t *)0xC2A1C7F0u != 0x100527A8u || !n)
        return 0;
    uint32_t a = (uint32_t)p & ~63u;
    n += (uint32_t)p - a;
    if (RANGE_SERVICE(a, n, 1, 2) <= 0) return 0;
    __asm__ volatile("dsb" ::: "memory");
    return 1;
}

static int save(uint32_t preset)
{
    uint32_t *h = (uint32_t *)G.pool;
#ifdef DIAG
    if (G.count > CAP) G.count = CAP;
    h[0] = 0x4E414641u; h[1] = 0x00324843u;            /* "AFANCH2\0" */
    h[2] = G.count; h[3] = preset; h[4] = sizeof(struct rec);
    h[5] = G.calls; h[6] = G.gated; h[7] = G.ticks;
#else
    h[0] = 0x4E414641u; h[1] = 0x00314843u;            /* "AFANCH1\0" */
    h[2] = G.count; h[3] = preset; h[4] = sizeof(struct rec); h[5] = h[6] = h[7] = 0;
#endif
    char path[24] = "A:\\Z30\\AN000000.BIN";
    uint32_t sec = (uint32_t)(time_us() / 1000000u) + G.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    uint32_t n = HDR + G.count * sizeof(struct rec);
    shared_clean(G.pool, n);
    int32_t fd = FS_OPEN(path, 0x20);
    int ok = fd >= 0;
    const uint8_t *p = G.pool;
    while (ok && n) {
        uint32_t chunk = n > 65536u ? 65536u : n, done = 0;
        FS_WRITE(fd, p, chunk, &done);
        if (done == 0 || done > chunk) ok = 0;
        p += done; n -= done;
    }
    if (fd >= 0) FS_CLOSE(fd);
    G.count = 0;
    return ok;
}

static void put_s(char **p, const char *s) { while (*s) *(*p)++ = *s++; }
static uint32_t say(const struct z30_module_api *api, struct context *c, const char *a)
{ char *p = c->text; put_s(&p, a); *p = 0; return api->set_text(c->text); }

#ifdef DIAG
static void put_u(char **p, uint32_t v)
{
    char t[10]; int n = 0;
    do { t[n++] = (char)('0' + v % 10u); v /= 10u; } while (v);
    while (n) *(*p)++ = t[--n];
}

/* "<prefix> cb N ok M t T" for the preset just saved */
static uint32_t say_counts(const struct z30_module_api *api, struct context *c, const char *prefix,
                           uint32_t calls, uint32_t gated, uint32_t ticks)
{
    char *p = c->text;
    put_s(&p, prefix); put_s(&p, " cb "); put_u(&p, calls);
    put_s(&p, " ok "); put_u(&p, gated); put_s(&p, " t "); put_u(&p, ticks);
    *p = 0;
    return api->set_text(c->text);
}
#endif

static const char *name(uint32_t i)
{
    switch (i) {
    case 0: return "Anchor: radius 2, lost after 6";
    case 1: return "Anchor: radius 3, lost after 10";
    case 2: return "Anchor: radius 1, lost after 4";
    default: return "Stock (off)";
    }
}

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say(api, c, "No IMU hook: flash research EG");
    if (*(const volatile uint16_t *)ANCHOR_SITE == 0xF104u) return say(api, c, "No anchor hook: flash anchor EG");
    if (*IMU_HOOK_CELL && *IMU_HOOK_CELL != (uint32_t)tick) return say(api, c, "IMU hook in use");
    if (*ANCHOR_CELL && *ANCHOR_CELL != (uint32_t)anchor) return say(api, c, "Anchor hook in use");
    if (WIN4[0] < 1 || WIN4[0] > 25 || GROUP[0] < 1 || GROUP[0] > 9) return say(api, c, "Unexpected tables, not touched");
    if (!G.pool) {
        G.pool = POOL_ALLOC(HDR + CAP * sizeof(struct rec), 0);
        if (!G.pool) return say(api, c, "No memory");
    }
    if (G.on) {
        G.on = 0; barrier();
        for (uint32_t spin = 0; G.busy && spin < 50000000u; spin++) barrier();
        if (G.busy) return say(api, c, "Busy, Run again");
        int ok = save(G.sel);
        G.sel++; G.anchored = 0;
#ifdef DIAG
        uint32_t calls = G.calls, gated = G.gated, ticks = G.ticks;
        G.calls = G.gated = G.ticks = 0;
        memset(&G.last, 0, sizeof G.last);
#endif
        if (G.sel >= STOCK) {
            *ANCHOR_CELL = 0; *IMU_HOOK_CELL = 0; barrier();
            WIN4[0] = 11; WIN4[1] = 9; GROUP[0] = 3; GROUP[1] = 3;
            G.sel = 0;
#ifdef DIAG
            return say_counts(api, c, ok ? "S3" : "S3 FAIL", calls, gated, ticks);
#else
            return say(api, c, ok ? "Saved. Stock (off)" : "Save failed. Stock (off)");
#endif
        }
        if (!ok) return say(api, c, "Save failed");
#ifdef DIAG
        G.on = 1; barrier();
        *ANCHOR_CELL = (uint32_t)anchor;
        *IMU_HOOK_CELL = (uint32_t)tick;
        { char pre[3] = "S1"; pre[1] = (char)('0' + G.sel); return say_counts(api, c, pre, calls, gated, ticks); }
#endif
    } else { G.sel = 0; G.count = 0; G.anchored = 0; }
    G.on = 1; barrier();
    *ANCHOR_CELL = (uint32_t)anchor;
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say(api, c, name(G.sel));
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, "AF-C anchor ready, Run=next"); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
