/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF-C background tracker (research SD module, v45, 2026-11-23).
 *
 * User: the auto-area AF-C zone group should follow a background tracker
 * instead of jumping every cycle, with no tracking box.
 *
 * v40 (WP000079) and static work: auto-area AF-C picks the main point in
 * 0x101AAB98, which scans the search window (selection block 0xC21A23C0
 * +0x92) over the 25 x 11 cell grid G = 0xC21B1200 (cell (x, y) at
 * G + y * 500 + x * 20: +0x14 u16 point index, 0xFFFF none; +0x18 s32 value),
 * sorts the candidates into classes and takes the median of one class with
 * 0x101ACF20 (call 0x101AAD4A). The median ignores where the main point was,
 * so the point, and the zone group built around it, jumps.
 *
 * Needs the research EG with afsel_hook (tools/build_af_log.py --module track,
 * the same EG as hyst): after the stock median, cb(picked, list) runs here and
 * returns the point to use. list = {u16 n, u16 mid + 1, n x {+4 u16 point,
 * +8 s32 value}}. The result is always one of the list's points.
 *
 * v41 on a camera (TK000103/129/165): the returned point jumped far less than
 * the stock median, yet the group looked the same. 0x101AADD8 runs the pick
 * twice per AF cycle, A in window +0x92 and B in window +0x9A, and keeps one
 * of them as the main point (+0x60 / +0x7C, B classes + 5); v41 fed both into
 * one track, mapped B's candidates with A's window (the unmapped picks) and
 * returned the far stock pick while coasting (a quarter of the picks).
 *
 * Tracker (only while half-pressed in auto-area AF-C; dropped otherwise):
 * position and velocity on the cell grid in 1/16 cell (alpha-beta filter,
 * alpha 1/2, beta 1/8, |v| <= 1.5 cells per cycle). The window of the current
 * call is the copy 0x101AAB98 puts at G + 0xA; the call is A when it equals
 * block +0x92. Each pick returns the candidate nearest the predicted track
 * (Chebyshev, ties to the value nearest the stock median's), A and B alike.
 * Only A updates the track: within RADIUS cells it is measured; otherwise
 * the track coasts (v decays) and after LOST such A picks in a row it
 * restarts on the stock pick. No candidate cells are changed and no tables
 * are written.
 * v42 on a camera (TK000076/134): with the main point steered the screen group
 * still moved almost as often. The returned point wanders within the radius
 * around the track (the median's class list rarely has a point right on it),
 * and a zone is about 2.8 cells wide, so the 3 x 3 group still flips. The
 * stock group centre itself moved more than one zone in 190 of 499 builds
 * (v40 WP000079, caller 0x101A9F98).
 *
 * v43 also needs afwin_hook (cell 0xC1832D30): 0x101AA128 builds the AF-C
 * group with 0x101A9F64 -> 0x101A9F98 builder(centre, 3 x 3), centre = the
 * main point's zone (1..9 per axis, from block +0x50 / +0x64); in this branch
 * the centre is used for nothing else. Group stabiliser (per half-press, zone
 * space, 1/16 zone): f += (stock centre - f) / 2; the centre shown moves to
 * round(f) only when f is more than 0.75 zone away from it. Steering presets
 * write it into the builder's centre before the 3 x 3 is built.
 * v43 on a camera (screen only): stock / shown centre moves 741/741 shadow,
 * 293/235 and 355/289 steered: jumps of two zones went straight through.
 * v44: f += (stock centre - f) / 4; the shown centre steps one zone towards
 * f when f is at least one zone away, at most once every two group builds.
 * User (2026-11-23): in a large group such as 9 x 7 the green zones must be
 * connected (around (3,3) only (3,4), (3,2), (4,3), (2,3) count); a zone whose
 * vertical plus horizontal gap to the others is 2 or more is dropped. With
 * afzone_hook (cell 0xC1832D2C), after 0x101AA128 wrote block +0xBC =
 * {u16 count, u16 zone[]} (zone = (row - 1) * 9 + column - 1), only the
 * 4-connected component of the shown centre zone (or of the listed zone
 * nearest to it) is kept, centre first (v44; replaced in v45, below). Presets
 * 2 and 3 also set the AF-C group size (0xC18851AA: w, h); 3 x 3 otherwise.
 * v44 on a camera (TK000056/147/207): the shown centre was steady (moves of
 * more than one zone 267 -> 5 and 297 -> 0), but keeping only the zones
 * connected to the centre left a single zone in about 30 % of the lists
 * (the stock in-focus zones are often scattered). User: groups larger than
 * the stock 3 x 3 must be connected, but a failed check must never blank the
 * display or the focus; only that zone is given up.
 * v45 zone list: each zone keeps its last three AF cycles (in focus or not);
 * a zone inside the current group window counts when it was in focus in at
 * least two of them; a counted zone is shown only if a zone directly above,
 * below, left or right of it counts too (an isolated one, gap >= 2, is given
 * up); the group centre comes first. If nothing would be shown, the stock list
 * is kept. Groups 5 x 5 and 7 x 7.
 * Every IMU tick in AF-C half-press, the zone list shown on screen
 * (0xC237D5B0 count, 0xC237D5BA zone numbers, row * 9 + column) and the main
 * point +0x60 are logged when they change, to measure what the user sees.
 *
 * Presets (Run): 0 shadow (tracker runs and is logged, stock pick returned),
 * 1 track RADIUS 2 / LOST 8, 2 track RADIUS 3 / LOST 12, then off (hooks
 * released). Each Run saves A:\Z30\TKnnnnnn.BIN for the preset just used and
 * shows "S<n> c<picks> g<stock group centre moves>/<shown centre moves>
 * d<zones dropped as unconnected>".
 * File: "AFTRAK2\0", u32 count, u32 preset, u32 rec bytes, u32 picks,
 * u32 changed, u32 unmapped, then records (24 bytes, kind 1 pick, 2 screen,
 * 3 group centre: stock and shown, 4 zone list: zones in / kept).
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
#define SEL_CELL ((volatile uint32_t *)0xC1832D40u)
#define SEL_SITE 0x101ACF20u              /* stock: push {r4-r6,lr} = 0xB570 */
#define BLOCK 0xC21A23C0u
#define GRID 0xC21B1200u
#define HALF 0xC237F680u
#define AREA 0xC237C7F8u
#define AFMODE 0xC237C7F9u
#define RD8(a) (*(const volatile uint8_t *)(a))
#define RD16(a) (*(const volatile uint16_t *)(a))
#define RDS16(a) (*(const volatile int16_t *)(a))
#define RD32(a) (*(const volatile uint32_t *)(a))
#define GRID_W 25
#define GRID_H 11
#define MAXN 96u                          /* candidates considered (window is at most 11 x 9) */
#define NONE 0xFFFFu

struct rec {                              /* 24 bytes */
    uint32_t ms;
    uint8_t kind, event;                  /* kind 1: pick; event: see EV_* */
    uint16_t n, picked, result;
    int8_t sx, sy, rx, ry;                /* stock pick / returned point cell, -1 unmapped */
    int16_t tx, ty;                       /* track after the update, 1/16 cell */
    uint8_t call, preset;                 /* call: 0 A (+0x92), 1 B (other window) */
    uint16_t pad;
};
struct screen {                           /* 24 bytes, kind 2 */
    uint32_t ms;
    uint8_t kind, count;                  /* zones on screen */
    uint16_t main;                        /* block +0x60 */
    uint16_t zone[8];                     /* first eight zone numbers */
};
struct group {                            /* 24 bytes, kind 3 */
    uint32_t ms;
    uint8_t kind, steer;
    int8_t zx, zy;                        /* stock group centre (zone 1..9) */
    int8_t ox, oy;                        /* centre used */
    int16_t fx, fy;                       /* filter, 1/16 zone */
    uint8_t pad[10];
};
_Static_assert(sizeof(struct rec) == 24, "rec");
_Static_assert(sizeof(struct screen) == 24, "screen");
struct zrec {                             /* 24 bytes, kind 4 */
    uint32_t ms;
    uint8_t kind, steer, nin, nout;
    uint8_t seed, centre, pad[14];
};
_Static_assert(sizeof(struct group) == 24, "group");
_Static_assert(sizeof(struct zrec) == 24, "zrec");
#define ZONE_CELL ((volatile uint32_t *)0xC1832D2Cu)
#define ZONE_SITE 0x101AB016u             /* stock: mov r1,r6 = 0x4631 */
#define GROUP_SIZE ((volatile int16_t *)0xC18851AAu)
#define WIN_CELL ((volatile uint32_t *)0xC1832D30u)
#define WIN_SITE 0x101D8F54u              /* stock: push {r4,lr} = 0xB510 */
#define GROUP_RETURN 0x101A9F9Du          /* bl 0x101D8F54 at 0x101A9F98 */
enum { EV_START = 1, EV_SAME = 2, EV_MOVED = 3, EV_COAST = 4, EV_RESTART = 5, EV_UNMAPPED = 6, EV_B = 7 };
#define UI_COUNT 0xC237D5B0u
#define UI_ZONES 0xC237D5BAu
#define HDR 32u
#define CAP 40000u
#define NP 4u
#define STOCK (NP - 1u)

void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct {
    uint8_t *pool;
    volatile uint32_t on, sel, busy, count, ms, file_no;
    volatile uint32_t picks, changed, unmapped, afc_ticks;
    int32_t active, px, py, vx, vy, miss;
    int32_t gactive, fx, fy, gx, gy, hold;
    volatile uint32_t dropped;
    uint8_t hist[81];
    volatile uint32_t groups, gmoves, smoves;
    int32_t lzx, lzy, lox, loy;
    struct screen last;
} G;
struct context { uint32_t runs, pad; char text[48]; };

static int32_t radius(void) { return G.sel == 2 ? 3 : 2; }
static int32_t lost(void) { return G.sel == 2 ? 12 : 8; }
static int32_t iabs(int32_t v) { return v < 0 ? -v : v; }
static int32_t clampv(int32_t v) { return v > 24 ? 24 : v < -24 ? -24 : v; }
static int afc_half(void) { return RD32(HALF) && RD8(AFMODE) == 2u && RD8(AREA) == 6u; }

/* Cell of each candidate: scan this call's window (G + 0xA) in the stock grid. */
static void map_cells(const uint8_t *list, uint32_t n, int8_t *cx, int8_t *cy)
{
    for (uint32_t i = 0; i < n; i++) cx[i] = cy[i] = -1;
    int32_t x0 = RDS16(GRID + 0xA), y0 = RDS16(GRID + 0xC), x1 = RDS16(GRID + 0xE), y1 = RDS16(GRID + 0x10);
    if (x0 < 0) x0 = 0;
    if (y0 < 0) y0 = 0;
    if (x1 > GRID_W - 1) x1 = GRID_W - 1;
    if (y1 > GRID_H - 1) y1 = GRID_H - 1;
    for (int32_t y = y0; y <= y1; y++)
        for (int32_t x = x0; x <= x1; x++) {
            uint32_t idx = RD16(GRID + 0x14u + (uint32_t)y * 500u + (uint32_t)x * 20u);
            if (idx == NONE) continue;
            for (uint32_t i = 0; i < n; i++)
                if (*(const uint16_t *)(list + 4u + 8u * i) == idx) { cx[i] = (int8_t)x; cy[i] = (int8_t)y; }
        }
}

static uint32_t pick(uint32_t picked, const uint8_t *list)
{
    if (!G.on) return picked;
    if (!afc_half()) { G.active = 0; return picked; }
    uint32_t n = *(const uint16_t *)list;
    if (n == 0u) return picked;
    if (n > MAXN) n = MAXN;
    int8_t cx[MAXN], cy[MAXN];
    map_cells(list, n, cx, cy);
    int32_t si = -1, sv = 0;
    for (uint32_t i = 0; i < n; i++)
        if (*(const uint16_t *)(list + 4u + 8u * i) == picked) { si = (int32_t)i; sv = *(const int32_t *)(list + 8u + 8u * i); break; }
    G.picks++;
    int is_a = RD32(GRID + 0xA) == RD32(BLOCK + 0x92) && RD32(GRID + 0xE) == RD32(BLOCK + 0x96);
    uint32_t result = picked;
    int32_t ri = si, ev;
    if (si < 0 || cx[si] < 0) {
        G.unmapped++; ev = EV_UNMAPPED;           /* cannot place the stock pick: leave it alone */
    } else if (!G.active) {
        if (is_a) { G.px = cx[si] * 16; G.py = cy[si] * 16; G.vx = G.vy = 0; G.miss = 0; G.active = 1; ev = EV_START; }
        else ev = EV_B;
    } else {
        int32_t qx = G.px + G.vx, qy = G.py + G.vy, best = 0x7FFFFFFF, bv = 0x7FFFFFFF, bi = -1;
        for (uint32_t i = 0; i < n; i++) {
            if (cx[i] < 0) continue;
            int32_t dx = iabs(cx[i] * 16 - qx), dy = iabs(cy[i] * 16 - qy), d = dx > dy ? dx : dy;
            int32_t dv = iabs(*(const int32_t *)(list + 8u + 8u * i) - sv);
            if (d < best || (d == best && dv < bv)) { best = d; bv = dv; bi = (int32_t)i; }
        }
        ri = bi >= 0 ? bi : si;                   /* always the candidate nearest the track */
        if (!is_a) {
            ev = EV_B;
        } else if (bi >= 0 && best <= radius() * 16 + 8) {
            int32_t rx = cx[bi] * 16 - qx, ry = cy[bi] * 16 - qy;
            G.px = qx + rx / 2; G.py = qy + ry / 2;
            G.vx = clampv(G.vx + rx / 8); G.vy = clampv(G.vy + ry / 8);
            G.miss = 0;
            ev = bi == si ? EV_SAME : EV_MOVED;
        } else if (++G.miss >= lost()) {
            G.px = cx[si] * 16; G.py = cy[si] * 16; G.vx = G.vy = 0; G.miss = 0; ri = si; ev = EV_RESTART;
        } else {
            G.px = qx; G.py = qy; G.vx = G.vx * 3 / 4; G.vy = G.vy * 3 / 4; ev = EV_COAST;
        }
    }
    if (G.sel != 0u && ri >= 0) result = *(const uint16_t *)(list + 4u + 8u * (uint32_t)ri);
    if (result != picked) G.changed++;
    if (G.pool) {
        uint32_t k = __atomic_fetch_add(&G.count, 1u, __ATOMIC_RELAXED);
        if (k < CAP) {
            struct rec *q = (struct rec *)(G.pool + HDR) + k;
            q->ms = G.ms; q->kind = 1; q->event = (uint8_t)ev;
            q->n = (uint16_t)n; q->picked = (uint16_t)picked; q->result = (uint16_t)result;
            q->sx = si >= 0 ? cx[si] : -1; q->sy = si >= 0 ? cy[si] : -1;
            q->rx = ri >= 0 ? cx[ri] : -1; q->ry = ri >= 0 ? cy[ri] : -1;
            q->tx = (int16_t)G.px; q->ty = (int16_t)G.py;
            q->call = is_a ? 0 : 1; q->preset = (uint8_t)G.sel; q->pad = 0;
        }
    }
    return result;
}

/* A quarter of d, rounded away from zero so the filter reaches its target. */
static int32_t step4(int32_t d) { return (d + (d > 0 ? 3 : d < 0 ? -3 : 0)) / 4; }

/* Before every window build; only the AF-C zone group (caller 0x101A9F98). */
static void group(uint32_t lr, int16_t *centre, const int16_t *size, int16_t *out)
{
    (void)size; (void)out;
    if (!G.on || lr != GROUP_RETURN) return;
    if (!afc_half()) { G.gactive = 0; memset(G.hist, 0, sizeof G.hist); return; }
    int32_t zx = centre[0], zy = centre[1];
    if (zx < 1 || zx > 9 || zy < 1 || zy > 9) return;
    if (!G.gactive) {
        G.fx = zx * 16; G.fy = zy * 16; G.gx = zx; G.gy = zy; G.gactive = 1; G.hold = 0;
    } else {
        G.fx += step4(zx * 16 - G.fx); G.fy += step4(zy * 16 - G.fy);
        if (++G.hold >= 2) {
            int32_t dx = G.fx - G.gx * 16, dy = G.fy - G.gy * 16, moved = 0;
            if (dx >= 16 && G.gx < 9) { G.gx++; moved = 1; } else if (dx <= -16 && G.gx > 1) { G.gx--; moved = 1; }
            if (dy >= 16 && G.gy < 9) { G.gy++; moved = 1; } else if (dy <= -16 && G.gy > 1) { G.gy--; moved = 1; }
            if (moved) G.hold = 0;
        }
    }
    G.groups++;
    if (G.groups > 1u && (zx != G.lzx || zy != G.lzy)) G.smoves++;
    G.lzx = zx; G.lzy = zy;
    int steer = G.sel != 0u;
    int32_t ox = steer ? G.gx : zx, oy = steer ? G.gy : zy;
    if (G.groups > 1u && (ox != G.lox || oy != G.loy)) G.gmoves++;
    G.lox = ox; G.loy = oy;
    if (G.pool) {
        struct group r;
        r.ms = G.ms; r.kind = 3; r.steer = (uint8_t)steer;
        r.zx = (int8_t)zx; r.zy = (int8_t)zy;
        r.ox = (int8_t)ox; r.oy = (int8_t)oy;
        r.fx = (int16_t)G.fx; r.fy = (int16_t)G.fy;
        for (int i = 0; i < 10; i++) r.pad[i] = 0;
        uint32_t k = __atomic_fetch_add(&G.count, 1u, __ATOMIC_RELAXED);
        if (k < CAP) ((struct group *)(G.pool + HDR))[k] = r;
    }
    if (steer) { centre[0] = (int16_t)G.gx; centre[1] = (int16_t)G.gy; }
}

/* After 0x101AA128 wrote the zone list: smooth it over three cycles inside
 * the group window and give up isolated zones, never blanking the list. */
static void zones(uint8_t *block)
{
    if (!G.on || !afc_half()) return;
    volatile uint16_t *L = (volatile uint16_t *)(block + 0xBC);
    uint32_t n = L[0];
    if (n > 81u) return;
    uint8_t occ[81], show[81];
    for (uint32_t i = 0; i < 81u; i++) occ[i] = 0;
    for (uint32_t i = 1; i <= n; i++) { uint32_t z = L[i]; if (z < 81u) occ[z] = 1; }
    int32_t cx = G.gactive ? G.gx - 1 : n ? (int32_t)(L[1] % 9u) : 4, cy = G.gactive ? G.gy - 1 : n ? (int32_t)(L[1] / 9u) : 4;
    int32_t hw = GROUP_SIZE[0] / 2, hh = GROUP_SIZE[1] / 2;
    for (uint32_t z = 0; z < 81u; z++) {
        G.hist[z] = (uint8_t)(((G.hist[z] << 1) | occ[z]) & 7u);
        uint32_t h = G.hist[z], votes = (h & 1u) + ((h >> 1) & 1u) + ((h >> 2) & 1u);
        int32_t x = (int32_t)(z % 9u), y = (int32_t)(z / 9u);
        show[z] = votes >= 2u && iabs(x - cx) <= hw && iabs(y - cy) <= hh;
    }
    uint8_t out[81];
    uint32_t nout = 0, centre = (uint32_t)(cy * 9 + cx);
    for (uint32_t z = 0; z < 81u; z++) {
        if (!show[z]) continue;
        uint32_t x = z % 9u, y = z / 9u;
        if (!((x > 0 && show[z - 1]) || (x < 8 && show[z + 1]) || (y > 0 && show[z - 9]) || (y < 8 && show[z + 9])))
            continue;                                   /* isolated: give up this zone only */
        if (z == centre && nout) { out[nout] = out[0]; out[0] = (uint8_t)z; nout++; }
        else out[nout++] = (uint8_t)z;
    }
    int steer = G.sel != 0u;
    if (nout) G.dropped += n > nout ? n - nout : 0;
    if (steer && nout) {
        for (uint32_t i = 0; i < nout; i++) L[1 + i] = out[i];
        L[0] = (uint16_t)nout;
    }
    if (G.pool) {
        struct zrec r;
        r.ms = G.ms; r.kind = 4; r.steer = (uint8_t)steer; r.nin = (uint8_t)n; r.nout = (uint8_t)nout;
        r.seed = nout ? out[0] : 0xFFu; r.centre = (uint8_t)centre;
        for (int i = 0; i < 14; i++) r.pad[i] = 0;
        uint32_t k = __atomic_fetch_add(&G.count, 1u, __ATOMIC_RELAXED);
        if (k < CAP) ((struct zrec *)(G.pool + HDR))[k] = r;
    }
}

static void tick(uint32_t stock_result)
{
    (void)stock_result;
    if (!G.on || G.busy) return;
    G.busy = 1; barrier();
    G.ms += 50u;
    {
        int afc = RD8(AFMODE) == 2u && RD8(AREA) == 6u;
        int16_t w = !afc ? 3 : G.sel == 1u ? 5 : G.sel == 2u ? 7 : 3, h = w;
        if (GROUP_SIZE[0] != w || GROUP_SIZE[1] != h) { GROUP_SIZE[0] = w; GROUP_SIZE[1] = h; }
    }
    if (afc_half()) {
        G.afc_ticks++;
        struct screen r;
        uint32_t c = RD32(UI_COUNT);
        r.ms = 0; r.kind = 2; r.count = (uint8_t)(c > 255u ? 255u : c); r.main = RD16(BLOCK + 0x60);
        for (uint32_t i = 0; i < 8u; i++) r.zone[i] = i < c ? RD16(UI_ZONES + 2u * i) : 0xFFFFu;
        const uint8_t *a = (const uint8_t *)&r, *b = (const uint8_t *)&G.last;
        int same = 1;
        for (uint32_t i = 0; i < sizeof r; i++) if (a[i] != b[i]) { same = 0; break; }
        if (!same && G.pool) {
            G.last = r; r.ms = G.ms;
            uint32_t k = __atomic_fetch_add(&G.count, 1u, __ATOMIC_RELAXED);
            if (k < CAP) ((struct screen *)(G.pool + HDR))[k] = r;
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

static int save(uint32_t preset)
{
    uint32_t *h = (uint32_t *)G.pool;
    uint32_t count = G.count > CAP ? CAP : G.count;
    h[0] = 0x52544641u; h[1] = 0x00324B41u;            /* "AFTRAK2\0" */
    h[2] = count; h[3] = preset; h[4] = sizeof(struct rec);
    h[5] = G.picks; h[6] = G.changed; h[7] = G.unmapped;
    char path[24] = "A:\\Z30\\TK000000.BIN";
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
static uint32_t say(const struct z30_module_api *api, struct context *c, const char *a)
{ char *p = c->text; put_s(&p, a); *p = 0; return api->set_text(c->text); }

static const char *name(uint32_t i)
{
    switch (i) {
    case 0: return "1/3 Shadow: stock + track log";
    case 1: return "2/3 Track, group 5x5";
    case 2: return "3/3 Track, group 7x7";
    default: return "Stock (off)";
    }
}

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (*(const volatile uint16_t *)0x1021C360u == 0xF7FFu) return say(api, c, "No IMU hook: flash research EG");
    if (*(const volatile uint16_t *)SEL_SITE == 0xB570u) return say(api, c, "No pick hook: flash track EG");
    if (*IMU_HOOK_CELL && *IMU_HOOK_CELL != (uint32_t)tick) return say(api, c, "IMU hook in use");
    if (*SEL_CELL && *SEL_CELL != (uint32_t)pick) return say(api, c, "Pick hook in use");
    if (*(const volatile uint16_t *)WIN_SITE == 0xB510u) return say(api, c, "No group hook: flash v43 EG");
    if (*WIN_CELL && *WIN_CELL != (uint32_t)group) return say(api, c, "Group hook in use");
    if (*(const volatile uint16_t *)ZONE_SITE == 0x4631u) return say(api, c, "No zone hook: flash v44 EG");
    if (*ZONE_CELL && *ZONE_CELL != (uint32_t)zones) return say(api, c, "Zone hook in use");
    if (GROUP_SIZE[0] < 1 || GROUP_SIZE[0] > 9 || GROUP_SIZE[1] < 1 || GROUP_SIZE[1] > 9) return say(api, c, "Unexpected group size");
    if (!G.pool) {
        G.pool = POOL_ALLOC(HDR + CAP * sizeof(struct rec), 0);
        if (!G.pool) return say(api, c, "No memory");
    }
    if (G.on) {
        G.on = 0; barrier();
        for (uint32_t spin = 0; G.busy && spin < 50000000u; spin++) barrier();
        if (G.busy) return say(api, c, "Busy, Run again");
        int ok = save(G.sel);
        uint32_t picks = G.picks, smoves = G.smoves, gmoves = G.gmoves, dropped = G.dropped;
        G.sel++; G.active = 0; G.gactive = 0; G.count = 0; memset(&G.last, 0, sizeof G.last); memset(G.hist, 0, sizeof G.hist);
        G.picks = G.changed = G.unmapped = G.afc_ticks = 0; G.groups = G.smoves = G.gmoves = G.dropped = 0;
        char *p = c->text;
        put_s(&p, ok ? "S" : "FAIL S"); put_u(&p, G.sel);
        put_s(&p, " c"); put_u(&p, picks); put_s(&p, " g"); put_u(&p, smoves);
        put_s(&p, "/"); put_u(&p, gmoves); put_s(&p, " d"); put_u(&p, dropped);
        *p = 0;
        if (G.sel >= STOCK) {
            *SEL_CELL = 0; *WIN_CELL = 0; *ZONE_CELL = 0; *IMU_HOOK_CELL = 0; barrier();
            GROUP_SIZE[0] = 3; GROUP_SIZE[1] = 3;
            G.sel = 0;
            put_s(&p, " off"); *p = 0;
            return api->set_text(c->text);
        }
        G.on = 1; barrier();
        return api->set_text(c->text);
    }
    G.sel = 0; G.count = 0; G.active = 0; G.gactive = 0; memset(&G.last, 0, sizeof G.last); memset(G.hist, 0, sizeof G.hist);
    G.picks = G.changed = G.unmapped = G.afc_ticks = 0; G.groups = G.smoves = G.gmoves = G.dropped = 0;
    G.on = 1; barrier();
    *SEL_CELL = (uint32_t)pick;
    *WIN_CELL = (uint32_t)group;
    *ZONE_CELL = (uint32_t)zones;
    *IMU_HOOK_CELL = (uint32_t)tick;
    return say(api, c, name(G.sel));
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, "AF-C tracker ready, Run=start"); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
