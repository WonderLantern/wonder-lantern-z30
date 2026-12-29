/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0 */
/* Copyright (c) 2026 Wonder Lantern Z30 contributors */
/* https://github.com/WonderLantern/wonder-lantern-z30 */
/* Research ZMOD of the AF-C tracker (2026-11-28, build_af_log.py --module trk; research EG
 * = full without gyro-evr / af-tracker + SD module host + IMU hook + afsel / afwin / afzone
 * hooks, the same cells as the product). The same tracker, plus a recording of what it saw:
 * every fourth half-press tick (100 ms at 25 ms ticks) the live view at 180 x 120 (every
 * fourth pixel) with the camera's zones and the tracker's state, saved by Run as
 * A:\Z30\RCnnnnnn.BIN in the af_imtrack format (parse_afrecord.py / replay_aftracker.py read
 * it), per frame header {u32 ms, u8 zones, u8 zone[9], pad 2, int16 x, y, u8 state, good,
 * steer, t, int16 score, second, u16 tick_us / 10, u8 k, u8 result, u16 ticks, u16 maxtick_us
 * / 10}. Run 1: start (3 x 3 group). Run 2: stop, save, off.
 * v58: a 64-byte frame header (file header word 7 = 64; parse_afrecord.py reads both): +32
 * u16 AF picks while steering since the last frame, of them near the track, nearest valid
 * (fallback), left stock; u16 IMU period (ms), u8 fast, u8 window w, h; u8 stages skipped
 * for the budget since the last frame; u16 last steered pick's distance (px); u16 ticks
 * since the last frame; u16 the slowest of them (us / 10); v62: +52 u16 AF-C cycles (window
 * builds) since the last frame, +54 u16 motion-blurred matches held. */
#define IMU_HOOK_CELL ((volatile uint32_t *)0xC1832D48u)
#define SEL_SITE 0x101ACF20u
#define WIN_SITE 0x101D8F54u
#define ZONE_SITE 0x101AB016u
#define POOL_ALLOC ((void *(*)(uint32_t, uint32_t))0x10211F4Du)
#define FS_OPEN   ((int32_t (*)(const char *, uint32_t))0x102C8AFDu)
#define FS_WRITE  ((int32_t (*)(int32_t, const void *, uint32_t, uint32_t *))0x102C8A6Bu)
#define FS_CLOSE  ((int32_t (*)(int32_t))0x102C89EFu)
#define RESULT 0xC25A1E70u
#define REC_W 180u
#define REC_H 120u
#define REC_HDR 64u                                 /* v73: back to 64 (v70..v72: + 256 bytes of AF state) */
#define REC_FRAME (REC_HDR + REC_W * REC_H)
#define REC_FRAMES 150u                             /* 15 s of half-press at 100 ms */

struct context { uint32_t runs, pad; char text[40]; };
static struct { uint8_t *rec; uint32_t frames, sub, ticks, maxus, file_no, fmax, fticks, picks[4], skipped, cycles, blurs; } Z;

static void rec_tick(uint32_t y, uint32_t pitch, uint32_t n, uint32_t us)
{
    if (!Z.rec) return;
    Z.ticks++;
    if (us > Z.maxus) Z.maxus = us;
    if (us > Z.fmax) Z.fmax = us;
    Z.fticks++;
    if (++Z.sub & 3u || Z.frames >= REC_FRAMES || !y || !smp_ok()) return;
    uint8_t *f = Z.rec + 32u + Z.frames * REC_FRAME;
    for (uint32_t r = 0; r < REC_H; r++) {
        uint32_t row = y + r * 4u * pitch, a = row & ~63u, end = (row + 720u + 63u) & ~63u;
        if (RANGE_SERVICE(a, end - a, 2, 2) <= 0) return;
    }
    __asm__ volatile("dsb" ::: "memory");
    for (uint32_t r = 0; r < REC_H; r++) {
        const volatile uint32_t *src = (const volatile uint32_t *)(y + r * 4u * pitch);
        uint8_t *d = f + REC_HDR + r * REC_W;
        for (uint32_t c = 0; c < REC_W; c++) d[c] = (uint8_t)src[c];
    }
    uint32_t *h = (uint32_t *)f;
    h[0] = G.now;
    f[4] = (uint8_t)(n > 9u ? 9u : n);
    for (uint32_t i = 0; i < 9u; i++) f[5 + i] = i < n ? (uint8_t)RD16(UI_ZONES + 2u * i) : 0xFF;
    int16_t *s16 = (int16_t *)(f + 16);
    s16[0] = (int16_t)G.x; s16[1] = (int16_t)G.y;
    f[20] = (uint8_t)G.state; f[21] = (uint8_t)G.good; f[22] = (uint8_t)G.steer; f[23] = (uint8_t)G.cur.t;
    s16 = (int16_t *)(f + 24);
    s16[0] = (int16_t)(G.dbg_score > 32767 ? 32767 : G.dbg_score); s16[1] = (int16_t)(G.second > 32767 ? 32767 : G.second);
    ((uint16_t *)(f + 28))[0] = (uint16_t)(us / 10u > 65535u ? 65535u : us / 10u);
    f[30] = (uint8_t)G.cur.k; f[31] = (uint8_t)RD8(RESULT);
    uint16_t *e = (uint16_t *)(f + 32);
    e[0] = (uint16_t)(G.picks - Z.picks[0]); Z.picks[0] = G.picks;   /* v73: +34..+39 (near / fallback / none) no longer recorded */
    volatile uint32_t *per = imu_period();
    e[4] = (uint16_t)(per ? *per : 0u);
    f[42] = (uint8_t)G.fast; f[43] = (uint8_t)WIN4[0]; f[44] = (uint8_t)WIN4[1];
    f[45] = (uint8_t)(G.skipped - Z.skipped > 255u ? 255u : G.skipped - Z.skipped); Z.skipped = G.skipped;
    e[7] = (uint16_t)G.pick_d; e[8] = (uint16_t)Z.fticks; e[9] = (uint16_t)(Z.fmax / 10u > 65535u ? 65535u : Z.fmax / 10u);
    Z.fticks = 0; Z.fmax = 0;
    e[10] = (uint16_t)(G.cycles - Z.cycles); Z.cycles = G.cycles;      /* v62: AF-C cycles since the last frame */
    e[11] = (uint16_t)(G.blurs - Z.blurs); Z.blurs = G.blurs;          /* v62: motion-blurred matches held */
    /* v73: where the time goes, 100 us units since the last frame: +56 grabbing the live view
     * (cache maintenance and reads), +58 searches in all (grabs within included), +60 the
     * whole-frame searches among them, +62 the number of searches (v70..v72: the AF state) */
    e[12] = (uint16_t)(zus_grab / 100u); e[13] = (uint16_t)(zus_search / 100u);
    e[14] = (uint16_t)(zus_whole / 100u); e[15] = (uint16_t)zn_search;
    zus_grab = zus_search = zus_whole = zn_search = 0;
    Z.frames++;
}

static int shared_clean(const void *p, uint32_t n)
{
    if (!smp_ok() || !n) return 0;
    uint32_t a = (uint32_t)p & ~63u;
    n += (uint32_t)p - a;
    if (RANGE_SERVICE(a, n, 1, 2) <= 0) return 0;
    __asm__ volatile("dsb" ::: "memory");
    return 1;
}

static int save_rec(void)
{
    uint32_t *h = (uint32_t *)Z.rec;
    h[0] = 0x45524641u; h[1] = 0x00314443u;            /* "AFRECD1\0" */
    h[2] = Z.frames; h[3] = REC_FRAME; h[4] = Z.ticks; h[5] = Z.maxus; h[6] = 74u; h[7] = REC_HDR;
    char path[24] = "A:\\Z30\\RC000000.BIN";
    uint32_t sec = (uint32_t)(time_us() >> 20) + Z.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    uint32_t n = 32u + Z.frames * REC_FRAME;
    shared_clean(Z.rec, n);
    int32_t fd = FS_OPEN(path, 0x20);
    int ok = fd >= 0;
    const uint8_t *p = Z.rec;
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
{ char t[10]; int n = 0; do { t[n++] = (char)('0' + v % 10u); v /= 10u; } while (v); while (n) *(*p)++ = t[--n]; }
static uint32_t say(const struct z30_module_api *api, struct context *c, const char *a)
{ char *p = c->text; put_s(&p, a); *p = 0; return api->set_text(c->text); }

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say(api, c, "No IMU hook");
    if (*(const volatile uint16_t *)WIN_SITE == 0xB510u || *(const volatile uint16_t *)ZONE_SITE == 0x4631u ||
        *(const volatile uint16_t *)SEL_SITE == 0xB570u) return say(api, c, "No AF hooks");
    if (G.on) {                                          /* Run 2: stop and save */
        G.on = 0; barrier();
        for (uint32_t spin = 0; G.busy && spin < 50000000u; spin++) barrier();
        *WIN_CELL = 0; *ZONE_CELL = 0; *SEL_CELL = 0; *IMU_HOOK_CELL = 0; barrier();
        window_size(0); fast_ticks(0);
        GROUP_SIZE[0] = 3; GROUP_SIZE[1] = 3;
        int ok = save_rec();
        char *p = c->text;
        put_s(&p, ok ? "Saved F" : "FAIL F"); put_u(&p, Z.frames);
        put_s(&p, " T"); put_u(&p, Z.ticks); put_s(&p, " max"); put_u(&p, Z.maxus / 1000u); put_s(&p, "ms");
        *p = 0;
        Z.frames = Z.ticks = Z.maxus = Z.sub = Z.fticks = Z.fmax = 0;
        return api->set_text(c->text);
    }
    if (*IMU_HOOK_CELL || *WIN_CELL || *ZONE_CELL || *SEL_CELL) return say(api, c, "AF / IMU hook in use");
    if (!G.buf) {
        uint8_t *w = POOL_ALLOC(WORK_BYTES + 64u, 0);
        if (!w) return say(api, c, "No memory");
        memset(w, 0, WORK_BYTES);
        work_area(w);
    }
    if (!Z.rec) {
        Z.rec = POOL_ALLOC(32u + REC_FRAMES * REC_FRAME, 0);
        if (!Z.rec) return say(api, c, "No memory for the recording");
    }
    Z.frames = Z.ticks = Z.maxus = Z.sub = Z.fticks = Z.fmax = 0;
    Z.picks[0] = G.picks; Z.picks[1] = G.pick_near; Z.picks[2] = G.pick_fb; Z.picks[3] = G.pick_none; Z.skipped = G.skipped;
    Z.cycles = G.cycles; Z.blurs = G.blurs;
    G.api = api; G.state = IDLE; G.size = choice(); G.has_prev = 0;
    G.on = 1; barrier();
    *WIN_CELL = (uint32_t)group;
    *ZONE_CELL = (uint32_t)zones;
    *SEL_CELL = (uint32_t)pick;
    barrier();
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say(api, c, "Tracking + rec, Run=save");
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    G.api = api;
    char *p = c->text; put_s(&p, "v74 Run"); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
