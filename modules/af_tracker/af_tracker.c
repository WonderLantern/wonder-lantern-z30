/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF-C tracker, product build (built into the EG with the photo shooting menu item
 * "AF-C tracking": OFF / 3x3 / 5x3 / 7x5, 2026-11-24; v54..v56 2026-11-27).
 *
 * v58 (2026-11-28, docs/af-tracker.md; from the camera recording RC000069 of the v57
 * research ZMOD): samples average their block (no aliasing at 8 px); a time budget per
 * tick for the optional stages and a 16 px first pass of the whole-frame search (the
 * camera measured 5..60 ms ticks, up to 386 ms); a pick with no valid point near the track
 * takes the window's valid point nearest it instead of the camera's (the camera focused on
 * a nearer object below the tracked one); a search window of about the subject's size.
 * v56 (2026-11-27, docs/af-tracker.md):the template size follows the in-focus zones
 * shown at the half-press (80..192 px); ties go to the place nearest the prediction and
 * an ambiguous match teaches no speed (no hopping along a blurred / repeating texture);
 * on a miss the whole frame is searched and a far match taken only when unique (fast
 * moves); a blurred subject where predicted is held; 0.6 s hold, 0.6 s relock near the
 * lost spot; row prefix sums, early-out scores and a downhill fine step: a tracking
 * tick costs about a third of v55's. Work buffers in the loader's block.
 * v55: 25 ms IMU ticks while a half-press is tracked; sub-pixel refinement; the
 * template as locked kept as an anchor for drift recovery; on a miss the template
 * rescaled by +-12 % (re-taken only when the size change itself made the match).
 *
 * Photo, auto-area AF-C half-press: image tracker + zone group size.
 * Movie, auto-area AF-F: the zone group size only (no tracker, 2026-11-27).
 *
 * The algorithm started as the research module research/af/modules/af_imtrack
 * (v53, docs/af-tracking-research.md v46..v53). v54 (docs/af-tracker.md):
 * - lock: after the camera has shown in-focus zones for 2 ticks, the most
 *   distinctive 20 x 20 quarter-resolution patch (80 x 80 px of the 720 x 480
 *   live view) among the zones' centroid and the zones themselves. A patch is
 *   only taken when it has contrast and a 12 px shift of it scores clearly worse
 *   than the patch itself (flat areas and smooth, defocused gradients are refused):
 *   no lock means stock AF until a lock succeeds;
 * - track: coarse search at eighth resolution within +-96 px of the prediction
 *   (+-192 px on a miss), refined at quarter resolution; samples average four
 *   pixels; ties stay at the prediction (v53 took the first, top-left, offset,
 *   so a flat view ran the track into the top-left corner); a match is accepted
 *   only when it beats a flat patch by a margin and the matched patch still has
 *   contrast; the position follows the match directly;
 * - a miss stops all steering at once (stock AF) and the track holds still (no
 *   coasting); after 6 misses (0.3 s) it is lost: the camera's next zones are
 *   locked, the lost patch is searched for every fourth tick and switched back to;
 * - steer, only while the last match was good: the camera's search window centre
 *   (block +0x7E/+0x80) on the track's cell; the main-point pick (afsel_hook) to
 *   the candidate of the chosen class nearest the track, else the nearest valid
 *   point, within 56 px; when that pick was steered, the AF-C group centre
 *   (afwin_hook at 0x101A9F98) on the zone of the point actually picked and the
 *   shown zones (afzone_hook) trimmed to the in-focus zones connected to it. A
 *   pick left to the camera leaves the group and the zones stock, so the green
 *   zones always show where the camera focuses and only zones it reports in focus.
 * Size (menu): group w x h zones; OFF = stock behaviour. The choice is read through
 * api->get_property(AFTRK_KEY) at the start of each half-press (photo) and every
 * 16th tick (movie AF-F, no half-press).
 *
 * Started by the built-in loader (features/photo/af_tracker.py) from the IMU hook at
 * the first auto-area AF-C half-press (or auto-area AF-F) with the menu not OFF;
 * the run handler arms the four hook cells (the IMU tick has its own cell, TRK_CELL).
 */
#include "z30_research.h"

typedef int32_t (*range_fn)(uint32_t addr, uint32_t len, uint32_t op, uint32_t scope);
#define RANGE_SERVICE ((range_fn)0x10035AACu)
#define TRK_CELL ((volatile uint32_t *)0xC1832D28u)
#define WIN_CELL ((volatile uint32_t *)0xC1832D30u)
#define ZONE_CELL ((volatile uint32_t *)0xC1832D2Cu)
#define SEL_CELL ((volatile uint32_t *)0xC1832D40u)
#define GRID 0xC21B1200u
#define BLOCK 0xC21A23C0u
#define GROUP_RETURN 0x101A9F9Du
#define GROUP_SIZE ((volatile int16_t *)0xC18851AAu)
#define LCD 0x20144000u
#define HALF 0xC237F680u
#define AREA 0xC237C7F8u
#define AFMODE 0xC237C7F9u
#define UI_COUNT 0xC237D5B0u
#define UI_ZONES 0xC237D5BAu
#define AFTRK_KEY 0x4146544Bu               /* "AFTK": the menu choice, 0 OFF, 1 3x3, 2 5x3, 3 7x5 */
#define RD8(a) (*(const volatile uint8_t *)(a))
#define RD16(a) (*(const volatile uint16_t *)(a))
#define RD32(a) (*(const volatile uint32_t *)(a))

#ifndef TMIN
#define TMIN 16                             /* template side in samples: 16..24 at 4 px, 12..24 at 8 px (64..192 px; v56 80, v57 64) */
#endif
#define TMAX 24                             /* v58: also in the research ZMOD (prev / tmp in the work area) */
#define TCMAX TMAX                          /* coarse (8 px) template side: t / 2 at 4 px, t at 8 px */
#define RF 3                                /* fine refinement radius, samples */
#ifndef COARSE_SP
#define COARSE_SP 1                         /* 2: coarse scans score a checkerboard half (cheaper; lost on the 2x replays) */
#endif
#ifndef CLIMB
#define CLIMB 1                             /* fine: downhill over 3 x 3 neighbours (0: all 7 x 7) */
#endif
#ifndef RNEAR
#define RNEAR 96                            /* coarse search radius around the prediction, px (+ the speed) */
#endif
#define RWIDE 192                           /* around the last position after a miss, px */
#define MIN_CONTRAST 10
#define HOLD_MS 600u                        /* misses this long before the track is lost (v55: 0.3 s) */
#define RELOCK_MS 600u                      /* after a loss, only zones near the lost spot for 0.6 s */
#define RELOCK_PX 160
#define BLUR_SPEED 4                        /* v69: px a tick; low light (slow shutter) smears even slow moves (v62: 16) */
#define STALE_MS 500u                       /* v68: the last press's zones ignored this long */
#define IMU_ROOT 0xC1807DDCu                /* stock IMU task: period at [[root+4]+0x1A8]+0x20 (gyro_evr.c) */
#define FAST_PERIOD 25u                     /* ms: the first IMU period while tracking (stock 50) */
#define TICK_TARGET_MS 33u                  /* v62: a tick every 33 ms (30 a second, the user: the CPU left to AF): period = 33 - work */
#define PERIOD_MIN 6u
#define VMAX 128
#define NEAR_PX 56
#define WIN4 ((volatile int16_t *)0xC18852E4u)  /* AF search window size (cells), table entry 4 (af_tune) */
#define WORK_OFF 128u                       /* work area: the loader's block, 128 bytes after the context */
#define IMG_BYTES 5400u                     /* 90 x 60 coarse samples (8 px) */
#define RP_MAX 5520u                        /* row prefix sums (uint16), (w + 1) x h */
#define SC_MAX 4800u                        /* coarse scores (int16) */
#define TMPL_BYTES 1172u                    /* sizeof(struct tmpl) (asserted below) */
/* v58: + the lost patch and the scratch template (prev, tmp; 2.3 KB out of the 16 KB payload) */
#define WORK_BYTES (IMG_BYTES + 2u * RP_MAX + 2u * SC_MAX + 2u * TMPL_BYTES)  /* 28384: the loader allocates and zeroes it */
_Static_assert(WORK_BYTES <= 28384u, "features/photo/af_tracker.py WORK_BYTES");
enum { IDLE, ACQUIRE, TRACK };
#define PREV (*G.prevp)
#define TMP (*G.tmpp)
enum { AF_C = 2, AF_F = 4, AUTO_AREA = 6 };

void *memset(void *d, int v, uint32_t n)
{ uint8_t *p = d; while (n--) *p++ = (uint8_t)v; return d; }
void *memcpy(void *d, const void *src, uint32_t n)
{ uint8_t *a = d; const uint8_t *b = src; while (n--) *a++ = *b++; return d; }

/* A template: t x t samples of k px (k 4 or 8), and the same at 8 px (pc). */
struct tmpl { uint8_t px[TMAX * TMAX]; uint8_t pc[TCMAX * TCMAX]; int32_t contrast, x, y, t, k; };
_Static_assert(sizeof(struct tmpl) == TMPL_BYTES, "TMPL_BYTES");

static const uint8_t SIZE_W[4] = { 3, 3, 5, 7 }, SIZE_H[4] = { 3, 3, 3, 5 };

static struct {
    const struct z30_module_api *api;
    volatile uint32_t on, busy;
    uint32_t size;                          /* menu choice at this half-press, 0 = OFF */
    uint32_t state, seen, miss, ohits, has_prev, tickno;
    int32_t x, y, vx, vy, fine;
    volatile uint32_t good;                 /* the last tick matched: steering allowed */
    volatile uint32_t steer;                /* the last pick was steered */
    volatile int32_t pzx, pzy;              /* zone (1..9) of the point that pick returned */
    uint32_t per_orig, fast;                /* stock IMU period while we shortened it */
    volatile uint32_t *per_at;
    uint32_t retakes, recovers;             /* scale re-takes, anchor recoveries (tests) */
    struct tmpl cur, anchor;                /* anchor: the template as locked (drift recovery) */
    struct tmpl *prevp, *tmpp;              /* v58: the lost patch, scratch (work area) */
    uint32_t jumps, softs, lost_at;         /* whole-frame recoveries, soft (blurred) matches, loss time (ms) */
    uint32_t now, miss_at;                  /* stock clock (ms) at this tick, at the first miss */
    int32_t second;                         /* last search: best score away from the match */
    uint8_t *buf;                           /* work area (loader block): samples */
    uint16_t *rp;                           /* work area: row prefix sums of buf */
    int16_t *sc;                            /* work area: coarse scores */
    uint32_t win_saved, win_w, win_h;       /* the stock search window size while ours is set */
    int32_t dbg_score;                      /* last tick's match score (research recording) */
    uint32_t skipped;                       /* v58: stages skipped for the tick's time budget */
    uint32_t picks, pick_near, pick_fb, pick_none;  /* v58: AF picks while steering: near the track, nearest valid, left stock */
    int32_t pick_d;                         /* v58: last steered pick's distance from the track, px */
    uint32_t per_set, per_next;             /* v61: the IMU period we wrote, the one for the next tick */
    uint32_t last_y;                        /* v61: the live-view buffer of the last tracked tick */
    volatile uint32_t cycles;               /* v62: AF-C window builds (one an AF cycle) */
    uint32_t blurs;                         /* v62: motion-blurred matches held */
    uint32_t old_zones, half_at;            /* v68: the zones shown at the release, the half-press time */
    volatile uint32_t pick_at;              /* v71: when the last pick was steered (G.now) */
    uint32_t stk;                           /* v75: the stock tracker started this half-press (STOCK_TRACK) */
#ifdef TRK_DEBUG
    int32_t dbg[12];
#endif
} G;
/* tests/test_af_tracker_module.py reads these offsets */
#define OFF(f) __builtin_offsetof(__typeof__(G), f)
_Static_assert(OFF(state) == 16 && OFF(miss) == 24 && OFF(has_prev) == 32 && OFF(x) == 40 && OFF(y) == 44 &&
               OFF(good) == 60 && OFF(steer) == 64 && OFF(pzx) == 68 && OFF(retakes) == 88 && OFF(recovers) == 92 &&
               OFF(cur) == 96 && OFF(jumps) == 96 + 2 * 1172 + 8 && OFF(skipped) == OFF(jumps) + 52 &&
               OFF(picks) == OFF(jumps) + 56 && OFF(pick_none) == OFF(jumps) + 68, "tracker state layout");

static int32_t iabs(int32_t v) { return v < 0 ? -v : v; }
static int32_t imax(int32_t a, int32_t b) { return a > b ? a : b; }
static int32_t clampi(int32_t v, int32_t lo, int32_t hi) { return v < lo ? lo : v > hi ? hi : v; }
static int af_auto(uint32_t mode) { return RD8(AFMODE) == mode && RD8(AREA) == AUTO_AREA; }
static int afc_half(void) { return RD32(HALF) && af_auto(AF_C); }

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

/* Current frame: Y address and pitch, 0 when unusable (word aligned for the word reads). */
static uint32_t frame(uint32_t *pitch)
{
    uint32_t size = RD32(LCD + 0x204u), y = RD32(LCD + 0x210u + 4u * ((RD32(LCD + 0x260u) >> 8) & 3u));
    *pitch = RD32(LCD + 0x240u);
    if ((size & 0xFFFFu) != 720u || (size >> 16) != 480u || *pitch < 720u || *pitch > 2048u) return 0;
    if ((y | *pitch) & 3u) return 0;
    if (!readable(y, *pitch * 480u)) return 0;
    return y;
}

static void prefix(int32_t w, int32_t h);

/* Read samples [sx0, sx0 + w) x [sy0, sy0 + h) at k pixels per sample (k 4 or 8) into G.buf,
 * row pitch w. A sample is the mean of the four pixels of one word at its left edge; v58,
 * for an 8 px template (avg, k 8) the mean of the two words of rows 0, 2, 4 and 6 (32 of its
 * 64 pixels): v57 took 4 of 64, a texture aliased, a half-sample move changed the samples and
 * 8 px matches scored 40..80 on the camera against 5..20 at 4 px (RC000069). Its coarse
 * scan is the same samples (its coarse template is the template). 4 px templates and their
 * 8 px coarse scans keep one word (an average there misses the coarse grid by half a sample).
 * Each sample row's lines are invalidated with one service call. */
#ifdef ZMOD
static uint32_t zus_grab, zus_search, zus_whole, zn_search;   /* v73: the research recording's cost split (us since the last frame) */
#endif
static int grab_k(uint32_t y, uint32_t pitch, int32_t k, int32_t sx0, int32_t sy0, int32_t w, int32_t h, int avg)
{
    if (sx0 < 0 || sy0 < 0 || w <= 0 || h <= 0 || (sx0 + w) * k > 720 || (sy0 + h) * k > 480 ||
        (uint32_t)(w * h) > IMG_BYTES || !G.buf) return 0;
    if (!smp_ok()) return 0;
#ifdef ZMOD
    uint32_t g0 = (uint32_t)time_us();
#endif
#ifndef FINE_AVG
#define FINE_AVG 1
#endif
    avg = FINE_AVG && avg && k >= 8;
    /* v73: the cache invalidated once a tick for the whole live view (one service call; v58..v72
     * one a sampled row and grab: RC000027 / RC000056 spent 40 % of the search time grabbing) */
    static uint32_t inv_tick = 0xFFFFFFFFu, inv_y;
    if (inv_tick != G.tickno || inv_y != y) {
        uint32_t a = y & ~63u, end = (y + 480u * pitch + 63u) & ~63u;
        if (RANGE_SERVICE(a, end - a, 2, 2) <= 0) return 0;
        inv_tick = G.tickno; inv_y = y;
    }
    __asm__ volatile("dsb" ::: "memory");
    uint32_t p2 = pitch * (uint32_t)k / 16u, w2 = (uint32_t)k / 8u;  /* words in k/4 pixel rows; the second word, k/2 px on */
    for (int32_t r = 0; r < h; r++) {
        const volatile uint32_t *src = (const volatile uint32_t *)(y + (uint32_t)((sy0 + r) * k) * pitch + (uint32_t)(sx0 * k));
        uint8_t *dst = G.buf + r * w;
        if (!avg) {
            for (int32_t c = 0; c < w; c++) {
                uint32_t v = src[c * (k / 4)];
                uint32_t s = (v & 0x00FF00FFu) + ((v >> 8) & 0x00FF00FFu);
                dst[c] = (uint8_t)(((s & 0xFFFFu) + (s >> 16) + 2u) >> 2);
            }
        } else {
            for (int32_t c = 0; c < w; c++) {
                const volatile uint32_t *q = src + (k / 4) * c;
                uint32_t s = 0;
                for (int32_t j = 0; j < 4; j++, q += p2) {
                    uint32_t v0 = q[0], v1 = q[w2];
                    s += (v0 & 0x00FF00FFu) + ((v0 >> 8) & 0x00FF00FFu) + (v1 & 0x00FF00FFu) + ((v1 >> 8) & 0x00FF00FFu);
                }
                dst[c] = (uint8_t)(((s & 0xFFFFu) + (s >> 16) + 16u) >> 5);
            }
        }
    }
    prefix(w, h);                                              /* row prefix sums: window means in O(rows) */
#ifdef ZMOD
    zus_grab += (uint32_t)time_us() - g0;
#endif
    return 1;
}

static void prefix(int32_t w, int32_t h)
{
    if ((uint32_t)((w + 1) * h) > RP_MAX || !G.rp) return;
    for (int32_t r = 0; r < h; r++) {
        uint16_t *pr = G.rp + r * (w + 1); const uint8_t *src = G.buf + r * w; uint32_t acc = 0;
        pr[0] = 0;
        for (int32_t c = 0; c < w; c++) { acc += src[c]; pr[c + 1] = (uint16_t)acc; }
    }
}

/* Template sum (the mean normalisation) and the centre weights' total. */
static int32_t tsum_of(const uint8_t *tp, int32_t tn)
{
    int32_t s = 0;
    for (int32_t i = 0; i < tn * tn; i++) s += tp[i];
    return s;
}

/* Centre-weighted mean-normalised SAD of template tp (tn x tn, sum tsum) against G.buf (pitch w)
 * at (ox, oy), in quarter grey levels. The window's sum comes from the row prefix sums; the SAD
 * stops early (0x7FFF) once it is over lim. */
/* sp 2: a checkerboard half of the pixels (the coarse scans; the candidates are refined in full). */
static int32_t score_s(const uint8_t *tp, int32_t tn, int32_t tsum, int32_t w, int32_t ox, int32_t oy, int32_t lim, int32_t sp)
{
    int32_t n = tn * tn, lo = tn / 4, hi = tn - tn / 4, wsum = (n + 2 * (hi - lo) * (hi - lo)) / sp, sum = 0;
    if ((uint32_t)((w + 1) * (oy + tn)) <= RP_MAX && G.rp) {
        const uint16_t *pr = G.rp + oy * (w + 1) + ox;
        for (int32_t r = 0; r < tn; r++, pr += w + 1) sum += (int32_t)pr[tn] - (int32_t)pr[0];
    } else {
        for (int32_t r = 0; r < tn; r++) { const uint8_t *p = G.buf + (oy + r) * w + ox; for (int32_t c = 0; c < tn; c++) sum += p[c]; }
    }
    int32_t d = (sum - tsum) / n, sad = 0, stop = lim >= 0x7FFF ? 0x7FFFFFFF : (lim * wsum) / 4 + 1;
    for (int32_t r = 0; r < tn; r++) {
        const uint8_t *p = G.buf + (oy + r) * w + ox; const uint8_t *q = tp + r * tn;
        int32_t rs = 0, c0 = sp == 2 ? (r & 1) : 0;
        for (int32_t c = c0; c < tn; c += sp) { int32_t v = (int32_t)p[c] - (int32_t)q[c] - d; rs += v < 0 ? -v : v; }
        if (r >= lo && r < hi)                                   /* centre weighted 3x */
            for (int32_t c = lo + ((c0 ^ lo) & (sp - 1)); c < hi; c += sp) { int32_t v = (int32_t)p[c] - (int32_t)q[c] - d; rs += 2 * (v < 0 ? -v : v); }
        sad += rs;
        if (sad > stop) return 0x7FFF;
    }
    return sad * 4 / wsum;
}
static int32_t score_l(const uint8_t *tp, int32_t tn, int32_t tsum, int32_t w, int32_t ox, int32_t oy, int32_t lim)
{
    return score_s(tp, tn, tsum, w, ox, oy, lim, 1);
}
static int32_t score_at(const uint8_t *tp, int32_t tn, int32_t w, int32_t ox, int32_t oy)
{
    return score_l(tp, tn, tsum_of(tp, tn), w, ox, oy, 0x7FFF);
}

/* Mean absolute deviation (quarter grey levels) of a tn x tn patch with pitch w. */
static int32_t contrast_of(const uint8_t *p, int32_t tn, int32_t w)
{
    int32_t sum = 0, dev = 0;
    for (int32_t r = 0; r < tn; r++) for (int32_t c = 0; c < tn; c++) sum += p[r * w + c];
    int32_t m = sum / (tn * tn);
    for (int32_t r = 0; r < tn; r++) for (int32_t c = 0; c < tn; c++) dev += iabs((int32_t)p[r * w + c] - m);
    return dev * 4 / (tn * tn);
}

/* Candidates of tp (tn x tn samples of ks px, contrast con) around pixel (cx, cy) within rad px
 * (rad < 0: the whole frame), as template centres in pixels, v56: (cx, cy) itself; the offset
 * nearest it among those within a margin of the best (on a blurred or repeating texture the
 * track stays where it is instead of hopping to a look-alike); the best. Returns the count (up to
 * 3), 0 if the frame was not readable; the best at least half a template away from those (the
 * rival: how unique the match is) goes to c[3] and its coarse score to *fsec.
 * Scores over best * 3 / 2 + con / 4 + 8 are cut short (they can be neither a tie nor a rival). */
static int32_t cands(uint32_t y, uint32_t pitch, const uint8_t *tp, int32_t tn, int32_t ks, int32_t con,
                     int32_t cx, int32_t cy, int32_t rad, int32_t c[4][2], int32_t *fsec, int avg)
{
    int32_t W = 720 / ks, H = 480 / ks;
    int32_t pcx = cx / ks - tn / 2, pcy = cy / ks - tn / 2;
    int32_t r = rad < 0 ? 1000 : (rad + ks - 1) / ks;
    int32_t x0 = clampi(pcx - r, 0, W - tn), x1 = clampi(pcx + r, 0, W - tn);
    int32_t y0 = clampi(pcy - r, 0, H - tn), y1 = clampi(pcy + r, 0, H - tn);
    int32_t gw = x1 - x0 + tn, gh = y1 - y0 + tn, nx = x1 - x0 + 1, ny = y1 - y0 + 1;
    if (!grab_k(y, pitch, ks, x0, y0, gw, gh, avg)) return 0;
    int32_t ts = tsum_of(tp, tn), best = 0x7FFF, gx = 0, gy = 0, px = pcx - x0, py = pcy - y0;
    int use = G.sc && (uint32_t)(nx * ny) <= SC_MAX;
    /* v58: the whole frame on every second offset (16 px; a quarter of the cost: a whole-frame
     * tick took tens of ms on the camera), then the 8 px neighbours of the best two */
#ifndef WHOLE_STRIDE
#define WHOLE_STRIDE 2
#endif
    int32_t st = rad < 0 && use && ks == 8 ? WHOLE_STRIDE : 1;
    for (int32_t dy = 0; dy < ny; dy++)
        for (int32_t dx = 0; dx < nx; dx++) {
            if (st == 2 && ((dx | dy) & 1)) { G.sc[dy * nx + dx] = 0x7FFF; continue; }
            int32_t lim = best >= 0x7FFF ? 0x7FFF : best * 3 / 2 + con / 4 + 8;
            int32_t s = score_s(tp, tn, ts, gw, dx, dy, lim, COARSE_SP);
            if (use) G.sc[dy * nx + dx] = (int16_t)s;
            if (s < best) { best = s; gx = dx; gy = dy; }
        }
    if (st == 2) {
        /* the four best places half a template apart get their 8 px neighbours scored: the
         * match, and its look-alikes in full (the uniqueness of a jump depends on them) */
        int32_t px4[4], py4[4], np = 0, far2 = tn / 2 + 1;
        for (; np < 4; np++) {
            int32_t sb = 0x7FFF, sxb = -1, syb = -1;
            for (int32_t dy = 0; dy < ny; dy += 2)
                for (int32_t dx = 0; dx < nx; dx += 2) {
                    int32_t s = G.sc[dy * nx + dx], ok = s < sb;
                    for (int32_t i = 0; ok && i < np; i++) ok = iabs(dx - px4[i]) >= far2 || iabs(dy - py4[i]) >= far2;
                    if (ok) { sb = s; sxb = dx; syb = dy; }
                }
            if (sxb < 0) break;
            px4[np] = sxb; py4[np] = syb;
        }
        for (int32_t i = 0; i < np; i++)
            for (int32_t dy = py4[i] - 1; dy <= py4[i] + 1; dy++)
                for (int32_t dx = px4[i] - 1; dx <= px4[i] + 1; dx++) {
                    if (dx < 0 || dy < 0 || dx >= nx || dy >= ny || G.sc[dy * nx + dx] != 0x7FFF) continue;
                    int32_t s = score_s(tp, tn, ts, gw, dx, dy, 0x7FFF, COARSE_SP);
                    G.sc[dy * nx + dx] = (int16_t)s;
                    if (s < best) { best = s; gx = dx; gy = dy; }
                }
    }
    int32_t margin = imax(3, best / 8), bd = 0x7FFFFFFF, bx = gx, by = gy, bs = best;
    for (int32_t dy = 0; dy < ny; dy++)
        for (int32_t dx = 0; dx < nx; dx++) {
            int32_t s = use ? G.sc[dy * nx + dx] : score_s(tp, tn, ts, gw, dx, dy, 0x7FFF, COARSE_SP);
            if (s > best + margin) continue;
            int32_t d = iabs(dx - px) + iabs(dy - py);
            if (d < bd || (d == bd && s < bs)) { bd = d; bx = dx; by = dy; bs = s; }
        }
    int32_t n = 0, far = tn / 2 + 1, sec = 0x7FFF, sx = -1, sy = -1;
    if (px >= 0 && py >= 0 && px < nx && py < ny && (iabs(px - bx) > 1 || iabs(py - by) > 1)) { c[n][0] = px; c[n][1] = py; n++; }
    c[n][0] = bx; c[n][1] = by; n++;
    if (iabs(gx - bx) > 1 || iabs(gy - by) > 1) { c[n][0] = gx; c[n][1] = gy; n++; }
    if (use)
        for (int32_t dy = 0; dy < ny; dy++)
            for (int32_t dx = 0; dx < nx; dx++) {
                if ((iabs(dx - bx) < far && iabs(dy - by) < far) || (iabs(dx - gx) < far && iabs(dy - gy) < far)) continue;
                int32_t s = G.sc[dy * nx + dx];
                if (s < sec) { sec = s; sx = dx; sy = dy; }
            }
    *fsec = sec;                                               /* the rival: its coarse score (not refined) */
    if (sx >= 0) { c[3][0] = (x0 + sx) * ks + tn * ks / 2; c[3][1] = (y0 + sy) * ks + tn * ks / 2; }
    for (int32_t i = 0; i < n; i++) { c[i][0] = (x0 + c[i][0]) * ks + tn * ks / 2; c[i][1] = (y0 + c[i][1]) * ks + tn * ks / 2; }
    return n;
}

/* Fine match of t at its k px within RF samples of the template centre (cx, cy) (pixels).
 * Leaves the window in G.buf (G.fine: the match's offset); centre in pixels to (bx, by). */
static int32_t refine(uint32_t y, uint32_t pitch, const struct tmpl *t, int32_t cx, int32_t cy,
                      int32_t *bx, int32_t *by, int32_t *pcon)
{
    int32_t k = t->k, tn = t->t, Wf = 720 / k, Hf = 480 / k, w = tn + 2 * RF;
    int32_t qx = cx / k - tn / 2, qy = cy / k - tn / 2;
    int32_t fx = clampi(qx, RF, Wf - tn - RF), fy = clampi(qy, RF, Hf - tn - RF);
    if (!grab_k(y, pitch, k, fx - RF, fy - RF, w, w, 1)) return 0x7FFF;
    int32_t ts = tsum_of(t->px, tn), s, ox = clampi(qx - fx + RF, 0, 2 * RF), oy = clampi(qy - fy + RF, 0, 2 * RF), sx = 0, sy = 0;
    /* downhill from the coarse position over the 3 x 3 neighbours (v56; the full 7 x 7 cost
     * three times as much): the scores are smooth at this scale, ties stay put */
    int16_t memo[(2 * RF + 1) * (2 * RF + 1)];
    for (int32_t i = 0; i < (2 * RF + 1) * (2 * RF + 1); i++) memo[i] = -1;
    s = memo[oy * (2 * RF + 1) + ox] = (int16_t)score_l(t->px, tn, ts, w, ox, oy, 0x7FFF);
    if (!CLIMB)
        for (int32_t ey = 0; ey <= 2 * RF; ey++)
            for (int32_t ex = 0; ex <= 2 * RF; ex++) {
                int16_t *m = &memo[ey * (2 * RF + 1) + ex];
                if (*m < 0) *m = (int16_t)score_l(t->px, tn, ts, w, ex, ey, 0x7FFF);
                if (*m * 8 + iabs(ex - (qx - fx + RF)) + iabs(ey - (qy - fy + RF)) < s * 8 + iabs(ox - (qx - fx + RF)) + iabs(oy - (qy - fy + RF))) { s = *m; ox = ex; oy = ey; }
            }
    for (int32_t step = 0; CLIMB && step < 2 * RF; step++) {
        int32_t nx = ox, ny = oy, ns = s;
        for (int32_t dy = -1; dy <= 1; dy++)
            for (int32_t dx = -1; dx <= 1; dx++) {
                int32_t ex = ox + dx, ey = oy + dy;
                if ((!dx && !dy) || ex < 0 || ey < 0 || ex > 2 * RF || ey > 2 * RF) continue;
                int16_t *m = &memo[ey * (2 * RF + 1) + ex];
                if (*m < 0) *m = (int16_t)score_l(t->px, tn, ts, w, ex, ey, ns);
                if (*m < ns) { ns = *m; nx = ex; ny = ey; }
            }
        if (nx == ox && ny == oy) break;
        ox = nx; oy = ny; s = ns;
    }
    G.fine = oy * w + ox;
    *pcon = contrast_of(G.buf + G.fine, tn, w);
    /* sub-sample: parabola through the scores either side (k / 4 px per step) */
#define MEMO(ex, ey) (memo[(ey) * (2 * RF + 1) + (ex)] >= 0 && memo[(ey) * (2 * RF + 1) + (ex)] < 0x7FFF ? memo[(ey) * (2 * RF + 1) + (ex)] \
                     : score_l(t->px, tn, ts, w, ex, ey, 0x7FFF))
    if (ox > 0 && ox < 2 * RF) {
        int32_t a = MEMO(ox - 1, oy), b = MEMO(ox + 1, oy), d = a - 2 * s + b;
        if (d > 0) sx = clampi(k * (a - b) / (2 * d), -k / 2, k / 2);
    }
    if (oy > 0 && oy < 2 * RF) {
        int32_t a = MEMO(ox, oy - 1), b = MEMO(ox, oy + 1), d = a - 2 * s + b;
        if (d > 0) sy = clampi(k * (a - b) / (2 * d), -k / 2, k / 2);
    }
#undef MEMO
    *bx = (fx - RF + ox) * k + tn * k / 2 + sx; *by = (fy - RF + oy) * k + tn * k / 2 + sy;
    return s;
}

/* Search t around pixel (cx, cy) within rad px (rad < 0: the whole frame): candidates at 8 px,
 * refined at the template's k; of the
 * refined ones within a margin of the best the one nearest (cx, cy) is taken. Centre in pixels
 * to (bx, by), the matched patch's contrast to *pcon, the best score of a candidate away from
 * it (uniqueness) to G.second. */
#ifdef ZMOD
#define search search_impl
#endif
static int32_t search(uint32_t y, uint32_t pitch, const struct tmpl *t, int32_t cx, int32_t cy, int32_t rad,
                      int32_t *bx, int32_t *by, int32_t *pcon)
{
    /* v59: an 8 px template's coarse scan at 16 px (a quarter of the cost: its ticks took
     * 20..60 ms on the camera, RC000136, the 4 px ones 2..5 ms) */
    int32_t k = t->k, tn = t->t, cs = k == 8 ? 16 : 8, tc = tn * k / cs, c[4][2], nc;
    G.second = 0x7FFF;
    /* 4 px templates: 8 px also for the whole frame (at 16 px a fine texture averages to grey) */
    int32_t fsec = 0x7FFF, w = tn + 2 * RF, ww = w * w;
    c[3][0] = c[3][1] = -10000;
    nc = cands(y, pitch, t->pc, tc, cs, t->contrast, cx, cy, rad, c, &fsec, k == 8);
    if (!nc) return 0x7FFF;
    int32_t fs[3], fx[3], fy[3], fp[3], fo[3], best = 0x7FFF;
    uint8_t *keep = (uint8_t *)G.sc;                           /* the refined windows (sc is free now) */
    for (int32_t i = 0; i < nc; i++) {
        fs[i] = refine(y, pitch, t, c[i][0], c[i][1], &fx[i], &fy[i], &fp[i]);
        fo[i] = G.fine;
        if (keep) memcpy(keep + i * ww, G.buf, (uint32_t)ww);
        if (fs[i] < best) best = fs[i];
    }
    /* ties at the fine level: within a quarter (a half-sample shift of sharp detail costs that much) */
    int32_t ch = 0, bd = 0x7FFFFFFF, margin = imax(3, best / 4), half = tn * k / 2;
    for (int32_t i = 0; i < nc; i++) {
        if (fs[i] > best + margin) continue;
        int32_t d = iabs(fx[i] - cx) + iabs(fy[i] - cy);
        if (d < bd) { bd = d; ch = i; }
    }
    for (int32_t i = 0; i < nc; i++)
        if ((iabs(fx[i] - fx[ch]) > half || iabs(fy[i] - fy[ch]) > half) && fs[i] < G.second) G.second = fs[i];
    int dirty = 0;
    if (iabs(c[3][0] - fx[ch]) > half || iabs(c[3][1] - fy[ch]) > half) {
        if (fsec < G.second) G.second = fsec;
        /* v58: an 8 px template's whole-frame rival refined like the match when its coarse
         * score could matter: with block-averaged samples a look-alike half a sample off the
         * 8 px grid scores much worse coarse than it is (a twin then looks unique, a jump is
         * taken). Only there: a lower rival everywhere made near matches ambiguous (RC000104
         * replay 69 -> 45 frames) */
        if (k == 8 && rad < 0 && fsec < 0x7FFF && fsec <= best * 2 + t->contrast / 2) {
            int32_t rx, ry, rc, rv = refine(y, pitch, t, c[3][0], c[3][1], &rx, &ry, &rc);
            dirty = 1;
            if ((iabs(rx - fx[ch]) > half || iabs(ry - fy[ch]) > half) && rv < G.second) G.second = rv;
        }
    }
#ifdef TRK_DEBUG
    G.dbg[0] = nc; G.dbg[1] = ch;
    for (int32_t i = 0; i < nc && i < 3; i++) { G.dbg[2 + 3 * i] = fs[i]; G.dbg[3 + 3 * i] = fx[i]; G.dbg[4 + 3 * i] = fy[i]; }
    G.dbg[11] = fsec;
#endif
    if (ch != nc - 1 || dirty) {                               /* G.buf / G.fine back on the chosen match */
        if (keep) { memcpy(G.buf, keep + ch * ww, (uint32_t)ww); prefix(w, w); G.fine = fo[ch]; }
        else refine(y, pitch, t, c[ch][0], c[ch][1], &fx[ch], &fy[ch], &fp[ch]);
    }
    *bx = fx[ch]; *by = fy[ch]; *pcon = fp[ch];
    return fs[ch];
}
#ifdef ZMOD
#undef search
static int32_t search(uint32_t y, uint32_t pitch, const struct tmpl *t, int32_t cx, int32_t cy, int32_t rad,
                      int32_t *bx, int32_t *by, int32_t *pcon)
{
    uint32_t t0 = (uint32_t)time_us();
    int32_t r = search_impl(y, pitch, t, cx, cy, rad, bx, by, pcon);
    uint32_t d = (uint32_t)time_us() - t0;
    zus_search += d; zn_search++;
    if (rad < 0) zus_whole += d;
    return r;
}
#endif

/* Accept a match: better than a flat patch by a margin, and still with contrast. */
static int32_t thr(const struct tmpl *t) { int32_t a = 20 + t->contrast / 3, b = t->contrast * 5 / 8; return a < b ? a : b; }
static int accepted(const struct tmpl *t, int32_t score, int32_t pcon) { return score <= thr(t) && pcon * 2 >= t->contrast; }
/* v56: a blurred view of the subject (defocus, motion blur) right where it is predicted, with
 * no look-alike nearby: held (the position follows, the template is not adapted). */
static int soft_ok(const struct tmpl *t, int32_t score, int32_t pcon, int32_t dx, int32_t dy)
{
    int32_t lim = imax(24, 6 * t->k), m = imax(t->contrast / 8, score / 4);
    /* score * 4 <= pcon * 3: the match explains part of the patch (against a template that has
     * nothing in common with it a patch scores about its own contrast) */
    return score <= thr(t) * 3 / 2 && pcon * 3 >= t->contrast && score * 4 <= pcon * 3 &&
           iabs(dx) <= lim && iabs(dy) <= lim && G.second >= score + m;
}

static void coarse_of(struct tmpl *t);
/* v62, motion blur: dst = src smeared along the track's motion (vx, vy px a tick) over
 * len samples, as a moving subject smears in the live view; the coarse template follows. */
__attribute__((unused)) static void smear(const struct tmpl *src, int32_t vx, int32_t vy, int32_t len, struct tmpl *dst)
{
    int32_t tn = src->t, a = iabs(vx) + iabs(vy);
    for (int32_t r = 0; r < tn; r++)
        for (int32_t c = 0; c < tn; c++) {
            int32_t acc = 0;
            for (int32_t i = -len; i <= len; i++) {
                int32_t x = clampi(c + i * vx / a, 0, tn - 1), y = clampi(r + i * vy / a, 0, tn - 1);
                acc += src->px[y * tn + x];
            }
            dst->px[r * tn + c] = (uint8_t)(acc / (2 * len + 1));
        }
    dst->t = tn; dst->k = src->k; dst->x = src->x; dst->y = src->y;
    dst->contrast = contrast_of(dst->px, tn, tn);
    coarse_of(dst);
}
/* v56: a jump found by the whole-frame search: clearly good, and unique in the frame (no other
 * candidate within a quarter of the template's contrast of it). */
static int jump_ok(const struct tmpl *t, int32_t score, int32_t pcon)
{
    return score * 4 <= thr(t) * 3 && pcon * 2 >= t->contrast && G.second >= score + imax(t->contrast / 4, score / 3);
}

/* The template at 8 px samples (the coarse search): every second sample of 4 px ones. */
static void coarse_of(struct tmpl *t)
{
    int32_t tn = t->t, tc = tn / 2;
    if (t->k == 8) {                                           /* v59: 16 px, 2 x 2 means of the 8 px samples */
        for (int32_t r = 0; r < tc; r++)
            for (int32_t c = 0; c < tc; c++) {
                const uint8_t *q = t->px + 2 * r * tn + 2 * c;
                t->pc[r * tc + c] = (uint8_t)((q[0] + q[1] + q[tn] + q[tn + 1] + 2) >> 2);
            }
        return;
    }
    for (int32_t r = 0; r < tc; r++)                           /* the 8 px image reads one word per 8 px */
        for (int32_t c = 0; c < tc; c++) t->pc[r * tc + c] = t->px[2 * r * tn + 2 * c];
}

/* Template of side tn samples at k px around pixel (cx, cy) into *t if the patch is
 * trackable: contrast, and a 3-sample shift scores clearly worse than the patch itself in
 * some direction and not nearly as well in all. Returns its distinctiveness (> 0), 0 if refused. */
#define SH 3
static int32_t take(uint32_t y, uint32_t pitch, struct tmpl *t, int32_t cx, int32_t cy, int32_t tn, int32_t k)
{
    int32_t Wf = 720 / k, Hf = 480 / k;
    int32_t sx = clampi(cx / k - tn / 2, SH, Wf - tn - SH), sy = clampi(cy / k - tn / 2, SH, Hf - tn - SH);
    int32_t w = tn + 2 * SH;
    if (!grab_k(y, pitch, k, sx - SH, sy - SH, w, w, 1)) return 0;
    t->t = tn; t->k = k;
    for (int32_t r = 0; r < tn; r++) for (int32_t c = 0; c < tn; c++) t->px[r * tn + c] = G.buf[(r + SH) * w + c + SH];
    t->contrast = contrast_of(G.buf + SH * w + SH, tn, w);
    if (t->contrast < MIN_CONTRAST * 4) return 0;
    int32_t worst = 0x7FFFFFFF, most = 0;
    for (int32_t dy = -SH; dy <= SH; dy += SH)
        for (int32_t dx = -SH; dx <= SH; dx += SH) {
            if (!dx && !dy) continue;
            int32_t s = score_at(t->px, tn, w, SH + dx, SH + dy);
            if (s < worst) worst = s;
            if (s > most) most = s;
        }
    /* A smooth (defocused) gradient or a flat patch looks the same shifted in every direction;
     * an edge only along itself, which the tracker can still follow (v53 did). */
    if (most * 4 < t->contrast * 3 || worst * 8 < t->contrast) return 0;
    coarse_of(t);
    t->x = (sx + tn / 2) * k; t->y = (sy + tn / 2) * k;
    return 1 + (worst + most) * 8 / t->contrast;
}

/* Zone geometry (v31): pixel <-> zone 1..9. */
static int32_t zone_x(int32_t px) { return clampi((px * 5568 / 720 - 800 + 248) / 496, 0, 8) + 1; }
static int32_t zone_y(int32_t py) { return clampi((py * 3712 / 480 - 552 + 163) / 326, 0, 8) + 1; }
static int32_t px_of_zone_x(int32_t i0) { return (800 + 496 * i0) * 720 / 5568; }
static int32_t py_of_zone_y(int32_t j0) { return (552 + 326 * j0) * 480 / 3712; }


/* Phase-detection cell (25 x 11 grid, block +0x7E/+0x80 coordinates) <-> pixel (v48 fit). */
static int32_t cell_px(int32_t cx) { return (800 + 248 * (cx - 1)) * 720 / 5568; }
static int32_t cell_py(int32_t cy) { return (552 + 326 * 7 * (cy - 1) / 8) * 480 / 3712; }
static int32_t cell_of_x(int32_t px) { return clampi((px * 5568 / 720 - 800 + 124 + 248 * 4) / 248 - 4 + 1, 0, 24); }
static int32_t cell_of_y(int32_t py) { return clampi(((py * 3712 / 480 - 552) * 8 / 7 + 163 + 326 * 4) / 326 - 4 + 1, 0, 10); }

static void start_track(const struct tmpl *t, int32_t x, int32_t y)
{
    G.cur = *t; G.anchor = *t; G.x = x; G.y = y; G.vx = G.vy = 0; G.miss = 0; G.state = TRACK; G.good = 1;
}

/* IMU ticks every 25 ms while an auto-area AF-C half-press is tracked (twice the stock
 * rate: fresher track positions for every AF cycle); the stock period comes back on
 * release. Only a sane stock value (30..100 ms) is touched, and only restored while
 * it still holds ours. */
static volatile uint32_t *imu_period(void)
{
    uint32_t b = RD32(IMU_ROOT + 4u);
    if (b < 0xC0000000u || b >= 0xD0000000u || (b & 3u)) return 0;
    uint32_t cfg = RD32(b + 0x1A8u);
    if (cfg < 0xC0000000u || cfg >= 0xD0000000u || (cfg & 3u)) return 0;
    return (volatile uint32_t *)(cfg + 0x20u);
}
static void fast_ticks(int on)
{
    if (on) {
        volatile uint32_t *per = imu_period();
        if (!per) return;
        if (!G.per_orig) {
            uint32_t v = *per;
            if (v < 30u || v > 100u) return;
            G.per_orig = v; G.per_at = per;
        }
        uint32_t want = G.per_next ? G.per_next : FAST_PERIOD;
        if (*per != want && (*per == G.per_set || *per == G.per_orig)) { *per = want; G.per_set = want; barrier(); }
        G.fast = *per == G.per_set;
    } else if (G.per_orig) {
        if (*G.per_at == G.per_set) *G.per_at = G.per_orig;
        G.per_orig = 0; G.fast = 0; G.per_set = 0; G.per_next = 0; barrier();
    }
}

/* v56: the template side follows the in-focus zones the camera shows at the lock (the
 * focus point found at the half-press): 3/4 of the geometric mean of their bounding box
 * (zones about 64 x 42 px), 56..192 px; 4 px samples up to 96 px, 8 px beyond. */
static void size_of_zones(uint32_t n, int32_t *tn, int32_t *k)
{
    int32_t x0 = 9, x1 = -1, y0 = 9, y1 = -1;
    for (uint32_t i = 0; i < n; i++) {
        int32_t z = (int32_t)RD16(UI_ZONES + 2u * i), zx = z % 9, zy = z / 9;
        if (zx < x0) x0 = zx;
        if (zx > x1) x1 = zx;
        if (zy < y0) y0 = zy;
        if (zy > y1) y1 = zy;
    }
    int32_t bw = (x1 - x0 + 1) * 64, bh = (y1 - y0 + 1) * 42, a = bw * bh, s = 1;
    while ((s + 1) * (s + 1) <= a) s++;
#ifndef SIZE_NUM
#define SIZE_NUM 3
#endif
    s = clampi(s * SIZE_NUM / 4, TMIN * 4, TMAX * 8);
#ifdef FIXED_SIDE
    s = FIXED_SIDE;
#endif
    *k = s <= TMAX * 4 ? 4 : 8;
    *tn = clampi(s / *k, TMIN, TMAX) & ~1;
}

/* Lock on the camera's shown zones: their centroid, or the most distinctive of the zones,
 * at the size of the zones; a smaller template if no patch of that size is trackable. */
static int lock_zones(uint32_t y, uint32_t pitch, uint32_t n)
{
    int32_t sx = 0, sy = 0, tn, k;
    for (uint32_t i = 0; i < n; i++) { uint32_t z = RD16(UI_ZONES + 2u * i); sx += (int32_t)(z % 9u); sy += (int32_t)(z / 9u); }
    int32_t zw = px_of_zone_x(1) - px_of_zone_x(0), zh = py_of_zone_y(1) - py_of_zone_y(0);
    int32_t ccx = px_of_zone_x(0) + zw * sx / (int32_t)n, ccy = py_of_zone_y(0) + zh * sy / (int32_t)n;
    if (G.has_prev && G.now - G.lost_at < RELOCK_MS &&
        (iabs(ccx - PREV.x) > RELOCK_PX || iabs(ccy - PREV.y) > RELOCK_PX)) return 0;   /* stay on the lost spot */
    size_of_zones(n, &tn, &k);
    int32_t bestq = 0;
    for (int pass = 0; pass < 2 && !bestq; pass++) {
        if (pass) { if (tn == TMIN && k == 4) break; tn = TMIN; k = 4; }
        for (uint32_t i = 0; i <= n && i < 5u; i++) {
            int32_t cx, cy;
            if (i == 0) { cx = ccx; cy = ccy; }
            else { uint32_t z = RD16(UI_ZONES + 2u * (i - 1)); if (n == 1u) break; cx = px_of_zone_x((int32_t)(z % 9u)); cy = py_of_zone_y((int32_t)(z / 9u)); }
            int32_t q = take(y, pitch, &TMP, cx, cy, tn, k);
            /* v63: a single zone only when clearly more distinctive than the centroid (RC000158:
             * the box edge of zone 57 won over the bottle cap of zones 40 / 49 by a point) */
            if (i ? q > bestq * 3 / 2 + 2 : q > bestq) { bestq = q; G.cur = TMP; }
        }
    }
    if (bestq) start_track(&G.cur, G.cur.x, G.cur.y);
    return bestq != 0;
}

static uint32_t choice(void)
{
#ifdef ZMOD
    return 1u;                                  /* research ZMOD: on, 3 x 3 (no menu in the research EG) */
#endif
    uint32_t v = G.api->get_property(AFTRK_KEY);
    return v == 1u ? 1u : 0u;                  /* v59: OFF / ON, the group always 3 x 3 */
}

/* v68: the zones the camera shows, as one number (count and the first four) */
static uint32_t zones_key(void)
{
    uint32_t n = RD32(UI_COUNT), k = n;
    if (n > 81u) return 0;
    for (uint32_t i = 0; i < n && i < 4u; i++) k = k * 97u + RD16(UI_ZONES + 2u * i);
    return k;
}

#ifndef STOCK_TRACK
#ifdef ZMOD
#define STOCK_TRACK 0                       /* the research ZMOD records the template tracker */
#else
#define STOCK_TRACK 1
#endif
#endif
#if STOCK_TRACK
/* v75, the user: the stock subject tracker (the touch / 3D tracking one) holds far better than
 * the template tracker. At the AF-C auto-area half-press, once the camera reports focus (result 2)
 * with no person / animal, ask the stock tracker to start at the centre of the in-focus zones,
 * the same request a touch on the screen makes (0x10466587 {720, 480, x, y}, research v28
 * af_autotrack: on the camera it started within 0.1..0.4 s, held, and AF-C kept its rate);
 * on release, leave tracking (0x1045A21D). Once a half-press. */
#define TOUCH_TRACK ((uint32_t (*)(const int16_t *))0x10466587u)
#define EXIT_TRACK ((uint32_t (*)(void))0x1045A21Du)
#define TRACKING 0xC237F688u
#define SHOWN 0xC237F684u
#define SUBJECTS 0xC237E3E4u
#define AF_RESULT 0xC25A1E70u
/* v91 (2026-11-29, the user: the product is to do what the research EG + af_autotrack ZMOD did,
 * research v79..v90, docs/af-tracking-research.md): the stock tracker leads in the background and the
 * screen shows the stock auto-area AF-C frames (the fixed 9 x 9 zones) only where the AF is in focus
 * inside the 3 x 3 zones around it, instead of the tracking box. ZONE_CELL (the trkui_hook cell,
 * features/research/trkui_hook.py) holds ui_cb while a tracking runs; the hook calls it on every
 * frame list build (UI task, ~90 a second) with the AF message and the rectangles to fill. */
#define TRK_MODE 0xC23A9CB4u                /* u16: 0x202 while the stock tracker tracks */
#define NFRAMES 0xC237CAFCu                 /* displayed AF frames, rectangles x0 y0 x1 y1 from FRAMES */
#define FRAMES 0xC237C874u
#define SENSOR_W 5568
#define SENSOR_H 3712
#define THR_FALLBACK 4000                   /* only when the stock threshold cannot be read */
static volatile uint32_t ui_show;           /* UI_NONE / UI_TRACK / UI_LIST: what ui_cb draws */
enum { UI_NONE, UI_TRACK, UI_LIST };
static uint32_t ui_rel, ui_focus_at, ui_req_at, ui_started, ui_yield;
static uint32_t ui_search, ui_lost_at, ui_focus_n;   /* v93: tracking lost, plain AF-C until a new point */
static uint32_t ui_giveup, ui_track_at;              /* v97: a quick loss ends our tracking for this half-press */
#define LIST ((const volatile uint16_t *)(BLOCK + 0xBCu))   /* the AF's in-focus zone list: n, zones (row * 9 + col) */
static volatile uint32_t lat_cnt, lat_thr;  /* the AF's count / threshold blocks, 0 = not usable */
static uint32_t prev_cnt, prev_thr;

static int tracker_on(void) { return RD16(TRK_MODE) == 0x202u; }

/* the run-time pointers [0xC1885218] (candidate counts) / [0xC188522C] (threshold): used (in the UI
 * task) only after the IMU tick has seen the same value twice in a row inside DRAM */
static int ptr_ok(uint32_t a) { return !(a & 3u) && ((a >= 0xC0000000u && a < 0xC3FF0000u) || (a >= 0xC8000000u && a < 0xC8FF0000u)); }
static void latch_ptrs(void)
{
    uint32_t c = RD32(0xC1885218u), t = RD32(0xC188522Cu);
    lat_cnt = c == prev_cnt && ptr_ok(c) ? c : 0u;
    lat_thr = t == prev_thr && ptr_ok(t) ? t : 0u;
    prev_cnt = c; prev_thr = t;
}

/* phase cell -> zone, the fit of the stock tracking box (research v89): x = 190 cx + 510, y = 284 cy + 450 */
static int cell_zone(int32_t cx, int32_t cy, int32_t *col, int32_t *row)
{
    if (cx < 0 || cx > 24 || cy < 0 || cy > 10) return 0;
    *col = clampi((190 * cx + 510 - 558) / 496, 0, 8);
    *row = clampi((284 * cy + 450 - 395) / 326, 0, 8);
    return 1;
}

/* the zone of the AF search window centre (selection block +0x7E/+0x80), which follows the stock tracker */
static int win_zone(int32_t *col, int32_t *row)
{
    return cell_zone(*(const volatile int16_t *)(BLOCK + 0x7Eu), *(const volatile int16_t *)(BLOCK + 0x80u), col, row);
}

/* bit (dr + 1) * 3 + dc + 1 of the 3 x 3 around (col, row): zones holding an in-focus point, the stock
 * AF-C rule (0x101AA128): a point of candidate table A 0xC21B7354 / B 0xC21B7674 (50 x {u16 cx, cy;
 * s32 defocus; u32 type, 3 = none; u32}) whose defocus is within the stock threshold of the main point's */
static uint32_t focus_mask(int32_t col, int32_t row)
{
    uint32_t cnt_base = lat_cnt, thr_base = lat_thr;
    int32_t thr = thr_base ? *(const volatile int32_t *)(thr_base + 0x38u) : 0;
    if (thr <= 0 || thr > 0x100000) thr = THR_FALLBACK;
    int32_t main = *(const volatile int32_t *)(BLOCK + 0x54u);
    uint32_t mask = 0;
    for (uint32_t t = 0; t < 2u; t++) {
        uint32_t n = cnt_base ? RD16(cnt_base + (t ? 0x76CCu : 4u)) : t ? 0u : 25u;   /* fallback: A's 5 x 5 window */
        const volatile uint32_t *e = (const volatile uint32_t *)(t ? 0xC21B7674u : 0xC21B7354u);
        if (n > 50u) n = 50u;
        for (uint32_t i = 0; i < n; i++, e += 4) {
            if (e[2] == 3u) continue;
            int32_t d = (int32_t)e[1] - main, pc, pr;
            if (d < 0) d = -d;
            if (d >= thr) continue;
            if (!cell_zone((int32_t)(e[0] & 0xFFFFu), (int32_t)(e[0] >> 16), &pc, &pr)) continue;
            int32_t dc = pc - col, dr = pr - row;
            if (dc < -1 || dc > 1 || dr < -1 || dr > 1) continue;
            mask |= 1u << ((dr + 1) * 3 + dc + 1);
        }
    }
    return mask;
}

/* UI task: n = ui_cb(AF message, rectangles) (trkui_hook); 0 frames until focus, after the release */
static void zone_rect(int16_t *q, int32_t c, int32_t r)
{
    q[0] = (int16_t)(558 + 496 * c); q[1] = (int16_t)(395 + 326 * r);
    q[2] = (int16_t)(q[0] + 484); q[3] = (int16_t)(q[1] + 314);
}

/* UI task: n = ui_cb(AF message, rectangles) (trkui_hook). UI_TRACK: the in-focus zones in the 3 x 3
 * around the tracker; UI_LIST (v93: tracking lost, plain AF-C): the AF's own in-focus zones, the frames
 * the stock screen shows, drawn by us so the tracking box can never come up; UI_NONE: nothing */
static uint32_t ui_cb(const uint8_t *msg, int16_t *out)
{
    (void)msg;
    uint32_t mode = ui_show, n = 0;
    if (mode == UI_NONE || !RD32(HALF)) return 0;
    if (mode == UI_LIST) {
        uint32_t m = LIST[0];
        if (m > 81u || RD8(AF_RESULT) != 2u) return 0;
        for (uint32_t i = 0; i < m && n < 42u; i++) {
            uint32_t z = LIST[1 + i];
            if (z < 81u) zone_rect(out + 4u * n++, (int32_t)(z % 9u), (int32_t)(z / 9u));
        }
        return n;
    }
    int32_t col, row;
    if (!win_zone(&col, &row)) return 0;
    uint32_t mask = focus_mask(col, row);
    for (uint32_t k = 0; k < 9u; k++) {
        if (!(mask >> k & 1u)) continue;
        int32_t c = col + (int32_t)(k % 3u) - 1, r = row + (int32_t)(k / 3u) - 1;
        if (c < 0 || c > 8 || r < 0 || r > 8) continue;
        zone_rect(out + 4u * n++, c, r);
    }
    return n;
}

/* centre of the AF's in-focus zones, screen pixels (plain AF-C found a point) */
static int list_point(int16_t *x, int16_t *y)
{
    uint32_t m = LIST[0], k = 0;
    int32_t sc = 0, sr = 0;
    if (m > 81u) return 0;
    for (uint32_t i = 0; i < m; i++) { uint32_t z = LIST[1 + i]; if (z < 81u) { sc += (int32_t)(z % 9u); sr += (int32_t)(z / 9u); k++; } }
    if (!k) return 0;
    *x = (int16_t)((800 * (int32_t)k + 496 * sc) * 720 / 5568 / (int32_t)k);
    *y = (int16_t)((552 * (int32_t)k + 326 * sr) * 480 / 3712 / (int32_t)k);
    return 1;
}

/* centroid of the displayed frame centres, in screen pixels; 0 if none */
static int frames_point(int16_t *x, int16_t *y)
{
    uint32_t n = RD32(NFRAMES);
    if (n == 0 || n > 42u) return 0;
    int32_t sx = 0, sy = 0;
    const volatile int16_t *f = (const volatile int16_t *)FRAMES;
    for (uint32_t i = 0; i < n; i++) { sx += f[4 * i] + f[4 * i + 2]; sy += f[4 * i + 1] + f[4 * i + 3]; }
    int32_t cx = sx / (int32_t)(2u * n), cy = sy / (int32_t)(2u * n);
    if (cx < 0 || cx >= SENSOR_W || cy < 0 || cy >= SENSOR_H) return 0;
    *x = (int16_t)(cx * 720 / SENSOR_W); *y = (int16_t)(cy * 480 / SENSOR_H);
    return 1;
}

/* the AF window centre's zone, in screen pixels (a new press while our empty frames are held) */
static int window_point(int16_t *x, int16_t *y)
{
    int32_t c, r;
    if (!win_zone(&c, &r)) return 0;
    *x = (int16_t)((800 + 496 * c) * 720 / 5568); *y = (int16_t)((552 + 326 * r) * 480 / 3712);
    return 1;
}

/* IMU tick, photo / movie, menu ON or a tracking of ours still running.
 * v93 (the user: the tracking box still came up sometimes; when the tracker loses the subject during the
 * half-press, find a new sensible point and track again; where nothing is trackable, e.g. sky, plain AF-C
 * until it finds a point, then track from there): once our request is sent, the cell stays ours for the
 * whole half-press, so the stock tracking box never shows. A tracking that ends (the tracker leaves 0x202)
 * or never starts (1 s) is left (exit), plain auto-area AF-C runs with its own in-focus frames (drawn by
 * ui_cb from the AF's zone list) and, once it has been in focus for 3 ticks with zones and no subject,
 * the tracker is started again at the centre of those zones. */
#define SETTLE_MS 300u                      /* after a loss: let plain AF-C pick before a new point is taken */
#define FOCUS_TICKS 3u
/* v97 (the user: a bird of a few pixels in the sky came into focus for an instant, the tracker
 * started, lost it at once and was cancelled, and the lens ran original -> nearest -> farthest ->
 * original; where the scene does not allow tracking, do not start it): a request needs the AF in
 * focus for START_TICKS ticks in a row (~0.2 s, one flash of focus is not enough) and at least
 * MIN_POINTS phase points of its candidate tables in focus (the stock rule: |defocus - main| <
 * threshold); a tracking lost within QUICK_LOSS_MS of its start, or one that never started, is
 * not retried in this half-press: plain auto-area AF-C (stock) until the release. */
#define START_TICKS 4u
#define MIN_POINTS 3u
#define QUICK_LOSS_MS 1500u

/* phase points of tables A and B in focus by the stock rule (focus_mask without the zones) */
static uint32_t points_in_focus(void)
{
    uint32_t cnt_base = lat_cnt, thr_base = lat_thr, k = 0;
    int32_t thr = thr_base ? *(const volatile int32_t *)(thr_base + 0x38u) : 0;
    if (thr <= 0 || thr > 0x100000) thr = THR_FALLBACK;
    int32_t main = *(const volatile int32_t *)(BLOCK + 0x54u);
    for (uint32_t t = 0; t < 2u; t++) {
        uint32_t n = cnt_base ? RD16(cnt_base + (t ? 0x76CCu : 4u)) : t ? 0u : 25u;
        const volatile uint32_t *e = (const volatile uint32_t *)(t ? 0xC21B7674u : 0xC21B7354u);
        if (n > 50u) n = 50u;
        for (uint32_t i = 0; i < n; i++, e += 4) {
            if (e[2] == 3u) continue;
            int32_t d = (int32_t)e[1] - main;
            if (d < 0) d = -d;
            if (d < thr) k++;
        }
    }
    return k;
}

static void stock_track(int photo)
{
    uint32_t half = RD32(HALF) != 0u, stock = RD32(TRACKING) != 0u || tracker_on();
    uint32_t held = *ZONE_CELL == (uint32_t)ui_cb, subj = RD32(SUBJECTS) != 0u, focus = RD8(AF_RESULT) == 2u;
    latch_ptrs();
    if (focus) ui_focus_at = G.now;
    ui_focus_n = focus ? ui_focus_n + 1u : 0u;
    if (!half) { ui_yield = 0; ui_search = 0; ui_giveup = 0; }
    if (G.stk && !half) {
        EXIT_TRACK();
        G.stk = 0;
    } else if (G.stk && subj) {
        /* v92: a person / animal: the press goes back to the stock subject-detection auto area */
        EXIT_TRACK();
        G.stk = 0; ui_yield = 1; ui_search = 0;
    } else if (G.stk) {
        if (tracker_on() && !ui_started) { ui_started = 1; ui_track_at = G.now; }
        if ((ui_started && !tracker_on()) || (!ui_started && G.now - ui_req_at >= 1000u)) {
            EXIT_TRACK();                   /* lost (or never started): plain AF-C, then a new point */
            G.stk = 0; ui_search = 1; ui_lost_at = G.now; ui_focus_n = 0;
            if (!ui_started || G.now - ui_track_at < QUICK_LOSS_MS) ui_giveup = 1;   /* v97: not trackable here */
        }
    } else if (!ui_yield && !ui_giveup && half && photo && !tracker_on() && !subj && !RD32(SHOWN) && focus &&
               ui_focus_n >= START_TICKS && points_in_focus() >= MIN_POINTS) {
        int16_t req[4] = { 720, 480, 0, 0 };
        int ok = 0;
        if (ui_search)                      /* plain AF-C has settled on a point again */
            ok = G.now - ui_lost_at >= SETTLE_MS && ui_focus_n >= FOCUS_TICKS && list_point(&req[2], &req[3]);
        else if (!RD32(TRACKING) || held)   /* the first point of the press */
            ok = frames_point(&req[2], &req[3]) || window_point(&req[2], &req[3]);
        if (ok) {
            TOUCH_TRACK(req);
            G.stk = 1; ui_req_at = G.now; ui_started = 0; ui_search = 0;
        }
    }
    if (ui_yield || subj) {                 /* subject AF: everything stock */
        ui_show = UI_NONE; barrier();
        if (held) *ZONE_CELL = 0;
        return;
    }
    if (half && (G.stk || ui_search)) {
        ui_show = G.stk ? (stock && G.now - ui_focus_at < 300u ? UI_TRACK : UI_NONE) : UI_LIST;
        barrier();
        *ZONE_CELL = (uint32_t)ui_cb;
        ui_rel = G.now;
    } else if (held && G.now - ui_rel < 2000u && (G.now - ui_rel < 600u || stock)) {
        ui_show = UI_NONE;                  /* released: no frames until the stock tracking ends */
    } else {
        ui_show = UI_NONE;
        if (held) *ZONE_CELL = 0;
    }
}
#endif

static void reset_track(void)
{
    G.state = IDLE; G.has_prev = 0; G.seen = 0; G.good = 0; G.steer = 0; G.miss = 0;
}

/* dst = src resampled about its centre to sc/16 of its size (a subject that grew: sc > 16). */
static void resample(const struct tmpl *src, int32_t sc, struct tmpl *dst)
{
    int32_t tn = src->t;
    for (int32_t r = 0; r < tn; r++)
        for (int32_t c = 0; c < tn; c++) {
            /* source position in 1/16 samples: centre + (dst - centre) / scale */
            int32_t fx = (tn * 8) + ((2 * c + 1 - tn) * 8 * 16) / sc - 8, fy = (tn * 8) + ((2 * r + 1 - tn) * 8 * 16) / sc - 8;
            fx = clampi(fx, 0, (tn - 1) * 16 - 1); fy = clampi(fy, 0, (tn - 1) * 16 - 1);
            int32_t ix = fx >> 4, iy = fy >> 4, ax = fx & 15, ay = fy & 15;
            const uint8_t *q = src->px + iy * tn + ix;
            int32_t top = q[0] * (16 - ax) + q[1] * ax, bot = q[tn] * (16 - ax) + q[tn + 1] * ax;
            dst->px[r * tn + c] = (uint8_t)((top * (16 - ay) + bot * ay + 128) >> 8);
        }
    dst->contrast = src->contrast; dst->x = src->x; dst->y = src->y; dst->t = tn; dst->k = src->k;
    coarse_of(dst);
}

/* Blend 1/8 of the patch the last search matched (still in G.buf, no new read) into the template. */
static void adapt(void)
{
    int32_t tn = G.cur.t, w = tn + 2 * RF;
    for (int32_t r = 0; r < tn; r++)
        for (int32_t c = 0; c < tn; c++) {
            uint8_t *q = &G.cur.px[r * tn + c];
            *q = (uint8_t)(*q + ((int32_t)G.buf[G.fine + r * w + c] - *q) / 8);
        }
    coarse_of(&G.cur);
}

/* A match further from the last position than the near window: only taken as a jump, when it
 * is unique in the whole frame (v56: a look-alike within the wide window is not a reason to move). */
static int far_off(int32_t bx, int32_t by) { return iabs(bx - G.x) > RNEAR || iabs(by - G.y) > RNEAR; }

/* v57: the camera's AF-C search window (phase-detection cells around the window centre;
 * stock 11 x 9, the size table entry WIN4 shared with AF-S) shrunk around the track while it
 * is tracked: the camera only looks near the subject (v56 on the camera: with the stock
 * window a nearer object anywhere near the centre still took the focus). Restored as soon
 * as the track ends, the half-press is released or the menu is OFF. */
static void window_size(int on)
{
    if (on) {
        if (WIN4[0] < 1 || WIN4[0] > 25 || WIN4[1] < 1 || WIN4[1] > 11) return;
        int32_t side = G.cur.t * G.cur.k;
        /* v58: about the subject's own extent (cells 32 x 37 px): 3 x 3 up to 115 px, 5 x 3 to 151
         * (v57: 7 x 5 at 128 px, wide enough for a nearer object below the subject, RC000069) */
        int16_t w = (int16_t)clampi(2 * (side / 116) + 3, 3, 11), h = (int16_t)clampi(2 * (side / 152) + 3, 3, 9);
        if (!G.win_saved) { G.win_w = WIN4[0]; G.win_h = WIN4[1]; G.win_saved = 1; }
        if (WIN4[0] != w || WIN4[1] != h) { WIN4[0] = w; WIN4[1] = h; }
    } else if (G.win_saved) {
        WIN4[0] = (int16_t)G.win_w; WIN4[1] = (int16_t)G.win_h; G.win_saved = 0;
    }
}

#ifdef ZMOD
static void rec_tick(uint32_t y, uint32_t pitch, uint32_t n, uint32_t us);
#endif
/* v58: a time budget per tick (the IMU task must not be held: the camera measured 5..60 ms
 * ticks and up to 386 ms with v57, RC000069). The optional stages run only while the tick
 * has spent less than their budget so far: a rescale try, the whole-frame search after a
 * miss (and of the lost patch), the ambiguity re-search. */
/* v63: wall time includes the camera's own tasks preempting this one (RC000158: ticks of 14 ms
 * median; the 3 ms whole-frame budget skipped nearly every recovery search) */
#define BUDGET_WHOLE_US 20000u               /* v72: RC000135 skipped 3..8 stages a frame while lost; replayed without a budget the whole-frame search found the subject again */
#define BUDGET_RESCALE_US 14000u
#define BUDGET_AMB_US 16000u
static uint64_t t_tick;
static int within(uint32_t budget)
{
    int ok = (uint32_t)(time_us() - t_tick) < budget;
    if (!ok) G.skipped++;
    return ok;
}
static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    uint64_t t_start = t_tick = time_us();
    G.tickno++; G.now = (uint32_t)((t_start * 1049u) >> 20);   /* ms (v69: x 1049 / 2^20, no 64-bit division helper; v68's 32-bit form wrapped every 9.5 h) */
    int photo = af_auto(AF_C), movie = af_auto(AF_F);
    if (!afc_half()) {
        if (G.state != IDLE) { reset_track(); G.old_zones = zones_key(); }   /* v68: the zones of this press */
        if (!photo && (!movie || (G.tickno & 15u) == 0u)) G.size = choice();   /* movie AF-F: no half-press */
    } else if (G.state == IDLE) {
        G.size = choice(); G.state = ACQUIRE; G.seen = 0; G.half_at = G.now;   /* a new half-press: the menu choice holds for it */
    }
    {
        int16_t w = (photo || movie) && G.size ? SIZE_W[G.size] : 3, h = (photo || movie) && G.size ? SIZE_H[G.size] : 3;
        if (GROUP_SIZE[0] != w || GROUP_SIZE[1] != h) { GROUP_SIZE[0] = w; GROUP_SIZE[1] = h; }
    }
#if STOCK_TRACK
    if (G.size || G.stk || *ZONE_CELL) {          /* ON: the stock tracker, nothing of ours steers (v91: and until our frames are released) */
        fast_ticks(0); window_size(0);
        if (G.state != IDLE) reset_track();
        stock_track(photo && G.size);
        barrier(); G.busy = 0; return;
    }
#endif
    fast_ticks(afc_half() && G.size);
    if (!afc_half() || !G.size) { window_size(0); barrier(); G.busy = 0; return; }   /* movie: group size only */
    uint32_t pitch, y = frame(&pitch);
    uint32_t n = RD32(UI_COUNT);
    if (n > 81u) n = 0;
    /* v61: ticks may come faster than live-view frames: a tick on the frame already tracked
     * only steers (no search, no state change) */
    int stale = y && y == G.last_y && G.state != IDLE;
    if (y) G.last_y = y;
    if (stale) {
    } else if (!y) {
        G.good = 0;
    } else if (G.state == ACQUIRE) {
        /* v68: a quick new half-press still shows the last press's zones (RC000216: relocked on
         * the old spot): those are not a lock for 0.5 s, until the camera reports new ones */
        if (n && G.has_prev == 0 && G.now - G.half_at < STALE_MS && zones_key() == G.old_zones) n = 0;
        G.seen = n ? G.seen + 1 : 0;
        if (G.seen >= 2u && lock_zones(y, pitch, n)) G.has_prev = 0;
    } else if (G.state == TRACK) {
        int32_t bx, by, pcon = 0, soft = 0;
        int32_t px = clampi(G.x + G.vx, 24, 696), py = clampi(G.y + G.vy, 24, 456);
        int32_t rad = RNEAR + iabs(G.vx) + iabs(G.vy);
        int32_t score = search(y, pitch, &G.cur, px, py, rad > RWIDE ? RWIDE : rad, &bx, &by, &pcon);
        /* the near result, for a soft (blurred) hold if nothing below matches properly */
        int32_t s0 = score, bx0 = bx, by0 = by, pc0 = pcon, soft_cand = soft_ok(&G.cur, score, pcon, bx - px, by - py);
        if (!accepted(&G.cur, score, pcon)) {                     /* the subject changed size: the template rescaled */
            /* +-12 % and +-25 % (v56), two a tick in turn (the cost of a miss tick stays bounded) */
            static const int32_t SC[4] = { 18, 14, 20, 12 };
            for (int k = (G.miss & 1u) ? 2 : 0, e = k + 2; k < e && !accepted(&G.cur, score, pcon) && within(BUDGET_RESCALE_US); k++) {
                int32_t ax, ay, acon = 0, as;
                resample(&G.cur, SC[k], &TMP);
                as = search(y, pitch, &TMP, px, py, 32, &ax, &ay, &acon);
                int32_t tn = G.cur.t, w = tn + 2 * RF, lim = 12 * G.cur.k;
                /* re-take only near the prediction, and only where the size change itself made the
                 * match: there the unscaled template must score clearly worse (else it is a chance
                 * match on the background, which v55 replays drifted onto) */
                if (accepted(&TMP, as, acon) && iabs(ax - px) <= lim && iabs(ay - py) <= lim &&
                    as * 5 <= score_at(G.cur.px, tn, w, G.fine % w, G.fine / w) * 4) {
                    for (int32_t r = 0; r < tn; r++)
                        for (int32_t c = 0; c < tn; c++) G.cur.px[r * tn + c] = G.buf[G.fine + r * w + c];
                    G.cur.contrast = acon; coarse_of(&G.cur);
                    score = score_at(G.cur.px, tn, w, G.fine % w, G.fine / w); bx = ax; by = ay; pcon = acon; G.retakes++;
                }
            }
        }
        int32_t speed = iabs(G.vx) + iabs(G.vy);
        if (BLUR_SPEED < 0x10000 && !accepted(&G.cur, score, pcon) && speed >= BLUR_SPEED && within(BUDGET_RESCALE_US)) {
            /* v62, a fast subject smeared by its motion: match a template smeared the same way
             * (half the track's speed a tick) near the prediction; unique, held (not adapted) */
            int32_t len = clampi(speed / G.cur.k / 2, 1, G.cur.t / 3), ax, ay, acon = 0;
            smear(&G.cur, G.vx, G.vy, len, &TMP);
            int32_t as = search(y, pitch, &TMP, px, py, 48, &ax, &ay, &acon);
            if (accepted(&TMP, as, acon) && G.second >= as + imax(TMP.contrast / 8, as / 4)) {
                soft = 1; s0 = as; bx0 = ax; by0 = ay; pc0 = acon; G.blurs++;
            }
        }
        if (!accepted(&G.cur, score, pcon) && (soft || soft_cand)) {   /* blurred but where predicted and unique: hold on */
            soft = 1; score = s0; bx = bx0; by = by0; pcon = pc0;
        }
        if (!accepted(&G.cur, score, pcon) && !soft) {
            /* the whole frame (16 px candidates): near the last position a normal match; further
             * away only a jump, unique in the frame (a fast move). The template as locked (the
             * anchor: the adapted one may have drifted) on every second miss. */
            uint32_t m = G.miss & 3u;
            int anc = m != 0u && G.cur.px[0] != G.anchor.px[0];
            const struct tmpl *tt = anc ? &G.anchor : &G.cur;
            /* miss 0: the current template, whole frame; 1: the anchor near the last position;
             * 2: the anchor, whole frame; 3: nothing (bounded cost) */
            int32_t ax = 0, ay = 0, acon = 0, as = m == 3u || (m == 1u && !anc) || (m != 1u && !within(BUDGET_WHOLE_US)) ? 0x7FFF
                : search(y, pitch, tt, G.x, G.y, m == 1u ? RNEAR : -1, &ax, &ay, &acon);
            int ok = as < 0x7FFF && (far_off(ax, ay) ? jump_ok(tt, as, acon) : accepted(tt, as, acon));
            if (ok) {
                if (tt == &G.anchor) { G.cur = G.anchor; G.recovers++; }
                if (far_off(ax, ay)) { G.jumps++; G.vx = G.vy = 0; }
                score = as; bx = ax; by = ay; pcon = acon;
            }
        }
        /* v56: an ambiguous match (another place scores about as well: a repeating or blurred
         * texture) is taken nearest the last position, not the prediction, and teaches no
         * speed: the speed would otherwise carry the track along the look-alikes */
        G.dbg_score = score;
        int amb = (soft || accepted(&G.cur, score, pcon)) && G.second < score + imax(G.cur.contrast / 8, score / 4);
        if (amb && (G.vx || G.vy) && !soft && within(BUDGET_AMB_US)) {
            int32_t ax, ay, acon = 0, as = search(y, pitch, &G.cur, G.x, G.y, RNEAR, &ax, &ay, &acon);
            if (accepted(&G.cur, as, acon)) { score = as; bx = ax; by = ay; pcon = acon; }
        }
        if (soft || accepted(&G.cur, score, pcon)) {
            int32_t dx = bx - G.x, dy = by - G.y;
            if (amb) G.vx = G.vy = 0;
            else { G.vx = clampi((G.vx + 3 * dx) / 4, -VMAX, VMAX); G.vy = clampi((G.vy + 3 * dy) / 4, -VMAX, VMAX); }
            G.x = bx; G.y = by; G.miss = 0; G.good = 1;
            if (soft) G.softs++;
            else if (score * 2 <= thr(&G.cur)) adapt();          /* faster adaptation drifted onto backgrounds (v55 replays) */
        } else {
            G.good = 0; G.steer = 0;                              /* held: steering stays on the last position (v57) */
            G.vx /= 2; G.vy /= 2;
            if (G.miss++ == 0u) G.miss_at = G.now;
            if (G.now - G.miss_at >= HOLD_MS) {
                PREV = G.cur; PREV.x = G.x; PREV.y = G.y; G.has_prev = 1; G.ohits = 0;
                G.state = ACQUIRE; G.seen = 0; G.lost_at = G.now;
            }
        }
    }
    if (y && !stale && G.has_prev && G.state != TRACK && (G.tickno & (G.fast ? 3u : 1u)) == 0u && within(BUDGET_WHOLE_US)) {   /* the lost patch: anywhere (every 0.1 s) */
        int32_t bx, by, pcon = 0;
        int32_t oscore = search(y, pitch, &PREV, PREV.x, PREV.y, -1, &bx, &by, &pcon);
        int near = iabs(bx - PREV.x) <= RWIDE && iabs(by - PREV.y) <= RWIDE;
        if (near ? accepted(&PREV, oscore, pcon) : jump_ok(&PREV, oscore, pcon)) {
            if (++G.ohits >= 2u) { start_track(&PREV, bx, by); G.has_prev = 0; G.ohits = 0; }
            else PREV.x = bx, PREV.y = by;
        } else G.ohits = 0;
    }
    /* v57: steer for as long as the track is held (a short miss keeps the window, the pick and
     * the group on the last position instead of handing the camera back its own choice) */
    if (G.state == TRACK) {
        *(volatile int16_t *)(BLOCK + 0x7Eu) = (int16_t)cell_of_x(G.x);
        *(volatile int16_t *)(BLOCK + 0x80u) = (int16_t)cell_of_y(G.y);
    }
    window_size(G.state == TRACK && afc_half() && G.size);
    {   /* v61: the next period is what is left of the target after this tick's work (6..33 ms) */
        uint32_t work = (uint32_t)(time_us() - t_start) / 1000u;
        G.per_next = work + PERIOD_MIN >= TICK_TARGET_MS ? PERIOD_MIN : TICK_TARGET_MS - work;
        if (G.per_orig && G.per_at && *G.per_at == G.per_set && G.per_set != G.per_next) {
            *G.per_at = G.per_next; G.per_set = G.per_next;
        }
    }
#ifdef ZMOD
    rec_tick(y, pitch, n, (uint32_t)(time_us() - t_start));
#endif
    barrier(); G.busy = 0;
}

/* The work area: samples, row prefix sums, coarse scores, the lost patch, the scratch template. */
static void work_area(uint8_t *w)
{
    G.buf = w; G.rp = (uint16_t *)(w + IMG_BYTES); G.sc = (int16_t *)(G.rp + RP_MAX);
    G.prevp = (struct tmpl *)(void *)(G.sc + SC_MAX); G.tmpp = G.prevp + 1;
}

static int steering(void) { return G.on && G.size && G.state == TRACK && afc_half(); }

/* Main-point pick (while the track is good): among the cells of this pick's window within
 * NEAR_PX of the track, the candidate of the chosen class list nearest the track, else the
 * nearest valid point of any class. req is the stock caller's request (its r5): +4 point
 * table, entry type at +8 + 16 * index (3: skipped by the stock scan). list = {u16 count,
 * u16 mid + 1, 8-byte entries {+4 u16 point}}. */
static const uint32_t RAMRANGE_LO = 0xC0000000u;
__attribute__((noinline, used)) uint32_t pick_c(uint32_t picked, const uint8_t *list, uint32_t req)
{
    if (!steering()) { G.steer = 0; return picked; }
    uint32_t n = *(const uint16_t *)list;
    if (n == 0u || n > 96u || !readable(req, 0x20u)) { G.steer = 0; return picked; }
    uint32_t table = RD32(req + 4u);
    if (table < RAMRANGE_LO || !readable(table, 16u)) { G.steer = 0; return picked; }
    int32_t x0 = (int16_t)RD16(GRID + 0xA), y0 = (int16_t)RD16(GRID + 0xC), x1 = (int16_t)RD16(GRID + 0xE), y1 = (int16_t)RD16(GRID + 0x10);
    x0 = clampi(x0, 0, 24); y0 = clampi(y0, 0, 10); x1 = clampi(x1, 0, 24); y1 = clampi(y1, 0, 10);
    int32_t tx = G.x, ty = G.y, near = imax(NEAR_PX, G.cur.t * G.cur.k / 2);
    G.picks++;
    /* v58: no valid point near the track (RC000069: most picks, the camera then took a nearer
     * object anywhere in the window): the valid point of the window nearest the track */
    int32_t wx0 = x0, wx1 = x1, wy0 = y0, wy1 = y1;
    {
        int32_t a0 = cell_of_x(tx - near), a1 = cell_of_x(tx + near), b0 = cell_of_y(ty - near), b1 = cell_of_y(ty + near);
        if (a0 > x0) x0 = a0;
        if (a1 < x1) x1 = a1;
        if (b0 > y0) y0 = b0;
        if (b1 < y1) y1 = b1;
    }
    int32_t best[2] = { 0x7FFFFFFF, 0x7FFFFFFF }, res[2] = { -1, -1 }, rx[2] = { 0, 0 }, ry[2] = { 0, 0 };
    for (int32_t wide = 0; wide < 2 && res[0] < 0 && res[1] < 0; wide++) {
    if (wide) { x0 = wx0; x1 = wx1; y0 = wy0; y1 = wy1; }
    for (int32_t cy = y0; cy <= y1; cy++)
        for (int32_t cx = x0; cx <= x1; cx++) {
            uint32_t idx = RD16(GRID + 0x14u + (uint32_t)cy * 500u + (uint32_t)cx * 20u);
            if (idx >= 0x400u) continue;                        /* 0xFFFF: no point */
            int32_t dx = iabs(cell_px(cx) - tx), dy = iabs(cell_py(cy) - ty);
            if (!wide && (dx > near || dy > near)) continue;
            if (!readable(table + 16u * idx + 8u, 4u) || RD32(table + 16u * idx + 8u) == 3u) continue;
            int32_t d = dx * 2 + dy * 3;                        /* zones are about 64 x 42 px */
            int32_t in = 0;
            for (uint32_t i = 0; i < n; i++) if (*(const uint16_t *)(list + 4u + 8u * i) == idx) { in = 1; break; }
            for (int32_t k = 0; k <= in; k++)
                if (d < best[k]) { best[k] = d; res[k] = (int32_t)idx; rx[k] = cx; ry[k] = cy; }
        }
    if (wide) { best[1] = 0x7FFFFFFF; res[1] = -1; }          /* far off: the nearest, of any class */
    if (res[0] >= 0) { if (wide) G.pick_fb++; else G.pick_near++; }
    }
    int32_t k = res[1] >= 0 ? 1 : 0;
    if (res[k] < 0) { G.steer = 0; G.pick_none++; return picked; }   /* no valid point in the window: the camera's pick */
    G.pick_d = iabs(cell_px(rx[k]) - tx) + iabs(cell_py(ry[k]) - ty);
    G.pzx = zone_x(cell_px(rx[k])); G.pzy = zone_y(cell_py(ry[k])); G.pick_at = G.now;
    barrier(); G.steer = 1;
    return (uint32_t)res[k];
}

/* afsel_hook entry: r0 picked, r1 list, r5 = 0x101AAB98's request. */
__attribute__((naked, used)) static uint32_t pick(__attribute__((unused)) uint32_t picked,
                                                 __attribute__((unused)) const uint8_t *list)
{
    __asm__ volatile("mov r2, r5\n\tb pick_c\n");
}

/* AF-C group: centre on the zone of the steered point (the camera's own centre otherwise). */
static void group(uint32_t lr, int16_t *centre, const int16_t *size, int16_t *out)
{
    (void)size; (void)out;
    if (lr != GROUP_RETURN) return;
    G.cycles++;                                   /* v62: AF-C cycles (the research recording's rate) */
    if (!steering()) return;
    /* v71: the steered point's zone only while that pick is fresh and still on the track (RC000030:
     * the camera stops picking for seconds while the subject moves; v57..v70 kept the group on the
     * last pick's zone, the group and the green frame stayed behind); else the track's zone */
    int32_t tx = zone_x(G.x), ty = zone_y(G.y);
    if (G.steer && G.now - G.pick_at < 100u && iabs(G.pzx - tx) <= 1 && iabs(G.pzy - ty) <= 1) { tx = G.pzx; ty = G.pzy; }
    centre[0] = (int16_t)tx; centre[1] = (int16_t)ty;
    /* and the AF block's window centre (the camera rewrites it between ticks: RC000030 +0x7E) */
    *(volatile int16_t *)(BLOCK + 0x7Eu) = (int16_t)cell_of_x(G.x);
    *(volatile int16_t *)(BLOCK + 0x80u) = (int16_t)cell_of_y(G.y);
}

/* Shown zones while tracking (v62; v54..v61 showed the reported in-focus zones connected to the
 * steered point, which could sit away from the subject when the pick fell back, the user saw
 * the green frame in the wrong place): the reported in-focus zones within one zone of the
 * track's zone; when none is, the track's zone itself (the window and the pick are there). */
static void zones(uint8_t *block)
{
    if (!steering()) return;
    volatile uint16_t *L = (volatile uint16_t *)(block + 0xBC);
    uint32_t n = L[0];
    if (n > 81u) return;
    uint16_t keep[9];
    uint32_t nout = 0;
    for (uint32_t i = 1; i <= n && nout < 9u; i++) {
        uint32_t z = L[i];
        if (z >= 81u) continue;
        /* v67: only a zone overlapping the tracked subject (zone 64 x 42 px around its centre; the
         * subject the template's side): v62's +-1 zone showed focus beside it, on nothing (RC000250) */
        int32_t zcx = px_of_zone_x((int32_t)(z % 9u)), zcy = py_of_zone_y((int32_t)(z / 9u)), half = G.cur.t * G.cur.k / 2;
        if (iabs(zcx - G.x) <= half + 32 && iabs(zcy - G.y) <= half + 21) keep[nout++] = (uint16_t)z;
    }
    /* v63: none near the track: none shown (v62 showed the track's own zone, green where the
     * camera had not focused, RC000158) */
    for (uint32_t i = 0; i < nout; i++) L[1 + i] = keep[i];
    L[0] = (uint16_t)nout;
}

#ifdef ZMOD
#include "af_tracker_zmod.inc"
#else
/* Run handler (called once by the built-in loader): arm the hook cells. */
static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    if (G.on) return 1;
    /* v56 work area (features/photo/af_tracker.py WORK_BYTES, zeroed by the loader): after the
     * context, its API block and the handler slot */
    work_area((uint8_t *)vctx + WORK_OFF);
    G.api = api; G.state = IDLE; G.size = choice();
    G.on = 1; barrier();
#if !STOCK_TRACK
    *WIN_CELL = (uint32_t)group;
    *ZONE_CELL = (uint32_t)zones;           /* afzone_hook; the stock-tracker build: ui_cb (trkui_hook), set by stock_track */
    *SEL_CELL = (uint32_t)pick;
#else
    /* v97 (review of PR 50): the product installs neither afwin_hook nor afsel_hook; their cells
     * 0xC1832D30 / 0xC1832D40 belong to the card loader's status word and the ready banner's
     * QEMU test state in card builds, so the stock-tracker build never writes them */
    (void)zones; (void)group; (void)pick;
#endif
    barrier();
    *TRK_CELL = (uint32_t)tick;
    return 1;
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    (void)ctx;
    G.api = api;
    return api->set_run_handler(module_run);
}
#endif
