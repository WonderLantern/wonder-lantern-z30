/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0 AND MIT
 * Copyright (c) 2026 JKWTCN (z7ii-extensions, extensions/sdk/core/subject_af_meter.h)
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Subject shield (docs/subject-shield.md): keep AF on a detected subject when a branch, a hand
 * or the background takes over part of its box.
 *
 * Runs in the AF task right after the stock phase selector 0x101AC8F6 succeeded, before its
 * consumer 0x101ACB28 reads the measurement block. It looks at the up to 3 x 3 phase cells around
 * the subject centre and may put another MEASURED cell of the same table into the block (cell,
 * defocus and index together). It never writes a computed defocus and never drives the lens.
 *
 * The cell rules come from z7ii-extensions. Different here: its image based occlusion check is
 * left out, and the reference plane is held for HOLD_MS (HOLD_MAX_MS while most cells still see
 * it) instead of one correction; planes are compared by how many cells see them, because the
 * stock selector of the Z30 already takes the median of a face's cells and moving to the centre
 * on the word of one neighbour undid that. The times and LENS_SLACK are not tuned on a camera.
 *
 * Position independent, no writable data: the state is the menu page's block. */
#include <stdint.h>
typedef uint32_t u32;

#define WORD(a) (*(volatile u32 *)(uintptr_t)(a))
#define HALF(a) (*(volatile uint16_t *)(uintptr_t)(a))
#define SHALF(a) (*(volatile int16_t *)(uintptr_t)(a))
#define BYTE(a) (*(volatile uint8_t *)(uintptr_t)(a))

#define MEAS 0xC21A23C0u            /* the photo AF measurement block */
#define GLOBAL 0xC1885208u          /* +0x10 raw table, +0x14 recipe, +0x24 parameters */
#define STATE_PTR 0xC18851E8u       /* -> +9: 1 face, 2 / 3 eye; +0x3C: selector used, 4 = subject */
#define CANDIDATE_A 0xC21B7354u     /* 50 x {u16 cx, cy; s32 defocus; u32 type, 0 = good; u32} */
#define CANDIDATE_B 0xC21B7674u     /* up to 5 x 6 observed, 16 bytes per result */
#define GRID_PITCH 0xC21B7994u      /* per grid {u16 dx, dy} */
#define GRID_ORIGIN 0xC21B79A4u     /* per grid {s16 x, y} */
#define GRID_LIMIT 0xC21B79E4u      /* per grid {u16 columns, rows} */
#define AF_MODE 0xC237C7F9u         /* 1 AF-S, 2 AF-C */
#define HALF_PRESS 0xC237F680u
#define VIEW_KIND 0xC18292ACu       /* 0 photo live view */
#define LENS 0xC237F588u            /* s16 focus position */
#define MS_CLOCK 0xC18EB098u
#define RAW_CELL 0x1F8u             /* raw record i of table A: its cell at table + RAW_CELL + i * RAW_STRIDE */
#define RAW_STRIDE 0x260u
#define NONE 0x7FFFFFFFu
enum { WIDTH = 5568, HEIGHT = 3712, MAX_A = 50, MAX_B = 30, AIM_SLACK = 40,
       GAP_MS = 65, HOLD_MS = 500, HOLD_MAX_MS = 2000, LENS_SLACK = 4 };

struct reference {                  /* a plane that the centre and a neighbour agreed on */
    u32 valid, tick, born, mode, parent, size, aim;
    int32_t lens;
    u32 defocus, predicted;
};
struct state {                      /* features/photo/subject_shield_ui.py */
    u32 on, fd, unused;
    struct reference ref;
    u32 checked, centred, kept, last_old, last_new;   /* counters and the last change, for a USB readout */
};
struct cell { u32 rank, distance, defocus; };
struct window { u32 center, parent, size; };

static u32 delta(u32 a, u32 b) { return (int32_t)a > (int32_t)b ? a - b : b - a; }
static u32 lo(u32 v) { return v & 65535u; }
static u32 hi(u32 v) { return v >> 16; }
static int inside(u32 p) { return lo(p) < WIDTH && hi(p) < HEIGHT; }

static int grid_ok(u32 grid, u32 *ox, u32 *oy, u32 *dx, u32 *dy, u32 *cols, u32 *rows)
{
    int32_t x = SHALF(GRID_ORIGIN + grid * 8u), y = SHALF(GRID_ORIGIN + grid * 8u + 2u);
    *dx = HALF(GRID_PITCH + grid * 4u); *dy = HALF(GRID_PITCH + grid * 4u + 2u);
    *cols = HALF(GRID_LIMIT + grid * 4u); *rows = HALF(GRID_LIMIT + grid * 4u + 2u);
    if (x < 0 || y < 0 || !*dx || !*dy || *dx > WIDTH || *dy > HEIGHT || *cols > 64u || *rows > 64u) return 0;
    *ox = (u32)x; *oy = (u32)y;
    return *ox + *dx * *cols <= WIDTH && *oy + *dy * *rows <= HEIGHT;
}

/* The good cells of the 3 x 3 around the subject centre. A cell beside the centre one must lie in
 * the inner two thirds of the head box (for an eye, with its half width as well). */
static unsigned collect(u32 table, u32 count, u32 grid, const struct window *w, int eye, struct cell *out)
{
    u32 ox, oy, dx, dy, cols, rows, x = lo(w->center), y = hi(w->center);
    u32 width = lo(w->size), height = hi(w->size), ax = lo(w->parent), ay = hi(w->parent);
    if (!grid_ok(grid, &ox, &oy, &dx, &dy, &cols, &rows) || x < ox || y < oy) return 0;
    u32 col = (x - ox) / dx, row = (y - oy) / dy, seen = 0;
    unsigned n = 0;
    if (col >= cols || row >= rows) return 0;
    for (u32 i = 0; i < count; i++) {
        u32 e = CANDIDATE_A + i * 16u, xy = WORD(e), cx = lo(xy), cy = hi(xy), d = WORD(e + 4u);
        if (cx + 1u - col > 2u || cy + 1u - row > 2u || cx >= cols || cy >= rows) continue;
        if (WORD(e + 8u) || d == NONE || WORD(table + RAW_CELL + i * RAW_STRIDE) != xy) continue;
        u32 bit = 1u << ((cy + 1u - row) * 3u + cx + 1u - col);
        if (seen & bit) continue;
        u32 px = ox + cx * dx + dx / 2u, py = oy + cy * dy + dy / 2u, distance = 0;
        if (cx != col || cy != row) {
            u32 hx = delta(px, ax), hy = delta(py, ay), ex = delta(px, x), ey = delta(py, y);
            if (hx * 3u >= width || hy * 3u >= height) continue;
            if (eye && (hx * 2u + dx / 2u >= width || hy * 2u + dy / 2u >= height)) continue;
            distance = ex * ex + ey * ey;
            if (!distance) distance = 1;
        }
        seen |= bit;
        out[n++] = (struct cell){i, distance, d};
    }
    return n == 1u && out[0].distance ? 0u : n;    /* never a lone cell beside an unusable centre */
}

/* The second table can only stop a change: its cell over the subject agrees with the current plane. */
static int veto(u32 table, u32 grid, u32 aim, u32 current, u32 proposed, u32 band)
{
    u32 ox, oy, dx, dy, cols, rows, n = HALF(table + 0x76CCu);
    if (!n || n > MAX_B || grid > 3u || !grid_ok(grid, &ox, &oy, &dx, &dy, &cols, &rows) ||
        lo(aim) < ox || hi(aim) < oy) return 0;
    u32 x = (lo(aim) - ox) / dx, y = (hi(aim) - oy) / dy;
    if (x >= cols || y >= rows) return 0;
    u32 xy = x | y << 16;
    for (u32 i = 0; i < n; i++) {
        u32 e = CANDIDATE_B + i * 16u, d = WORD(e + 4u);
        if (WORD(e) != xy || WORD(e + 8u) || d == NONE) continue;
        return delta(d, current) <= band && delta(d, proposed) > band;
    }
    return 0;
}

static int same_subject(const struct reference *r, u32 mode, const struct window *w)
{
    u32 sx = lo(w->size), sy = hi(w->size);
    return r->mode == mode &&
        delta(lo(w->parent), lo(r->parent)) * 4u < sx && delta(hi(w->parent), hi(r->parent)) * 4u < sy &&
        delta(sx, lo(r->size)) * 4u < sx && delta(sy, hi(r->size)) * 4u < sy &&
        delta(lo(w->center), lo(r->aim)) <= AIM_SLACK + sx / 8u &&
        delta(hi(w->center), hi(r->aim)) <= AIM_SLACK + sy / 8u;
}

static u32 choose(struct state *s, u32 table, u32 grid_b, const struct cell *c, unsigned n, u32 old, u32 band,
                  u32 mode, const struct window *w)
{
    struct reference *r = &s->ref;
    u32 continuous = mode >> 4 == 2u, merged = WORD(MEAS + 0x54u), tick = WORD(MS_CLOCK), age = tick - r->born;
    int32_t lens = SHALF(LENS), moved = lens - r->lens;
    unsigned best = 0;
    for (unsigned i = 1; i < n; i++) if (c[i].distance < c[best].distance) best = i;
    int center = !c[best].distance;
    u32 d = center ? c[best].defocus : merged;
    int recent = r->valid && tick - r->tick <= GAP_MS && age <= HOLD_MAX_MS &&
        moved <= LENS_SLACK && moved >= -LENS_SLACK && same_subject(r, mode, w);
    int jump = recent && delta(d, r->predicted) > band;

    /* How many cells see the centre's plane, stock's choice and the reference plane. */
    unsigned on_center = 0, on_stock = 0, on_ref = 0, winner = 0;
    for (unsigned i = 0; i < n; i++) {
        u32 v = c[i].defocus;
        if (delta(v, merged) <= band) on_stock++;
        if (delta(v, d) <= band) on_center++;
        else if (jump && c[i].distance && delta(v, r->predicted) <= band) {
            if (!on_ref || c[i].distance < c[winner].distance) winner = i;
            on_ref++;
        }
    }
    if (jump && on_ref >= 2u && on_ref >= on_center && (age <= HOLD_MS || on_ref * 2u > n)) {
        /* Something is over the centre while the subject is still seen beside it. Follow the box,
         * but not the plane, its age or its lens position: a correction must not confirm the
         * reference it came from. */
        r->tick = tick; r->parent = w->parent; r->size = w->size; r->aim = w->center;
        if (delta(merged, r->predicted) <= band || veto(table, grid_b, w->center, d, c[winner].defocus, band)) return old;
        s->kept++;
        return c[winner].rank;
    }
    int supported = center && on_center > 1u;
    if (supported) {
        /* Two cells agree: the new reference, with a little of the movement since the last one. */
        u32 predicted = d;
        if (recent && delta(d, r->defocus) <= band) {
            int32_t step = (int32_t)(d - r->defocus), sum;
            if (!__builtin_add_overflow((int32_t)d, step / (continuous ? 2 : 4), &sum)) predicted = (u32)sum;
        }
        *r = (struct reference){1, tick, tick, mode, w->parent, w->size, w->center, lens, d, predicted};
    } else if (recent) {
        r->tick = tick; r->parent = w->parent; r->size = w->size; r->aim = w->center;
    } else {
        r->valid = 0;
    }
    /* Otherwise only the centre itself, when stock settled on a plane that fewer cells see. */
    if (!center || (!supported && n > 1u) || delta(d, merged) <= band || on_stock >= on_center) return old;
    s->centred++;
    return c[best].rank;
}

/* r0 the selector's first argument (+8 the raw table), r1 its measurement block, r2 the page state */
__attribute__((section(".text.entry"), used))
void shield_select(u32 block, u32 meas, struct state *s)
{
    if (meas != MEAS || BYTE(VIEW_KIND) || !WORD(HALF_PRESS)) return;
    u32 focus = BYTE(AF_MODE), table = WORD(block + 8u), recipe = WORD(GLOBAL + 0x14u);
    u32 used = WORD(STATE_PTR), params = WORD(GLOBAL + 0x24u);
    if ((focus != 1u && focus != 2u) || !table || table != WORD(GLOBAL + 0x10u) || !recipe || !used || !params) return;
    /* A detected subject in auto-area AF, measured by the subject selector in table A. */
    u32 choice = BYTE(used + 9u);
    if (WORD(recipe + 0x10u) != 4u || WORD(recipe + 0x80u) != 1u || !WORD(recipe + 0x88u) ||
        BYTE(used + 0x3Cu) != 4u || choice < 1u || choice > 3u ||
        WORD(MEAS + 0x64u) != 1u || WORD(MEAS + 0xA4u) != CANDIDATE_A || WORD(MEAS + 0x54u) == NONE) return;
    u32 grid = WORD(recipe + 0x1A8u), count = HALF(table + 4u), old = HALF(MEAS + 0x60u), band = WORD(params + 0x28u);
    if (grid > 1u || count > MAX_A || old >= count || (int32_t)band <= 0 ||
        WORD(MEAS + 0x50u) != WORD(CANDIDATE_A + 16u * old) ||
        WORD(MEAS + 0x50u) != WORD(table + RAW_CELL + old * RAW_STRIDE)) return;
    struct window w = {WORD(MEAS + 0xA8u), WORD(recipe + 0x94u), WORD(recipe + 0x98u)};
    u32 width = lo(w.size), height = hi(w.size), prepared = WORD(MEAS + 0xACu);
    if (!lo(prepared) || !hi(prepared) || !width || !height || width > WIDTH || height > HEIGHT ||
        !inside(w.center) || !inside(w.parent) || (choice == 1u && w.center != w.parent) ||
        delta(lo(w.center), lo(w.parent)) * 2u >= width || delta(hi(w.center), hi(w.parent)) * 2u >= height) return;
    s->checked++;
    struct cell cells[9];
    unsigned n = collect(table, count, grid, &w, choice >= 2u, cells);
    if (!n) return;
    u32 rank = choose(s, table, WORD(recipe + 0x1ACu), cells, n, old, band, focus << 4 | choice, &w);
    if (rank == old) return;
    u32 e = CANDIDATE_A + 16u * rank;
    s->last_old = WORD(MEAS + 0x54u);
    s->last_new = WORD(e + 4u);
    WORD(MEAS + 0x50u) = WORD(e);
    WORD(MEAS + 0x54u) = WORD(e + 4u);
    HALF(MEAS + 0x60u) = (uint16_t)rank;
}
