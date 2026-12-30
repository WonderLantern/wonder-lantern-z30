/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF-C sequence (research SD module, read only, 2026-11-17).
 *
 * User (camera photos): auto-area AF-S in focus draws up to 42 zone frames,
 * AF-C up to 9 (a small group, e.g. 3 x 3); the wish is that this AF-C group
 * stays on / follows one area instead of jumping around (Z9-like), without
 * switching to the tracking box. The group is the AF engine's output: the
 * record at AF state +0x2A40 (count +0x34, rectangles +0x42), written by
 * 0x10075982 -> 0x10078CFA; AF object = *(0xC18C73F4) (0xC18C73D4 + 0x20), AF
 * state = *(object + 0x144). Camera CQ000054: 0xC18C73F4 holds many different
 * (message) pointers; whenever it is an AF object, +0x144 is one of three AF
 * states 0xC3BB3D68 / 0xC3BB6AC0 / 0xC3BB9818 (0x2D58 apart, rotating). v2
 * accepts 0xC2000000..0xC3FFFFFF and keeps the last good state pointer.
 *
 * While auto-area AF-C is half-pressed (0xC237F680 = 1, mode byte 0xC237C7F9 =
 * 2, area byte 0xC237C7F8 = 6) every IMU tick (50 ms) stores: time, focus
 * result, displayed frames (count + up to 12 rectangles from 0xC237C874), the
 * two pointers, and STATE_BYTES of the AF state from STATE_OFF. The parser
 * lines the group position up with every state word to find the selection.
 *
 * -DSEL (AFCSEQ3, FD000085 + static, 2026-11-17): the AF engine context is the
 * fixed 0xC2192380 (literal 0x100E624C, passed to 0x100E5902); its point
 * selection block is ctx + 0x10040 = 0xC21A23C0: +0x60 main point, +0x7C kind,
 * +0x92 / +0x9A search windows (written by 0x101AB024, read by the selector
 * 0x101AAB98), +0xBC point list (count + u16 zone indices, built by 0x101AA128
 * from the main point's defocus), +0x160..+0x165 previous position. SEL copies
 * STATE_BYTES of that block every tick of any auto-area half-press (AF-S and
 * AF-C, afmode recorded), up to CAP ticks.
 *
 * Run 1: arm.  Run 2: disarm and write A:\Z30\CQnnnnnn.BIN.  Power off disarms.
 * File: "AFCSEQ2\0" (v1: AFCSEQ1, state copies never valid), u32 count, u32 ticks, u32 rec_bytes, u32 state_off, u32 state_bytes, u32 0,
 *       then count x (struct rec + STATE_BYTES).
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
#define RD8(a) (*(const volatile uint8_t *)(a))
#define HALF 0xC237F680u
#define AREA 0xC237C7F8u
#define AFMODE 0xC237C7F9u
#define RESULT 0xC25A1E70u
#define NFRAMES 0xC237CAFCu
#define FRAMES 0xC237C874u
#define AF_OBJECT 0xC18C73F4u
#define STATE_OFF 0x0u
#ifdef SEL
#define SEL_BLOCK 0xC21A23C0u
#define STATE_BYTES 0x1C0u
#define MAGIC1 0x00335145u                  /* "EQ3\0" */
#undef CAP_N
#define CAP_N 1200u
#else
#define STATE_BYTES 0x2D58u
#define MAGIC1 0x00325145u
#define CAP_N 300u
#endif
#define MAXF 12u

struct rec {                          /* 128 bytes */
    uint32_t t_ms;
    uint8_t result, afmode, area, nframes;
    uint32_t object, state, valid;
    int16_t frames[MAXF][4];
    uint32_t pad[3];
};
_Static_assert(sizeof(struct rec) == 128, "rec");
#define SLOT (sizeof(struct rec) + STATE_BYTES)
#define HDR 32u
#define CAP CAP_N

void *memcpy(void *d, const void *s, uint32_t n)
{ uint8_t *a = d; const uint8_t *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct {
    uint8_t *pool;
    uint32_t count, ticks, file_no, last_state;
    uint64_t t0;
    volatile uint32_t on, busy;
} G;

struct context { uint32_t runs, pad; char text[40]; };

static int ram(uint32_t a, uint32_t n) { return a >= 0xC2000000u && a + n <= 0xC4000000u && !(a & 3u); }

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    G.ticks++;
#ifdef SEL
    if (RD(HALF) && RD8(AREA) == 6u && G.count < CAP) {
#else
    if (RD(HALF) && RD8(AFMODE) == 2u && RD8(AREA) == 6u && G.count < CAP) {
#endif
        uint8_t *slot = G.pool + HDR + G.count * SLOT;
        struct rec *r = (struct rec *)slot;
        memset(r, 0, sizeof *r);
        r->t_ms = (uint32_t)((time_us() - G.t0) / 1000u);
        r->result = (uint8_t)RD(RESULT); r->afmode = RD8(AFMODE); r->area = 6u;
        uint32_t n = RD(NFRAMES); if (n > MAXF) n = MAXF;
        r->nframes = (uint8_t)RD(NFRAMES);
        const volatile int16_t *f = (const volatile int16_t *)FRAMES;
        for (uint32_t i = 0; i < 4u * n; i++) r->frames[i / 4u][i % 4u] = f[i];
#ifdef SEL
        G.last_state = SEL_BLOCK;
#else
        r->object = RD(AF_OBJECT);
        if (ram(r->object + 0x144u, 4)) {
            uint32_t st = RD(r->object + 0x144u);
            if (st >= 0xC3000000u && ram(st + STATE_OFF, STATE_BYTES)) G.last_state = st;
        }
#endif
        r->state = G.last_state;
        {
            if (r->state && ram(r->state + STATE_OFF, STATE_BYTES)) {
                const volatile uint32_t *s = (const volatile uint32_t *)(r->state + STATE_OFF);
                uint32_t *d = (uint32_t *)(slot + sizeof *r);
                for (uint32_t i = 0; i < STATE_BYTES / 4u; i++) d[i] = s[i];
                r->valid = 1;
            }
        }
        G.count++;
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
    h[0] = 0x53434641u; h[1] = MAGIC1;                 /* "AFCSEQ2\0" / "AFCSEQ3\0" (SEL) */
    h[2] = G.count; h[3] = G.ticks; h[4] = sizeof(struct rec); h[5] = STATE_OFF; h[6] = STATE_BYTES; h[7] = 0;
    char path[24] = "A:\\Z30\\CQ000000.BIN";
    uint32_t sec = (uint32_t)(time_us() / 1000000u) + G.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    uint32_t bytes = HDR + G.count * SLOT;
    shared_clean(G.pool, bytes);
    int32_t fd = FS_OPEN(path, 0x20);
    int ok = fd >= 0 && write_all(fd, G.pool, bytes);
    if (fd >= 0) FS_CLOSE(fd);
    char *p = c->text;
    if (!ok) { put_s(&p, "Save failed "); put_u(&p, (uint32_t)fd); }
    else { put_s(&p, "Saved, AF-C ticks "); put_u(&p, G.count); }
    *p = 0;
    return api->set_text(c->text);
}

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (!G.pool) {
        G.pool = POOL_ALLOC(HDR + CAP * SLOT, 0);
        if (!G.pool) return say_s(api, c, "No memory");
    }
    if (G.on) return save(api, c);
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say_s(api, c, "No IMU hook: flash research EG");
    if (*IMU_HOOK_CELL && *IMU_HOOK_CELL != (uint32_t)tick) return say_s(api, c, "IMU hook in use");
    memset(G.pool, 0, HDR);
    G.count = G.ticks = G.last_state = 0;
    G.t0 = time_us();
    barrier();
    G.on = 1; barrier();
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say_s(api, c, "AF-C log armed, Run=save");
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, "AF-C sequence ready"); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
