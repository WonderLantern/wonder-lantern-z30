/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF-C tuning (research SD module, writes two AF engine constants in RAM only, 2026-11-17).
 *
 * CQ000064 (af_cseq -DSEL): in auto-area AF-C the selector 0x101AAB98 searches
 * a window of the 25 x 11 phase-point grid centred on the previous main point
 * (block 0xC21A23C0 +0x7E / +0x80); the window is built at 0x101AC5A0 from
 * the size table 0xC18852C4 (index 4 = 11 x 9, also used by AF-S) and stored
 * at +0x92. 11 x 9 covers most of the frame, so the main point changed in 177
 * of 269 consecutive ticks. The AF-C zone group (0x101A9F64, path for engine
 * mode 2 / 4) keeps only zones inside main +- size/2 with size u16 x2 at
 * 0xC18851AA (3 x 3, hence at most 9 frames); AF-S (mode 1 / 3) keeps the
 * nearest 42 instead (0x101A9DCA) and is not touched.
 *
 * Both are initialised data in the RAM scatter region. While auto-area AF-C
 * is selected (mode byte 0xC237C7F9 = 2, area byte 0xC237C7F8 = 6) every IMU
 * tick writes the preset values; any other time it writes the stock values
 * back. Run cycles the presets (last one = stock = off). Nothing in the
 * firmware image changes: power off restores everything.
 *
 * v2 (user: AF-C presets work, AF-S stays stock; asked for 9 x 7 + 7 x 7):
 * presets window 9x7 / group 7x7, window 7x7 / group 9x7, window 7x5 / group
 * 5x5, stock. Groups above 42 zones are cut to 42 by the UI (0x1039D602).
 * -DLOG also copies the selection block 0xC21A23C0 (0x1C0 bytes) every tick of
 * an auto-area AF-C half-press in the af_cseq -DSEL format (AFCSEQ3, header
 * word 7 = preset index), so parse_afsel.py counts main-point jumps per
 * preset: each Run saves A:\Z30\CQnnnnnn.BIN for the preset just used, then
 * moves to the next one.
 */
#include "z30_research.h"

#define IMU_HOOK_CELL ((volatile uint32_t *)0xC1832D48u)
#define AREA 0xC237C7F8u
#define AFMODE 0xC237C7F9u
#define WIN4 ((volatile int16_t *)0xC18852E4u)     /* search window size, table entry 4 */
#define GROUP ((volatile int16_t *)0xC18851AAu)    /* AF-C zone group size */
#define RD8(a) (*(const volatile uint8_t *)(a))

struct preset { int16_t ww, wh, gw, gh; };
static const struct preset P[] = { {9, 7, 7, 7}, {7, 7, 9, 7}, {7, 5, 5, 5}, {11, 9, 3, 3} };
#define NP (sizeof P / sizeof P[0])
#define STOCK (NP - 1u)

void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct { volatile uint32_t sel, on, busy, applied, restored; } G;

#ifdef LOG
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
#define HALF 0xC237F680u
#define RESULT 0xC25A1E70u
#define BLOCK 0xC21A23C0u
#define BLOCK_BYTES 0x1C0u
#define REC 128u
#define SLOT (REC + BLOCK_BYTES)
#define HDR 32u
#define CAP 1200u
static struct { uint8_t *pool; uint32_t count, ticks, file_no; uint64_t t0; } L;

static void log_tick(void)
{
    L.ticks++;
    if (!(*(const volatile uint32_t *)HALF) || L.count >= CAP) return;
    uint8_t *slot = L.pool + HDR + L.count * SLOT;
    uint32_t *w = (uint32_t *)slot;
    memset(slot, 0, REC);
    w[0] = (uint32_t)((time_us() - L.t0) / 1000u);
    slot[4] = (uint8_t)*(const volatile uint32_t *)RESULT; slot[5] = 2u; slot[6] = 6u;
    w[3] = BLOCK; w[4] = 1u;
    const volatile uint32_t *b = (const volatile uint32_t *)BLOCK;
    uint32_t *d = (uint32_t *)(slot + REC);
    for (uint32_t i = 0; i < BLOCK_BYTES / 4u; i++) d[i] = b[i];
    L.count++;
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

static int save_log(uint32_t preset)
{
    uint32_t *h = (uint32_t *)L.pool;
    h[0] = 0x53434641u; h[1] = 0x00335145u;            /* "AFCSEQ3\0" */
    h[2] = L.count; h[3] = L.ticks; h[4] = REC; h[5] = 0; h[6] = BLOCK_BYTES; h[7] = preset;
    char path[24] = "A:\\Z30\\CQ000000.BIN";
    uint32_t sec = (uint32_t)(time_us() / 1000000u) + L.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    uint32_t n = HDR + L.count * SLOT;
    shared_clean(L.pool, n);
    int32_t fd = FS_OPEN(path, 0x20);
    int ok = fd >= 0;
    const uint8_t *p = L.pool;
    while (ok && n) {
        uint32_t chunk = n > 65536u ? 65536u : n, done = 0;
        FS_WRITE(fd, p, chunk, &done);
        if (done == 0 || done > chunk) ok = 0;
        p += done; n -= done;
    }
    if (fd >= 0) FS_CLOSE(fd);
    L.count = L.ticks = 0; L.t0 = time_us();
    return ok;
}
#endif
struct context { uint32_t runs, pad; char text[48]; };
#ifdef LOG
#define READY "AF-C tune+log ready, Run=next"
#else
#define READY "AF-C tune ready, Run=next"
#endif

static void put(const struct preset *p)
{
    if (WIN4[0] != p->ww || WIN4[1] != p->wh) { WIN4[0] = p->ww; WIN4[1] = p->wh; }
    if (GROUP[0] != p->gw || GROUP[1] != p->gh) { GROUP[0] = p->gw; GROUP[1] = p->gh; }
}

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    if (RD8(AFMODE) == 2u && RD8(AREA) == 6u) {
        put(&P[G.sel]); G.applied++;
#ifdef LOG
        log_tick();
#endif
    }
    else { put(&P[STOCK]); G.restored++; }
    barrier(); G.busy = 0;
}

static void put_s(char **p, const char *s) { while (*s) *(*p)++ = *s++; }

static const char *name(uint32_t i)
{
    switch (i) {                      /* string literals stay PC-relative; a pointer table would not */
    case 0: return "AF-C window 9x7, group 7x7";
    case 1: return "AF-C window 7x7, group 9x7";
    case 2: return "AF-C window 7x5, group 5x5";
    default: return "Stock (off)";
    }
}

static uint32_t say(const struct z30_module_api *api, struct context *c, const char *a)
{ char *p = c->text; put_s(&p, a); *p = 0; return api->set_text(c->text); }

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say(api, c, "No IMU hook: flash research EG");
    if (*IMU_HOOK_CELL && *IMU_HOOK_CELL != (uint32_t)tick) return say(api, c, "IMU hook in use");
    if (WIN4[0] < 1 || WIN4[0] > 25 || GROUP[0] < 1 || GROUP[0] > 9) return say(api, c, "Unexpected tables, not touched");
#ifdef LOG
    if (!L.pool) {
        L.pool = POOL_ALLOC(HDR + CAP * SLOT, 0);
        if (!L.pool) return say(api, c, "No memory");
    }
    int saved = 1;
    if (G.on) {
        G.on = 0; barrier();
        for (uint32_t spin = 0; G.busy && spin < 50000000u; spin++) barrier();
        if (G.busy) return say(api, c, "Busy, Run again");
        saved = save_log(G.sel);
        G.on = 1;
    } else { L.count = L.ticks = 0; L.t0 = time_us(); }
    if (!saved) return say(api, c, "Save failed");
#endif
    if (!G.on) G.sel = 0;
    else G.sel = (G.sel + 1u) % NP;
    if (G.sel == STOCK) {
        G.on = 0; barrier();
        for (uint32_t spin = 0; G.busy && spin < 50000000u; spin++) barrier();
        if (*IMU_HOOK_CELL == (uint32_t)tick) *IMU_HOOK_CELL = 0;
        put(&P[STOCK]);
        return say(api, c, name(STOCK));
    }
    G.on = 1; barrier();
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say(api, c, name(G.sel));
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, READY); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
