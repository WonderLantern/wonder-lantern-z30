/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Lens log (research SD module, read only, 2026-11-27): find where the lens focus
 * position, the lens identity and the AF drive target live in RAM, for the per-lens
 * focus range lock (docs/lens-focus-lock.md).
 *
 * Run 1 arms. The first ticks scan SCAN_LO..SCAN_HI (1 MiB per 50 ms IMU tick) for
 * the lens name ("NIKKOR"); every hit becomes a watched window of WIN_HIT bytes
 * around it, next to fixed windows (photo display info with the focal length, the
 * AF display block, AF state and result words). Then every tick each watched word
 * that changed is logged {tick ms, address, new value}, with a status record
 * (half-press, focus mode, AF result, focal length) whenever that changes. The
 * windows' contents when logging starts are stored too, so every word's history
 * can be rebuilt offline. Run 2 writes A:\Z30\LNnnnnnn.BIN and stops; Run again
 * re-arms (a new scan, e.g. after changing the lens). Nothing is written anywhere
 * but the module's own pool block and the file.
 *
 * File: "LENSLOG1", u32 nwin, u32 nrec, u32 scan_hits, u32 ticks, u32 dropped,
 *       u32 hit_addr[16], u8 hit_text[16][32], then nwin x {u32 addr, u32 len},
 *       the windows' bytes at save time, then nrec x {u32 ms, u32 addr, u32 old, u32 new}
 *       (addr 0: status record, value = half | mode << 8 | result << 16; addr 1:
 *       focal length 0.1 mm).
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
#define AFMODE 0xC237C7F9u
#define RESULT 0xC25A1E70u
#define FOCAL 0xC2016DE4u                 /* photo display info: focal length, 0.1 mm (focal-length.md) */
#define SCAN_LO 0xC1800000u
#define SCAN_HI 0xC4000000u
#define CHUNK 0x100000u
#define MAXHITS 16u
#define WIN_HIT 0x1000u                   /* 2 KiB either side of a name hit */
#define MAXWIN 24u
#define POOL_BYTES 0x100000u
#define HDR (32u + 16u * 4u + 16u * 32u)
#define PERTICK 512u                      /* change records per tick at most */

/* fixed windows: photo display info (current / previous, the focal-length source), AF
 * display block, the half-press / tracking record, AF state with the AF result word */
static const uint32_t FIXED[][2] = {
    { 0xC2016800u, 0x0A00u }, { 0xC237C7B4u, 0x0470u }, { 0xC237F500u, 0x0300u }, { 0xC25A1C00u, 0x0400u },
    { 0xC18C7200u, 0x0200u },
    /* v2 (2026-11-27, after LN000102 / LN000109): the lens link's other buffers. The table at
     * 0x100FBF4C names 0xC28E4F00 / 0xC28E5060 next to the RX buffers 0xC28E0B80 / 0x0CC0 (the
     * focus position at +0x31) and 0xC28E0700..0x0A00: the AF drive target should be in one of them */
    { 0xC28E4E00u, 0x0500u }, { 0xC28E0400u, 0x0780u },
#ifdef DRIVE
    /* the command buffers of 0x3B..0x4C (lens opcodes 0xC2..0xF0; 0x48 = 0xE6 at 0xC28F3D00) */
    { 0xC28F3300u, 0x0E00u },
#endif
};
#define NFIXED (sizeof FIXED / sizeof FIXED[0])

void *memcpy(void *d, const void *s, uint32_t n)
{ uint8_t *a = d; const uint8_t *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct {
    uint8_t *pool;
    uint32_t nwin, waddr[MAXWIN], wlen[MAXWIN], wshadow[MAXWIN];
    uint32_t hits, hit[MAXHITS], next, scanning, logging, nrec, cap, rec0, ticks, dropped, status, focal, file_no;
    uint32_t pool_lo, pool_hi;
    uint64_t t0;
    volatile uint32_t on, busy;
} G;

struct context { uint32_t runs, pad; char text[40]; };

#ifdef DRIVE
/* -DDRIVE (2026-11-28, build_af_log.py --module lens-drive, research EG with lensdrv_hook):
 * every AF drive command (0x48 / 0x49) with its 16 parameter bytes, from the lens command
 * task, into a ring the IMU tick drains into the log as records addr 2 {cmd, p0}, 3 {p1, p2},
 * 4 {p3, 0} (parse_lenslog.py). */
#define DRIVE_CELL ((volatile uint32_t *)0xC1832D2Cu)
#define DRING 512u
static uint32_t now_ms(void);
static struct { uint32_t ms, cmd, p[4]; } D[DRING];
static volatile uint32_t d_head, d_tail;
static void drive_cb(const uint32_t *params, uint32_t cmd)
{
    if (!G.logging) return;
    uint32_t h = d_head;
    if (h - d_tail >= DRING) return;
    uint32_t i = h % DRING;
    D[i].ms = now_ms(); D[i].cmd = cmd;
    for (int k = 0; k < 4; k++) D[i].p[k] = params[k];
    barrier(); d_head = h + 1u;
}
#endif

static uint32_t now_ms(void) { return (uint32_t)((time_us() - G.t0) / 1000u); }

static void add_window(uint32_t a, uint32_t n)
{
    a &= ~3u; n = (n + 3u) & ~3u;
    for (uint32_t i = 0; i < G.nwin; i++)                 /* merge overlaps */
        if (a < G.waddr[i] + G.wlen[i] && G.waddr[i] < a + n) {
            uint32_t lo = a < G.waddr[i] ? a : G.waddr[i], hi = a + n > G.waddr[i] + G.wlen[i] ? a + n : G.waddr[i] + G.wlen[i];
            G.waddr[i] = lo; G.wlen[i] = hi - lo; return;
        }
    if (G.nwin < MAXWIN) { G.waddr[G.nwin] = a; G.wlen[G.nwin] = n; G.nwin++; }
}

static void log_rec(uint32_t ms, uint32_t addr, uint32_t old, uint32_t value)
{
    if (G.nrec >= G.cap) { G.dropped++; return; }
    uint32_t *r = (uint32_t *)(G.pool + G.rec0) + 4u * G.nrec++;
    r[0] = ms; r[1] = addr; r[2] = old; r[3] = value;
}

/* windows fixed: lay out header, window table and the shadows (= initial contents) */
static int start_logging(void)
{
    uint32_t off = HDR + G.nwin * 8u, total = 0;
    for (uint32_t i = 0; i < G.nwin; i++) total += G.wlen[i];
    if (off + total + 16u * 1024u > POOL_BYTES) return 0;
    for (uint32_t i = 0; i < G.nwin; i++) {
        uint32_t *t = (uint32_t *)(G.pool + HDR) + 2u * i;
        t[0] = G.waddr[i]; t[1] = G.wlen[i];
        G.wshadow[i] = off;
        const volatile uint32_t *s = (const volatile uint32_t *)G.waddr[i];
        uint32_t *d = (uint32_t *)(G.pool + off);
        for (uint32_t k = 0; k < G.wlen[i] / 4u; k++) d[k] = s[k];
        off += G.wlen[i];
    }
    G.rec0 = off; G.nrec = 0; G.cap = (POOL_BYTES - off) / 16u;
    G.logging = 1;
    return 1;
}

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    G.ticks++;
    if (G.scanning) {
        uint32_t lo = G.next, hi = lo + CHUNK;
        if (hi <= G.pool_lo || lo >= G.pool_hi) {            /* never our own pool */
            const volatile uint8_t *p = (const volatile uint8_t *)lo;
            for (uint32_t i = 0; i + 8u < CHUNK && G.hits < MAXHITS; i++) {
                if (p[i] != 'N' || p[i + 1] != 'I' || p[i + 2] != 'K' || p[i + 3] != 'K' || p[i + 4] != 'O' || p[i + 5] != 'R') continue;
                uint32_t a = lo + i, dup = 0;
                for (uint32_t k = 0; k < G.hits; k++) if (a - G.hit[k] < 32u) dup = 1;
                if (dup) continue;
                G.hit[G.hits] = a;
                uint8_t *t = G.pool + 32u + 16u * 4u + G.hits * 32u;
                for (uint32_t k = 0; k < 32u; k++) t[k] = p[i + k];
                G.hits++;
                i += 31u;
            }
        }
        G.next = hi;
        if (G.next >= SCAN_HI) {
            G.scanning = 0;
            for (uint32_t k = 0; k < G.hits; k++) add_window(G.hit[k] - WIN_HIT / 2u, WIN_HIT);
            if (!start_logging()) G.on = 0;
        }
    } else if (G.logging) {
        uint32_t ms = now_ms(), n0 = G.nrec;
        uint32_t st = (RD(HALF) & 0xFFu) | (uint32_t)*(const volatile uint8_t *)AFMODE << 8 | (RD(RESULT) & 0xFFu) << 16;
        if (st != G.status) { log_rec(ms, 0, G.status, st); G.status = st; }
        uint32_t f = RD(FOCAL);
        if (f != G.focal) { log_rec(ms, 1, G.focal, f); G.focal = f; }
#ifdef DRIVE
        while (d_tail != d_head) {
            uint32_t i = d_tail % DRING;
            log_rec(D[i].ms, 2, D[i].cmd, D[i].p[0]); log_rec(D[i].ms, 3, D[i].p[1], D[i].p[2]); log_rec(D[i].ms, 4, D[i].p[3], 0);
            barrier(); d_tail = d_tail + 1u;
        }
#endif
        for (uint32_t i = 0; i < G.nwin; i++) {
            const volatile uint32_t *s = (const volatile uint32_t *)G.waddr[i];
            uint32_t *d = (uint32_t *)(G.pool + G.wshadow[i]);
            for (uint32_t k = 0; k < G.wlen[i] / 4u; k++) {
                uint32_t v = s[k];
                if (v == d[k]) continue;
                if (G.nrec - n0 < PERTICK) log_rec(ms, G.waddr[i] + 4u * k, d[k], v); else G.dropped++;
                d[k] = v;
            }
        }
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
#ifdef DRIVE
    if (*DRIVE_CELL == (uint32_t)drive_cb) *DRIVE_CELL = 0;
#endif
    if (!G.logging) return say_s(api, c, "Still scanning, Run=arm again");
    uint32_t *h = (uint32_t *)G.pool;
    h[0] = 0x534E454Cu; h[1] = 0x31474F4Cu;            /* "LENSLOG1" */
    h[2] = G.nwin; h[3] = G.nrec; h[4] = G.hits; h[5] = G.ticks; h[6] = G.dropped; h[7] = POOL_BYTES;
    for (uint32_t k = 0; k < MAXHITS; k++) h[8 + k] = k < G.hits ? G.hit[k] : 0;
    char path[24] = "A:\\Z30\\LN000000.BIN";
    uint32_t sec = (uint32_t)(time_us() / 1000000u) + G.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    uint32_t bytes = G.rec0 + G.nrec * 16u;
    shared_clean(G.pool, bytes);
    int32_t fd = FS_OPEN(path, 0x20);
    int ok = fd >= 0 && write_all(fd, G.pool, bytes);
    if (fd >= 0) FS_CLOSE(fd);
    G.logging = 0;
    char *p = c->text;
    if (!ok) { put_s(&p, "Save failed "); put_u(&p, (uint32_t)fd); }
    else { put_s(&p, "Saved N"); put_u(&p, G.hits); put_s(&p, " W"); put_u(&p, G.nwin); put_s(&p, " R"); put_u(&p, G.nrec); }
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
    memset(G.pool, 0, HDR);
    G.nwin = G.hits = G.nrec = G.ticks = G.dropped = G.logging = 0;
    G.status = 0xFFFFFFFFu; G.focal = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < NFIXED; i++) add_window(FIXED[i][0], FIXED[i][1]);
    G.next = SCAN_LO; G.scanning = 1;
    G.t0 = time_us();
    barrier();
    G.on = 1; barrier();
    *IMU_HOOK_CELL = (uint32_t)tick;
#ifdef DRIVE
    d_head = d_tail = 0;
    if (*(const volatile uint16_t *)0x100F7CC4u == 0xE92Du) return say_s(api, c, "No drive hook: lens-drive EG");
    *DRIVE_CELL = (uint32_t)drive_cb;
#endif
    return say_s(api, c, "Armed: wait 3 s, Run=save");
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
#ifdef DRIVE
    char *p = c->text; put_s(&p, "Lens drive log ready"); *p = 0;
#else
    char *p = c->text; put_s(&p, "Lens log ready"); *p = 0;
#endif
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
