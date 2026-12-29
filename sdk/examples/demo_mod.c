/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.demo",
    .version = WL_VER(1, 0),
    .min_core_api = 1,
    .priority = 50,
    .name = "SDK Demo Mod",
    .author = "Wonder Lantern"
);

static uint32_t g_tick_hits = 0;
static uint32_t g_overlay_hits = 0;

static void on_tick(void *ctx) {
    uint32_t *counter = (uint32_t *)ctx;
    (*counter)++;
}

static void on_overlay(void *ctx) {
    uint32_t *counter = (uint32_t *)ctx;
    (*counter)++;
}

int wl_mod_init(const wl_core_api_t *api) {
    if (!wl_register_tick(api, 100, on_tick, &g_tick_hits)) {
        return 0;
    }
    if (!wl_register_overlay(api, 50, on_overlay, &g_overlay_hits)) {
        return 0;
    }
    return 1;
}
