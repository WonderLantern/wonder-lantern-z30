/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF-C main-point hysteresis (research SD module, 2026-11-17).
 *
 * Needs the research EG with afsel_hook (tools/build_af_log.py --module hyst):
 * the stock median pick 0x101ACF20(list), when called from 0x101AAD4A, is
 * followed by cb(picked, list) through SEL_CELL 0xC1832D40. list = {u16 count, u16 mid+1,
 * entries of 8 bytes at +4: {u16 point, pad, s32 value}}, sorted by value up
 * to the median. The previous main point is block 0xC21A23C0 +0x60.
 *
 * Only in auto-area AF-C (0xC237C7F9 = 2, 0xC237C7F8 = 6): when the previous
 * main point is still a candidate and its rank (number of candidates with a
 * smaller value) is within KEEP of the median rank, it is returned instead of
 * the median. KEEP per preset (unit-free): off / count/4 / 3*count/8 / any.
 * The IMU tick also applies the user's default AF-C zone preset (window 7 x 5,
 * group 5 x 5, af_tune) in AF-C and the stock values otherwise.
 *
 * Every AF-C pick is logged (count, mid, picked, prev, rank, result, values);
 * each Run saves A:\Z30\HYnnnnnn.BIN for the preset just used and moves on;
 * after the last preset ("Stock") both hooks are released.
 * File: "AFHYST1\0", u32 count, u32 preset, u32 rec bytes, u32 0 x3, records.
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
#define SEL_CELL ((volatile uint32_t *)0xC1832D40u)
#define SEL_SITE 0x101ACF20u              /* stock: push {r4-r6,lr} = 0xB570 */
#define AREA 0xC237C7F8u
#define AFMODE 0xC237C7F9u
#define PREV ((const volatile uint16_t *)(0xC21A23C0u + 0x60u))
#define WIN4 ((volatile int16_t *)0xC18852E4u)
#define GROUP ((volatile int16_t *)0xC18851AAu)
#define RD8(a) (*(const volatile uint8_t *)(a))

struct rec {                       /* 32 bytes */
    uint32_t ms;
    uint16_t count, mid, picked, prev, result;
    int16_t rank;                  /* -1: previous point not a candidate */
    int32_t v_picked, v_prev, v_min, v_max;
};
_Static_assert(sizeof(struct rec) == 32, "rec");
#define HDR 32u
#define CAP 8000u
#define NP 4u
#define STOCK (NP - 1u)

void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct {
    uint8_t *pool;
    volatile uint32_t on, sel, busy, count, ms, file_no;
} G;
struct context { uint32_t runs, pad; char text[48]; };

static uint32_t keep_for(uint32_t n)
{
    switch (G.sel) {
    case 0: return n / 4u;
    case 1: return 3u * n / 8u;
    case 2: return 0xFFFFu;
    default: return 0u;
    }
}

static uint32_t pick(uint32_t picked, const uint8_t *list)
{
    if (!G.on || RD8(AFMODE) != 2u || RD8(AREA) != 6u) return picked;
    uint32_t n = *(const uint16_t *)list, prev = *PREV, result = picked;
    if (n > 128u) return picked;
    const uint8_t *e = list + 4;
    int32_t vp = 0, vk = 0, lo = 0x7FFFFFFF, hi = -0x7FFFFFFF;
    int found = 0;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t pt = *(const uint16_t *)(e + 8u * i);
        int32_t v = *(const int32_t *)(e + 8u * i + 4u);
        if (v < lo) lo = v;
        if (v > hi) hi = v;
        if (pt == prev) { vp = v; found = 1; }
        if (pt == picked) vk = v;
    }
    int32_t rank = -1;
    if (found) {
        uint32_t r = 0;
        for (uint32_t i = 0; i < n; i++) if (*(const int32_t *)(e + 8u * i + 4u) < vp) r++;
        rank = (int32_t)r;
        uint32_t mid = (n - 1u) / 2u, d = r > mid ? r - mid : mid - r;
        if (G.sel != STOCK && d <= keep_for(n)) result = prev;
    }
    if (G.pool && G.count < CAP) {
        struct rec *q = (struct rec *)(G.pool + HDR) + G.count;
        q->ms = G.ms; q->count = (uint16_t)n; q->mid = *(const uint16_t *)(list + 2);
        q->picked = (uint16_t)picked; q->prev = (uint16_t)prev; q->result = (uint16_t)result;
        q->rank = (int16_t)rank; q->v_picked = vk; q->v_prev = vp; q->v_min = lo; q->v_max = hi;
        G.count++;
    }
    return result;
}

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    G.ms += 50u;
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
    h[0] = 0x59484641u; h[1] = 0x00315453u;            /* "AFHYST1\0" */
    h[2] = G.count; h[3] = preset; h[4] = sizeof(struct rec); h[5] = h[6] = h[7] = 0;
    char path[24] = "A:\\Z30\\HY000000.BIN";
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

static const char *name(uint32_t i)
{
    switch (i) {
    case 0: return "Hold prev point: near median";
    case 1: return "Hold prev point: wide";
    case 2: return "Hold prev point: always";
    default: return "Stock (off)";
    }
}

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say(api, c, "No IMU hook: flash research EG");
    if (*(const volatile uint16_t *)SEL_SITE == 0xB570u) return say(api, c, "No pick hook: flash hyst EG");
    if (*IMU_HOOK_CELL && *IMU_HOOK_CELL != (uint32_t)tick) return say(api, c, "IMU hook in use");
    if (*SEL_CELL && *SEL_CELL != (uint32_t)pick) return say(api, c, "Pick hook in use");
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
        G.sel++;
        if (G.sel >= STOCK) {
            *SEL_CELL = 0; *IMU_HOOK_CELL = 0; barrier();
            WIN4[0] = 11; WIN4[1] = 9; GROUP[0] = 3; GROUP[1] = 3;
            G.sel = 0;
            return say(api, c, ok ? "Saved. Stock (off)" : "Save failed. Stock (off)");
        }
        if (!ok) return say(api, c, "Save failed");
    } else { G.sel = 0; G.count = 0; }
    G.on = 1; barrier();
    *SEL_CELL = (uint32_t)pick;
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say(api, c, name(G.sel));
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, "AF-C hold ready, Run=next"); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
