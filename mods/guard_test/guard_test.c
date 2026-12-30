/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/*
 * Guard test (debug mod): fails on purpose so the Core guards can be checked on the
 * camera (docs/device-test-checklist.md, section "Mod guards"). Never ship it in a
 * normal kit.
 *
 * The first character of A:\Z30\MODS\GUARD.CFG picks what goes wrong:
 *
 *   (no file), 'r'   rollback: registers a tick, an overlay and a pre-JPEG callback,
 *                    then returns 0 from wl_mod_init. Core must drop all three: no
 *                    red square ever shows in the live view, photos are untouched,
 *                    the other mods still load, and Z30/WL.LOG has
 *                    "MOD GUARD_TE.PAT S=0E" (a load-time function reported failure).
 *   'h'              hang: wl_mod_init never returns, so the boot window never
 *                    completes and Z30/MODS/.BOOTING stays on the card. After a
 *                    battery pull the next boot skips every mod (crash-loop guard)
 *                    and WL.LOG has "CORE ... X=03". Remove .BOOTING (and this mod
 *                    from MODS.LST) to get the mods back.
 */
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.debug.guard_test",
    .version = WL_VER(1, 0),
    .min_core_api = 2,
    .priority = 99,
    .required_caps = WL_CORE_FLAG_TICK_BUS | WL_CORE_FLAG_SERVICES,
    .name = "Guard test (debug)",
    .author = "Wonder Lantern"
);

#define CFG_PATH  "A:\\Z30\\MODS\\GUARD.CFG"
#define RED       0xFFFF0000u

static const wl_draw_ops_t *g_draw;
static volatile uint32_t g_ran;     /* non-zero if any callback ran after the rollback */

/* None of these may ever run: Core drops a mod's registrations when its init fails. */
static void on_tick(void *ctx) {
    (void)ctx;
    g_ran |= 1u;
}

static void on_overlay(void *ctx) {
    (void)ctx;
    g_ran |= 2u;
    if (g_draw) {
        g_draw->fill_rect(40, 40, 120, 120, RED);   /* visible proof the guard failed */
    }
}

static void on_jpeg(const wl_jpeg_frame_t *f, void *ctx) {
    (void)ctx;
    g_ran |= 4u;
    if (f->site == WL_JPEG_SITE_MAIN && f->width >= 64u && f->height >= 64u) {
        for (uint32_t y = 0; y < 64u; ++y) {        /* a white block top-left of the photo */
            uint8_t *row = f->y + y * f->y_stride;
            for (uint32_t x = 0; x < 64u; ++x) {
                row[x] = 0xFFu;
            }
        }
    }
}

int wl_mod_init(const wl_core_api_t *api) {
    const wl_file_ops_t *file = (const wl_file_ops_t *)wl_get_service(api, WL_SERVICE_FILE, 1u);
    char mode = 'r';
    uint32_t got = 0;
    if (file && file->read(CFG_PATH, &mode, 1u, &got) && got) {
        mode = (char)(mode | 0x20);                 /* either case */
    }
    if (mode == 'h') {
        for (;;) {
            __asm__ volatile("" ::: "memory");      /* hang inside the boot window */
        }
    }
    g_draw = (const wl_draw_ops_t *)wl_get_service(api, WL_SERVICE_DRAW, 1u);
    wl_register_tick(api, 50u, on_tick, 0);
    if (g_draw) {
        wl_register_overlay(api, 1u, on_overlay, 0);
    }
    wl_register_jpeg_pre(api, 1u, on_jpeg, 0);
    return 0;                                       /* rollback: Core must drop all of the above */
}
