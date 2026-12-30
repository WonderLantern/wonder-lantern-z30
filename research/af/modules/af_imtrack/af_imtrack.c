/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF-C image tracker (research SD module, v53, 2026-11-24).
 *
 * v52 on a camera (IT000025 / IT000054 / RC000097): ticks median 4 ms; setting
 * 2 held 5 locks without a loss and the replay of RC000097 held the drawing on
 * a door for 80 frames while the camera's own zones jumped between window
 * bars and curtain; but focus was steered in only 18 of 74 picks (46 with no
 * valid point near the track), thin subjects were lost, green zones showed on
 * the background, and the refresh seemed affected. v53:
 * - the match weights the template's central half 3x (a thin subject under the
 *   camera's first zone counts more than the background around it);
 * - while tracking in setting 2 the track's cell is written to block
 *   +0x7E / +0x80 every tick: the camera centres its next 11 x 9 search window
 *   on it (v39: window +0x92 follows +0x7E), so valid points near the track
 *   are in the window;
 * - the pick scans only the cells within 56 px of the track;
 * - shown zones: in focus (2 of 3 cycles) within one zone of the tracked zone
 *   and connected to it (or to the one nearest it); the tracked zone alone if
 *   none; the stock 3 x 3 group;
 * - no lock snapshots in setting 2 (each was a slow 180 x 120 read).
 *
 * v52:
 *
 * v51 on a camera: setting 2 held every lock (4 locks, 0 losses); offline
 * replay of the recording RC000123 (research/af/replay_aftrack.py) followed the
 * bag, the arch and a hand. User: "only bites a little and gives up easily";
 * keep locking strictly on the camera's first region, a new one after a loss.
 * v52: the tracker works at quarter resolution (K = 4 pixels a sample) with a
 * 20 x 20 template (80 x 80 px, about 1.25 x 2 zones), reach +-12 samples
 * (48 px) a tick; the previous region is searched +-24 samples (step 2) and
 * refined; lost after 8 misses (0.4 s), coasting on the velocity meanwhile.
 * The main point is picked among every valid point of this pick's window
 * inside the tracked box (+-56 px), not only the class list: the stock caller
 * 0x101AAB98 keeps its request in r5 (set at 0x101AABAA, still live at the
 * pick 0x101AAD4A; the afsel wrapper preserves it); request +4 is the point
 * table, whose entry type at +8 + 16 * index is 3 for points the stock scan
 * skips (0x101AAC84). Replay with the same parameters: 65 of 80 frames tracked,
 * no loss.
 *
 * v51:
 *
 * v50 on a camera (IT000040 / IT000111): ticks median 11 ms; focus steered
 * (252 of 549 picks, 207 with no candidate near the track); but 25 losses in
 * 29 locks: mostly a jump of the score within one tick (motion beyond the
 * +-16 px reach), some low-texture templates (threshold 8) and locks taken
 * while moving. v51: reach +-32 px (+-16 samples, step 2, then +-1); threshold
 * 6 + 2/3 contrast; no lock under contrast 12. Preset 3 records the live view
 * for offline tuning: 180 x 120 (every fourth pixel) every second tick in
 * auto-area AF-C half-press, up to 80 frames, with the camera's zones, saved as
 * A:\Z30\RCnnnnnn.BIN ("AFRECD1\0", u32 frames, then per frame 32 bytes
 * {u32 ms, u8 zones, u8 zone[9], pad} and the pixels).
 *
 * v50:
 *
 * v49 on a camera (IT000075 / IT000123): ticks got slower (median 34 ms, max
 * 125..133 ms) although the search does a sixth of v48's work: v49 moved the
 * search window from the module image into the pool, which reads like the
 * uncached frame buffers. v50 keeps it in the module image again (4 KB).
 * Focus was never steered (0 picks): the pick callback now counts every call
 * and why it returned early (header words 16..21, screen F<steered>/<calls>).
 *
 * v49:
 *
 * v48 on a camera (IT000041 / IT000071): the tracker held a target for 2.2 s
 * while the camera panned (track 380 -> 621 px, scores 2..7) and let go when
 * it left the frame, but a tracking tick took 13 ms and a tick with the
 * previous-region search up to 65 ms; switch-back scores of 7..10 missed the
 * 3/4-threshold bar; and focus still followed the camera. v49: every second
 * template sample, +-8 samples; the previous region is searched at quarter
 * resolution (12 x 12, +-48 px) and refined at half resolution, accepted
 * within the normal threshold; preset 2 also steers the main point: at the
 * auto-area AF-C pick (afsel_hook, cell 0xC1832D40) the candidate nearest the
 * track (within 96 x 63 px, about 1.5 zones) is used. Cell -> pixel from the
 * shadow logs (v42 / v44 / v45: stock A pick vs the group centre the stock
 * code derived from it in the same cycle): x = zone centre of half a zone
 * per cell, cell 1 on zone 1 (800 + 248 (x - 1) sensor units); y = 552 + 326
 * * 7/8 (y - 1).
 *
 * User (plan B): track the region the camera focused on in the first frames
 * of a half-press in the live-view image; when it is lost let the camera pick
 * a new region; when the previous region comes back, track it again.
 *
 * Image (v47 on a camera, LG000046): the LCD controller 0x20144000 bank-0 Y
 * address (+0x210, rotating through four DMA buffers in 0xEE.../0xEF...) is
 * the scanned-out 720 x 480 luma, pitch +0x240 (768); reads are fine after an
 * op-2 invalidate of the rows (svc service 0x10035AAC) and cost about 0.8 us
 * a byte, so only a window around the target is read, at half resolution
 * (samples = pixels / 2, 360 x 240).
 *
 * Tracker (IMU tick, 50 ms, auto-area AF-C half-press only):
 * - ACQUIRE: when the camera has shown in-focus zones for 3 ticks, lock: the
 *   template is the 24 x 24-sample patch centred on those zones' centroid
 *   (not when its mean deviation is under 8: too flat to track; retried).
 * - TRACK: search every offset within +-10 samples of the prediction for
 *   the lowest mean-normalised SAD per sample; a score within the threshold
 *   (4 + contrast / 2) moves the track (alpha-beta) and blends 1/8 of the patch
 *   into the template when the score is under half the threshold.
 * - Four failed ticks in a row: lost; the template is kept as the previous
 *   region and the camera's next choice is locked as in ACQUIRE.
 * - With a previous region, every second tick searches +-40 samples around its
 *   last position (step 4, then +-2, +-1); two good matches in a row switch
 *   back to it; the region given up then is forgotten (only a lost region
 *   pulls the track back).
 * Output (preset 2): the AF-C group centre (afwin_hook at 0x101A9F98, cell
 * 0xC1832D30) is the zone under the track, and the zone list (afzone_hook,
 * cell 0xC1832D2C) keeps the zones of a 5 x 5 group around it that touch
 * another one (v45 rule, never empty). Preset 1 runs the tracker without
 * steering. Zones (v31): 9 x 9 over 5568 x 3712, centres 800 + 496 i and
 * 552 + 326 j; the live view is the same frame at 720 x 480.
 * Log: one record a tick, plus a 180 x 120 frame and the template at each lock,
 * re-lock and switch back. Run: 1 shadow, 2 steer, then off; each saves
 * A:\Z30\ITnnnnnn.BIN and shows "S<n> L<locks> X<lost> R<returns> F<main points
 * steered> ms<max>".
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
#define WIN_CELL ((volatile uint32_t *)0xC1832D30u)
#define SEL_CELL ((volatile uint32_t *)0xC1832D40u)
#define SEL_SITE 0x101ACF20u                /* stock: push {r4-r6,lr} = 0xB570 */
#define GRID 0xC21B1200u                    /* 0x101AAB98 cell grid; this call's window at +0xA */
#define BLOCK 0xC21A23C0u
#define ZONE_CELL ((volatile uint32_t *)0xC1832D2Cu)
#define WIN_SITE 0x101D8F54u                /* stock: push {r4,lr} = 0xB510 */
#define ZONE_SITE 0x101AB016u               /* stock: mov r1,r6 = 0x4631 */
#define GROUP_RETURN 0x101A9F9Du
#define GROUP_SIZE ((volatile int16_t *)0xC18851AAu)
#define LCD 0x20144000u
#define HALF 0xC237F680u
#define AREA 0xC237C7F8u
#define AFMODE 0xC237C7F9u
#define UI_COUNT 0xC237D5B0u
#define UI_ZONES 0xC237D5BAu
#define RD8(a) (*(const volatile uint8_t *)(a))
#define RD16(a) (*(const volatile uint16_t *)(a))
#define RD32(a) (*(const volatile uint32_t *)(a))

#define SW 360                              /* sample grid (pixels / 2) */
#define SH 240
#define T 20                                /* template side, samples */
#define K 4                                 /* pixels per sample (quarter resolution) */
#define S 12                                /* tracking search radius, samples (48 px) */
#define WQ 24                               /* re-acquire radius, samples (96 px) */
#define BUF (T + 2 * WQ)                    /* search window side, samples */
enum { IDLE = 0, ACQUIRE = 1, TRACK = 2 };

struct trec {                               /* 24 bytes, kind 1 */
    uint32_t ms;
    uint8_t kind, state;
    uint16_t score, thr;
    uint16_t x, y;                          /* track, pixels */
    uint16_t oscore;                        /* previous-region search score, 0xFFFF none */
    uint8_t zx, zy;                         /* zone under the track (1..9) */
    uint8_t sx, sy;                         /* camera's zone centroid (1..9), 0 none */
    uint16_t us;                            /* tick work */
    uint8_t event, pad;                     /* 1 lock, 2 lost, 3 switch back */
};
struct snap {                               /* 64 bytes, directory entry */
    uint32_t ms, event, x, y, offset, w, h, toffset;
    uint32_t pad[8];
};
_Static_assert(sizeof(struct trec) == 24, "trec");
_Static_assert(sizeof(struct snap) == 64, "snap");
#define SNAPS 16u
#define HDR 128u
#define DIR (HDR)
#define RECS (DIR + SNAPS * 64u)
#define CAP 12000u
#define DATA (RECS + CAP * 24u)
#define SNAPDATA (DATA)
#define POOL_BYTES (SNAPDATA + SNAPS * (180u * 120u + T * T) + 1024u)
#define REC_FRAMES 80u
#define REC_FRAME (32u + 180u * 120u)
#define REC_BYTES (32u + REC_FRAMES * REC_FRAME)

void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }
void *memcpy(void *d, const void *src, uint32_t n)
{ uint8_t *a = d; const uint8_t *b = src; while (n--) *a++ = *b++; return d; }

struct tmpl { uint8_t px[T * T]; int32_t mean, contrast, x, y; };

static struct {
    uint8_t *pool;
    volatile uint32_t on, sel, busy, ms, file_no;
    uint32_t count, nsnap, used;
    uint32_t state, seen, miss, ohits, has_prev, tickno;
    int32_t x, y, vx, vy;                   /* pixels */
    struct tmpl cur, prev;
    uint8_t buf[BUF * BUF];                 /* search window: in the module image (the pool is slow) */
    uint32_t locks, losts, returns, maxus;
    volatile uint32_t picks, steered, pcalls, p_gate, p_state, p_half, p_n, p_none;
    uint8_t *rec;                           /* preset 3: recorded frames */
    uint32_t frames;
    int32_t gzx, gzy;                       /* zone shown (1..9), 0 none */
    uint8_t hist[81];
} G;
struct context { uint32_t runs, pad; char text[48]; };

static int32_t iabs(int32_t v) { return v < 0 ? -v : v; }
static int32_t clampi(int32_t v, int32_t lo, int32_t hi) { return v < lo ? lo : v > hi ? hi : v; }
static int afc_half(void) { return RD32(HALF) && RD8(AFMODE) == 2u && RD8(AREA) == 6u; }

static const uint32_t RAM[4][2] = {
    { 0xC0000000u, 0x0E9E0000u }, { 0xCEA00000u, 0x063CB400u }, { 0xD4E00000u, 0x107E8000u }, { 0xE5600000u, 0x1A2EB400u } };
static int readable(uint32_t a, uint32_t n)
{
    if (!n || n >= 0x01000000u) return 0;
    for (uint32_t i = 0; i < 4u; i++)
        if (a >= RAM[i][0] && (uint64_t)a + n <= (uint64_t)RAM[i][0] + RAM[i][1]) return 1;
    return 0;
}
static int smp_ok(void)
{
    volatile uint32_t *smp = (volatile uint32_t *)0xC2ABC8B8u;
    return smp[0] == 1 && *(volatile uint32_t *)0xC18EB038u == 2 && smp[5] == 3 && smp[1] == 1 &&
           *(volatile uint32_t *)0xC2A1C7F0u == 0x100527A8u;
}

/* Current frame: Y address and pitch, 0 when unusable. */
static uint32_t frame(uint32_t *pitch)
{
    uint32_t size = RD32(LCD + 0x204u), y = RD32(LCD + 0x210u + 4u * ((RD32(LCD + 0x260u) >> 8) & 3u));
    *pitch = RD32(LCD + 0x240u);
    if ((size & 0xFFFFu) != 720u || (size >> 16) != 480u || *pitch < 720u || *pitch > 2048u) return 0;
    if (!readable(y, *pitch * 480u)) return 0;
    return y;
}

/* Read samples [sx0, sx0 + w) x [sy0, sy0 + h) at scale k pixels per sample (2: half, 4: quarter
 * resolution) into G.buf, row pitch w. */
static int grab_k(uint32_t y, uint32_t pitch, int32_t k, int32_t sx0, int32_t sy0, int32_t w, int32_t h)
{
    if (sx0 < 0 || sy0 < 0 || (sx0 + w) * k > 720 || (sy0 + h) * k > 480 || w * h > BUF * BUF) return 0;
    uint32_t first = y + (uint32_t)(sy0 * k) * pitch, span = (uint32_t)((h - 1) * k) * pitch + 720u;
    uint32_t a = first & ~63u;
    if (!smp_ok() || RANGE_SERVICE(a, ((first - a) + span + 63u) & ~63u, 2, 2) <= 0) return 0;
    __asm__ volatile("dsb" ::: "memory");
    for (int32_t r = 0; r < h; r++) {
        const volatile uint8_t *src = (const volatile uint8_t *)(first + (uint32_t)(r * k) * pitch + (uint32_t)(sx0 * k));
        uint8_t *dst = G.buf + r * w;
        for (int32_t c = 0; c < w; c++) dst[c] = src[c * k];
    }
    return 1;
}

/* Mean-normalised SAD per used sample of template tp (tn x tn, pitch tn, every sub-th sample)
 * against G.buf (pitch w) at (ox, oy). */
static int32_t score_at(const uint8_t *tp, int32_t tn, int32_t sub, int32_t w, int32_t ox, int32_t oy)
{
    int32_t sum = 0, tsum = 0, n = 0, lo = tn / 4, hi = tn - tn / 4;
    for (int32_t r = 0; r < tn; r += sub) {
        const uint8_t *p = G.buf + (oy + r) * w + ox; const uint8_t *q = tp + r * tn;
        for (int32_t c = 0; c < tn; c += sub) { sum += p[c]; tsum += q[c]; n++; }
    }
    int32_t d = (sum - tsum) / n, sad = 0, wsum = 0;
    for (int32_t r = 0; r < tn; r += sub) {
        const uint8_t *p = G.buf + (oy + r) * w + ox; const uint8_t *q = tp + r * tn;
        int32_t inr = r >= lo && r < hi;
        for (int32_t c = 0; c < tn; c += sub) {
            int32_t k = inr && c >= lo && c < hi ? 3 : 1;        /* centre weighted 3x */
            sad += k * iabs((int32_t)p[c] - (int32_t)q[c] - d); wsum += k;
        }
    }
    return sad / wsum;
}

/* Search template tp (tn samples at scale k) within rad samples of pixel (cx, cy), every step-th
 * offset, then refine; the best centre in pixels goes to (bx, by). */
static int32_t search_k(uint32_t y, uint32_t pitch, const uint8_t *tp, int32_t tn, int32_t sub, int32_t k,
                        int32_t cx, int32_t cy, int32_t rad, int32_t step, int32_t *bx, int32_t *by)
{
    int32_t gw = 720 / k, gh = 480 / k;
    int32_t scx = clampi(cx / k, tn / 2 + rad, gw - tn / 2 - rad), scy = clampi(cy / k, tn / 2 + rad, gh - tn / 2 - rad);
    int32_t x0 = scx - tn / 2 - rad, y0 = scy - tn / 2 - rad, w = tn + 2 * rad;
    if (!grab_k(y, pitch, k, x0, y0, w, w)) return 0x7FFF;
    int32_t best = 0x7FFFFFFF, ox = rad, oy = rad;
    for (int32_t dy = 0; dy <= 2 * rad; dy += step)
        for (int32_t dx = 0; dx <= 2 * rad; dx += step) {
            int32_t s = score_at(tp, tn, sub, w, dx, dy);
            if (s < best) { best = s; ox = dx; oy = dy; }
        }
    for (int32_t st = step / 2; st >= 1; st /= 2) {
        int32_t cx2 = ox, cy2 = oy;
        for (int32_t dy = -st; dy <= st; dy += st)
            for (int32_t dx = -st; dx <= st; dx += st) {
                int32_t nx = cx2 + dx, ny = cy2 + dy;
                if (nx < 0 || ny < 0 || nx > 2 * rad || ny > 2 * rad) continue;
                int32_t s = score_at(tp, tn, sub, w, nx, ny);
                if (s < best) { best = s; ox = nx; oy = ny; }
            }
    }
    *bx = (x0 + ox + tn / 2) * k; *by = (y0 + oy + tn / 2) * k;
    return best;
}

/* Tracking: half resolution, every second template sample. */
static int32_t search(uint32_t y, uint32_t pitch, const struct tmpl *t, int32_t cx, int32_t cy, int32_t rad, int32_t step,
                      int32_t *bx, int32_t *by)
{ return search_k(y, pitch, t->px, T, 2, K, cx, cy, rad, step, bx, by); }

/* Re-acquire: quarter resolution over a wide area, then refine at half resolution. */
static int32_t search_wide(uint32_t y, uint32_t pitch, const struct tmpl *t, int32_t cx, int32_t cy, int32_t *bx, int32_t *by)
{
    int32_t qx, qy;
    if (search_k(y, pitch, t->px, T, 2, K, cx, cy, WQ, 2, &qx, &qy) >= 0x7FFF) return 0x7FFF;
    return search_k(y, pitch, t->px, T, 2, K, qx, qy, 2, 1, bx, by);
}

/* Template around pixel (cx, cy). */
static int take(uint32_t y, uint32_t pitch, struct tmpl *t, int32_t cx, int32_t cy)
{
    int32_t sx = clampi(cx / K - T / 2, 0, 720 / K - T), sy = clampi(cy / K - T / 2, 0, 480 / K - T);
    if (!grab_k(y, pitch, K, sx, sy, T, T)) return 0;
    int32_t sum = 0;
    for (int32_t i = 0; i < T * T; i++) { t->px[i] = G.buf[i]; sum += G.buf[i]; }
    t->mean = sum / (T * T);
    int32_t dev = 0;
    for (int32_t i = 0; i < T * T; i++) dev += iabs((int32_t)t->px[i] - t->mean);
    t->contrast = dev / (T * T);
    t->x = (sx + T / 2) * K; t->y = (sy + T / 2) * K;
    return 1;
}
static int32_t thr(const struct tmpl *t) { return 6 + t->contrast * 2 / 3; }

static int32_t cell_of_x(int32_t px);
static int32_t cell_of_y(int32_t py);

/* Zone geometry (v31): pixel <-> zone 1..9. */
static int32_t zone_x(int32_t px) { return clampi((px * 5568 / 720 - 800 + 248) / 496, 0, 8) + 1; }
static int32_t zone_y(int32_t py) { return clampi((py * 3712 / 480 - 552 + 163) / 326, 0, 8) + 1; }
static int32_t px_of_zone_x(int32_t i0) { return (800 + 496 * i0) * 720 / 5568; }
static int32_t py_of_zone_y(int32_t j0) { return (552 + 326 * j0) * 480 / 3712; }

/* 180 x 120: every fourth pixel of the frame, rows invalidated first. */
static int quarter(uint32_t y, uint32_t pitch, uint8_t *out)
{
    for (uint32_t part = 0; part < 4u; part++) {       /* 4 stripes of 30 rows */
        uint32_t first = y + part * 120u * pitch, a = first & ~63u;
        if (!smp_ok() || RANGE_SERVICE(a, ((first - a) + 120u * pitch + 63u) & ~63u, 2, 2) <= 0) return 0;
        __asm__ volatile("dsb" ::: "memory");
        for (uint32_t r = 0; r < 30u; r++) {
            const volatile uint8_t *src = (const volatile uint8_t *)(first + r * 4u * pitch);
            for (uint32_t c = 0; c < 180u; c++) out[(part * 30u + r) * 180u + c] = src[c * 4u];
        }
    }
    return 1;
}

static void snapshot(uint32_t y, uint32_t pitch, uint32_t event)
{
    if (G.nsnap >= SNAPS || G.used + 180u * 120u + T * T > POOL_BYTES) return;
    struct snap *d = (struct snap *)(G.pool + DIR) + G.nsnap;
    memset(d, 0, sizeof *d);
    d->ms = G.ms; d->event = event; d->x = (uint32_t)G.x; d->y = (uint32_t)G.y; d->w = 180; d->h = 120;
    if (!quarter(y, pitch, G.pool + G.used)) return;
    d->offset = G.used; G.used += 180u * 120u;
    for (uint32_t i = 0; i < T * T; i++) G.pool[G.used + i] = G.cur.px[i];
    d->toffset = G.used; G.used += T * T;
    G.nsnap++;
}

#define MIN_CONTRAST 12

static int lock_on(uint32_t y, uint32_t pitch, int32_t cx, int32_t cy, uint32_t event)
{
    struct tmpl t;
    if (!take(y, pitch, &t, cx, cy) || t.contrast < MIN_CONTRAST) return 0;   /* too flat to track */
    G.cur = t;
    G.x = G.cur.x; G.y = G.cur.y; G.vx = G.vy = 0; G.miss = 0; G.state = TRACK; G.locks++;
    if (G.sel != 1u) snapshot(y, pitch, event);           /* setting 2: no slow snapshot */
    return 1;
}

static void log_tick(int32_t score, int32_t th, int32_t oscore, int32_t szx, int32_t szy, uint32_t us, uint32_t event)
{
    if (!G.pool || G.count >= CAP) return;
    struct trec *q = (struct trec *)(G.pool + RECS) + G.count++;
    q->ms = G.ms; q->kind = 1; q->state = (uint8_t)G.state;
    q->score = (uint16_t)clampi(score, 0, 0xFFFF); q->thr = (uint16_t)clampi(th, 0, 0xFFFF);
    q->x = (uint16_t)clampi(G.x, 0, 0xFFFF); q->y = (uint16_t)clampi(G.y, 0, 0xFFFF);
    q->oscore = (uint16_t)clampi(oscore, 0, 0xFFFF);
    q->zx = (uint8_t)(G.state == TRACK ? zone_x(G.x) : 0); q->zy = (uint8_t)(G.state == TRACK ? zone_y(G.y) : 0);
    q->sx = (uint8_t)szx; q->sy = (uint8_t)szy; q->us = (uint16_t)clampi((int32_t)us, 0, 0xFFFF);
    q->event = (uint8_t)event; q->pad = 0;
}

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    G.ms += 50u; G.tickno++;
    {
        int afc = RD8(AFMODE) == 2u && RD8(AREA) == 6u;
        int16_t w = 3;                                  /* v53: stock group size */
        (void)afc;
        if (GROUP_SIZE[0] != w || GROUP_SIZE[1] != w) { GROUP_SIZE[0] = w; GROUP_SIZE[1] = w; }
    }
    if (G.sel == 2u) {                                  /* preset 3: record */
        if (afc_half() && G.rec && G.frames < REC_FRAMES && (G.tickno & 1u)) {
            uint32_t pitch, y = frame(&pitch);
            uint8_t *f = G.rec + 32u + G.frames * REC_FRAME;
            if (y && quarter(y, pitch, f + 32u)) {
                uint32_t n = RD32(UI_COUNT);
                *(uint32_t *)f = G.ms; f[4] = (uint8_t)(n > 9u ? 9u : n);
                for (uint32_t i = 0; i < 9u; i++) f[5 + i] = i < n ? (uint8_t)RD16(UI_ZONES + 2u * i) : 0xFFu;
                G.frames++;
            }
        }
        barrier(); G.busy = 0; return;
    }
    if (!afc_half()) {
        if (G.state != IDLE) { G.state = IDLE; G.has_prev = 0; G.seen = 0; G.gzx = G.gzy = 0; memset(G.hist, 0, sizeof G.hist); }
        barrier(); G.busy = 0; return;
    }
    uint64_t t0 = time_us();
    uint32_t pitch, y = frame(&pitch);
    int32_t szx = 0, szy = 0;                           /* the camera's zones: centroid */
    uint32_t n = RD32(UI_COUNT);
    if (n && n <= 81u) {
        int32_t sx = 0, sy = 0;
        for (uint32_t i = 0; i < n; i++) { uint32_t z = RD16(UI_ZONES + 2u * i); sx += (int32_t)(z % 9u); sy += (int32_t)(z / 9u); }
        szx = sx * 2 / (int32_t)n; szy = sy * 2 / (int32_t)n;   /* doubled zone index (0..16) */
    }
    int32_t score = 0xFFFF, th = 0, oscore = 0xFFFF;
    uint32_t event = 0;
    if (G.state == IDLE) { G.state = ACQUIRE; G.seen = 0; }
    if (y && G.state == ACQUIRE) {
        G.seen = n ? G.seen + 1 : 0;
        if (G.seen >= 3u) {
            int32_t cx = (px_of_zone_x(0) * 2 + (px_of_zone_x(1) - px_of_zone_x(0)) * szx) / 2;
            int32_t cy = (py_of_zone_y(0) * 2 + (py_of_zone_y(1) - py_of_zone_y(0)) * szy) / 2;
            if (lock_on(y, pitch, cx, cy, 1)) event = 1;
        }
    } else if (y && G.state == TRACK) {
        int32_t bx, by;
        score = search(y, pitch, &G.cur, G.x + G.vx, G.y + G.vy, S, 2, &bx, &by);
        th = thr(&G.cur);
        if (score <= th) {
            int32_t rx = bx - (G.x + G.vx), ry = by - (G.y + G.vy);
            G.x = G.x + G.vx + rx / 2; G.y = G.y + G.vy + ry / 2;
            G.vx = clampi(G.vx + rx / 4, -24, 24); G.vy = clampi(G.vy + ry / 4, -24, 24);
            G.x = clampi(G.x, T * K / 2, 720 - T * K / 2); G.y = clampi(G.y, T * K / 2, 480 - T * K / 2);
            G.miss = 0;
            if (score * 2 <= th) {                       /* adapt slowly while the match is good */
                int32_t sx0 = clampi(bx / K - T / 2, 0, 720 / K - T), sy0 = clampi(by / K - T / 2, 0, 480 / K - T);
                if (grab_k(y, pitch, K, sx0, sy0, T, T)) {
                    int32_t sum = 0;
                    for (int32_t i = 0; i < T * T; i++) {
                        int32_t v = G.cur.px[i] + ((int32_t)G.buf[i] - G.cur.px[i]) / 8;
                        G.cur.px[i] = (uint8_t)v; sum += v;
                    }
                    G.cur.mean = sum / (T * T);
                }
            }
        } else if (++G.miss < 8u) {                     /* coast on the velocity */
            G.x = clampi(G.x + G.vx, T * K / 2, 720 - T * K / 2); G.y = clampi(G.y + G.vy, T * K / 2, 480 - T * K / 2);
        } else {
            G.prev = G.cur; G.prev.x = G.x; G.prev.y = G.y; G.has_prev = 1; G.ohits = 0;
            G.state = ACQUIRE; G.seen = 0; G.losts++; event = 2;
        }
    }
    if (y && G.has_prev && (G.tickno & 1u)) {           /* look for the previous region */
        int32_t bx, by;
        oscore = search_wide(y, pitch, &G.prev, G.prev.x, G.prev.y, &bx, &by);
        if (oscore <= thr(&G.prev)) {
            if (++G.ohits >= 2u) {
                /* Only a region that was lost pulls the track back; the one given up now is forgotten. */
                G.cur = G.prev; G.x = bx; G.y = by; G.vx = G.vy = 0; G.miss = 0; G.state = TRACK;
                G.has_prev = 0;
                G.ohits = 0; G.returns++; event = 3;
                if (G.sel != 1u) snapshot(y, pitch, 3);
            }
        } else G.ohits = 0;
    }
    if (G.state == TRACK) { G.gzx = zone_x(G.x); G.gzy = zone_y(G.y); } else { G.gzx = G.gzy = 0; }
    if (G.sel == 1u && G.state == TRACK) {             /* centre the camera's next search window on the track */
        *(volatile int16_t *)(BLOCK + 0x7Eu) = (int16_t)cell_of_x(G.x);
        *(volatile int16_t *)(BLOCK + 0x80u) = (int16_t)cell_of_y(G.y);
    }
    uint32_t us = (uint32_t)(time_us() - t0);
    if (us > G.maxus) G.maxus = us;
    log_tick(score, th, oscore, szx ? szx / 2 + 1 : 0, szy ? szy / 2 + 1 : 0, us, event);
    barrier(); G.busy = 0;
}

/* Cell -> pixel (see the top). */
static int32_t cell_px(int32_t cx) { return (800 + 248 * (cx - 1)) * 720 / 5568; }
static int32_t cell_py(int32_t cy) { return (552 + 326 * 7 * (cy - 1) / 8) * 480 / 3712; }

static int32_t cell_of_x(int32_t px) { return clampi((px * 5568 / 720 - 800 + 124 + 248 * 4) / 248 - 4 + 1, 0, 24); }
static int32_t cell_of_y(int32_t py) { return clampi(((py * 3712 / 480 - 552) * 8 / 7 + 163 + 326 * 4) / 326 - 4 + 1, 0, 10); }

/* Main-point pick (preset 2, while tracking): the valid point of this pick's
 * window nearest the track, inside the tracked box. req is the stock caller's
 * request (its r5): +4 point table, entry type at +8 + 16 * index (3: skipped
 * by the stock scan). */
static const uint32_t RAMRANGE_LO = 0xC0000000u;
__attribute__((noinline, used)) uint32_t pick_c(uint32_t picked, const uint8_t *list, uint32_t req)
{
    G.pcalls++;
    if (!G.on || G.sel != 1u) { G.p_gate++; return picked; }
    if (G.state != TRACK) { G.p_state++; return picked; }
    if (!afc_half()) { G.p_half++; return picked; }
    uint32_t n = *(const uint16_t *)list;
    if (n == 0u || n > 96u || !readable(req, 0x20u)) { G.p_n++; return picked; }
    uint32_t table = RD32(req + 4u);
    if (table < RAMRANGE_LO || !readable(table, 16u)) { G.p_n++; return picked; }
    int32_t x0 = (int16_t)RD16(GRID + 0xA), y0 = (int16_t)RD16(GRID + 0xC), x1 = (int16_t)RD16(GRID + 0xE), y1 = (int16_t)RD16(GRID + 0x10);
    x0 = clampi(x0, 0, 24); y0 = clampi(y0, 0, 10); x1 = clampi(x1, 0, 24); y1 = clampi(y1, 0, 10);
    int32_t tx = G.x, ty = G.y, best = 0x7FFFFFFF, result = -1;
    {                                                       /* only the cells near the track */
        int32_t a0 = cell_of_x(tx - 56), a1 = cell_of_x(tx + 56), b0 = cell_of_y(ty - 56), b1 = cell_of_y(ty + 56);
        if (a0 > x0) x0 = a0;
        if (a1 < x1) x1 = a1;
        if (b0 > y0) y0 = b0;
        if (b1 < y1) y1 = b1;
    }
    G.picks++;
    for (int32_t cy = y0; cy <= y1; cy++)
        for (int32_t cx = x0; cx <= x1; cx++) {
            uint32_t idx = RD16(GRID + 0x14u + (uint32_t)cy * 500u + (uint32_t)cx * 20u);
            if (idx >= 0x400u) continue;                        /* 0xFFFF: no point */
            int32_t dx = iabs(cell_px(cx) - tx), dy = iabs(cell_py(cy) - ty);
            if (dx > 56 || dy > 56) continue;
            if (!readable(table + 16u * idx + 8u, 4u) || RD32(table + 16u * idx + 8u) == 3u) continue;
            int32_t d = dx * 2 + dy * 3;                        /* zones are about 64 x 42 px */
            if (d < best) { best = d; result = (int32_t)idx; }
        }
    if (result < 0) { G.p_none++; return picked; }          /* nothing near the track: the camera's pick */
    if ((uint32_t)result != picked) G.steered++;
    return (uint32_t)result;
}

/* afsel_hook entry: r0 picked, r1 list, r5 = 0x101AAB98's request. */
__attribute__((naked, used)) static uint32_t pick(__attribute__((unused)) uint32_t picked,
                                                 __attribute__((unused)) const uint8_t *list)
{
    __asm__ volatile("mov r2, r5\n\tb pick_c\n");
}

/* AF-C group: centre on the tracked zone (preset 2). */
static void group(uint32_t lr, int16_t *centre, const int16_t *size, int16_t *out)
{
    (void)size; (void)out;
    if (!G.on || G.sel != 1u || lr != GROUP_RETURN || !afc_half() || !G.gzx) return;
    centre[0] = (int16_t)G.gzx; centre[1] = (int16_t)G.gzy;
}

/* Zone list: v45 rule around the tracked zone, never empty (preset 2). */
static void zones(uint8_t *block)
{
    if (!G.on || G.sel != 1u || !afc_half() || !G.gzx) return;
    volatile uint16_t *L = (volatile uint16_t *)(block + 0xBC);
    uint32_t n = L[0];
    if (n > 81u) return;
    uint8_t occ[81], show[81], keep[81], stack[81];
    for (uint32_t i = 0; i < 81u; i++) occ[i] = keep[i] = 0;
    for (uint32_t i = 1; i <= n; i++) { uint32_t z = L[i]; if (z < 81u) occ[z] = 1; }
    int32_t cx = G.gzx - 1, cy = G.gzy - 1;
    uint32_t centre = (uint32_t)(cy * 9 + cx);
    int32_t seed = -1, bestd = 100;
    for (uint32_t z = 0; z < 81u; z++) {
        G.hist[z] = (uint8_t)(((G.hist[z] << 1) | occ[z]) & 7u);
        uint32_t h = G.hist[z], votes = (h & 1u) + ((h >> 1) & 1u) + ((h >> 2) & 1u);
        int32_t dx = iabs((int32_t)(z % 9u) - cx), dy = iabs((int32_t)(z / 9u) - cy);
        show[z] = votes >= 2u && dx <= 1 && dy <= 1;           /* within one zone of the track */
        if (show[z] && dx + dy < bestd) { bestd = dx + dy; seed = (int32_t)z; }
    }
    uint32_t nout = 0;
    if (seed < 0) {                                         /* nothing in focus there: the tracked zone */
        stack[0] = (uint8_t)centre; nout = 1;
    } else {                                                /* the connected zones around it */
        uint32_t sp = 0;
        keep[seed] = 1; stack[sp++] = (uint8_t)seed;
        while (sp) {
            uint32_t z = stack[--sp], x = z % 9u, y = z / 9u;
            uint32_t nb[4] = { x > 0 ? z - 1 : 81u, x < 8 ? z + 1 : 81u, y > 0 ? z - 9 : 81u, y < 8 ? z + 9 : 81u };
            for (int k = 0; k < 4; k++)
                if (nb[k] < 81u && show[nb[k]] && !keep[nb[k]]) { keep[nb[k]] = 1; stack[sp++] = (uint8_t)nb[k]; }
        }
        stack[nout++] = (uint8_t)seed;
        for (uint32_t z = 0; z < 81u; z++) if (keep[z] && z != (uint32_t)seed) stack[nout++] = (uint8_t)z;
    }
    for (uint32_t i = 0; i < nout; i++) L[1 + i] = stack[i];
    L[0] = (uint16_t)nout;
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

static int save(uint32_t preset)
{
    uint32_t *h = (uint32_t *)G.pool;
    h[0] = 0x54494641u; h[1] = 0x00314B52u;            /* "AFITRK1\0" */
    h[2] = G.used; h[3] = preset; h[4] = G.count; h[5] = G.nsnap; h[6] = G.locks; h[7] = G.losts;
    h[8] = G.returns; h[9] = G.maxus; h[10] = RECS; h[11] = DIR; h[12] = G.picks; h[13] = G.steered;
    h[14] = T; h[15] = K;
    h[16] = G.pcalls; h[17] = G.p_gate; h[18] = G.p_state; h[19] = G.p_half; h[20] = G.p_n; h[21] = G.p_none;
    for (uint32_t i = 22; i < HDR / 4u; i++) h[i] = 0;
    char path[24] = "A:\\Z30\\IT000000.BIN";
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

static int save_rec(void)
{
    uint32_t *h = (uint32_t *)G.rec;
    h[0] = 0x45524641u; h[1] = 0x00314443u;            /* "AFRECD1\0" */
    h[2] = G.frames; h[3] = REC_FRAME; for (uint32_t i = 4; i < 8u; i++) h[i] = 0;
    char path[24] = "A:\\Z30\\RC000000.BIN";
    uint32_t sec = (uint32_t)(time_us() / 1000000u) + G.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    uint32_t n = 32u + G.frames * REC_FRAME;
    shared_clean(G.rec, n);
    int32_t fd = FS_OPEN(path, 0x20);
    int ok = fd >= 0;
    const uint8_t *p = G.rec;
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

static void reset_session(void)
{
    G.count = G.nsnap = 0; G.used = SNAPDATA; G.state = IDLE; G.has_prev = 0; G.seen = 0; G.miss = 0;
    G.locks = G.losts = G.returns = G.maxus = 0; G.ms = 0; G.gzx = G.gzy = 0; G.picks = G.steered = 0;
    G.pcalls = G.p_gate = G.p_state = G.p_half = G.p_n = G.p_none = 0;
    memset(G.hist, 0, sizeof G.hist);
    memset(G.pool, 0, DATA);
}

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say(api, c, "No IMU hook: flash research EG");
    if (*(const volatile uint16_t *)WIN_SITE == 0xB510u) return say(api, c, "No group hook: flash v44 EG");
    if (*(const volatile uint16_t *)ZONE_SITE == 0x4631u) return say(api, c, "No zone hook: flash v44 EG");
    if (*IMU_HOOK_CELL && *IMU_HOOK_CELL != (uint32_t)tick) return say(api, c, "IMU hook in use");
    if (*WIN_CELL && *WIN_CELL != (uint32_t)group) return say(api, c, "Group hook in use");
    if (*(const volatile uint16_t *)SEL_SITE == 0xB570u) return say(api, c, "No pick hook: flash v44 EG");
    if (*SEL_CELL && *SEL_CELL != (uint32_t)pick) return say(api, c, "Pick hook in use");
    if (*ZONE_CELL && *ZONE_CELL != (uint32_t)zones) return say(api, c, "Zone hook in use");
    if (GROUP_SIZE[0] < 1 || GROUP_SIZE[0] > 9) return say(api, c, "Unexpected group size");
    if (!G.pool) {
        G.pool = POOL_ALLOC(POOL_BYTES, 0);
        if (!G.pool) return say(api, c, "No memory");
    }
    if (G.on) {
        G.on = 0; barrier();
        for (uint32_t spin = 0; G.busy && spin < 50000000u; spin++) barrier();
        if (G.sel == 2u) {                               /* end of recording */
            int ok = G.rec && save_rec();
            *WIN_CELL = 0; *ZONE_CELL = 0; *SEL_CELL = 0; *IMU_HOOK_CELL = 0; barrier();
            GROUP_SIZE[0] = 3; GROUP_SIZE[1] = 3;
            uint32_t frames = G.frames;
            G.sel = 0;
            char *p = c->text;
            put_s(&p, ok ? "S3 frames " : "FAIL S3 frames "); put_u(&p, frames); put_s(&p, " off"); *p = 0;
            return api->set_text(c->text);
        }
        int ok = save(G.sel);
        uint32_t locks = G.locks, losts = G.losts, returns = G.returns, maxus = G.maxus, steered = G.steered, pcalls = G.pcalls;
        G.sel++;
        char *p = c->text;
        put_s(&p, ok ? "S" : "FAIL S"); put_u(&p, G.sel); put_s(&p, " L"); put_u(&p, locks);
        put_s(&p, " X"); put_u(&p, losts); put_s(&p, " R"); put_u(&p, returns);
        put_s(&p, " F"); put_u(&p, steered); put_s(&p, "/"); put_u(&p, pcalls);
        put_s(&p, " ms"); put_u(&p, maxus / 1000u);
        *p = 0;
        if (G.sel == 2u) {                               /* next: record */
            if (!G.rec) G.rec = POOL_ALLOC(REC_BYTES, 0);
            G.frames = 0;
            if (!G.rec) { put_s(&p, " norec"); *p = 0; }
        }
        reset_session();
        G.on = 1; barrier();
        return api->set_text(c->text);
    }
    G.sel = 0;
    reset_session();
    G.on = 1; barrier();
    *WIN_CELL = (uint32_t)group;
    *ZONE_CELL = (uint32_t)zones;
    *SEL_CELL = (uint32_t)pick;
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say(api, c, "1/2 Track (shadow), Run=next");
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, "Image tracker ready, Run=start"); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
