/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/*
 * Photo effects (Core API v6): skin softening, soft focus and film grain as one card mod.
 *
 * The pixel code is the built-in features' own (modules/skin_soften, modules/soft_focus,
 * modules/film_grain, compiled in by fx_*.c); this file gives it settings, a menu page
 * and the Core's pre-JPEG bus instead of the extension menu and the WL.PATCH gate:
 *
 *   Skin softening    CHOICE  Off / Low / Mid / Strong
 *   Soft focus        CHOICE  Off / White Mist / Black Mist
 *   Soft focus level  CHOICE  Low / Mid / Strong
 *   Film grain        CHOICE  Off / FUJI400 / HP5
 *   Grain strength    CHOICE  1 .. 6
 *   Write to NEF      SWITCH  Lightroom grain settings in each NEF (FUJI400 / HP5)
 *
 * Bus order is the built-ins': skin softening and soft focus at priority 20 (before the
 * photo LUT, 30), film grain at 40 (after the LUT, before the date stamp, 50). Settings
 * persist in Z30/WL.CFG (tag 'WLFX').
 *
 * Skin softening reads the face boxes of the AF subject table when the photo is encoded;
 * when the table has already cleared it uses the last boxes latched within 2 s. The
 * built-in latches them in the stock face-detection writer, which 3d-tracking also owns;
 * this mod latches them from the tick bus every 50 ms instead (no stock site).
 *
 * Write to NEF (as the built-in, Wonder Lantern Z5 A48/A49): the stock writer of each NEF's
 * XMP crd: block closes it at 0x101B86B4 (r7 = writer {cursor, bytes left, overflow}); a
 * Core API v7 shared hook there adds GrainAmount / GrainSize / GrainFrequency before the
 * closer, through the stock element writer. Aspect profiles' crop is an after-client of
 * the same site, so both work. The mod must not run next to the same built-ins in
 * WL.PATCH: the kit build refuses that combination.
 *
 * Z30 C 1.20 only: the pixel code reads the capture context and calls stock functions.
 */
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.photo_fx",
    .version = WL_VER(1, 0),
    .min_core_api = 7,
    .required_caps = WL_CORE_FLAG_MENU | WL_CORE_FLAG_JPEG_PRE,
    .name = "Photo effects",
    .author = "Wonder Lantern"
);

#define CFG_TAG   WL_TAG('W', 'L', 'F', 'X')
#define CFG_MAGIC 0x31584657u                   /* "WFX1" */

/* ---- the three payloads (fx_*.c) ---------------------------------------------- */

/* Their call block: {args, ctx, site, state...} (modules/<name>/<name>.c). The words after
 * state differ: skin softening and soft focus take par_for[, pipe_stage] there, film grain
 * data, par_for, pipe_stage; 0 = not available. */
typedef struct {
    const void *args;       /* stock encode argument block */
    const void *ctx;        /* capture context */
    uint32_t site;          /* return address of the stock encode call (call site + 5) */
    uint32_t *state;        /* settings in, status out (the built-in's menu state words) */
    const uint8_t *data;    /* film grain only: grain_data(); 0 for the others (their par_for) */
    uint32_t none[2];       /* par_for and pipe_stage: the mod runs on one core */
} fx_call_t;

uint32_t skin_soften(const fx_call_t *c);
uint32_t soft_focus(const fx_call_t *c);
uint32_t film_grain(const fx_call_t *c);

/* State words, as the payloads read them (features/photo/*_ui.py). */
#define SKIN_WORDS 40u
#define SKIN_LEVEL 0u           /* 0 Off, 1 Low, 2 Mid, 3 Strong */
#define SKIN_LATCH_MS 12u
#define SKIN_LATCH_GRID 13u
#define SKIN_LATCH_CNT 14u
#define SKIN_LATCH_BOX 15u      /* 4 faces x {cx | cy << 16, w | h << 16} */
#define SOFT_WORDS 16u
#define SOFT_STYLE 0u           /* 0 Off, 1 White Mist, 2 Black Mist */
#define SOFT_LEVEL 2u           /* 0 Low, 1 Mid, 2 Strong */
#define GRAIN_WORDS 16u
#define GRAIN_STYLE 0u          /* 0 Off, 1 FUJI400, 2 HP5 */
#define GRAIN_STRENGTH 2u       /* code: strength = (code + 2) % 6 + 1 */

static uint32_t g_skin[SKIN_WORDS];
static uint32_t g_soft[SOFT_WORDS];
static uint32_t g_grain[GRAIN_WORDS];

/* Z30 C 1.20: the stock encode call of each WL_JPEG_SITE_* (date_stamp.CALL_SITES + 5). */
static const uint32_t g_sites[5] = { 0x100A619Du, 0x100A6309u, 0x100A6545u, 0x100A66B3u, 0x100A684Fu };

#define MS_CLOCK (*(volatile uint32_t *)0xC18EB098u)

/* gcc turns the payloads' clearing loops into memset calls at O2; the mod has no libc. */
__attribute__((optimize("no-tree-loop-distribute-patterns"))) void *memset(void *dst, int value, unsigned int n) {
    uint8_t *p = (uint8_t *)dst;
    while (n--) *p++ = (uint8_t)value;
    return dst;
}

/* ---- film grain tables (host/film_grain.py payload_data, built at init) ------------- */

#define GRAIN_EDGE 256u
#define GRAIN_FIELD 65536u
#define GRAIN_LUT 1024u
#define GRAIN_STRENGTHS 6u
#define GRAIN_DATA (2u * GRAIN_FIELD + 2u * GRAIN_STRENGTHS * 2u * GRAIN_LUT)

static uint8_t g_grain_data[GRAIN_DATA];

static const int8_t g_filters[2][4] = { { 34, 17, -2, 14 }, { 30, 12, -4, 16 } };
static const uint8_t g_gains[2][9] = { { 0, 77, 118, 156, 182, 151, 109, 64, 0 },
                                       { 0, 102, 128, 174, 187, 169, 139, 77, 0 } };

static uint32_t hash32(uint32_t v) {
    v ^= v >> 16;
    v *= 0x7FEB352Du;
    v ^= v >> 15;
    v *= 0x846CA68Bu;
    return v ^ (v >> 16);
}

/* One row of the horizontal pass: (filtered white noise + 32) >> 6. */
static void grain_row(int16_t *out, uint32_t row, const int8_t *k) {
    int32_t w[GRAIN_EDGE];
    for (uint32_t x = 0; x < GRAIN_EDGE; ++x) {
        uint32_t r = hash32((row << 8) | x);
        w[x] = (int32_t)(r & 255u) - (int32_t)((r >> 8) & 255u);
    }
    for (uint32_t x = 0; x < GRAIN_EDGE; ++x) {
        int32_t n = 64 * w[x] + k[0] * (w[(x - 1u) & 255u] + w[(x + 1u) & 255u]) +
                    k[1] * (w[(x - 2u) & 255u] + w[(x + 2u) & 255u]) +
                    k[2] * (w[(x - 3u) & 255u] + w[(x + 3u) & 255u]);
        out[x] = (int16_t)((n + 32) >> 6);
    }
}

/* 256 x 256 signed noise samples (packed for SXTB16); vertical pass over a ring of 8 rows. */
static void grain_field(uint8_t *out, const int8_t *k) {
    static int16_t ring[8][GRAIN_EDGE];
    for (uint32_t d = 0; d < 7u; ++d) {
        uint32_t row = (d - 3u) & 255u;
        grain_row(ring[row & 7u], row, k);
    }
    for (uint32_t y = 0; y < GRAIN_EDGE; ++y) {
        if (y) {
            uint32_t row = (y + 3u) & 255u;
            grain_row(ring[row & 7u], row, k);
        }
        const int16_t *r0 = ring[y & 7u];
        const int16_t *m1 = ring[(y - 1u) & 7u], *p1 = ring[(y + 1u) & 7u];
        const int16_t *m2 = ring[(y - 2u) & 7u], *p2 = ring[(y + 2u) & 7u];
        const int16_t *m3 = ring[(y - 3u) & 7u], *p3 = ring[(y + 3u) & 7u];
        for (uint32_t x = 0; x < GRAIN_EDGE; ++x) {
            int32_t n = 64 * r0[x] + k[0] * (m1[x] + p1[x]) + k[1] * (m2[x] + p2[x]) + k[2] * (m3[x] + p3[x]);
            int32_t level = (n * k[3] + 8192) >> 14;
            if (level < -31) level = -31;
            if (level > 31) level = 31;
            /* Compensate the low halfword sign extension in the packed multiply. */
            uint32_t i = (y << 8) | x;
            int32_t borrow = (x & 2u) && out[i - 2u] >= 128u;
            out[i] = (uint8_t)(4 * level - borrow);
        }
    }
}

/* [strength 1..6][main, preview]: 4x step for each sum of four luma bytes. */
static void grain_luts(uint8_t *out, const uint8_t *gain) {
    for (uint32_t strength = 1; strength <= GRAIN_STRENGTHS; ++strength) {
        for (uint32_t preview = 0; preview < 2u; ++preview) {
            for (uint32_t s = 0; s < GRAIN_LUT; ++s) {
                uint32_t y = s >> 2, k = y >> 5, f = y & 31u;
                uint32_t q8 = (gain[k] * (32u - f) + gain[k + 1u] * f + 16u) >> 5;
                uint32_t scaled = q8 * (strength + 1u);
                *out++ = (uint8_t)(4u * (preview ? (scaled * 5u + 256u) >> 9 : (scaled + 32u) >> 6));
            }
        }
    }
}

static void grain_data(void) {
    for (uint32_t style = 0; style < 2u; ++style) {
        grain_field(g_grain_data + style * GRAIN_FIELD, g_filters[style]);
        grain_luts(g_grain_data + 2u * GRAIN_FIELD + style * GRAIN_STRENGTHS * 2u * GRAIN_LUT, g_gains[style]);
    }
}

/* ---- face boxes for skin softening (the built-in's detection latch, from the tick bus) ---- */

#define AF_SUBJECTS 0xC259EF18u

static void latch_faces(void *ctx) {
    (void)ctx;
    if (!g_skin[SKIN_LEVEL]) return;
    const volatile uint8_t *t = (const volatile uint8_t *)AF_SUBJECTS;
    uint32_t count = *(const volatile uint32_t *)(t + 0x38);
    uint32_t gw = *(const volatile uint16_t *)(t + 0x0A), gh = *(const volatile uint16_t *)(t + 0x0C);
    if (!count || count > 16u || !gw || !gh || gw > 4096u || gh > 4096u) return;
    uint32_t n = 0;
    for (uint32_t i = 0; i < count && n < 4u; ++i) {
        const volatile uint8_t *e = t + 0x3C + i * 0x40u;
        if (e[4] != 1u) continue;                       /* human face */
        int32_t x = *(const volatile int16_t *)(e + 6), y = *(const volatile int16_t *)(e + 8);
        int32_t w = *(const volatile int16_t *)(e + 10), h = *(const volatile int16_t *)(e + 12);
        if (w <= 0 || h <= 0 || x < 0 || y < 0 || (uint32_t)x >= gw || (uint32_t)y >= gh) continue;
        g_skin[SKIN_LATCH_BOX + n * 2u] = (uint32_t)x | (uint32_t)y << 16;
        g_skin[SKIN_LATCH_BOX + n * 2u + 1u] = (uint32_t)w | (uint32_t)h << 16;
        ++n;
    }
    if (!n) return;
    g_skin[SKIN_LATCH_GRID] = gw | gh << 16;
    g_skin[SKIN_LATCH_MS] = MS_CLOCK;
    __asm__ volatile("dmb ish" ::: "memory");
    g_skin[SKIN_LATCH_CNT] = n;
}

/* ---- Write to NEF: Lightroom grain in the XMP crd: block (Core API v7 shared hook) ---- */

#define CRD_ELEMENT 0x101B86DFu                 /* (writer, name, "%u", value): <crd:name>value</crd:name> */
#define CRD_ROOM 160u                           /* the three elements take 113 bytes */
WL_HOOK(g_crd_close, 0x101B86B4u, 8, 0xd3, 0xa1, 0x38, 0x46, 0x00, 0xf0, 0x08, 0xf8);
static uint32_t g_nef;

static void crd_grain(uint32_t *regs, void *ctx) {
    (void)ctx;
    uint32_t style = g_grain[GRAIN_STYLE], *writer = (uint32_t *)regs[7];
    if (!g_nef || style < 1u || style > 2u || !writer || writer[2] || writer[1] < CRD_ROOM) return;
    uint32_t strength = (g_grain[GRAIN_STRENGTH] + 2u) % GRAIN_STRENGTHS + 1u;   /* the payload's code */
    uint32_t amount = style == 1u ? 8u * (strength + 1u) : (28u * (strength + 1u) + 1u) / 3u;
    void (*element)(uint32_t *, const char *, const char *, uint32_t) =
        (void (*)(uint32_t *, const char *, const char *, uint32_t))CRD_ELEMENT;
    element(writer, "GrainAmount", "%u", amount);
    element(writer, "GrainSize", "%u", style == 1u ? 40u : 33u);
    element(writer, "GrainFrequency", "%u", 65u);
}

/* ---- pre-JPEG bus -------------------------------------------------------------- */

static int make_call(fx_call_t *c, const wl_jpeg_frame_t *f, uint32_t *state) {
    if (f->site >= sizeof(g_sites) / sizeof(g_sites[0]) || !f->raw_args || !f->raw_capture) return 0;
    c->args = f->raw_args;
    c->ctx = f->raw_capture;
    c->site = g_sites[f->site];
    c->state = state;
    c->data = state == g_grain ? g_grain_data : 0;
    c->none[0] = c->none[1] = 0u;
    return 1;
}

static void before_lut(const wl_jpeg_frame_t *f, void *ctx) {
    (void)ctx;
    fx_call_t c;
    if (g_skin[SKIN_LEVEL] && make_call(&c, f, g_skin)) skin_soften(&c);
    if (g_soft[SOFT_STYLE] && make_call(&c, f, g_soft)) soft_focus(&c);
}

static void after_lut(const wl_jpeg_frame_t *f, void *ctx) {
    (void)ctx;
    fx_call_t c;
    if (g_grain[GRAIN_STYLE] && make_call(&c, f, g_grain)) film_grain(&c);
}

/* ---- settings and menu ------------------------------------------------------- */

enum { ID_SKIN = 1, ID_SOFT = 2, ID_SOFT_LEVEL = 3, ID_GRAIN = 4, ID_GRAIN_STRENGTH = 5, ID_NEF = 6 };
enum { V_SKIN, V_SOFT, V_SOFT_LEVEL, V_GRAIN, V_GRAIN_STRENGTH, V_NEF, V_COUNT };

static const wl_core_api_t *g_api;
static uint32_t g_values[V_COUNT];
static const uint8_t g_limits[V_COUNT] = { 3, 2, 2, 2, 5, 1 };

#define OFF WL_TEXT("Off", "关闭", "關閉")
static const char *const g_levels4[] = {
    OFF, WL_TEXT("Low", "弱", ""), WL_TEXT("Mid", "中", ""), WL_TEXT("Strong", "强", "強"),
};
static const char *const g_levels3[] = {
    WL_TEXT("Low", "弱", ""), WL_TEXT("Mid", "中", ""), WL_TEXT("Strong", "强", "強"),
};
static const char *const g_mists[] = {
    OFF, WL_TEXT("White Mist", "白色柔光", ""), WL_TEXT("Black Mist", "黑色柔光", ""),
};
static const char *const g_grains[] = { OFF, "FUJI400", "HP5" };
static const char *const g_strengths[] = { "1", "2", "3", "4", "5", "6" };

static const wl_menu_item_t g_items[] = {
    {WL_MENU_CHOICE, 4, ID_SKIN, WL_TEXT("Skin softening", "肌肤柔化", "肌膚柔化"), g_levels4},
    {WL_MENU_CHOICE, 3, ID_SOFT, WL_TEXT("Soft focus", "柔焦", ""), g_mists},
    {WL_MENU_CHOICE, 3, ID_SOFT_LEVEL, WL_TEXT("Soft focus level", "柔焦强度", "柔焦強度"), g_levels3},
    {WL_MENU_CHOICE, 3, ID_GRAIN, WL_TEXT("Film grain", "胶片颗粒", "膠片顆粒"), g_grains},
    {WL_MENU_CHOICE, 6, ID_GRAIN_STRENGTH, WL_TEXT("Grain strength", "颗粒强度", "顆粒強度"), g_strengths},
    {WL_MENU_SWITCH, 0, ID_NEF, WL_TEXT("Write to NEF", "写入 NEF", "寫入 NEF"), NULL},
};

/* Menu values into the payloads' state words. */
static void apply(void) {
    g_skin[SKIN_LEVEL] = g_values[V_SKIN];
    g_soft[SOFT_LEVEL] = g_values[V_SOFT_LEVEL];
    g_soft[SOFT_STYLE] = g_values[V_SOFT];
    g_grain[GRAIN_STRENGTH] = (g_values[V_GRAIN_STRENGTH] + 4u) % GRAIN_STRENGTHS;
    g_grain[GRAIN_STYLE] = g_values[V_GRAIN];
    g_nef = g_values[V_NEF];
}

static void defaults(void) {
    for (uint32_t i = 0; i < V_COUNT; ++i) g_values[i] = 0;
    g_values[V_SOFT_LEVEL] = 1;             /* Mid */
    g_values[V_GRAIN_STRENGTH] = 2;         /* 3, the built-in's default */
}

/* WL.CFG record: {magic, skin | soft << 8 | soft level << 16, grain | strength << 8 | NEF << 16, 0}. */
static void save(void) {
    uint32_t rec[4] = {
        CFG_MAGIC,
        g_values[V_SKIN] | g_values[V_SOFT] << 8 | g_values[V_SOFT_LEVEL] << 16,
        g_values[V_GRAIN] | g_values[V_GRAIN_STRENGTH] << 8 | g_values[V_NEF] << 16,
        0,
    };
    wl_cfg_write(g_api, CFG_TAG, rec);
}

static void load(void) {
    uint32_t rec[4], v[V_COUNT];
    if (wl_cfg_read(g_api, CFG_TAG, rec) != 1 || rec[0] != CFG_MAGIC) return;
    v[V_SKIN] = rec[1] & 0xFFu;
    v[V_SOFT] = rec[1] >> 8 & 0xFFu;
    v[V_SOFT_LEVEL] = rec[1] >> 16 & 0xFFu;
    v[V_GRAIN] = rec[2] & 0xFFu;
    v[V_GRAIN_STRENGTH] = rec[2] >> 8 & 0xFFu;
    v[V_NEF] = rec[2] >> 16 & 0xFFu;
    for (uint32_t i = 0; i < V_COUNT; ++i) {
        if (v[i] > g_limits[i]) return;
    }
    for (uint32_t i = 0; i < V_COUNT; ++i) g_values[i] = v[i];
}

static uint32_t menu_get(uint16_t id, void *ctx) {
    (void)ctx;
    return id >= ID_SKIN && id <= ID_NEF ? g_values[id - ID_SKIN] : 0u;
}

static int menu_set(uint16_t id, uint32_t value, void *ctx) {
    (void)ctx;
    if (id < ID_SKIN || id > ID_NEF || value > g_limits[id - ID_SKIN]) return 0;
    g_values[id - ID_SKIN] = value;
    apply();
    save();
    return 1;
}

static const wl_menu_page_t g_page = {
    sizeof(wl_menu_page_t), NULL, sizeof(g_items) / sizeof(g_items[0]), g_items,
    menu_get, menu_set, NULL,
};

int wl_mod_init(const wl_core_api_t *api) {
    g_api = api;
    defaults();
    load();
    apply();
    grain_data();
    if (!wl_register_jpeg_pre(api, WL_JPEG_PRIO_SOFT_FOCUS, before_lut, 0) ||
        !wl_register_jpeg_pre(api, WL_JPEG_PRIO_FILM_GRAIN, after_lut, 0) ||
        !wl_hook_add(api, &g_crd_close, crd_grain, 0, 40u)) {
        return 0;
    }
    /* Without a tick bus skin softening still reads the AF table at the encode. */
    if (api->core_flags & WL_CORE_FLAG_TICK_BUS) wl_register_tick(api, 50u, latch_faces, 0);
    return wl_register_menu(api, &g_page);
}
