/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF record finder (research SD module, read only, 2026-11-17).
 *
 * The AF-C zone group is the AF engine's output record (count +0x34, zone
 * rectangles +0x42, 8 bytes each), copied by the UI into the AF display block
 * 0xC237C7B4 (+0xC0 list, +0x348 count). Camera CQ000053: the pointer chain
 * *(*(0xC18C73F4) + 0x144) does not lead to it. So search RAM for the
 * rectangles themselves: when a half-press is in focus with at least 2 zone
 * frames and the displayed list is unchanged for STABLE ticks, the first two
 * zone rectangles (realigned on 484 x 314 zones) become the pattern; then every
 * IMU tick (50 ms) scans CHUNK bytes of SCAN_LO..SCAN_HI (2-byte steps) and
 * stores each hit: address and 0x80 bytes before + 0x40 after. One pass per
 * Run; the pattern is not refreshed during the pass (the hits hold the record
 * as it was when the pattern was taken, or later copies of the same list).
 *
 * -DFIND_POINTS (2026-11-17, AF-C main zone): the AF engine reports focus points
 * as a 0xBC-byte result (+0xE u16 count, +0x10 u16 zone indices, row * 9 + col)
 * sent with event 0x04260051 and copied to the UI block 0xC237D2D4 (+0x2DC count,
 * +0x2E6 indices: 0xC237D5B0 / 0xC237D5BA). The pattern is then {count, first
 * four indices} (5 halfwords, at least 4 points) to find the engine's own buffer.
 * Header word 13 = 1.
 *
 * Run 1: arm.  Run 2: stop and write A:\Z30\FDnnnnnn.BIN.  Power off disarms.
 * File: "AFFIND1\0", u32 hits, u32 chunks_scanned, u32 ticks, u32 pattern_ms,
 *       u16 pattern[8], u32 hit_bytes, then hits x (u32 addr, u8 bytes[0xC0]).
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

#define RD(a) (*(const volatile uint32_t *)(a))
#define HALF 0xC237F680u
#define RESULT 0xC25A1E70u
#define NFRAMES 0xC237CAFCu
#define FRAMES 0xC237C874u            /* list start; read shifted by up to 6 bytes on the camera (CQ000053) */
#define POINTS_COUNT 0xC237D5B0u
#define POINTS_LIST 0xC237D5BAu
#ifdef FIND_POINTS
#define PATN 5u
#define VARIANT 1u
#define READY_TEXT "AF point finder ready"
#else
#define PATN 8u
#define VARIANT 0u
#define READY_TEXT "AF record finder ready"
#endif
#ifdef FIND_POINTS
#define SCAN_LO 0xC1800000u            /* main RAM starts here (EG scatter region) */
#else
#define SCAN_LO 0xC2000000u
#endif
#define SCAN_HI 0xC4000000u
#define CHUNK 0x100000u
#define STABLE 4u
#define BEFORE 0x80u
#define AFTER 0x40u
#define MAXHITS 2000u
#define HITB (4u + BEFORE + AFTER)
#define HDR 64u

void *memcpy(void *d, const void *s, uint32_t n)
{ uint8_t *a = d; const uint8_t *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct {
    uint8_t *pool;
    uint32_t hits, chunks, ticks, pattern_ms, stable, file_no, next, scanning, done, pool_lo, pool_hi;
    uint16_t pat[8], cand[8];
    uint64_t t0;
    volatile uint32_t on, busy;
} G;

struct context { uint32_t runs, pad; char text[40]; };

/* first two zone rectangles of the displayed list, realigned (x1-x0 ~ 484, y1-y0 ~ 314) */
#ifdef FIND_POINTS
static int take(uint16_t *out)
{
    uint32_t n = *(const volatile uint16_t *)POINTS_COUNT;
    if (n < 4u || n > 81u) return 0;
    const volatile uint16_t *l = (const volatile uint16_t *)POINTS_LIST;
    out[0] = (uint16_t)n;
    for (uint32_t i = 0; i < 4u; i++) { if (l[i] > 80u) return 0; out[1 + i] = l[i]; }
    out[5] = out[6] = out[7] = 0;
    return 1;
}
#else
static int take(uint16_t *out)
{
    uint32_t n = RD(NFRAMES);
    if (n < 2u || n > 42u) return 0;
    const volatile int16_t *f = (const volatile int16_t *)FRAMES;
    for (uint32_t k = 0; k < 4u; k++) {
        const volatile int16_t *q = f + k;
        int ok = 1;
        for (uint32_t i = 0; i < 2u && ok; i++) {
            int32_t w = q[4 * i + 2] - q[4 * i], h = q[4 * i + 3] - q[4 * i + 1];
            if (w < 400 || w > 600 || h < 250 || h > 400) ok = 0;
        }
        if (ok) { for (uint32_t i = 0; i < 8u; i++) out[i] = (uint16_t)q[i]; return 1; }
    }
    return 0;
}
#endif

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    G.ticks++;
    if (!G.scanning && !G.done) {
        uint16_t c[8];
        if (RD(HALF) && RD(RESULT) == 2u && take(c)) {
            int same = 1;
            for (uint32_t i = 0; i < 8u; i++) if (c[i] != G.cand[i]) same = 0;
            if (same) G.stable++; else { G.stable = 1; memcpy(G.cand, c, 16); }
            if (G.stable >= STABLE) {
                memcpy(G.pat, G.cand, 16); G.scanning = 1; G.next = SCAN_LO;
                G.pattern_ms = (uint32_t)((time_us() - G.t0) / 1000u);
            }
        } else G.stable = 0;
    } else if (G.scanning) {
        uint32_t lo = G.next, hi = lo + CHUNK;
        if (!(hi <= G.pool_lo || lo >= G.pool_hi)) { /* never scan our own pool */ }
        else {
            const volatile uint16_t *p = (const volatile uint16_t *)lo;
            uint32_t n = CHUNK / 2u - 8u;
            for (uint32_t i = 0; i < n; i++) {
                if (p[i] != G.pat[0] || p[i + 1] != G.pat[1]) continue;
                uint32_t j = 2;
                while (j < PATN && p[i + j] == G.pat[j]) j++;
                if (j < PATN || G.hits >= MAXHITS) continue;
                uint32_t a = lo + 2u * i;
                uint8_t *h = G.pool + HDR + G.hits * HITB;
                *(uint32_t *)h = a;
                const volatile uint8_t *s = (const volatile uint8_t *)(a - BEFORE);
                for (uint32_t k = 0; k < BEFORE + AFTER; k++) h[4 + k] = s[k];
                G.hits++;
            }
        }
        G.chunks++;
        G.next = hi;
        if (G.next >= SCAN_HI) { G.scanning = 0; G.done = 1; }
    }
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

static int write_all(int32_t fd, const uint8_t *p, uint32_t n)
{
    while (n) {
        uint32_t chunk = n > 65536u ? 65536u : n, done = 0;
        FS_WRITE(fd, p, chunk, &done);
        if (done == 0 || done > chunk) return 0;
        p += done; n -= done;
    }
    return 1;
}

static void put_u(char **p, uint32_t v)
{ char b[10]; int n = 0; do { b[n++] = (char)('0' + v % 10u); v /= 10u; } while (v); while (n) *(*p)++ = b[--n]; }
static void put_s(char **p, const char *s) { while (*s) *(*p)++ = *s++; }
static uint32_t say_s(const struct z30_module_api *api, struct context *c, const char *a)
{
    char *p = c->text;
    put_s(&p, a); *p = 0;
    return api->set_text(c->text);
}

static uint32_t save(const struct z30_module_api *api, struct context *c)
{
    G.on = 0; barrier();
    for (uint32_t spin = 0; G.busy && spin < 50000000u; spin++) barrier();
    if (G.busy) return say_s(api, c, "Busy, Run again");
    if (*IMU_HOOK_CELL == (uint32_t)tick) *IMU_HOOK_CELL = 0;
    uint32_t *h = (uint32_t *)G.pool;
    h[0] = 0x49464641u; h[1] = 0x0031444Eu;            /* "AFFIND1\0" */
    h[2] = G.hits; h[3] = G.chunks; h[4] = G.ticks; h[5] = G.pattern_ms;
    memcpy(&h[6], G.pat, 16); h[10] = HITB; h[11] = G.pool_lo; h[12] = G.pool_hi; h[13] = VARIANT;
    char path[24] = "A:\\Z30\\FD000000.BIN";
    uint32_t sec = (uint32_t)(time_us() / 1000000u) + G.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    uint32_t bytes = HDR + G.hits * HITB;
    shared_clean(G.pool, bytes);
    int32_t fd = FS_OPEN(path, 0x20);
    int ok = fd >= 0 && write_all(fd, G.pool, bytes);
    if (fd >= 0) FS_CLOSE(fd);
    char *p = c->text;
    if (!ok) { put_s(&p, "Save failed "); put_u(&p, (uint32_t)fd); }
    else { put_s(&p, "Saved hits "); put_u(&p, G.hits); put_s(&p, " MB "); put_u(&p, G.chunks); }
    *p = 0;
    return api->set_text(c->text);
}

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (!G.pool) {
        G.pool = POOL_ALLOC(HDR + MAXHITS * HITB, 0);
        if (!G.pool) return say_s(api, c, "No memory");
        G.pool_lo = (uint32_t)G.pool & ~(CHUNK - 1u);
        G.pool_hi = ((uint32_t)G.pool + HDR + MAXHITS * HITB + CHUNK - 1u) & ~(CHUNK - 1u);
    }
    if (G.on) return save(api, c);
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say_s(api, c, "No IMU hook: flash research EG");
    if (*IMU_HOOK_CELL && *IMU_HOOK_CELL != (uint32_t)tick) return say_s(api, c, "IMU hook in use");
    memset(G.pool, 0, HDR);
    G.hits = G.chunks = G.ticks = G.stable = G.scanning = G.done = 0;
    memset(G.cand, 0, 16); memset(G.pat, 0, 16);
    G.t0 = time_us();
    barrier();
    G.on = 1; barrier();
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say_s(api, c, "Finder armed, Run=save");
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, READY_TEXT); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
