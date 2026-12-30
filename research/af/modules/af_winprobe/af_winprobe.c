/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF search-window builder probe (research SD module, v40, 2026-11-23).
 *
 * v39 showed that in auto-area AF-C the selection block window +0x92 follows
 * the centre every cycle (11 x 9) while the afanchor_hook at 0x101AC5A4 is
 * never called, so another caller of the window builder 0x101D8F54 makes it.
 *
 * Needs the research EG with afwin_hook (tools/build_af_log.py --module
 * winprobe): before every window build, cb(caller return address, centre,
 * size, out) runs here. Read only: nothing in the AF engine is changed.
 *
 * Run 1 arms the probe. Run 2 disarms it, saves A:\Z30\WPnnnnnn.BIN and shows
 * the caller seen most often during auto-area AF-C half-press, as
 * "C <return address> <its calls>/<all AF-C calls>". Run 3 arms a new session.
 * - every call: per-caller counts (all modes, and auto-area AF-C half-pressed);
 * - AF-C half-pressed calls: one record each (caller, out pointer, centre, size);
 * - every IMU tick: the selection block 0xC21A23C0 whenever it changes
 *   (main point +0x60, class +0x7C, centre +0x7E/+0x80, window +0x92).
 * File: "AFWINP1\0", u32 count, u32 rec bytes, u32 callers, u32 ticks,
 * u32 calls, u32 AF-C calls, u32 0, then NCALLER x {u32 return address,
 * u32 calls, u32 AF-C calls}, then the records (24 bytes).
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
#define WIN_CELL ((volatile uint32_t *)0xC1832D30u)   /* v43: own cell */
#define WIN_SITE 0x101D8F54u               /* stock: push {r4,lr} = 0xB510 */
#define BLOCK 0xC21A23C0u
#define HALF 0xC237F680u
#define AREA 0xC237C7F8u
#define AFMODE 0xC237C7F9u
#define RD8(a) (*(const volatile uint8_t *)(a))
#define RD16(a) (*(const volatile uint16_t *)(a))
#define RD32(a) (*(const volatile uint32_t *)(a))

struct rec {                         /* 24 bytes */
    uint32_t ms;
    uint32_t a;                      /* 1: caller return address; 2: +0x60 | +0x7C << 16 */
    uint32_t b;                      /* 1: out pointer;           2: +0x7E | +0x80 << 16 */
    int16_t v[4];                    /* 1: centre x, y, size w, h; 2: window +0x92 */
    uint8_t kind, half, afmode, area;
};
_Static_assert(sizeof(struct rec) == 24, "rec");
struct caller { volatile uint32_t lr, all, afc; };
_Static_assert(sizeof(struct caller) == 12, "caller");
#define NCALLER 48u
#define HDR (32u + NCALLER * 12u)
#define CAP 40000u

void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct {
    uint8_t *pool;
    volatile uint32_t on, busy, count, ms, file_no, ticks, calls, afc, ncaller;
    struct caller tab[NCALLER];
    struct rec last;
} G;
struct context { uint32_t runs, pad; char text[48]; };

static void put(const struct rec *r)
{
    uint32_t i = __atomic_fetch_add(&G.count, 1u, __ATOMIC_RELAXED);
    if (i < CAP) ((struct rec *)(G.pool + HDR))[i] = *r;
}

static void count_caller(uint32_t lr, int afc)
{
    uint32_t n = G.ncaller;
    if (n > NCALLER) n = NCALLER;
    for (uint32_t i = 0; i < n; i++)
        if (G.tab[i].lr == lr) {
            __atomic_fetch_add(&G.tab[i].all, 1u, __ATOMIC_RELAXED);
            if (afc) __atomic_fetch_add(&G.tab[i].afc, 1u, __ATOMIC_RELAXED);
            return;
        }
    /* A racing insert can add the same caller twice; the parser merges them. */
    uint32_t i = __atomic_fetch_add(&G.ncaller, 1u, __ATOMIC_RELAXED);
    if (i >= NCALLER) return;
    G.tab[i].all = 1; G.tab[i].afc = afc ? 1u : 0u;
    barrier();
    G.tab[i].lr = lr;
}

static int afc_half(void) { return RD32(HALF) && RD8(AFMODE) == 2u && RD8(AREA) == 6u; }

static void probe(uint32_t lr, const int16_t *centre, const int16_t *size, int16_t *out)
{
    if (!G.on) return;
    int afc = afc_half();
    __atomic_fetch_add(&G.calls, 1u, __ATOMIC_RELAXED);
    if (afc) __atomic_fetch_add(&G.afc, 1u, __ATOMIC_RELAXED);
    count_caller(lr, afc);
    if (!afc) return;
    struct rec r;
    r.ms = G.ms; r.a = lr; r.b = (uint32_t)out;
    r.v[0] = centre[0]; r.v[1] = centre[1]; r.v[2] = size[0]; r.v[3] = size[1];
    r.kind = 1; r.half = (uint8_t)RD32(HALF); r.afmode = RD8(AFMODE); r.area = RD8(AREA);
    put(&r);
}

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    G.ms += 50u; G.ticks++;
    struct rec r;
    r.ms = 0;
    r.a = RD16(BLOCK + 0x60) | (uint32_t)RD16(BLOCK + 0x7C) << 16;
    r.b = RD16(BLOCK + 0x7E) | (uint32_t)RD16(BLOCK + 0x80) << 16;
    for (int i = 0; i < 4; i++) r.v[i] = (int16_t)RD16(BLOCK + 0x92 + 2 * i);
    r.kind = 2; r.half = (uint8_t)RD32(HALF); r.afmode = RD8(AFMODE); r.area = RD8(AREA);
    const uint8_t *a = (const uint8_t *)&r, *b = (const uint8_t *)&G.last;
    int same = 1;
    for (uint32_t i = 0; i < sizeof r; i++) if (a[i] != b[i]) { same = 0; break; }
    if (!same) { G.last = r; r.ms = G.ms; put(&r); }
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

static int save(void)
{
    uint32_t *h = (uint32_t *)G.pool;
    uint32_t count = G.count > CAP ? CAP : G.count, nc = G.ncaller > NCALLER ? NCALLER : G.ncaller;
    h[0] = 0x49574641u; h[1] = 0x0031504Eu;            /* "AFWINP1\0" */
    h[2] = count; h[3] = sizeof(struct rec); h[4] = nc; h[5] = G.ticks;
    h[6] = G.calls; h[7] = G.afc;
    uint32_t *t = h + 8;
    for (uint32_t i = 0; i < NCALLER; i++) {
        t[3 * i] = i < nc ? G.tab[i].lr : 0;
        t[3 * i + 1] = i < nc ? G.tab[i].all : 0;
        t[3 * i + 2] = i < nc ? G.tab[i].afc : 0;
    }
    char path[24] = "A:\\Z30\\WP000000.BIN";
    uint32_t sec = (uint32_t)(time_us() / 1000000u) + G.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    uint32_t n = HDR + count * sizeof(struct rec);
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
    return ok;
}

static void put_s(char **p, const char *s) { while (*s) *(*p)++ = *s++; }
static void put_u(char **p, uint32_t v)
{
    char t[10]; int n = 0;
    do { t[n++] = (char)('0' + v % 10u); v /= 10u; } while (v);
    while (n) *(*p)++ = t[--n];
}
static void put_x(char **p, uint32_t v)
{
    for (int i = 28; i >= 0; i -= 4) { uint32_t d = (v >> i) & 15u; *(*p)++ = (char)(d < 10 ? '0' + d : 'A' + d - 10); }
}
static uint32_t say(const struct z30_module_api *api, struct context *c, const char *a)
{ char *p = c->text; put_s(&p, a); *p = 0; return api->set_text(c->text); }

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say(api, c, "No IMU hook: flash research EG");
    if (*(const volatile uint16_t *)WIN_SITE == 0xB510u) return say(api, c, "No probe hook: flash probe EG");
    if (*IMU_HOOK_CELL && *IMU_HOOK_CELL != (uint32_t)tick) return say(api, c, "IMU hook in use");
    if (*WIN_CELL && *WIN_CELL != (uint32_t)probe) return say(api, c, "Probe hook in use");
    if (!G.pool) {
        G.pool = POOL_ALLOC(HDR + CAP * sizeof(struct rec), 0);
        if (!G.pool) return say(api, c, "No memory");
    }
    if (G.on) {
        G.on = 0; barrier();
        *WIN_CELL = 0; *IMU_HOOK_CELL = 0; barrier();
        for (uint32_t spin = 0; G.busy && spin < 50000000u; spin++) barrier();
        int ok = save();
        uint32_t nc = G.ncaller > NCALLER ? NCALLER : G.ncaller, best = 0, lr = 0;
        for (uint32_t i = 0; i < nc; i++) {
            uint32_t s = 0;                              /* merge duplicate entries */
            for (uint32_t j = 0; j < nc; j++) if (G.tab[j].lr == G.tab[i].lr) s += G.tab[j].afc;
            if (s > best) { best = s; lr = G.tab[i].lr; }
        }
        char *p = c->text;
        if (!ok) put_s(&p, "FAIL ");
        put_s(&p, "C "); put_x(&p, lr); put_s(&p, " "); put_u(&p, best);
        put_s(&p, "/"); put_u(&p, G.afc); put_s(&p, " t"); put_u(&p, G.ticks);
        *p = 0;
        return api->set_text(c->text);
    }
    G.count = G.calls = G.afc = G.ticks = G.ncaller = 0; G.ms = 0;
    memset((void *)G.tab, 0, sizeof G.tab); memset(&G.last, 0, sizeof G.last);
    barrier();
    G.on = 1; barrier();
    *WIN_CELL = (uint32_t)probe;
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say(api, c, "Probing, Run=save");
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, "Window probe ready, Run=start"); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
