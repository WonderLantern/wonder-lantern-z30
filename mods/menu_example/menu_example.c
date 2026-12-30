/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/*
 * Menu example (Core API v6): a mod's own settings page under Extensions > Mods.
 *
 * The page is declarative (sdk/include/wl_menu.h): Core draws it and calls get()/set()
 * from the camera's UI task when the user presses OK. Values persist in Z30/WL.CFG
 * (tag 'WLME') when the Core has the config store.
 *
 *   Highlight   SWITCH  Off / On
 *   Style       CHOICE  Soft / Normal / Hard     (OK, then up / down / the dial, then OK)
 *   Size        CHOICE  Small / Medium / Large
 *   Blink       SWITCH  Off / On
 *   Reset       ACTION  back to the defaults
 *
 * Every label and option is WL_TEXT: English, Simplified and Traditional Chinese, shown
 * in the camera's menu language (v6). With the mod's own row the five items take two
 * screens: down on the last row scrolls to the next.
 */
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.example.menu",
    .version = WL_VER(1, 2),
    .min_core_api = 6,
    .required_caps = WL_CORE_FLAG_MENU,
    .name = "Menu example",
    .author = "Wonder Lantern"
);

#define CFG_TAG WL_TAG('W', 'L', 'M', 'E')
enum { ID_HIGHLIGHT = 1, ID_STYLE = 2, ID_RESET = 3, ID_SIZE = 4, ID_BLINK = 5 };

static const wl_core_api_t *g_api;
static uint32_t g_values[4];            /* highlight, style, size, blink (the WL.CFG record) */

static const char *const g_styles[] = {
    WL_TEXT("Soft", "柔和", ""), WL_TEXT("Normal", "标准", "標準"), WL_TEXT("Hard", "强烈", "強烈"),
};
static const char *const g_sizes[] = {
    WL_TEXT("Small", "小", ""), WL_TEXT("Medium", "中", ""), WL_TEXT("Large", "大", ""),
};

static const wl_menu_item_t g_items[] = {
    {WL_MENU_SWITCH, 0, ID_HIGHLIGHT, WL_TEXT("Highlight", "高亮", ""), NULL},
    {WL_MENU_CHOICE, 3, ID_STYLE, WL_TEXT("Style", "风格", "風格"), g_styles},
    {WL_MENU_CHOICE, 3, ID_SIZE, WL_TEXT("Size", "大小", ""), g_sizes},
    {WL_MENU_SWITCH, 0, ID_BLINK, WL_TEXT("Blink", "闪烁", "閃爍"), NULL},
    {WL_MENU_ACTION, 0, ID_RESET, WL_TEXT("Reset", "重置", ""), NULL},
};

static void defaults(void) {
    g_values[0] = 0;
    g_values[1] = 1;                    /* Normal */
    g_values[2] = 0;                    /* Small */
    g_values[3] = 0;
}

static uint32_t menu_get(uint16_t id, void *ctx) {
    (void)ctx;
    if (id == ID_HIGHLIGHT) return g_values[0];
    if (id == ID_STYLE) return g_values[1];
    if (id == ID_SIZE) return g_values[2];
    if (id == ID_BLINK) return g_values[3];
    return 0;
}

static int menu_set(uint16_t id, uint32_t value, void *ctx) {
    (void)ctx;
    if (id == ID_HIGHLIGHT) {
        g_values[0] = value ? 1u : 0u;
    } else if (id == ID_STYLE) {
        if (value > 2u) return 0;
        g_values[1] = value;
    } else if (id == ID_SIZE) {
        if (value > 2u) return 0;
        g_values[2] = value;
    } else if (id == ID_BLINK) {
        g_values[3] = value ? 1u : 0u;
    } else if (id == ID_RESET) {
        defaults();
    } else {
        return 0;
    }
    wl_cfg_write(g_api, CFG_TAG, g_values);
    return 1;
}

static const wl_menu_page_t g_page = {
    sizeof(wl_menu_page_t), NULL, sizeof(g_items) / sizeof(g_items[0]), g_items,
    menu_get, menu_set, NULL,
};

int wl_mod_init(const wl_core_api_t *api) {
    uint32_t saved[4];
    g_api = api;
    defaults();
    if (wl_cfg_read(api, CFG_TAG, saved) == 1 && saved[0] <= 1u && saved[1] <= 2u &&
        saved[2] <= 2u && saved[3] <= 1u) {
        for (uint32_t i = 0; i < 4u; ++i) g_values[i] = saved[i];
    }
    return wl_register_menu(api, &g_page);
}
