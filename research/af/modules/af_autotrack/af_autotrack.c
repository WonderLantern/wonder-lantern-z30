/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF auto-tracking (research SD module, 2026-11-17): Z9-like AF-C without a
 * subject. When auto-area AF-C comes into focus during a half-press and no
 * person / animal is detected, start the stock tracker on the in-focus area,
 * the way a touch on the screen does; when the half-press is released, leave
 * the tracking again.
 *
 * Stock path (static, camera scans SC000061 / SN000092):
 *   the screen touch handler (0x104F19E6) passes {720, 480, x, y} (screen
 *   pixels) to 0x10466586 -> 0x102307DC -> AF interface 0x10162EFC ->
 *   0x100774B4, which under the AF lock copies the 8 bytes into the request
 *   mailbox 0xC25A1EB4 (+0xE) and sets +0xC = 1. The AF chooser picks it up
 *   on its next frame (0x10078AE6 -> touch subject search 0x10073C76): a
 *   subject there becomes the subject frame, otherwise tracking starts there.
 *   0x1045A21C() leaves the tracking (the OK handler 0x10368B6E, state 3).
 * The module runs on the stock IMU-task tick (50 ms in photo mode), reads a
 * few words and acts at most once per half-press: it does not touch the AF
 * engine or its refresh.
 *
 * Trigger (all at one tick): half-press 0xC237F680 = 1, AF mode byte
 * 0xC237C7F9 = 2 (AF-C), AF-area byte 0xC237C7F8 = 6 (auto area), not tracking
 * (0xC237F688 = 0), tracking box not shown (0xC237F684 = 0), focus result
 * 0xC25A1E70 = 2, no subject (0xC237E3E4 = 0) and 1..42 displayed AF frames
 * (0xC237CAFC; rectangles x0 y0 x1 y1 int16 from 0xC237C874, tracking units
 * 5568 x 3712). The point is the centroid of the frame centres, scaled to the
 * 720 x 480 screen. Release: half-press 0 after a request -> 0x1045A21C().
 *
 * Run 1: arm.  Run 2: disarm and write A:\Z30\ATnnnnnn.BIN.  Power off disarms.
 * Needs the research EG with the IMU hook (build_af_log.py --module autotrack).
 * File: "AFAUTO2\0" (v1 "AFAUTO1"), u32 count, u32 requests, u32 exits, u32 ticks, u32 rec_bytes (64; v1 32),
 *       then count x struct rec, one per tick while half-pressed (and the release tick),
 *       tracking or busy.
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
typedef uint32_t (*touch_fn)(const int16_t *size_point);
#define TOUCH_TRACK ((touch_fn)0x10466587u)
typedef uint32_t (*exit_fn)(void);
#define EXIT_TRACK ((exit_fn)0x1045A21Du)
#define IMU_HOOK_CELL ((volatile uint32_t *)0xC1832D48u)
#define UI_CELL ((volatile uint32_t *)0xC1832D2Cu)      /* trkui_hook (autotrack-ui EG); v83: was D38, the menu framework's lock */

#define RD(a) (*(const volatile uint32_t *)(a))
#define RD8(a) (*(const volatile uint8_t *)(a))
#define HALF 0xC237F680u
#define SHOWN 0xC237F684u
#define TRACKING 0xC237F688u
#define AREA 0xC237C7F8u
#define AFMODE 0xC237C7F9u
#define RESULT 0xC25A1E70u
#define SUBJECTS 0xC237E3E4u
#define NFRAMES 0xC237CAFCu
#define FRAMES 0xC237C874u
#define BOX0 0xC237D59Cu
#define BOX1 0xC237D5A0u
#define MAILBOX_STATE 0xC25A1EC0u
#define SENSOR_W 5568
#define SENSOR_H 3712

struct rec {                          /* 32 bytes */
    uint32_t t_ms;
    uint8_t half, tracking, shown, result;
    uint8_t afmode, area, subjects, nframes;
    uint8_t state, action, mailbox, pad;
    int16_t px, py;                   /* requested point, screen pixels */
    uint32_t box0, box1;              /* stock tracking box */
    uint32_t ret;                     /* stock call result */
    /* v2 (2026-11-29, AFAUTO2): does the AF keep choosing points around the stock tracker while it
     * tracks (could the tracker be a hidden hint for the auto-area AF, the green zones kept)? */
    uint16_t af_mode, trk_mode;       /* 0xC25A1E90 the AF's mode (0x200 auto, 0x202 tracking); 0xC23A9CB4 the tracker's */
    uint32_t trk_x, trk_y;            /* 0xC23AA028 / 02C the tracker's output position */
    uint8_t ui_n, zones[7];           /* 0xC237D5B0 / D5BA the AF's point (zone) list for the screen */
    uint32_t main_pt;                 /* the selection block 0xC21A23C0 +0x60: this cycle's main point */
    int16_t wcx, wcy;                 /* +0x7E / +0x80 the search window centre */
    int16_t win_x0, win_y0;           /* +0x92 the search window's corner */
#ifdef UI_ZONES
    /* v3 (AFAUTO3, autotrack-ui v84): the AF's per-zone focus flag grids (11 x 11 words, rows /
     * columns 1..9 used, 1 = in focus) as 81-bit maps, bit (row - 1) * 9 + column - 1:
     * 0xC21B6BC4 (AF-C zone group), 0xC21B6DA8, 0xC21B6F8C, 0xC21B7170 (AF-S) */
    uint8_t flags[4][11];
    uint8_t drawn, filter, pad2[2];   /* frames ui_cb last drew; 1 = drawn from the flag grid */
    uint32_t pad3[4];                 /* v87: last build's main defocus, threshold, points | table A << 16, zone mask */
#endif
};
#ifdef UI_ZONES
_Static_assert(sizeof(struct rec) == 128, "rec");
#define CAP 2048u                     /* v3: 128-byte records, 256 KiB (102 s of 50 ms ticks) */
#else
_Static_assert(sizeof(struct rec) == 64, "rec");
#define CAP 8192u                     /* v2: 64-byte records, 512 KiB (410 s of 50 ms ticks) */
#endif
#define HDR 32u
enum { IDLE, SENT, DONE };            /* DONE: acted this half-press, wait for release */
enum { A_NONE, A_TOUCH, A_EXIT };

void *memcpy(void *d, const void *s, uint32_t n)
{ uint8_t *a = d; const uint8_t *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct {
    uint8_t *pool; struct rec *rec;
    uint32_t count, requests, exits, ticks, state, file_no, prev_half;
    uint64_t t0;
    volatile uint32_t on, busy;
} G;

struct context { uint32_t runs, pad; char text[40]; };

/* centroid of the displayed frame centres, in screen pixels; 0 if none */
static int centre(int16_t *x, int16_t *y)
{
    uint32_t n = RD(NFRAMES);
    if (n == 0 || n > 42u) return 0;
    int32_t sx = 0, sy = 0;
    const volatile int16_t *f = (const volatile int16_t *)FRAMES;
    for (uint32_t i = 0; i < n; i++) { sx += f[4 * i] + f[4 * i + 2]; sy += f[4 * i + 1] + f[4 * i + 3]; }
    int32_t cx = sx / (int32_t)(2u * n), cy = sy / (int32_t)(2u * n);
    if (cx < 0 || cx >= SENSOR_W || cy < 0 || cy >= SENSOR_H) return 0;
    *x = (int16_t)(cx * 720 / SENSOR_W);
    *y = (int16_t)(cy * 480 / SENSOR_H);
    return 1;
}

#ifdef UI_ZONES
/* v79..v82: the screen draws auto-area frames instead of the stock tracking box (trkui_hook).
 * v81 listed the AF's in-focus zones near the tracker; v82 (AT000044: that list, selection block
 * +0xBC, is frozen while the stock tracker runs, and the frames moved in whole zones every 50 ms):
 * UI_CELL holds ui_cb, which the hook calls on every frame list build (UI task) with the AF
 * message. It lays a cluster of zone-sized frames (484 x 314, pitch 496 x 326, tracking units)
 * over the live tracking box of the message (+0x2CA in box mode +0x24 = 1, else +0x42): as many
 * columns / rows as cover the box (1..3), centred on it, so the frames move with the stock box.
 * The tick only decides whether to show them: while the module's tracking runs and the AF was
 * in focus (0xC25A1E70 = 2) within the last 300 ms. After the release the cell stays set with no
 * frames until the stock tracking has ended (at most 1 s), so the tracking box does not flash. */
static volatile uint32_t ui_show, ui_calls, ui_moves, ui_filter, ui_shown;
static uint32_t ui_last, ui_rel, ui_focus_at, ui_fresh_at, ui_hash;
#define FLAGS ((const volatile uint32_t *)0xC21B6BC4u)   /* AF-C zone group focus flags, 11 x 11 words */

/* v86: the frames are the fixed auto-area AF-C zones (9 x 9, 484 x 314 at 558 + 496 col, 395 + 326 row).
 * v87 (AT000061: frames on low-contrast / wrong spots, and one or two frames where the whole 3 x 3 was
 * in focus): the in-focus zones are decided the stock AF-C way (0x101AA128): every point of the AF's
 * candidate table whose defocus is within the stock threshold of the main point's is in focus, and its
 * zone is drawn if it lies in the 3 x 3 around the tracker (the zone of the AF search window centre,
 * selection block +0x7E/+0x80, which follows the stock tracker). The stock data (static, 0x101AADD6
 * via 0x101AC9D8, and 0x101AA128):
 *   tables A 0xC21B7354 / B 0xC21B7674, 50 entries of 16 bytes {u16 cell x, u16 cell y, s32 defocus,
 *   u32 type (3 = no point), u32}; the main point is entry +0x60 of A (+0x64 = 1) or B, its cell at
 *   +0x50/+0x52, its defocus at +0x54; counts u16 at [0xC1885218] + 4 (A) / + 0x76CC (B);
 *   threshold s32 at [0xC188522C] + 0x38. Phase cell -> zone: column cx / 2, row as win_zone.
 * Checked on every frame list build; nothing while the AF reports no focus or the half-press is off. */
#define BLOCK 0xC21A23C0u
/* v89 (AT000059 + photo: the frames sat right of the subject; the stock's own main zone +0x6C/+0x6E
 * is about (cx - 1) / 2, not cx / 2): cell -> zone through the stock tables (0x101AA128):
 * P = [0xC188521C]; set = [P + 0x20] (0..2), sub = [P + 0x1A8] (table A) / [P + 0x1AC] (B) (0..3);
 * e = 0xC1885374 + set * 48 + sub * 12; column = s16 [[e + 4] + 4 * cx], row = s16 [[e + 8] + 2 * cy];
 * -1: the cell lies outside the zones. If the chain is not readable: the fit of the stock tracking
 * box (same coordinates as the zone frames) against the search window centre over three logs
 * (AT000061 / 0124 / 0073): x = 190 * cx + 510, y = 284 * cy + 450 (the +0x6C/+0x6E zone and the
 * EG's boot tables do not match the tracking data). */
static int32_t fit_col(int32_t cx) { int32_t c = (190 * cx + 510 - 558) / 496; return c < 0 ? 0 : c > 8 ? 8 : c; }
static int32_t fit_row(int32_t cy) { int32_t r = (284 * cy + 450 - 395) / 326; return r < 0 ? 0 : r > 8 ? 8 : r; }
static uint32_t zmap_x, zmap_y;               /* this build's stock tables, 0 = defaults */

static int in_ram(uint32_t a) { return a >= 0xC1800000u && a < 0xC1900000u && !(a & 1u); }

/* v90 (review): the three AF pointers are only dereferenced (in the UI task) after the IMU tick has
 * seen the same value twice in a row inside DRAM 0xC0000000..0xC3FFFFFF or 0xC8000000..0xC8FFFFFF
 * (where the camera's parameter block was seen, 0xC8760900); otherwise 0 = not usable */
static volatile uint32_t lat_cnt, lat_thr, lat_P;
static uint32_t prev_cnt, prev_thr, prev_P;
static int ptr_ok(uint32_t a) { return !(a & 3u) && ((a >= 0xC0000000u && a < 0xC3FF0000u) || (a >= 0xC8000000u && a < 0xC8FF0000u)); }
static void latch_ptrs(void)
{
    uint32_t c = *(const volatile uint32_t *)0xC1885218u, t = *(const volatile uint32_t *)0xC188522Cu, P = *(const volatile uint32_t *)0xC188521Cu;
    lat_cnt = c == prev_cnt && ptr_ok(c) ? c : 0u;
    lat_thr = t == prev_thr && ptr_ok(t) ? t : 0u;
    lat_P = P == prev_P && ptr_ok(P) ? P : 0u;
    prev_cnt = c; prev_thr = t; prev_P = P;
}

static void zone_tables(uint32_t table_a)
{
    zmap_x = zmap_y = 0;
    uint32_t P = lat_P;
    if (!P) return;
    uint32_t set = *(const volatile uint32_t *)(P + 0x20u), sub = *(const volatile uint32_t *)(P + (table_a ? 0x1A8u : 0x1ACu));
    if (set > 2u || sub > 3u) return;
    uint32_t e = 0xC1885374u + set * 48u + sub * 12u;
    uint32_t xt = *(const volatile uint32_t *)(e + 4u), yt = *(const volatile uint32_t *)(e + 8u);
    if (in_ram(xt) && in_ram(yt)) { zmap_x = xt; zmap_y = yt; }
}

/* 0 when the cell has no zone */
static int cell_zone(int32_t cx, int32_t cy, int32_t *col, int32_t *row)
{
    if (cx < 0 || cx > 24 || cy < 0 || cy > 10) return 0;
    /* drawn by the tracking-box fit (it matches where the subject is on the screen); the stock
     * table's zone for the window centre is only logged (ui_dbg[2] bits 20..27) */
    int32_t c = fit_col(cx), r = fit_row(cy);
    if (c < 0 || c > 8 || r < 0 || r > 8) return 0;
    *col = c; *row = r;
    return 1;
}

static uint32_t ztab_centre;                  /* stock table zone of the window centre: col | row << 4, 0xFF none */

static int32_t win_zone(int32_t *col, int32_t *row)
{
    int32_t cx = *(const volatile int16_t *)(BLOCK + 0x7Eu), cy = *(const volatile int16_t *)(BLOCK + 0x80u);
    zone_tables(*(const volatile uint16_t *)(BLOCK + 0x64u) != 0u);
    ztab_centre = 0xFFu;
    if (zmap_x && cx >= 0 && cx <= 24 && cy >= 0 && cy <= 10)
        ztab_centre = (uint32_t)(*(const volatile int16_t *)(zmap_x + 4u * (uint32_t)cx) & 15) |
                      (uint32_t)(*(const volatile int16_t *)(zmap_y + 2u * (uint32_t)cy) & 15) << 4;
    return cell_zone(cx, cy, col, row);
}

static int window_point(int16_t *x, int16_t *y)
{
    int32_t c, r;
    if (!win_zone(&c, &r)) return 0;
    *x = (int16_t)((800 + 496 * c) * 720 / 5568); *y = (int16_t)((552 + 326 * r) * 480 / 3712);
    return 1;
}

static volatile uint32_t ui_dbg[4], ui_ptr[2];
#define THR_FALLBACK 4000          /* v88: used only when the stock threshold cannot be read (logged) */           /* last build: main defocus, threshold, count | table, zone mask */

/* bit (dr + 1) * 3 + dc + 1 of the 3 x 3 around (col, row): zones holding an in-focus point */
static uint32_t focus_mask(int32_t col, int32_t row)
{
    uint32_t a_main = *(const volatile uint16_t *)(BLOCK + 0x64u) != 0u;
    uint32_t cnt_base = lat_cnt, thr_base = lat_thr;
    uint32_t cnt_ok = cnt_base != 0u, thr_ok = thr_base != 0u;
    int32_t thr = thr_ok ? *(const volatile int32_t *)(thr_base + 0x38u) : 0;
    uint32_t fallback = 0;
    if (thr <= 0 || thr > 0x100000) { thr = THR_FALLBACK; fallback = 1; }
    int32_t main = *(const volatile int32_t *)(BLOCK + 0x54u);
    uint32_t mask = 0, cnt_all = 0;
    for (uint32_t t = 0; t < 2u; t++) {                /* A and B: both tables' points count */
        uint32_t n = cnt_ok ? *(const volatile uint16_t *)(cnt_base + (t ? 0x76CCu : 4u)) : t ? 0u : 25u;   /* fallback: A's 5 x 5 window */
        const volatile uint32_t *e = (const volatile uint32_t *)(t ? 0xC21B7674u : 0xC21B7354u);
        if (n > 50u) n = 50u;
        cnt_all += n;
        for (uint32_t i = 0; i < n; i++, e += 4) {
            if (e[2] == 3u) continue;
            int32_t d = (int32_t)e[1] - main;
            if (d < 0) d = -d;
            if (d >= thr) continue;
            int32_t pc, pr;
            if (!cell_zone((int32_t)(e[0] & 0xFFFFu), (int32_t)(e[0] >> 16), &pc, &pr)) continue;
            int32_t dc = pc - col, dr = pr - row;
            if (dc < -1 || dc > 1 || dr < -1 || dr > 1) continue;
            mask |= 1u << ((dr + 1) * 3 + dc + 1);
        }
    }
    ui_dbg[0] = (uint32_t)main; ui_dbg[1] = (uint32_t)thr;
    ui_dbg[2] = cnt_all | a_main << 16 | fallback << 17 | (uint32_t)!cnt_ok << 18;
    ui_dbg[3] = mask;
    ui_ptr[0] = cnt_base; ui_ptr[1] = thr_base;
    ui_dbg[2] |= (uint32_t)(zmap_x != 0u) << 19 | ztab_centre << 20;
    return mask;
}

static uint32_t ui_cb(const uint8_t *msg, int16_t *out)
{
    (void)msg;
    ui_calls++;
    int32_t col, row;
    if (!ui_show || !RD(HALF) || !win_zone(&col, &row)) { ui_shown = 0; return 0; }
    uint32_t mask = focus_mask(col, row);
    if (mask != ui_last) { ui_last = mask; ui_moves++; }
    uint32_t n = 0;
    for (uint32_t k = 0; k < 9u; k++) {
        if (!(mask >> k & 1u)) continue;
        int32_t c = col + (int32_t)(k % 3u) - 1, r = row + (int32_t)(k / 3u) - 1;
        if (c < 0 || c > 8 || r < 0 || r > 8) continue;
        int16_t *q = out + 4u * n++;
        q[0] = (int16_t)(558 + 496 * c); q[1] = (int16_t)(395 + 326 * r);
        q[2] = (int16_t)(q[0] + 484); q[3] = (int16_t)(q[1] + 314);
    }
    ui_shown = n;
    return n;
}

/* v86 research snapshot (v87: the selection block's first 0x100 bytes and the candidate tables A / B,
 * 0xC21B7354..0xC21B7994), every tracking tick, at most SNAPS times; saved after the records. */
#define SNAP_BASE 0xC21A23C0u
#define SNAP_BYTES 0x740u              /* 0x100 block bytes + 0x640 table bytes */
#define SNAPS 200u
static uint8_t *snap_buf; static uint32_t snap_n;

static void snap_tick(uint32_t stock, uint32_t t_ms)
{
    if (!snap_buf || !stock || snap_n >= SNAPS) return;
    uint8_t *d = snap_buf + snap_n * (16u + SNAP_BYTES);
    *(uint32_t *)d = t_ms; *(uint32_t *)(d + 4) = RD(RESULT);
    *(uint32_t *)(d + 8) = *(const volatile uint32_t *)0xC1885218u; *(uint32_t *)(d + 12) = *(const volatile uint32_t *)0xC188522Cu;   /* v88: the two pointers */
    const volatile uint32_t *w = (const volatile uint32_t *)SNAP_BASE, *tb = (const volatile uint32_t *)0xC21B7354u;
    for (uint32_t i = 0; i < 0x40u; i++) ((uint32_t *)(d + 16))[i] = w[i];
    for (uint32_t i = 0; i < 0x190u; i++) ((uint32_t *)(d + 16 + 0x100))[i] = tb[i];
    snap_n++;
}

static void flag_map(uint32_t base, uint8_t *m)
{
    for (uint32_t i = 0; i < 11u; i++) m[i] = 0;
    for (uint32_t r = 0; r < 9u; r++)
        for (uint32_t c = 0; c < 9u; c++)
            if (*(const volatile uint32_t *)(base + 4u * ((r + 1u) * 11u + c + 1u)) == 1u) {
                uint32_t bit = r * 9u + c; m[bit >> 3] |= (uint8_t)(1u << (bit & 7u));
            }
}

static void ui_frames(struct rec *r)
{
    uint32_t stock = r->tracking || *(const volatile uint16_t *)0xC23A9CB4u == 0x202u;
    uint32_t now = (uint32_t)((time_us() - G.t0) / 1000u);
    if (r->result == 2u) ui_focus_at = now;
    latch_ptrs();
    uint32_t hash = 0;
    for (uint32_t i = 12u; i < 109u; i++) hash = hash * 31u + FLAGS[i];
    if (hash != ui_hash) { ui_hash = hash; ui_fresh_at = now; }
    ui_filter = now - ui_fresh_at < 500u;
    /* v85 (AT000073: a quick press-release still flashed the tracking box): the cell is set as soon
     * as the touch request is sent, not when the stock tracking has started (it starts 0.05-0.4 s
     * later, after a quick release too), and after the release it stays set with no frames for at
     * least 1 s and while the stock tracking runs, at most 2 s. */
    if (G.state == SENT) {
        ui_show = stock && now - ui_focus_at < 300u;
        *UI_CELL = (uint32_t)ui_cb;
        ui_rel = now;
        r->pad = 3;
    } else if (*UI_CELL && now - ui_rel < 2000u && (now - ui_rel < 600u || stock)) {
        ui_show = 0; r->pad = 4;                 /* released: no frames until the stock tracking ends */
    } else {
        ui_show = 0; *UI_CELL = 0;
    }
    snap_tick(*(const volatile uint16_t *)0xC23A9CB4u == 0x202u, now);
    flag_map(0xC21B6BC4u, r->flags[0]); flag_map(0xC21B6DA8u, r->flags[1]);
    flag_map(0xC21B6F8Cu, r->flags[2]); flag_map(0xC21B7170u, r->flags[3]);
    r->drawn = (uint8_t)ui_shown; r->filter = (uint8_t)ui_filter;
    for (uint32_t i = 0; i < 4u; i++) r->pad3[i] = ui_dbg[i];
    const volatile uint16_t *L = (const volatile uint16_t *)(0xC21A23C0u + 0xBCu);   /* the AF's in-focus list */
    uint32_t n = L[0];
    r->ui_n = (uint8_t)(n > 255u ? 255u : n);
    for (uint32_t i = 0; i < 7u; i++) r->zones[i] = i < n ? (uint8_t)L[1 + i] : 0xFFu;
}
#endif

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    G.ticks++;
    struct rec r;
    memset(&r, 0, sizeof r);
    r.half = RD(HALF) != 0; r.tracking = RD(TRACKING) != 0; r.shown = RD(SHOWN) != 0;
    r.result = (uint8_t)RD(RESULT); r.afmode = RD8(AFMODE); r.area = RD8(AREA);
    r.subjects = (uint8_t)RD(SUBJECTS); r.nframes = (uint8_t)RD(NFRAMES);
#ifdef UI_ZONES
    /* v86: a new press may start while the screen's tracking flag F688 of the last one is still set
     * (it clears ~0.4 s after the exit, the tracker itself stops within one tick): wait only for the
     * tracker (0xC23A9CB4 != 0x202); the point is the AF window centre when our frames are shown */
    uint32_t idle_ok = *(const volatile uint16_t *)0xC23A9CB4u != 0x202u && (!r.tracking || *UI_CELL) && !r.shown;
    if (G.state == IDLE && r.half && r.afmode == 2u && r.area == 6u && idle_ok &&
        r.result == 2u && r.subjects == 0u && (centre(&r.px, &r.py) || window_point(&r.px, &r.py))) {
#else
    if (G.state == IDLE && r.half && r.afmode == 2u && r.area == 6u && !r.tracking && !r.shown &&
        r.result == 2u && r.subjects == 0u && centre(&r.px, &r.py)) {
#endif
        int16_t req[4] = { 720, 480, r.px, r.py };
        r.ret = TOUCH_TRACK(req);
        r.action = A_TOUCH; G.requests++; G.state = SENT;
    } else if (G.state != IDLE && !r.half) {
        if (G.state == SENT) { r.ret = EXIT_TRACK(); r.action = A_EXIT; G.exits++; }
        G.state = IDLE;
    }

#ifdef UI_ZONES
    ui_frames(&r);
#elif defined(SHOW_ZONES)
    /* v3 (AT000116: while the stock tracker runs, the AF's search-window centre +0x7E/+0x80 follows
     * it, but the screen's zone list stays as it was): an experiment, the zone list rewritten every
     * tick to the 3 x 3 zones around the window centre, to see whether the screen draws them */
    if (G.state == SENT && (r.tracking || *(const volatile uint16_t *)0xC23A9CB4u == 0x202u)) {
        int32_t cx = *(const volatile int16_t *)(0xC21A23C0u + 0x7Eu), cy = *(const volatile int16_t *)(0xC21A23C0u + 0x80u);
        int32_t px = (800 + 248 * (cx - 1)) * 720 / 5568, py = (552 + 326 * 7 * (cy - 1) / 8) * 480 / 3712;
        int32_t zx = (px * 5568 / 720 - 800 + 248) / 496, zy = (py * 3712 / 480 - 552 + 163) / 326;
        zx = zx < 1 ? 1 : zx > 7 ? 7 : zx; zy = zy < 1 ? 1 : zy > 7 ? 7 : zy;
        volatile uint16_t *L = (volatile uint16_t *)0xC237D5BAu;
        uint32_t k = 0;
        L[k++] = (uint16_t)(zy * 9 + zx);
        for (int32_t dy = -1; dy <= 1; dy++) for (int32_t dx = -1; dx <= 1; dx++)
            if (dx || dy) L[k++] = (uint16_t)((zy + dy) * 9 + zx + dx);
        *(volatile uint32_t *)0xC237D5B0u = k;
        r.pad = 1;
#ifdef HIDE_TRACKING
        /* v78 (AT000037: the rewritten list was not drawn, the tracking box was): the screen's
         * "tracking" flag 0xC237F688 cleared too, so the screen might draw the auto-area zones */
        *(volatile uint32_t *)TRACKING = 0;
        r.pad = 2;
#endif
    }
#endif
    r.state = (uint8_t)G.state; r.mailbox = RD8(MAILBOX_STATE);
    r.box0 = RD(BOX0); r.box1 = RD(BOX1);
    r.af_mode = *(const volatile uint16_t *)0xC25A1E90u; r.trk_mode = *(const volatile uint16_t *)0xC23A9CB4u;
    r.trk_x = RD(0xC23AA028u); r.trk_y = RD(0xC23AA02Cu);
#ifndef UI_ZONES
    {
        uint32_t n = RD(0xC237D5B0u);
        r.ui_n = (uint8_t)(n > 255u ? 255u : n);
        for (uint32_t i = 0; i < 7u; i++) r.zones[i] = i < n ? (uint8_t)*(const volatile uint16_t *)(0xC237D5BAu + 2u * i) : 0xFFu;
    }
#endif
#ifdef UI_ZONES
    /* v79: what the screen made of it, packed into ret on ticks without a call: frame kind
     * 0xC181A27E | message +0x61 / +0x62 (0xC237C815 / C816, a nibble each) << 8 |
     * v82: frame list builds (ui_cb calls) since the last tick << 16 | tracking box moves seen by ui_cb << 24 */
    if (!r.action) {
        uint32_t calls = ui_calls, moves = ui_moves;
        ui_calls = 0; ui_moves = 0;
        r.ret = RD8(0xC181A27Eu) | (uint32_t)((RD8(0xC237C815u) & 15u) << 4 | (RD8(0xC237C816u) & 15u)) << 8 |
                (calls > 255u ? 255u : calls) << 16 | (moves > 255u ? 255u : moves) << 24;
    }
#endif
    r.main_pt = RD(0xC21A23C0u + 0x60u);
    r.wcx = *(const volatile int16_t *)(0xC21A23C0u + 0x7Eu); r.wcy = *(const volatile int16_t *)(0xC21A23C0u + 0x80u);
    r.win_x0 = *(const volatile int16_t *)(0xC21A23C0u + 0x92u); r.win_y0 = *(const volatile int16_t *)(0xC21A23C0u + 0x94u);
    if ((r.half || G.prev_half || r.tracking || r.action || G.state != IDLE) && G.count < CAP) {
        r.t_ms = (uint32_t)((time_us() - G.t0) / 1000u);
        G.rec[G.count++] = r;
    }
    G.prev_half = r.half;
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
#ifdef UI_ZONES
    *UI_CELL = 0;
#endif
    uint32_t *h = (uint32_t *)G.pool;
    h[0] = 0x55414641u; h[1] = sizeof(struct rec) == 128u ? 0x00334F54u : 0x00324F54u;   /* "AFAUTO3" (128-byte) / "AFAUTO2" (64-byte records) */
    h[2] = G.count; h[3] = G.requests; h[4] = G.exits; h[5] = G.ticks; h[6] = sizeof(struct rec); h[7] = 0;
    char path[24] = "A:\\Z30\\AT000000.BIN";
    uint32_t sec = (uint32_t)(time_us() / 1000000u) + G.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    uint32_t bytes = HDR + G.count * sizeof(struct rec);
#ifdef UI_ZONES
    /* v86: the snapshot block right after the records: "SNAP", base, bytes, count, then count x
     * { u32 t_ms, result, box0, box1; u8 block[bytes] } */
    {
        uint32_t *b = (uint32_t *)(G.pool + bytes);
        b[0] = 0x50414E53u; b[1] = SNAP_BASE; b[2] = SNAP_BYTES; b[3] = snap_n;
        memcpy(b + 4, snap_buf, snap_n * (16u + SNAP_BYTES));
        h[7] = bytes;
        bytes += 16u + snap_n * (16u + SNAP_BYTES);
    }
#endif
    shared_clean(G.pool, bytes);
    int32_t fd = FS_OPEN(path, 0x20);
    int ok = fd >= 0 && write_all(fd, G.pool, bytes);
    if (fd >= 0) FS_CLOSE(fd);
    char *p = c->text;
    if (!ok) { put_s(&p, "Save failed "); put_u(&p, (uint32_t)fd); }
    else { put_s(&p, "Saved R"); put_u(&p, G.requests); put_s(&p, " X"); put_u(&p, G.exits); put_s(&p, " T"); put_u(&p, G.count); }
    *p = 0;
    return api->set_text(c->text);
}

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (!G.pool) {
#ifdef UI_ZONES
        G.pool = POOL_ALLOC(HDR + CAP * sizeof(struct rec) + 16u + SNAPS * (16u + SNAP_BYTES), 0);
        if (G.pool) snap_buf = G.pool + HDR + CAP * sizeof(struct rec) + 16u;
#else
        G.pool = POOL_ALLOC(HDR + CAP * sizeof(struct rec), 0);
#endif
        if (!G.pool) return say_s(api, c, "No memory");
        G.rec = (struct rec *)(G.pool + HDR);
    }
    if (G.on) return save(api, c);
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say_s(api, c, "No IMU hook: flash research EG");
    if (*IMU_HOOK_CELL && *IMU_HOOK_CELL != (uint32_t)tick) return say_s(api, c, "IMU hook in use");
#ifdef UI_ZONES
    if (*(const volatile uint16_t *)0x101915A6u == 0xF896u) return say_s(api, c, "No frame hook: flash v83 EG");
#endif
    memset(G.pool, 0, HDR);
#ifdef UI_ZONES
    snap_n = 0;
#endif
    G.count = G.requests = G.exits = G.ticks = G.prev_half = 0; G.state = IDLE;
    G.t0 = time_us();
    barrier();
    G.on = 1; barrier();
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say_s(api, c, "Auto-tracking armed, Run=save");
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, "AF auto-tracking ready"); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
