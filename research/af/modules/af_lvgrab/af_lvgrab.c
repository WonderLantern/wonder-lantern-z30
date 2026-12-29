/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Live-view frame grab (research SD module, v47, 2026-11-23). Read only.
 *
 * v46 on a camera (LG000119): the registers read fine (format 0x300104,
 * 720 x 480, pitch 768), but the camera does not switch banks: the firmware
 * rewrites the bank-0 Y address every frame, rotating through four buffers
 * 0xEEE5A800 / 0xEF01E800 / 0xEF1E2800 / 0xEF3A6800 (0x1C4000 apart), and
 * v46 only read inside 0xC0000000..0xD0000000, so no pixel was read. v47
 * reads inside the firmware RAM extents z30-qemu maps (z30-display-map.h,
 * from the scatter / pool tables; 0xE5600000..0xFF8EB400 holds the buffers),
 * and, as the stock file layer does before reading a DMA-filled buffer
 * (0x1058405A: svc service 0x10035AAC op 2, scope 2), invalidates exactly the
 * rows it reads first. The "bank" captures are now thumbnails of each
 * distinct Y address seen so far.
 *
 * Plan B (image tracker) needs the live-view image. z30-qemu models the LCD
 * controller at 0x20144000 (display instance 1): +0x200 format (0x300104:
 * the ISP's 720 x 480 two-plane 4:2:0 output), +0x204 size (w | h << 16),
 * +0x210 + 4 * bank Y address, +0x220 + 4 * bank UV address, +0x240 Y pitch
 * (768), +0x250 UV pitch, +0x260 bits 8..9 the bank being scanned out. This
 * module checks that on the camera: can a module read the frame (cache /
 * DMA), which bank is current, how fast they rotate, and how long a read
 * costs.
 *
 * Works on any research EG with the module host and the IMU hook (the v44
 * track EG). Run 1 arms; every IMU tick (50 ms) the controller registers are
 * logged when they change. For the first three half-presses: 150 ms after
 * the press one full Y frame (720 x 480, rows packed) and an 90 x 60
 * thumbnail of each of the four banks, then every 150 ms a 180 x 120 frame
 * (every fourth pixel), eight times. Frames are only read inside
 * 0xC0000000..0xD0000000. Each capture records the bank, address, read time
 * and the zone list on screen. Run 2 saves A:\Z30\LGnnnnnn.BIN and stops.
 * (v47: "bank" captures are per distinct Y address, see above.)
 * File: "AFLVGR1\0", u32 used bytes, u32 registers, u32 captures, then the
 * register log (REGS x 64 bytes) and the capture directory (CAPS x 64 bytes)
 * at fixed offsets, then the pixel data.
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
#define LCD 0x20144000u
#define HALF 0xC237F680u
#define UI_COUNT 0xC237D5B0u
#define UI_ZONES 0xC237D5BAu
#define RD8(a) (*(const volatile uint8_t *)(a))
#define RD16(a) (*(const volatile uint16_t *)(a))
#define RD32(a) (*(const volatile uint32_t *)(a))

static const uint16_t REG_OFF[14] = { 0x110, 0x1200, 0x200, 0x204, 0x210, 0x214, 0x218, 0x21C,
                                      0x220, 0x224, 0x228, 0x22C, 0x240, 0x250 };
#define NREG 15                            /* the 14 above + 0x260 */
struct regrec { uint32_t ms, v[NREG]; };   /* 64 bytes */
struct cap {                               /* 64 bytes */
    uint32_t ms, kind;                     /* 1 full, 2 small, 3 bank thumbnail */
    uint32_t press, bank, y, w, h, pitch;
    uint32_t us, offset, bytes, sum;
    uint16_t zones, zone[6], pad_inv;     /* pad_inv: 1 = the rows were invalidated first */
};
_Static_assert(sizeof(struct regrec) == 64, "regrec");
_Static_assert(sizeof(struct cap) == 64, "cap");
#define REGS 256u
#define CAPS 64u
#define HDR 32u
#define DATA (HDR + REGS * 64u + CAPS * 64u)
#define POOL_BYTES (DATA + 3u * (720u * 480u + 4u * 90u * 60u + 8u * 180u * 120u) + 4096u)

void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct {
    uint8_t *pool;
    volatile uint32_t on, busy, ms, file_no;
    uint32_t nreg, ncap, used, half, press, next, small_left;
    uint32_t last[NREG], seen[4], nseen;
} G;
struct context { uint32_t runs, pad; char text[48]; };

static uint32_t reg(uint32_t i) { return i < 14u ? RD32(LCD + REG_OFF[i]) : RD32(LCD + 0x260u); }

static const uint32_t RAM[4][2] = {           /* z30-qemu z30-display-map.h firmware RAM extents */
    { 0xC0000000u, 0x0E9E0000u }, { 0xCEA00000u, 0x063CB400u }, { 0xD4E00000u, 0x107E8000u }, { 0xE5600000u, 0x1A2EB400u } };

static int readable(uint32_t a, uint32_t n)
{
    if (!n || n >= 0x01000000u) return 0;
    for (uint32_t i = 0; i < 4u; i++)
        if (a >= RAM[i][0] && (uint64_t)a + n <= (uint64_t)RAM[i][0] + RAM[i][1]) return 1;
    return 0;
}

/* Same preconditions as the clean before saving; op 2 = invalidate (stock file reads). */
static int invalidate(uint32_t a, uint32_t n)
{
    volatile uint32_t *smp = (volatile uint32_t *)0xC2ABC8B8u;
    if (smp[0] != 1 || *(volatile uint32_t *)0xC18EB038u != 2 || smp[5] != 3 || smp[1] != 1 ||
        *(volatile uint32_t *)0xC2A1C7F0u != 0x100527A8u || !n || (a & 63u))
        return 0;
    n = (n + 63u) & ~63u;
    if (RANGE_SERVICE(a, n, 2, 2) <= 0) return 0;
    __asm__ volatile("dsb" ::: "memory");
    return 1;
}

static void capture(uint32_t kind, uint32_t bank, uint32_t y)
{
    if (G.ncap >= CAPS) return;
    uint32_t size = reg(3), w = size & 0xFFFFu, h = size >> 16, pitch = reg(12);
    uint32_t step = kind == 1u ? 1u : kind == 2u ? 4u : 8u, ow = w / step, oh = h / step;
    struct cap *c = (struct cap *)(G.pool + HDR + REGS * 64u) + G.ncap;
    memset(c, 0, sizeof *c);
    c->ms = G.ms; c->kind = kind; c->press = G.press; c->bank = bank; c->y = y; c->w = ow; c->h = oh; c->pitch = pitch;
    uint32_t z = RD32(UI_COUNT); c->zones = (uint16_t)(z > 0xFFFFu ? 0xFFFFu : z);
    for (uint32_t i = 0; i < 6u; i++) c->zone[i] = i < z ? RD16(UI_ZONES + 2u * i) : 0xFFFFu;
    G.ncap++;
    if (w == 0u || h == 0u || w > 2048u || h > 2048u || pitch < w || pitch > 8192u || !readable(y, pitch * h)) return;
    if (G.used + ow * oh > POOL_BYTES) return;
    uint8_t *out = G.pool + G.used;
    uint64_t t0 = time_us();
    c->pad_inv = (uint16_t)invalidate(y, pitch * ((oh - 1u) * step + 1u));
    uint32_t sum = 0;
    for (uint32_t r = 0; r < oh; r++) {
        const volatile uint8_t *src = (const volatile uint8_t *)(y + r * step * pitch);
        for (uint32_t x = 0; x < ow; x++) { uint8_t v = src[x * step]; out[r * ow + x] = v; sum += v; }
    }
    c->us = (uint32_t)(time_us() - t0);
    c->offset = G.used; c->bytes = ow * oh; c->sum = sum;
    G.used += ow * oh;
}

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    G.ms += 50u;
    uint32_t v[NREG], diff = 0;
    for (uint32_t i = 0; i < NREG; i++) { v[i] = reg(i); if (v[i] != G.last[i]) diff = 1; }
    {
        uint32_t y = v[4 + ((v[14] >> 8) & 3u)], known = 0;
        for (uint32_t i = 0; i < G.nseen; i++) if (G.seen[i] == y) known = 1;
        if (!known && y && G.nseen < 4u) G.seen[G.nseen++] = y;
    }
    if (diff && G.nreg < REGS) {
        struct regrec *q = (struct regrec *)(G.pool + HDR) + G.nreg++;
        q->ms = G.ms;
        for (uint32_t i = 0; i < NREG; i++) { q->v[i] = v[i]; G.last[i] = v[i]; }
    }
    uint32_t half = RD32(HALF) != 0u;
    if (half && !G.half && G.press < 3u) { G.press++; G.next = G.ms + 150u; G.small_left = 9u; }
    if (!half) G.small_left = 0;
    G.half = half;
    if (G.small_left && G.ms >= G.next) {
        uint32_t bank = (v[14] >> 8) & 3u;
        uint32_t y = v[4 + bank];
        if (G.small_left == 9u) {
            capture(1, bank, y);
            for (uint32_t b = 0; b < G.nseen; b++) capture(3, b, G.seen[b]);
        } else {
            capture(2, bank, y);
        }
        G.small_left--; G.next = G.ms + 150u;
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

static int save(void)
{
    uint32_t *h = (uint32_t *)G.pool;
    h[0] = 0x564C4641u; h[1] = 0x00315247u;            /* "AFLVGR1\0" */
    h[2] = G.used; h[3] = G.nreg; h[4] = G.ncap; h[5] = h[6] = h[7] = 0;
    char path[24] = "A:\\Z30\\LG000000.BIN";
    uint32_t sec = (uint32_t)(time_us() / 1000000u) + G.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    uint32_t n = G.used;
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
static uint32_t say(const struct z30_module_api *api, struct context *c, const char *a)
{ char *p = c->text; put_s(&p, a); *p = 0; return api->set_text(c->text); }

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say(api, c, "No IMU hook: flash research EG");
    if (*IMU_HOOK_CELL && *IMU_HOOK_CELL != (uint32_t)tick) return say(api, c, "IMU hook in use");
    if (!G.pool) {
        G.pool = POOL_ALLOC(POOL_BYTES, 0);
        if (!G.pool) return say(api, c, "No memory");
    }
    if (G.on) {
        G.on = 0; barrier();
        *IMU_HOOK_CELL = 0; barrier();
        for (uint32_t spin = 0; G.busy && spin < 50000000u; spin++) barrier();
        int ok = save();
        uint32_t maxus = 0;
        const struct cap *cp = (const struct cap *)(G.pool + HDR + REGS * 64u);
        for (uint32_t i = 0; i < G.ncap; i++) if (cp[i].kind == 1u && cp[i].us > maxus) maxus = cp[i].us;
        char *p = c->text;
        put_s(&p, ok ? "Saved r" : "FAIL r"); put_u(&p, G.nreg); put_s(&p, " c"); put_u(&p, G.ncap);
        put_s(&p, " us"); put_u(&p, maxus);
        *p = 0;
        return api->set_text(c->text);
    }
    G.nreg = G.ncap = G.press = G.half = G.small_left = G.nseen = 0; G.ms = 0; G.used = DATA;
    memset(G.pool, 0, DATA);
    for (uint32_t i = 0; i < NREG; i++) G.last[i] = 0xFFFFFFFFu;
    G.on = 1; barrier();
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say(api, c, "Grabbing: half-press 3x, Run=save");
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, "LV grab ready, Run=start"); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
