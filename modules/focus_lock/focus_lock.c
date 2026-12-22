/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Focus limit and focus distance scale (2026-11-28, docs/lens-focus-lock.md "v60").
 *
 * Built into the EG and run in place (features/photo/focus_lock.py): no writable data
 * of its own; its state lives in a pool block whose address sits in STATE_CELL (zero at
 * boot), allocated and filled from A:\WL-FOCUS.CFG by the IMU task 3 s after boot (v97), the menu or the card loader.
 *
 * Entries (a branch table at the start of the payload, Thumb):
 *   +0  fl_drive(params, cmd)   lens drive command builder hook (lens command task):
 *       while ON with a limit for this lens, bounds the AF drive target params[0];
 *   +4  fl_draw()               after every stock image draw (graphics task): the distance
 *       scale on the photo live view while the focus ring is turned;
 *   +8  fl_menu(row)            menu action (UI task): 0 OFF, 1 ON, 2 near limit = the
 *       current distance (at the near end: clears it), 3 far limit = the current
 *       distance (at infinity: clears it); saves the file; 1 ok, 0 failed;
 *   +12 fl_state()              the ON / OFF row for the menu (0 / 1);
 *   +24 fl_clear(rect)         observe a stock screen clear after portrait layout;
 *   +20 fl_level(desc, choice)  v98: before every stock image draw (graphics task): on the stock
 *       virtual horizon's image with choice 1 (Type A), draws the Type A level instead and
 *       returns 1 (the stub then skips the stock image); 0 otherwise;
 *   +16 fl_text(row)            v94: ASCII text for the menu: 2 / 3 the near / far limit of the
 *       attached lens, "0.45m" / "-1" (not set; v95: the value only, shown in the row's right
 *       column), 6 the lens
 *       ("SN 1234567 50mm", "No lens"). fl_menu rows 4 / 5: reset this lens / all lenses.
 *
 * Lens data (lens logs LN000042 / 49 / 86 / 356, research/af/lens_summary.py):
 *   0xC2502438 u16  focus distance, Nikon's code x 256: metres = 0.01 x 10^(v / 10240)
 *                   (16-50 near end 55 x 256 = 0.24 m, 50-250 68 x 256 = 0.50 m); 0 when the
 *                   lens does not report it (the Viltrox 9 mm);
 *   0xC2502558 u32  the lens's serial number (the key of its limits; 0: none);
 *   0xC237F588 s16  focus position in drive units (about -128 at infinity, 480..590 at the
 *                   near end; larger = nearer), the units of the drive target;
 *   0xC237C814 u8   the camera's distance scale, 0 near end .. 100 infinity;
 *   0xC2016DE4 u16  focal length (0.1 mm).
 * Command 0x48 (lens opcode 0xE6) params: +0 s32 the absolute drive target, +4 u16 speed
 * (0x3FFF: the stock move to infinity, never clamped).
 *
 * v60, the limit ahead of time (v59 learned a limit's position only once the lens had
 * crossed it: AF ran past the limit and came back). The distance <-> position relation of
 * this lens at this zoom is learned all the time (every drive command and live-view draw
 * stores the position seen at the distance seen, one word per distance code, written
 * atomically), and a limit's position is interpolated from it, a little inside the limit;
 * the target never goes past it. Until two distances are known, a target past the current
 * position while at or beyond the limit holds the lens where it is (v59).
 *
 * v60/v61, the readout as on EXPEED 7 bodies (the stock box, the stock font) low on the live
 * view, only
 * while the focus ring turns (the distance changes with no AF drive command in the last
 * 0.4 s), gone 1.5 s after it stops. The allowed range is the bright part of the scale.
 */
#include <stdint.h>

#define STATE_CELL ((volatile uint32_t *)0xC1832D3Cu)   /* v83: +0x18 of page-0 record 0xC1832D24; +0x10 / +0x14 are the menu framework's block and lock */
#define POOL_ALLOC ((void *(*)(uint32_t, uint32_t))0x10211F4Du)
#define POOL_FREE ((uint32_t (*)(void *))0x10211F5Fu)          /* the module host's release (0x10211F5E) */
#define FS_OPEN ((int32_t (*)(const char *, uint32_t, uint32_t))0x102C89C5u)   /* raw open(path, flags, mode) */
#define FS_TRUNC_WRITE 0x301u               /* the stock settings save's flags (0x1033820A via 0x103382A2): write, create, truncate */
#define FS_READ ((int32_t (*)(int32_t, void *, uint32_t, uint32_t *))0x102C8A3Bu)
#define FS_WRITE ((int32_t (*)(int32_t, const void *, uint32_t, uint32_t *))0x102C8A6Bu)
#define FS_CLOSE ((int32_t (*)(int32_t))0x102C89EFu)
#define RECT ((void (*)(const int32_t *))0x1047743Du)        /* x, y up, w, h, rgba, 0, 0 */
#define VG_GETI ((int32_t (*)(int32_t))0x1050A47Du)
#define VG_SETI ((void (*)(int32_t, int32_t))0x1050A407u)
#define VG_BLEND 0x1104
#define VG_BLEND_SRC 0x2000

#define DIST 0xC2502438u
#define SERIAL 0xC2502558u
#define POS 0xC237F588u
#define SCALE 0xC237C814u
#define FOCAL 0xC2016DE4u
#define MS_CLOCK 0xC18EB098u
#define TARGET 0xC1808758u                  /* render target, 2: the screen layer */
#define VIEW_KIND 0xC18292ACu               /* 0: photo live view */
#define UI_PHASE 0xC181F6FCu                /* 1 or 2 while the live view is up */
#define BUSY0 0xC2016904u                   /* both 0 unless a setting page is over the live view */
#define BUSY1 0xC20168F8u
#define AFMODE 0xC237C7F9u                 /* 1 AF-S, 2 AF-C, 4 AF-F (af_tracker.c); v68: the readout only in the others (MF) */
#define RD8(a) (*(const volatile uint8_t *)(a))
#define RD16(a) (*(const volatile uint16_t *)(a))
#define RD32(a) (*(const volatile uint32_t *)(a))

#define MAGIC 0x324C4657u                   /* "WFL2" (v60: the limits' scale positions) */
#define LENSES 16
#define SHOW_MS 2500u                       /* after the ring stops */
#define AF_QUIET_MS 400u                    /* no drive command this long: the ring moved it */
#define MARGIN 48                           /* inside a limit, distance code x 256 (~1 %) */

#define LV_BOXES 32
struct lens { uint32_t key; uint16_t near, far; uint8_t nscale, fscale; uint16_t pad; };   /* codes x 256; 0 = no limit */
struct file { uint32_t magic, on; struct lens l[LENSES]; uint32_t check; };
struct state {
    struct file f;
    uint32_t key, focal;
    volatile uint32_t map[256];             /* per distance code: d (low 16) | position (high 16), 0 = none */
    volatile uint8_t scale_at[256];         /* per distance code: the camera's scale there (+1, 0 = none) */
    int32_t pn, pf;                         /* v59 fallback: positions seen at / past a limit */
    uint32_t pn_ok, pf_ok;
    uint32_t last_d, changed_at, drive_at, drawn, last_key, clamped_at, clamps, drawn_at;
    char text[24];                          /* v94: fl_text's answer (menu, UI task) */
    uint32_t unloaded;                      /* v99b: made by the live-view draw, the file not read yet */
    struct {                                /* v98: the Type A level last drawn */
        int32_t c, s, shift, hidden;        /* the angle drawn (Q14 direction), pitch shift, hidden */
        uint32_t roll_ink, pitch_ink, reach;
        uint32_t shown, disp, nbox, used;
        uint32_t checked_at, outer_at, pending, layout, failed, portrait;
        uint32_t *buf;                      /* v101: per box the screen before (U) and after (D) the drawing */
        struct { int16_t x, y, w, h; uint32_t at; } box[LV_BOXES];   /* x, y (up), w, h; pixels at buf + at */
    } lv;
};

static void zero(void *p, uint32_t n) { uint8_t *b = p; while (n--) *b++ = 0; }
void *memcpy(void *d, const void *src, uint32_t n);
void *memcpy(void *d, const void *src, uint32_t n)
{ uint8_t *a = d; const uint8_t *b = src; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int v, uint32_t n);
void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }
static void barrier(void) { __asm__ volatile("dmb ish" ::: "memory"); }

static uint32_t check_of(const struct file *f)
{
    const uint32_t *w = (const uint32_t *)f;
    uint32_t s = 0x5A17u;
    for (uint32_t i = 0; i < (sizeof(*f) - 4u) / 4u; i++) s = (s << 5 | s >> 27) ^ w[i];
    return s;
}

static const char PATH[] = "A:\\WL-FOCUS.CFG";

static void load(struct state *s)
{
    struct file f;
    uint32_t got = 0;
    s->f.magic = MAGIC; s->f.on = 1;
    int32_t fd = FS_OPEN(PATH, 0, 0);
    if (fd < 0) return;
    int32_t r = FS_READ(fd, &f, sizeof(f), &got);
    FS_CLOSE(fd);
    if (r == 0 && got == sizeof(f) && f.magic == MAGIC && f.on <= 1u && f.check == check_of(&f)) s->f = f;
}

static int save(struct state *s)
{
    s->f.magic = MAGIC; s->f.check = check_of(&s->f);
    int32_t fd = FS_OPEN(PATH, FS_TRUNC_WRITE, 0);
    if (fd < 0) return 0;
    uint32_t done = 0;
    int32_t r = FS_WRITE(fd, &s->f, sizeof(s->f), &done);
    return FS_CLOSE(fd) == 0 && r == 0 && done == sizeof(s->f);
}

/* The state, loaded on first use (0 when not loaded yet / no memory). fl_drive never
 * loads, nor (v97) does fl_draw: the file is read by fl_state from the IMU task, the menu or the card loader. */
static struct state *state(int may_load)
{
    struct state *s = (struct state *)*STATE_CELL;
    if (s) {
        if (may_load == 1 && s->unloaded) { load(s); barrier(); s->unloaded = 0; }
        return s;
    }
    if (!may_load) return 0;
    s = POOL_ALLOC(sizeof(struct state) + 16u, 0);
    if (!s) return 0;
    zero(s, sizeof(*s));
    /* v99b: the Type A level (graphics task) may make the state at once, without the card: the
     * defaults until the IMU task's loader (or the menu) reads the file into it */
    if (may_load == 1) load(s);
    else { s->f.magic = MAGIC; s->f.on = 1; s->unloaded = 1; }
    barrier();
    /* v90: the live-view draw, the menu and the card loader can all get here first: only one block
     * becomes the state (compare-and-swap), a loser frees its own and uses the winner's */
    uint32_t none = 0;
    if (!__atomic_compare_exchange_n(STATE_CELL, &none, (uint32_t)s, 0, __ATOMIC_SEQ_CST, __ATOMIC_SEQ_CST)) {
        POOL_FREE(s);
        s = (struct state *)none;
        if (may_load == 1 && s->unloaded) { load(s); barrier(); s->unloaded = 0; }
        return s;
    }
    return s;
}

static struct lens *lens_of(struct state *s, uint32_t key, int create)
{
    if (!key) return 0;
    for (int i = 0; i < LENSES; i++) if (s->f.l[i].key == key) return &s->f.l[i];
    if (!create) return 0;
    for (int i = 0; i < LENSES; i++) if (!s->f.l[i].key || (!s->f.l[i].near && !s->f.l[i].far)) {
        zero(&s->f.l[i], sizeof(struct lens)); s->f.l[i].key = key; return &s->f.l[i];
    }
    for (int i = LENSES - 1; i > 0; i--) s->f.l[i] = s->f.l[i - 1];   /* full: drop the oldest */
    zero(&s->f.l[0], sizeof(struct lens)); s->f.l[0].key = key;
    return &s->f.l[0];
}

/* ---- the distance <-> position map of this lens at this zoom ---------------------- */

static void forget(struct state *s)
{
    for (uint32_t i = 0; i < 256u; i++) { s->map[i] = 0; s->scale_at[i] = 0; }
    s->pn_ok = s->pf_ok = 0;
}

/* Learn from what the lens reports now; forget on another lens or zoom. Also the v59
 * fallback bounds (the position seen at or past a limit). */
static void learn(struct state *s, const struct lens *l)
{
    uint32_t key = RD32(SERIAL), focal = RD16(FOCAL);
    if (key != s->key || focal != s->focal) { s->key = key; s->focal = focal; forget(s); }
    uint32_t d = RD16(DIST);
    if (!d) return;
    int32_t p = (int16_t)RD16(POS);
    s->map[d >> 8] = (d & 0xFFFFu) | ((uint32_t)(uint16_t)p << 16);
    s->scale_at[d >> 8] = (uint8_t)(RD8(SCALE) + 1u);
    if (!l) return;
    if (l->near && d <= l->near && (!s->pn_ok || p < s->pn)) { s->pn = p; s->pn_ok = 1; }
    if (l->far && d >= l->far && (!s->pf_ok || p > s->pf)) { s->pf = p; s->pf_ok = 1; }
}

/* The position at distance code c (x 256), interpolated (or extrapolated from the two
 * nearest) from the map; 0 if fewer than two distances are known. */
static int position_at(struct state *s, uint32_t c, int32_t *out)
{
    /* v97 (review of PR 50): a limit near the top code (>= 65488 with MARGIN) gave ci 256 and read map[256] */
    int32_t ci = (int32_t)(c >> 8), a = -1, b = -1;
    if (ci > 255) ci = 255;
    uint32_t wa = 0, wb = 0;
    for (int32_t i = ci; i >= 0 && a < 0; i--) if (s->map[i]) { a = i; wa = s->map[i]; }
    for (int32_t i = ci + 1; i < 256 && b < 0; i++) if (s->map[i]) { b = i; wb = s->map[i]; }
    if (a < 0 || b < 0 || (wa & 0xFFFFu) == (wb & 0xFFFFu)) {     /* one side empty: the next one out on the other */
        if (a < 0 && b >= 0) { for (int32_t i = b + 1; i < 256; i++) if (s->map[i]) { a = i; wa = s->map[i]; break; } }
        else if (b < 0 && a >= 0) { for (int32_t i = a - 1; i >= 0; i--) if (s->map[i]) { b = i; wb = s->map[i]; break; } }
        if (a < 0 || b < 0 || (wa & 0xFFFFu) == (wb & 0xFFFFu)) return 0;
    }
    int32_t da = (int32_t)(wa & 0xFFFFu), db = (int32_t)(wb & 0xFFFFu);
    int32_t pa = (int16_t)(wa >> 16), pb = (int16_t)(wb >> 16);
    *out = pa + (int32_t)(((int64_t)((int32_t)c - da) * (pb - pa)) / (db - da));
    return 1;
}

__attribute__((used)) void fl_drive(int32_t *params, uint32_t cmd)
{
    struct state *s = state(0);
    if (!s || cmd != 0x48u || !params) return;
    s->drive_at = RD32(MS_CLOCK);                 /* AF moves the lens: not the ring */
    if (!s->f.on) return;
    struct lens *l = lens_of(s, RD32(SERIAL), 0);
    struct lens lim = { 0, 0, 0, 0, 0, 0 };
    if (l) lim = *(volatile struct lens *)l;      /* one snapshot: the menu may rewrite the table */
    learn(s, (l && lim.key == RD32(SERIAL)) ? &lim : 0);
    if (!l || lim.key != RD32(SERIAL) || (!lim.near && !lim.far)) return;
    if (*(volatile uint16_t *)((uint8_t *)params + 4) == 0x3FFFu) return;   /* the stock move to infinity */
    uint32_t d = RD16(DIST);
    if (!d) return;
    int32_t p = (int16_t)RD16(POS), t = params[0], t0 = t, b;
    if (lim.near) {                               /* nearer = larger position, smaller code */
        if (position_at(s, lim.near + MARGIN, &b)) { if (t > b) t = b; }
        else if (s->pn_ok) { if (t > s->pn) t = s->pn; }
        else if (d <= lim.near && t > p) t = p;
    }
    if (lim.far) {
        if (position_at(s, lim.far > MARGIN ? lim.far - MARGIN : 0, &b)) { if (t < b) t = b; }
        else if (s->pf_ok) { if (t < s->pf) t = s->pf; }
        else if (d >= lim.far && t < p) t = p;
    }
    if (t != t0) { params[0] = t; s->clamps++; s->clamped_at = RD32(MS_CLOCK); }
}

/* ---- the distance scale ------------------------------------------------------------- */

/* v61, as the stock MF distance indicator of EXPEED 7 bodies: an outlined box filled from the
 * near end to the focus position, the near-end flower above its left end, infinity above its
 * right end and the distance in the camera's own font above its middle. The characters and
 * the two icons are build-time images (features/photo/focus_lock.py renders them from the
 * stock UI font) drawn through the stock image entry, as the ready banner; the box with the
 * stock rectangle entry. The allowed range is marked with amber ticks; the fill turns red
 * while the distance is outside it. */
/* v66: each glyph as horizontal runs of the stock-font character (build time, coverage >= 1/2),
 * drawn with the stock rectangle entry: the image entry never showed on the camera (v61-v65),
 * rectangles did (v61's box). runs: nd dark (the 1-px edge, under) then n white, {x, y down, w, h}. */
struct glyph { uint32_t runs; uint16_t n, nd, w, pad; };
enum { G_DOT = 10, G_M = 11, G_INF = 12, G_FLOWER = 13, GLYPHS = 14 };
/* v62: only the distance, in the stock font, on the camera's own MF distance scale (the Z30
 * shows it low in the middle in MF: near-end flower at x 248, infinity at 474, their row at
 * y ~388 on the 720 x 480 screen, from the user's photo of the camera): centred between them. */
#define TEXT_CX 361
/* v63b: above the stock scale, not on its row (the user's photo: at 376 nothing showed; the
 * stock scale line is at y ~364 with the OK hint below it, which the stock redraws over
 * anything there). v61's text at 326 was seen on the camera. */
#define TEXT_Y 361                          /* v65: below the electronic level's circle (to y ~334), above the stock scale's icons (~379) */
#define REDRAW_MS 300u                      /* while shown, redrawn this often (the stock may draw over it) */
#define AREA_X (TEXT_CX - 72)
#define AREA_Y (TEXT_Y - 1)
#define AREA_W 144                          /* the last glyph's padded buffer included */
#define AREA_H 26

static void rect(int32_t x, int32_t y, int32_t w, int32_t h, uint32_t rgba)
{
    int32_t r[7] = { x, 480 - y - h, w, h, (int32_t)rgba, 0, 0 };
    RECT(r);
}

#define TEXT_WHITE 0xFFFFFFFFu
#define TEXT_EDGE 0x000000A0u
static int32_t glyph_draw(const struct glyph *g, int32_t x, int32_t y)
{
    const uint8_t *r = (const uint8_t *)g->runs;
    for (uint32_t i = 0; i < (uint32_t)g->n + g->nd; i++, r += 4)
        rect(x + r[0], y + r[1], r[2], r[3], i < g->nd ? TEXT_EDGE : TEXT_WHITE);
    return x + g->w;
}

static void erase(void)
{
    int32_t blend = VG_GETI(VG_BLEND);
    VG_SETI(VG_BLEND, VG_BLEND_SRC);
    rect(AREA_X, AREA_Y, AREA_W, AREA_H, 0);
    VG_SETI(VG_BLEND, blend);
}

/* 10^(i / 40) x 1000, i = 0..40 */
static const uint16_t POW[41] = { 1000, 1059, 1122, 1189, 1259, 1334, 1413, 1496, 1585, 1679, 1778, 1884, 1995,
    2113, 2239, 2371, 2512, 2661, 2818, 2985, 3162, 3350, 3548, 3758, 3981, 4217, 4467, 4732, 5012, 5309, 5623,
    5957, 6310, 6683, 7079, 7499, 7943, 8414, 8913, 9441, 10000 };

/* Centimetres for a distance code x 256 (cm = 10^(v / 10240)). */
static uint32_t centimetres(uint32_t v)
{
    uint32_t decade = v / 10240u, rest = v % 10240u, i = rest / 256u, frac = rest % 256u;
    uint32_t m = (POW[i] * (256u - frac) + POW[i + 1] * frac) / 256u;      /* x 1000 */
    uint32_t cm = m;
    for (uint32_t k = 0; k < decade && cm < 100000000u; k++) cm *= 10u;
    return (cm + 500u) / 1000u;
}

/* The text as glyph indices: 0..9 digits, G_DOT, G_M, G_INF; returns the count. */
static int32_t text_of(uint32_t d, uint32_t scale, uint8_t *t)
{
    int32_t n = 0;
    if (scale >= 100u) { t[n++] = G_INF; return n; }
    uint32_t cm = centimetres(d);
    if (cm >= 9950u) { t[n++] = G_INF; return n; }   /* v97: 99.50..99.99 m rounded to 100 and showed ".0m" */
    if (cm < 100u) {                         /* 0.45m */
        t[n++] = 0; t[n++] = G_DOT; t[n++] = (uint8_t)(cm / 10u); t[n++] = (uint8_t)(cm % 10u);
    } else if (cm < 1000u) {                 /* 2.3m */
        uint32_t dm = (cm + 5u) / 10u;
        if (dm >= 100u) { t[n++] = 1; t[n++] = 0; }
        else { t[n++] = (uint8_t)(dm / 10u); t[n++] = G_DOT; t[n++] = (uint8_t)(dm % 10u); }
    } else {                                 /* 15m */
        uint32_t m = (cm + 50u) / 100u;
        t[n++] = (uint8_t)(m / 10u); t[n++] = (uint8_t)(m % 10u);
    }
    t[n++] = G_M;
    return n;
}

/* fl_draw(atlas): atlas = the GLYPHS build-time images (the draw stub passes it). */
__attribute__((used)) void fl_draw(const struct glyph *atlas)
{
    if (RD8(TARGET) != 2u || RD8(VIEW_KIND) != 0u || (uint8_t)(RD8(UI_PHASE) - 1u) > 1u || RD32(BUSY0) || RD32(BUSY1)) return;
    struct state *s = state(0);           /* v97 (review of PR 50): no SD access in the renderer; loaded from the IMU task */
    if (!s || !atlas) return;
    uint32_t now = RD32(MS_CLOCK), d = RD16(DIST), scale = RD8(SCALE);
    struct lens *l = lens_of(s, RD32(SERIAL), 0);
    learn(s, l);
    if (!s->last_d) { s->last_d = d; s->changed_at = now - SHOW_MS; }   /* the first sight is not a change */
    int32_t diff = (int32_t)d - (int32_t)s->last_d;
    if (d && (diff > 32 || diff < -32)) {
        s->last_d = d;
        if (now - s->drive_at >= AF_QUIET_MS) s->changed_at = now;     /* the ring, not AF */
    }
    uint32_t mode = RD8(AFMODE);
    int show = s->f.on && d && now - s->changed_at < SHOW_MS && mode != 1u && mode != 2u && mode != 4u;
    if (!show) {
        if (s->drawn) { erase(); s->drawn = 0; }
        return;
    }
    uint8_t t[8];
    int32_t n = text_of(d, scale, t);
    uint32_t key = (uint32_t)n;
    for (int32_t i = 0; i < n; i++) key = key * 13u + t[i];
    if (s->drawn && key == s->last_key && now - s->drawn_at < REDRAW_MS) return;   /* v63b: and every 150 ms */
    erase();
    int32_t w = 0;
    for (int32_t i = 0; i < n; i++) w += atlas[t[i]].w;
    int32_t x = TEXT_CX - w / 2;
    for (int32_t i = 0; i < n; i++) x = glyph_draw(&atlas[t[i]], x, TEXT_Y);
    s->drawn = 1; s->last_key = key; s->drawn_at = now;
}

/* ---- the menu ----------------------------------------------------------------------- */

__attribute__((used)) uint32_t fl_menu(uint32_t row)
{
    struct state *s = state(1);
    if (!s) return 0;
    if (row <= 1u) { s->f.on = row; return (uint32_t)save(s); }
    uint32_t d = RD16(DIST), key = RD32(SERIAL), scale = RD8(SCALE);
    if (row == 5u) {                          /* v94: reset all lenses */
        zero(s->f.l, sizeof(s->f.l));
        s->pn_ok = s->pf_ok = 0;
        return (uint32_t)save(s);
    }
    if (row == 4u) {                          /* v94: reset this lens */
        if (!key) return 0;
        struct lens *l = lens_of(s, key, 0);
        if (l) zero(l, sizeof(*l));
        s->pn_ok = s->pf_ok = 0;
        return (uint32_t)save(s);
    }
    if (!d || !key || row > 3u) return 0;     /* the lens reports no distance (or no serial) */
    struct lens *l = lens_of(s, key, 1);
    learn(s, l);
    if (row == 2u) {                          /* near limit: at the near end, none */
        l->near = scale == 0u ? 0u : (uint16_t)d; l->nscale = (uint8_t)scale;
        if (l->near && l->far && l->far <= l->near) l->far = 0;
    } else {                                  /* far limit: at infinity, none */
        l->far = scale >= 100u ? 0u : (uint16_t)d; l->fscale = (uint8_t)scale;
        if (l->near && l->far && l->near >= l->far) l->near = 0;
    }
    s->pn_ok = s->pf_ok = 0;
    s->f.on = 1;
    return (uint32_t)save(s);
}

__attribute__((used)) uint32_t fl_state(void)
{
    struct state *s = state(1);
    return s ? s->f.on : 1u;
}

/* ---- v94: the menu's texts ---------------------------------------------------------- */

static char *put_s(char *p, const char *a) { while (*a) *p++ = *a++; return p; }
static char *put_u(char *p, uint32_t v)
{ char b[10]; int n = 0; do { b[n++] = (char)('0' + v % 10u); v /= 10u; } while (v); while (n) *p++ = b[--n]; return p; }

/* metres from centimetres: 0.45m, 2.30m, 15.2m, 120m */
static char *put_m(char *p, uint32_t cm)
{
    if (cm < 1000u) { p = put_u(p, cm / 100u); *p++ = '.'; *p++ = (char)('0' + cm / 10u % 10u); *p++ = (char)('0' + cm % 10u); }
    else if (cm < 10000u) { uint32_t dm = (cm + 5u) / 10u; p = put_u(p, dm / 10u); *p++ = '.'; *p++ = (char)('0' + dm % 10u); }
    else p = put_u(p, (cm + 50u) / 100u);
    *p++ = 'm';
    return p;
}

__attribute__((used)) const char *fl_text(uint32_t row)
{
    struct state *s = state(1);
    if (!s) return "-";
    char *p = s->text;
    uint32_t key = RD32(SERIAL);
    struct lens *l = lens_of(s, key, 0);
    if (row == 2u || row == 3u) {
        uint32_t v = !l ? 0u : row == 2u ? l->near : l->far;
        if (v) p = put_m(p, centimetres(v)); else p = put_s(p, "-1");
    } else if (row == 6u) {
        if (!key) p = put_s(p, "No lens");
        else {
            p = put_s(p, "SN "); p = put_u(p, key);
            uint32_t f = RD16(FOCAL);
            if (f) { *p++ = ' '; p = put_u(p, (f + 5u) / 10u); p = put_s(p, "mm"); }
        }
    } else p = put_s(p, "-");
    *p = 0;
    return s->text;
}


/* ---- v98 / v99 / v101: the EXPEED 7 "Type A" virtual horizon --------------------------- */
/* The stock level (DISP level page, liveview-dual's page 5) is one image: a 228 x 228 picture
 * drawn by the image entry at (246, 126)..(474, 354) on the 720 x 480 screen, after a clear of
 * the same box, with a 12 x 12 centre dot image at (354, 234) (QEMU, docs/level-type-a-research.md).
 * With "Type A" chosen the stub calls fl_level before every image; both stock images are skipped
 * and, on the circle, Type A is drawn instead (v99, after the user's photos of a Z6III):
 *   - the horizon: a long line through the screen with a gap in the middle (60..420 px either
 *     side), rotated with the roll, green within 0.5 deg of level (any multiple of 90 deg);
 *   - the pitch indicator: two short dashes (17..46 px either side) on the horizon's direction,
 *     moved across it by the pitch (2 px / deg, up to 30 deg; above the centre when the lens
 *     points down), green within 0.5 deg;
 *   - a "+" in the middle, rotated with the roll;
 *   - faint marks fixed to the camera: ticks above and below (80..104 px) and dashes left and
 *     right (58..80 px) of the centre.
 * Lines: stock rectangles (the entry the distance readout uses) under a rotation matrix
 * (vgLoadMatrix, restored after). Hidden past 55 deg of pitch.
 *
 * v101 (camera: icons still lost now and then; a ghost of the level, mostly when a
 * retractable lens was locked): everything but the horizon's outer parts lies inside the stock
 * box, which the stock clears before every draw, so only the horizon outside it is saved, in a
 * few boxes. For each box the screen is read before (U) and after (D) the drawing. Taking it
 * away puts U back only on pixels that still read exactly D: whatever the stock drew there
 * since with a different colour stays. The old snapshot was used however old and
 * from whatever page (v99 dropped it after 2 s or a DISP change and left the old lines on the
 * screen, the ghost), and the lines also go when any image is drawn on another DISP page or
 * with Stock chosen. While the angle stays within LV_STILL of the drawn one and the outer
 * parts are intact, only the stock box is drawn again (scissored to it): one read per box and
 * no write, instead of the v99 read and write of 32 boxes on every update (each read waits for
 * the GPU), which made the 3-in-1 page slow.
 * Angles from the accelerometer the stock IMU task reads every 50 ms (camera log LV000104):
 * [IMU_ROOT + 4] + 0x22, s16 x, y, z little endian, 16384 = 1 g, gravity on +x when level;
 * roll = atan2(y, x) (left tilt negative), pitch = atan2(z, |(x, y)|) (lens up negative). */
#define IMU_ROOT 0xC1807DDCu
#define DISP 0xC2016BFEu                    /* the DISP page (0xC2016A68 + 0x196) */
#define VG_MATRIX_MODE 0x1100
#define VG_PATH_MATRIX 0x1400
#define VG_SCISSOR_RECTS 0x1106
#define VG_SCISSORING 0x1131
/* Same stock fill state contract as tracking3d/boxes.py. */
#define VG_IMAGE_MODE 0x1105
#define VG_VENDOR_MODE 0xC1A0
#define VG_FILL_PATH 2
#define VG_GET_PAINT ((uint32_t (*)(uint32_t))0x1050AD83u)
#define VG_SET_PAINT ((void (*)(uint32_t, uint32_t))0x1050AD67u)
#define VG_BLEND_DST_OVER 0x2002
#define VG_sRGBA_8888 1
#define VG_GETMATRIX ((void (*)(float *))0x1050A34Fu)
#define VG_LOADMATRIX ((void (*)(const float *))0x1050A337u)
#define VG_SETIV ((void (*)(int32_t, int32_t, const int32_t *))0x1050A443u)
#define VG_GETIV ((void (*)(int32_t, int32_t, int32_t *))0x1050A4D1u)
#define VG_VECTOR_SIZE ((int32_t (*)(int32_t))0x1050A497u)
#define VG_READPIXELS ((void (*)(void *, int32_t, int32_t, int32_t, int32_t, int32_t, int32_t))0x1050B0F5u)
#define VG_WRITEPIXELS ((void (*)(const void *, int32_t, int32_t, int32_t, int32_t, int32_t, int32_t))0x1050AFB9u)
#define LV_CX 360
#define LV_CY 240                           /* y up: the screen's middle */
#define LV_BX 246                           /* the stock level's box, cleared by the stock before each draw */
#define LV_BY 126
#define LV_BW 228
#define LV_GAP 60
#define LV_HALF 420
#define LV_IN 17
#define LV_OUT 46
#define LV_PLUS 9
#define LV_PX_PER_DEG10 2                   /* pitch: 2 px / deg (deg x 10 -> /10 below) */
#define LV_HIDE 550                         /* hidden past 55 deg pitch (deg x 10) */
#define LV_GREEN 5                          /* 0.5 deg */
#define LV_STILL 64                         /* |dc| + |ds| (Q14) under ~0.22 deg (~1 px at tip): outer horizon stays */
#define LV_CHECK_MS 500u                    /* re-verify outer horizon pixels via vgReadPixels at most every 500 ms */
#define LV_OUTER_MS 100u                    /* throttle multi-box outer-horizon GPU readbacks on tiny hand tremor */
#define LV_AREA 6000                        /* pixels in one box at most */
#define LV_PIX 40000                        /* pixels in all boxes at most */
#define LV_BUF ((2u * LV_PIX + LV_AREA) * 4u)
/* Keep opaque stock white/green distinct when UI repaints over a line.
 * Exact post-conversion collisions remain possible on quantized targets. */
#define LV_WHITE 0xF8F8F8FFu
#define LV_GREEN_INK 0x00F800FFu
#define LV_SHADOW 0x00000050u
#define LV_FAINT 0xFFFFFF60u

static uint32_t isqrt(uint32_t v)
{
    uint32_t r = 0, b = 1u << 30;
    while (b > v) b >>= 2;
    while (b) { if (v >= r + b) { v -= r + b; r = (r >> 1) + b; } else r >>= 1; b >>= 2; }
    return r;
}

/* atan(num / den) in tenths of a degree, den > 0 (|error| < 0.1 deg) */
static int32_t atan10(int32_t num, int32_t den)
{
    int32_t a = num < 0 ? -num : num, neg = num < 0;
    int32_t flip = a > den, r;
    int64_t t = flip ? ((int64_t)den << 10) / a : ((int64_t)a << 10) / den;    /* Q10, 0..1024 */
    r = (int32_t)((450 * t) / 1024 + (t * (1024 - t) * (143565 + 38 * t)) / ((int64_t)1024 * 1024 * 1024));
    if (flip) r = 900 - r;
    return neg ? -r : r;
}

static void lrect(int32_t x, int32_t y, int32_t w, int32_t h, uint32_t rgba)
{
    int32_t r[7] = { x, y, w, h, (int32_t)rgba, 0, 0 };
    RECT(r);
}

/* a horizontal bar from x = a to b at height y, thickness t, in the rotated frame, with its edge */
static void bar(int32_t a, int32_t b, int32_t y, int32_t t, uint32_t c)
{
    lrect(a, y - t / 2, b - a, t, c);
    lrect(a - 1, y - t / 2 - 1, b - a + 2, t + 2, LV_SHADOW);
}

/* the screen box (x, y up, w, h) of the horizon from x = a to b (rotated, + margin 4) */
static void seg_box(int32_t c, int32_t sn, int32_t a, int32_t b, int32_t out[4])
{
    int32_t lo_x = 1 << 20, hi_x = -(1 << 20), lo_y = 1 << 20, hi_y = -(1 << 20);
    for (int k = 0; k < 4; k++) {
        int32_t px = (k & 1) ? b : a, py = (k & 2) ? 4 : -4;
        int32_t sx = LV_CX + ((px * c - py * sn) >> 14);
        int32_t sy = LV_CY + ((px * sn + py * c) >> 14);
        if (sx < lo_x) lo_x = sx;
        if (sx > hi_x) hi_x = sx;
        if (sy < lo_y) lo_y = sy;
        if (sy > hi_y) hi_y = sy;
    }
    out[0] = lo_x - 2; out[1] = lo_y - 2; out[2] = hi_x - lo_x + 4; out[3] = hi_y - lo_y + 4;
}

static int32_t absl(int32_t v) { return v < 0 ? -v : v; }

static int inside_stock_box(int32_t x, int32_t y)
{
    return x >= LV_BX && x < LV_BX + LV_BW && y >= LV_BY && y < LV_BY + LV_BW;
}

/* adds the screen box of a horizon piece; 0 when the budget is spent */
static int add_box(struct state *s, int32_t x, int32_t y, int32_t w, int32_t h)
{
    if (x < 0) { w += x; x = 0; }
    if (y < 0) { h += y; y = 0; }
    if (x + w > 720) w = 720 - x;
    if (y + h > 480) h = 480 - y;
    if (w <= 0 || h <= 0) return 1;          /* off the screen: nothing to save */
    if (x >= LV_BX && y >= LV_BY && x + w <= LV_BX + LV_BW && y + h <= LV_BY + LV_BW) return 1;   /* inside the stock box */
    if (s->lv.nbox >= LV_BOXES || (uint32_t)(w * h) > LV_AREA || s->lv.used + (uint32_t)(w * h) > LV_PIX) return 0;
    s->lv.box[s->lv.nbox].x = (int16_t)x; s->lv.box[s->lv.nbox].y = (int16_t)y;
    s->lv.box[s->lv.nbox].w = (int16_t)w; s->lv.box[s->lv.nbox].h = (int16_t)h;
    s->lv.box[s->lv.nbox].at = s->lv.used;
    s->lv.nbox++; s->lv.used += (uint32_t)(w * h);
    return 1;
}

/* Commit only a complete, symmetric layout. Rounding varies along a segment. */
static void level_boxes(struct state *s)
{
    static const int16_t lengths[] = { 360, 180, 120, 90, 72, 60, 45, 36, 30, 24 };
    if (!s->lv.hidden) for (unsigned i = 0; i < sizeof lengths / sizeof lengths[0]; i++) {
        int32_t a, o[4];
        s->lv.nbox = s->lv.used = 0;
        /* The first 110 px (plus the stroke) fit inside the stock clear
         * for every orientation. They need no outer snapshot. */
        for (a = LV_BW / 2 - 4; a < LV_HALF; a += lengths[i]) {
            int32_t b = a + lengths[i];
            if (b > LV_HALF) b = LV_HALF;
            seg_box(s->lv.c, s->lv.s, a, b, o);
            if (!add_box(s, o[0], o[1], o[2], o[3])) break;
            seg_box(s->lv.c, s->lv.s, -b, -a, o);
            if (!add_box(s, o[0], o[1], o[2], o[3])) break;
        }
        if (a >= LV_HALF) { s->lv.reach = LV_HALF; return; }
    }
    s->lv.nbox = s->lv.used = 0;
    s->lv.reach = LV_GAP;
}

static uint32_t *under(struct state *s, uint32_t i) { return s->lv.buf + s->lv.box[i].at; }
static uint32_t *drawn(struct state *s, uint32_t i) { return s->lv.buf + LV_PIX + s->lv.box[i].at; }
static uint32_t *scratch(struct state *s) { return s->lv.buf + 2u * LV_PIX; }

static void read_box(struct state *s, uint32_t i, uint32_t *to)
{
    VG_READPIXELS(to, s->lv.box[i].w * 4, VG_sRGBA_8888, s->lv.box[i].x, s->lv.box[i].y, s->lv.box[i].w, s->lv.box[i].h);
}

/* one box now: put U back where the screen still shows our drawing (put != 0); returns 1 when
 * everything outside the stock box still shows it */
static int level_box_back(struct state *s, uint32_t i, int put)
{
    uint32_t *now = scratch(s), *u = under(s, i), *d = drawn(s, i);
    int32_t x0 = s->lv.box[i].x, y0 = s->lv.box[i].y, w = s->lv.box[i].w, h = s->lv.box[i].h;
    int changed = 0;
    read_box(s, i, now);
    /* Walk the major axis. At slope <= 1 a +/- 6 px band covers the
     * rotated 4 px stroke, AA fringe and pixel-centre rounding. */
    int vertical = absl(s->lv.s) > absl(s->lv.c);
    int32_t major = vertical ? s->lv.s : s->lv.c, minor = vertical ? s->lv.c : s->lv.s;
    int32_t step = minor * 16384 / major;
    int32_t pos = vertical ? (LV_CX - x0) * 16384 + (y0 - LV_CY) * step
                           : (LV_CY - y0) * 16384 + (x0 - LV_CX) * step;
    int32_t limit = vertical ? w : h, stride = vertical ? 1 : w;
    for (int j = 0; j < (vertical ? h : w); j++, pos += step) {
        int lo = (pos >> 14) - 6, hi = (pos >> 14) + 7;
        if (lo < 0) lo = 0;
        if (hi > limit) hi = limit;
        int p = (vertical ? j * w : j) + lo * stride;
        if (put) {
            for (int k = lo; k < hi; k++, p += stride)
                if (d[p] != u[p] && now[p] == d[p]) { now[p] = u[p]; changed = 1; }
        } else {
            for (int k = lo; k < hi; k++, p += stride)
                if (d[p] != u[p] && now[p] != d[p] &&
                    !inside_stock_box(x0 + (vertical ? k : j), y0 + (vertical ? j : k))) return 0;
        }
    }
    if (changed) VG_WRITEPIXELS(now, w * 4, VG_sRGBA_8888, x0, y0, w, h);
    return 1;
}

/* take our drawing away (whatever the stock drew over it since stays) */
static void level_restore(struct state *s)
{
    if (s->lv.shown && s->lv.buf)
        for (uint32_t i = 0; i < s->lv.nbox; i++) level_box_back(s, i, 1);
    s->lv.shown = 0;
}

static void level_shapes(const struct state *s)
{
    float saved[9];
    int32_t mode = VG_GETI(VG_MATRIX_MODE);
    VG_SETI(VG_MATRIX_MODE, VG_PATH_MATRIX);
    VG_GETMATRIX(saved);
    const float identity[9] = {1,0,0,0,1,0,0,0,1};
    VG_LOADMATRIX(identity);
    /* fixed to the camera: faint ticks and dashes around the centre */
    lrect(LV_CX - 1, LV_CY + 80, 1, 24, LV_FAINT); lrect(LV_CX - 1, LV_CY - 104, 1, 24, LV_FAINT);
    lrect(LV_CX + 58, LV_CY - 1, 22, 1, LV_FAINT); lrect(LV_CX - 80, LV_CY - 1, 22, 1, LV_FAINT);
    float c = (float)s->lv.c / 16384.0f, sn = (float)s->lv.s / 16384.0f;
    float m[9] = { c, sn, 0.0f, -sn, c, 0.0f, (float)LV_CX, (float)LV_CY, 1.0f };
    VG_LOADMATRIX(m);                        /* absolute: the screen's own coordinates, as the rectangles' */
    int32_t r = (int32_t)s->lv.reach;
    if (r > LV_GAP) { bar(LV_GAP, r, 0, 2, s->lv.roll_ink); bar(-r, -LV_GAP, 0, 2, s->lv.roll_ink); }
    bar(LV_IN, LV_OUT, s->lv.shift, 2, s->lv.pitch_ink); bar(-LV_OUT, -LV_IN, s->lv.shift, 2, s->lv.pitch_ink);
    bar(-LV_PLUS, LV_PLUS, 0, 2, LV_WHITE);
    lrect(-1, -LV_PLUS, 2, 2 * LV_PLUS, LV_WHITE);
    VG_LOADMATRIX(saved);
    VG_SETI(VG_MATRIX_MODE, mode);
}

/* Snapshot replacement and restoration require the full LCD. Defer them
 * on partial passes: vgWritePixels cannot retire just part of a snapshot. */
struct clip { int32_t enabled, n, rects[32]; };
static int level_clip(struct clip *clip)
{
    clip->enabled = VG_GETI(VG_SCISSORING);
    int n = clip->n = VG_VECTOR_SIZE(VG_SCISSOR_RECTS);
    if (n < 0 || n > 32 || (n & 3)) { clip->n = -1; return 0; }
    if (n) VG_GETIV(VG_SCISSOR_RECTS, n, clip->rects);
    if (!clip->enabled) return 1;
    for (int i = 0; i < n; i += 4) {
        int32_t *r = clip->rects + i;
        if (r[0] <= 0 && r[1] <= 0 && r[0] >= 720 - (int64_t)r[2] &&
            r[1] >= 480 - (int64_t)r[3]) return 1;
    }
    return 0;
}

/* Subtract disjoint x bands for the battery and graph from the LCD.
 * Portrait coordinates follow portrait/layout.py panel_box, y up.
 * Round x outward to keep chroma pairs together. */
static int level_regions(uint32_t layout, int32_t *out)
{
    /* Left, bottom, right, top. Sorted by x, with the graph optional. */
    static const int16_t regions[3][8] = {
        {0,48,64,90, 474,273,676,370},
        {98,0,170,192, 170,416,208,480},
        {512,0,550,64, 550,288,622,480}
    };
    unsigned grip = layout >> 3;
    if (grip > 2) grip = 0;
    int x = 0, n = 0;
    for (unsigned i = 0; i < 2; ++i) {
        unsigned graph_index = grip == 1 ? 0 : 1;
        if (!(layout & 4u) && i == graph_index) continue;
        const int16_t *r = regions[grip] + i * 4;
        if (x < r[0]) {
            out[n++] = x; out[n++] = 0; out[n++] = r[0] - x; out[n++] = 480;
        }
        if (r[1]) {
            out[n++] = r[0]; out[n++] = 0; out[n++] = r[2] - r[0]; out[n++] = r[1];
        }
        if (r[3] < 480) {
            out[n++] = r[0]; out[n++] = r[3]; out[n++] = r[2] - r[0]; out[n++] = 480 - r[3];
        }
        x = r[2];
    }
    out[n++] = x; out[n++] = 0; out[n++] = 720 - x; out[n++] = 480;
    return n;
}

static int centre_regions(const struct clip *clip, int32_t *out)
{
    if (!clip->enabled) {
        out[0] = LV_BX; out[1] = LV_BY; out[2] = out[3] = LV_BW;
        return 4;
    }
    int n = 0;
    for (int i = 0; i < clip->n; i += 4) {
        const int32_t *r = clip->rects + i;
        int x = r[0] < LV_BX ? LV_BX : r[0], y = r[1] < LV_BY ? LV_BY : r[1];
        int64_t right = (int64_t)r[0] + r[2], top = (int64_t)r[1] + r[3];
        if (right > LV_BX + LV_BW) right = LV_BX + LV_BW;
        if (top > LV_BY + LV_BW) top = LV_BY + LV_BW;
        if (right <= x || top <= y) continue;
        out[n++] = x; out[n++] = y; out[n++] = right - x; out[n++] = top - y;
    }
    return n;
}

static void level_draw(const struct state *s, int boxed, const struct clip *clip)
{
    int32_t regions[32];
    int n = boxed ? centre_regions(clip, regions) : level_regions(s->lv.layout, regions);
    if (!n) return;
    int32_t blend = VG_GETI(VG_BLEND), image = VG_GETI(VG_IMAGE_MODE), vendor = VG_GETI(VG_VENDOR_MODE);
    uint32_t paint = VG_GET_PAINT(VG_FILL_PATH);
    VG_SETIV(VG_SCISSOR_RECTS, n, regions);
    VG_SETI(VG_SCISSORING, 1);
    VG_SETI(VG_BLEND, VG_BLEND_DST_OVER);
    level_shapes(s);
    VG_SET_PAINT(paint, VG_FILL_PATH);
    VG_SETI(VG_VENDOR_MODE, vendor);
    VG_SETI(VG_IMAGE_MODE, image);
    VG_SETI(VG_BLEND, blend);
    VG_SETIV(VG_SCISSOR_RECTS, clip->n, clip->rects);
    VG_SETI(VG_SCISSORING, clip->enabled);
}

static int is_level_image(const uint8_t *d)
{
    return d && RD32(d) == 1u && RD16(d + 0x14) == 228u && RD16(d + 0x16) == 228u &&
           RD16(d + 0x18) == 246u && RD16(d + 0x1A) == 126u && RD16(d + 0x1C) == 474u && RD16(d + 0x1E) == 354u;
}

static int is_level_dot(const uint8_t *d)
{
    return d && RD16(d + 0x14) == 12u && RD16(d + 0x16) == 12u &&
           RD16(d + 0x18) == 354u && RD16(d + 0x1A) == 234u && RD16(d + 0x1C) == 366u && RD16(d + 0x1E) == 246u;
}

/* v102 (camera: Type A read about 0.6 deg off in roll and in pitch while the stock level was
 * level): the stock's own attitude, the angles its level draws from. The IMU task filters the
 * accelerometer (16 samples), applies the camera's factory calibration (per axis offset and
 * gain, cross-axis terms, then an angle correction: 0x1021BA26) and stores three angles,
 * degrees Q16 in 0..360, at STOCK_ATTITUDE (0xC1D41318 + 0x84; 0x1021C8D8 hands them to the
 * stock level, 0x104F13E8):
 *   [0] roll  = atan2(-y, x)   (0x1021B980 is atan2(b, a), checked in Unicorn)
 *   [1] pitch = atan2(-z, x)   (landscape)
 *   [2]         atan2(-z, -y)  (portrait: the pitch there)
 * Ours is the other way round (roll = atan2(y, x), pitch positive with the lens down), so
 * both change sign. Returns 0 while there is no reading (all zero, QEMU). */
#define STOCK_ATTITUDE 0xC1D4139Cu
#define LV_AGREE 150                        /* v103: 15 deg (x 10); the raw accelerometer reads ~5 deg off in pitch on the camera */
#define LV_AGREE_COS 259288740              /* cos(15 deg) x 16384^2 */
#define Q16_DEG(d) ((int32_t)(d) << 16)

static void sincos_q16(int32_t a, int32_t *c, int32_t *s)
{
    a %= Q16_DEG(360);
    if (a < 0) a += Q16_DEG(360);
    uint32_t quad = ((uint32_t)a + (uint32_t)Q16_DEG(45)) / (uint32_t)Q16_DEG(90);
    float x = (float)(a - (int32_t)quad * Q16_DEG(90)) * (3.14159265f / 180.0f / 65536.0f);   /* -45..45 deg */
    float x2 = x * x;
    float sv = x * (1.0f - x2 / 6.0f * (1.0f - x2 / 20.0f * (1.0f - x2 / 42.0f)));
    float cv = 1.0f - x2 / 2.0f * (1.0f - x2 / 12.0f * (1.0f - x2 / 30.0f));
    float cc, ss;
    switch (quad & 3u) {
    case 0: cc = cv; ss = sv; break;
    case 1: cc = -sv; ss = cv; break;
    case 2: cc = -cv; ss = -sv; break;
    default: cc = sv; ss = -cv; break;
    }
    *c = (int32_t)(cc * 16384.0f + (cc < 0 ? -0.5f : 0.5f));
    *s = (int32_t)(ss * 16384.0f + (ss < 0 ? -0.5f : 0.5f));
}

/* a stock angle (Q16 deg, 0..360) as a pitch in tenths of a degree, -90..90 (upside down folded) */
static int32_t folded10(int32_t a)
{
    if (a > Q16_DEG(180)) a -= Q16_DEG(360);
    if (a > Q16_DEG(90)) a = Q16_DEG(180) - a;
    else if (a < -Q16_DEG(90)) a = -Q16_DEG(180) - a;
    return (int32_t)(((int64_t)a * 10 + (a < 0 ? -32768 : 32768)) / 65536);
}

static int stock_angles(int32_t *c, int32_t *s, int32_t *pitch10, uint32_t *roll_ink, int green, int *portrait)
{
    const volatile int32_t *at = (const volatile int32_t *)STOCK_ATTITUDE;
    int32_t roll = at[0], land = at[1], port = at[2];
    if (!roll && !land && !port) return 0;
    if ((uint32_t)roll >= (uint32_t)Q16_DEG(360) || (uint32_t)land >= (uint32_t)Q16_DEG(360) ||
        (uint32_t)port >= (uint32_t)Q16_DEG(360)) return 0;
    sincos_q16(-roll, c, s);                          /* ours: the other sense */
    int32_t m = roll % Q16_DEG(90);
    if (m > Q16_DEG(45)) m = Q16_DEG(90) - m;         /* from the nearest multiple of 90 deg */
    if (m * 10 <= green * 65536) *roll_ink = LV_GREEN_INK;
    /* Hold the current projection within about 1 degree of the diagonal. */
    int delta = absl(*s) - absl(*c);
    if (*portrait < 0 || absl(delta) > 404) *portrait = delta > 0;
    *pitch10 = -folded10(*portrait ? port : land);
    return 1;
}

/* Stock clear (0x1047797E), after portrait has expanded a layout change.
 * A direct full-panel clear supersedes all saved pixels. A transformed
 * rectangle (+0x14 != 0), clipped clear or another target proves nothing. */
__attribute__((used)) void fl_clear(const int32_t *r)
{
    if (!r || r[0] || r[1] || r[2] != 720 || r[3] != 480 || r[5] || RD8(TARGET) != 2u) return;
    struct state *s = state(0);
    if (!s || !s->lv.shown) return;
    uint32_t ph = RD8(UI_PHASE);
    if ((ph != 1u && ph != 2u) || RD8(VIEW_KIND) || RD32(BUSY0) || RD32(BUSY1)) {
        s->lv.pending = 1;
        return;
    }
    struct clip clip;
    if (level_clip(&clip)) s->lv.shown = 0;
}

__attribute__((used)) uint32_t fl_level(const uint8_t *desc, uint32_t choice)
{
    /* NULL is the stock line painter querying the same replacement policy. */
    int level = is_level_image(desc), selected = (choice & 3u) == 1u;
    int match = level || is_level_dot(desc);
    struct state *s = state(0);
    uint32_t ph = RD8(UI_PHASE);
    int busy = (ph != 1u && ph != 2u) || RD8(VIEW_KIND) != 0u || RD32(BUSY0) || RD32(BUSY1) || RD8(TARGET) != 2u;
    /* The painter can run on a different task. Never allocate or touch VG there. */
    if (!desc) return selected && (s ? !s->lv.failed : busy);
    if (busy) {
        if (s && s->lv.shown) s->lv.pending = 1;
        return selected && match && (!s || !s->lv.failed);
    }
    struct clip clip;
    if (!selected || !match) {
        if (s && s->lv.shown && (!selected || RD8(DISP) != s->lv.disp) && level_clip(&clip))
            level_restore(s);
        return 0;
    }
    if (!s) s = state(2);
    if (!s) return 0;
    if (!s->lv.buf && (!s->lv.failed || level)) {
        s->lv.buf = POOL_ALLOC(LV_BUF, 0);
        s->lv.failed = !s->lv.buf;
    }
    if (!s->lv.buf) return 0;
    if (!level) return 1;
    uint32_t layout = choice & 28u;
    if (!level_clip(&clip)) {
        /* A partial pass can refresh the centre of the committed drawing.
         * Never advance the pose or consume outer snapshots on this path. */
        if (clip.n > 0 && s->lv.shown && !s->lv.pending && !s->lv.hidden &&
            s->lv.disp == RD8(DISP) && layout == s->lv.layout) level_draw(s, 1, &clip);
        return 1;
    }
    int32_t c = 16384, sn = 0, shift = 0, hidden, pitch;
    uint32_t roll_ink = LV_WHITE, pitch_ink = LV_WHITE, disp = RD8(DISP);
    int held = s->lv.shown && !s->lv.pending && disp == s->lv.disp && !s->lv.hidden;
    int green = LV_GREEN + (held && s->lv.roll_ink == LV_GREEN_INK);
    int portrait = held ? (int)s->lv.portrait : -1;
    /* the accelerometer, uncalibrated (v98): the fallback, and the check of the stock angles */
    int32_t x = 0, y = 0, z = 0;
    uint32_t p = RD32(IMU_ROOT + 4u);
    if (p >= 0xC0000000u && p <= 0xC3FFFFD8u && !(p & 1u)) {
        const volatile int16_t *acc = (const volatile int16_t *)(p + 0x22u);
        x = acc[0]; y = acc[1]; z = acc[2];
    }
    uint32_t n = isqrt((uint32_t)(x * x) + (uint32_t)(y * y));
    pitch = n ? atan10(z, (int32_t)n) : 900;
    hidden = n < 1024u;
    if (!hidden) {
        c = (int32_t)(((int64_t)x * 16384) / (int32_t)n);
        sn = (int32_t)(((int64_t)y * 16384) / (int32_t)n);
        int32_t ax = absl(x), ay = absl(y);
        int32_t off = ax >= ay ? atan10(ay, ax ? ax : 1) : atan10(ax, ay);   /* from the nearest axis */
        if (off <= green) roll_ink = LV_GREEN_INK;
    }
    /* v102: the stock's calibrated angles when they agree with it within LV_AGREE (a sign or
     * axis the other way round, a stale reading: the accelerometer stays) */
    int32_t sc, ss, sp;
    uint32_t sink = LV_WHITE;
    if (!hidden && stock_angles(&sc, &ss, &sp, &sink, green, &portrait) &&
        (int64_t)sc * c + (int64_t)ss * sn >= (int64_t)LV_AGREE_COS && absl(sp - pitch) <= LV_AGREE) {
        c = sc; sn = ss; pitch = sp; roll_ink = sink;
    }
    if (portrait < 0) portrait = absl(sn) > absl(c);
    s->lv.portrait = portrait;
    hidden = hidden || absl(pitch) > LV_HIDE + (held ? 5 : 0);
    if (!hidden) {
        if (absl(pitch) <= LV_GREEN + (held && s->lv.pitch_ink == LV_GREEN_INK)) pitch_ink = LV_GREEN_INK;
        int32_t cl = pitch > 300 ? 300 : pitch < -300 ? -300 : pitch;
        shift = cl * LV_PX_PER_DEG10 / 10;
    } else {
        c = 16384; sn = 0; roll_ink = LV_WHITE;
    }
    /* Stock clears its own centre before this callback. Clearing it again
     * here would erase AF and warning graphics already drawn over it. */
    /* v101+: pitch dashes live strictly inside the stock box, so pitch-only changes never need
     * outer-box vgReadPixels/vgWritePixels. Re-verify outer-box integrity at most every LV_CHECK_MS
     * instead of stalling the GPU on every tick, and throttle tiny tilted hand-tremor redraws. */
    uint32_t now = RD32(MS_CLOCK);
    int32_t delta = absl(c - s->lv.c) + absl(sn - s->lv.s);
    if (s->lv.shown && !s->lv.pending && layout == s->lv.layout && disp == s->lv.disp && hidden == s->lv.hidden &&
        roll_ink == s->lv.roll_ink &&
        (delta < LV_STILL || (s->lv.nbox > 2u && delta < 256 && now - s->lv.outer_at < LV_OUTER_MS))) {
        s->lv.shift = shift; s->lv.pitch_ink = pitch_ink;
        int intact = 1;
        if (now - s->lv.checked_at >= LV_CHECK_MS) {
            for (uint32_t i = 0; i < s->lv.nbox && intact; i++) intact = level_box_back(s, i, 0);
            if (intact) s->lv.checked_at = now;
        }
        if (intact) {
            if (!hidden) level_draw(s, 1, &clip);
            return 1;
        }
    }
    level_restore(s);
    s->lv.c = c; s->lv.s = sn; s->lv.shift = shift; s->lv.hidden = hidden;
    s->lv.roll_ink = roll_ink; s->lv.pitch_ink = pitch_ink;
    s->lv.layout = layout; s->lv.pending = 0;
    level_boxes(s);
    for (uint32_t i = 0; i < s->lv.nbox; i++) read_box(s, i, under(s, i));
    if (!hidden) level_draw(s, 0, &clip);
    for (uint32_t i = 0; i < s->lv.nbox; i++) read_box(s, i, drawn(s, i));
    s->lv.shown = 1; s->lv.disp = disp;
    s->lv.checked_at = now; s->lv.outer_at = now;
    return 1;
}

__attribute__((naked, used, section(".text.entry"))) void fl_entries(void)
{
    __asm__ volatile("b.w fl_drive\n\tb.w fl_draw\n\tb.w fl_menu\n\tb.w fl_state\n\tb.w fl_text\n\tb.w fl_level\n\tb.w fl_clear\n");
}
