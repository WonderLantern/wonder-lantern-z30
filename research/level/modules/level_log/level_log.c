/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Level log (research SD module, read only, 2026-12-04): where does the stock
 * virtual horizon keep its roll / pitch, and what does the accelerometer say
 * meanwhile? For the EXPEED 7 "Type A" level (docs/level-type-a-research.md).
 *
 * The stock IMU task reads the accelerometer every 50 ms and stores the 6 raw
 * bytes at [IMU_ROOT+4] + 0x22 just before our IMU hook (docs/gyro-evr.md).
 * The angle the level draws is somewhere in RAM; QEMU has no accelerometer, so
 * it can only be found on the camera.
 *
 * Run 1 arms. From then on every IMU tick hashes 1 MiB of 0xC1800000..0xC3FFFFFF
 * (256-byte blocks, a 40-tick sweep, about 2 s) and compares every block with
 * the previous sweep:
 *   0 .. 5 s    first sweeps only (baseline; leave the menu, DISP to the level page)
 *   5 .. 20 s   STILL: the camera lies still on a table; a block that changes is noise
 *   20 .. 40 s  TILT: roll and pitch the camera continuously; blocks that change
 *               here but never in STILL are candidates
 * At the end of the TILT sweep the candidates (at most MAXCAND blocks, merged into
 * windows) plus fixed windows (the IMU task's state) are watched: every tick each
 * changed word is logged {ms, addr, value} with the raw accelerometer bytes, until
 * Run 2 writes A:\Z30\LVnnnnnn.BIN. In WATCH the user does the scripted moves
 * (level, roll left / right, pitch up / down, portrait both ways).
 * Nothing is written anywhere but the module's own pool block and the file.
 *
 * File: "LEVELOG1", u32 nwin, u32 nrec, u32 ticks, u32 dropped, u32 cand_total,
 *       u32 blocks_still, u32 blocks_tilt, u32 sweeps_still, u32 sweeps_tilt,
 *       u32 watch_ms0, u32 accel_ptr, u32 pool, u32 reserved[1] (64 bytes),
 *       nwin x {u32 addr, u32 len}, the windows' bytes when WATCH started,
 *       then nrec x {u32 ms, u32 addr, u32 value}
 *       (addr 0: accel bytes 0..3 as stored, addr 1: bytes 4..5; ms since arming).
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
#define IMU_ROOT 0xC1807DDCu
#define ACC_OFF 0x22u

#define RD(a) (*(const volatile uint32_t *)(a))
#define SCAN_LO 0xC1800000u
#define SCAN_HI 0xC4000000u
#define CHUNK 0x100000u
#define BLOCK 256u
#define NBLK ((SCAN_HI - SCAN_LO) / BLOCK)        /* 163840 */
#define POOL_BYTES 0x100000u
#define ARR 0x10000u                              /* hash / count arrays from here */
#define HASH_OFF ARR
#define STILL_OFF (HASH_OFF + 2u * NBLK)
#define TILT_OFF (STILL_OFF + NBLK)
#define HDR 64u
#define MAXWIN 2048u
#define MAXCAND 1024u                             /* 256 KiB of watched blocks */
#define PERTICK 512u
#define T_STILL 5000u
#define T_TILT 20000u
#define T_END 40000u

_Static_assert(TILT_OFF + NBLK <= POOL_BYTES, "arrays fit");
_Static_assert(HDR + 8u * MAXWIN <= ARR, "window table fits");

static const uint32_t FIXED[][2] = {
    { 0xC1807C00u, 0x0400u },                     /* IMU_ROOT and its neighbours */
    { 0xC1D41200u, 0x0200u },                     /* periodic callback slots 0xC1D412A8 */
};
#define NFIXED (sizeof FIXED / sizeof FIXED[0])

void *memcpy(void *d, const void *s, uint32_t n)
{ uint8_t *a = d; const uint8_t *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

enum { PH_OFF, PH_SCAN, PH_WATCH };

static struct {
    uint8_t *pool;
    uint32_t phase, next, sweep, sweep_end_phase;
    uint32_t nwin, rec0, nrec, cap, ticks, dropped, cand_total, b_still, b_tilt, sw_still, sw_tilt, watch_ms0, acc_ptr;
    uint32_t pool_lo, pool_hi, file_no;
    uint64_t t0;
    volatile uint32_t on, busy;
} G;

struct context { uint32_t runs, pad; char text[40]; };

static uint32_t now_ms(void) { return (uint32_t)((time_us() - G.t0) / 1000u); }
static uint32_t *wtab(void) { return (uint32_t *)(G.pool + HDR); }

static void log_rec(uint32_t ms, uint32_t addr, uint32_t value)
{
    if (G.nrec >= G.cap) { G.dropped++; return; }
    uint32_t *r = (uint32_t *)(G.pool + G.rec0) + 3u * G.nrec++;
    r[0] = ms; r[1] = addr; r[2] = value;
}

static void add_window(uint32_t a, uint32_t n)
{
    uint32_t *t = wtab();
    if (G.nwin && t[2u * (G.nwin - 1u)] + t[2u * (G.nwin - 1u) + 1u] == a) { t[2u * (G.nwin - 1u) + 1u] += n; return; }
    if (G.nwin >= MAXWIN) return;
    t[2u * G.nwin] = a; t[2u * G.nwin + 1u] = n; G.nwin++;
}

static uint32_t accel_ptr(void)
{
    uint32_t p = RD(IMU_ROOT + 4u);
    if (p < 0xC0000000u || p >= 0xC4000000u) return 0;
    return p + ACC_OFF;
}

/* candidates -> windows; the shadows (initial contents) overwrite the arrays */
static void start_watch(void)
{
    const uint8_t *still = G.pool + STILL_OFF, *tilt = G.pool + TILT_OFF;
    uint32_t taken = 0;
    G.nwin = 0;
    for (uint32_t i = 0; i < NFIXED; i++) add_window(FIXED[i][0], FIXED[i][1]);
    for (uint32_t b = 0; b < NBLK; b++) {
        if (still[b]) G.b_still++;
        if (tilt[b]) G.b_tilt++;
        if (still[b] || tilt[b] < 2u) continue;
        G.cand_total++;
        uint32_t a = SCAN_LO + b * BLOCK;
        if (taken >= MAXCAND || (a >= FIXED[0][0] && a < FIXED[0][0] + FIXED[0][1]) ||
            (a >= FIXED[1][0] && a < FIXED[1][0] + FIXED[1][1])) continue;
        add_window(a, BLOCK); taken++;
    }
    uint32_t off = HDR + 8u * G.nwin;
    off = (off + 15u) & ~15u;
    uint32_t *t = wtab();
    for (uint32_t i = 0; i < G.nwin; i++) {
        const volatile uint32_t *s = (const volatile uint32_t *)t[2u * i];
        uint32_t *d = (uint32_t *)(G.pool + off);
        for (uint32_t k = 0; k < t[2u * i + 1u] / 4u; k++) d[k] = s[k];
        off += t[2u * i + 1u];
    }
    G.rec0 = off; G.nrec = 0; G.cap = (POOL_BYTES - off) / 12u;
    G.watch_ms0 = now_ms();
    G.phase = PH_WATCH;
}

static void scan_tick(uint32_t ms)
{
    uint32_t lo = G.next;
    uint16_t *hash = (uint16_t *)(G.pool + HASH_OFF);
    uint8_t *still = G.pool + STILL_OFF, *tilt = G.pool + TILT_OFF;
    uint32_t mode = ms < T_STILL ? 0u : ms < T_TILT ? 1u : ms < T_END ? 2u : 3u;
    if (!(lo + CHUNK <= G.pool_lo || lo >= G.pool_hi)) mode = 4u;   /* our own pool: skip */
    if (mode != 4u) {
        const volatile uint32_t *p = (const volatile uint32_t *)lo;
        uint32_t b0 = (lo - SCAN_LO) / BLOCK;
        for (uint32_t b = 0; b < CHUNK / BLOCK; b++, p += BLOCK / 4u) {
            uint32_t h = 0x811C9DC5u;
            for (uint32_t k = 0; k < BLOCK / 4u; k++) h = (h ^ p[k]) * 0x01000193u;
            uint16_t v = (uint16_t)(h ^ (h >> 16));
            if (G.sweep && hash[b0 + b] != v) {
                if (mode == 1u && still[b0 + b] < 255u) still[b0 + b]++;
                else if (mode == 2u && tilt[b0 + b] < 255u) tilt[b0 + b]++;
            }
            hash[b0 + b] = v;
        }
    }
    G.next = lo + CHUNK;
    if (G.next >= SCAN_HI) {
        G.next = SCAN_LO; G.sweep++;
        if (mode == 1u) G.sw_still++;
        else if (mode == 2u) G.sw_tilt++;
        if (ms >= T_END && G.sw_tilt) start_watch();
    }
}

static void watch_tick(uint32_t ms)
{
    uint32_t n0 = G.nrec;
    if (G.acc_ptr) {
        const volatile uint8_t *a = (const volatile uint8_t *)G.acc_ptr;
        log_rec(ms, 0, a[0] | (uint32_t)a[1] << 8 | (uint32_t)a[2] << 16 | (uint32_t)a[3] << 24);
        log_rec(ms, 1, a[4] | (uint32_t)a[5] << 8);
    }
    uint32_t *t = wtab(), off = (HDR + 8u * G.nwin + 15u) & ~15u;
    for (uint32_t i = 0; i < G.nwin; i++) {
        const volatile uint32_t *s = (const volatile uint32_t *)t[2u * i];
        uint32_t *d = (uint32_t *)(G.pool + off);
        for (uint32_t k = 0; k < t[2u * i + 1u] / 4u; k++) {
            uint32_t v = s[k];
            if (v == d[k]) continue;
            if (G.nrec - n0 < PERTICK) log_rec(ms, t[2u * i] + 4u * k, v); else G.dropped++;
            d[k] = v;
        }
        off += t[2u * i + 1u];
    }
}

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    G.ticks++;
    uint32_t ms = now_ms();
    if (G.phase == PH_SCAN) scan_tick(ms);
    else if (G.phase == PH_WATCH) watch_tick(ms);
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
    if (G.phase != PH_WATCH) { G.phase = PH_OFF; return say_s(api, c, "Too early (<45 s), Run=arm again"); }
    uint32_t *h = (uint32_t *)G.pool;
    h[0] = 0x4556454Cu; h[1] = 0x31474F4Cu;            /* "LEVELOG1" */
    h[2] = G.nwin; h[3] = G.nrec; h[4] = G.ticks; h[5] = G.dropped; h[6] = G.cand_total;
    h[7] = G.b_still; h[8] = G.b_tilt; h[9] = G.sw_still; h[10] = G.sw_tilt; h[11] = G.watch_ms0;
    h[12] = G.acc_ptr; h[13] = (uint32_t)G.pool; h[14] = h[15] = 0;
    char path[24] = "A:\\Z30\\LV000000.BIN";
    uint32_t sec = (uint32_t)(time_us() / 1000000u) + G.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    uint32_t bytes = G.rec0 + G.nrec * 12u;
    shared_clean(G.pool, bytes);
    int32_t fd = FS_OPEN(path, 0x20);
    int ok = fd >= 0 && write_all(fd, G.pool, bytes);
    if (fd >= 0) FS_CLOSE(fd);
    G.phase = PH_OFF;
    char *p = c->text;
    if (!ok) { put_s(&p, "Save failed "); put_u(&p, (uint32_t)fd); }
    else { put_s(&p, "Saved C"); put_u(&p, G.cand_total); put_s(&p, " W"); put_u(&p, G.nwin); put_s(&p, " R"); put_u(&p, G.nrec); }
    *p = 0;
    return api->set_text(c->text);
}

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (!G.pool) {
        G.pool = POOL_ALLOC(POOL_BYTES, 0);
        if (!G.pool) return say_s(api, c, "No memory");
        G.pool_lo = (uint32_t)G.pool & ~(CHUNK - 1u);
        G.pool_hi = ((uint32_t)G.pool + POOL_BYTES + CHUNK - 1u) & ~(CHUNK - 1u);
    }
    if (G.on) return save(api, c);
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say_s(api, c, "No IMU hook: flash research EG");
    if (*IMU_HOOK_CELL && *IMU_HOOK_CELL != (uint32_t)tick) return say_s(api, c, "IMU hook in use");
    memset(G.pool, 0, POOL_BYTES);
    G.nwin = G.nrec = G.ticks = G.dropped = G.cand_total = G.b_still = G.b_tilt = G.sw_still = G.sw_tilt = 0;
    G.sweep = 0; G.next = SCAN_LO; G.phase = PH_SCAN;
    G.acc_ptr = accel_ptr();
    G.t0 = time_us();
    barrier();
    G.on = 1; barrier();
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say_s(api, c, "Armed: table 5-20s, tilt 20-40s");
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, "Level log ready"); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
