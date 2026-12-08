/*
 * Menu example (Core API v3): a mod's own settings page under Extensions > Mods.
 *
 * The page is declarative (sdk/include/wl_menu.h): Core draws it and calls get()/set()
 * from the camera's UI task when the user presses OK. Values persist in Z30/WL.CFG
 * (tag 'WLME') when the Core has the config store.
 *
 *   Highlight   SWITCH  Off / On
 *   Style       CHOICE  Soft / Normal / Hard
 *   Reset       ACTION  back to Off / Normal
 */
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.example.menu",
    .version = WL_VER(1, 0),
    .min_core_api = 3,
    .required_caps = WL_CORE_FLAG_MENU,
    .name = "Menu example",
    .author = "Wonder Lantern"
);

#define CFG_TAG WL_TAG('W', 'L', 'M', 'E')
enum { ID_HIGHLIGHT = 1, ID_STYLE = 2, ID_RESET = 3 };

static const wl_core_api_t *g_api;
static uint32_t g_values[4];            /* highlight, style, (2 spare words for WL.CFG) */

static const char *const g_styles[] = {"Soft", "Normal", "Hard"};

static const wl_menu_item_t g_items[] = {
    {WL_MENU_SWITCH, 0, ID_HIGHLIGHT, "Highlight", NULL},
    {WL_MENU_CHOICE, 3, ID_STYLE, "Style", g_styles},
    {WL_MENU_ACTION, 0, ID_RESET, "Reset", NULL},
};

static uint32_t menu_get(uint16_t id, void *ctx) {
    (void)ctx;
    if (id == ID_HIGHLIGHT) return g_values[0];
    if (id == ID_STYLE) return g_values[1];
    return 0;
}

static int menu_set(uint16_t id, uint32_t value, void *ctx) {
    (void)ctx;
    if (id == ID_HIGHLIGHT) {
        g_values[0] = value ? 1u : 0u;
    } else if (id == ID_STYLE) {
        if (value > 2u) return 0;
        g_values[1] = value;
    } else if (id == ID_RESET) {
        g_values[0] = 0;
        g_values[1] = 1;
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
    g_values[1] = 1;                    /* Normal */
    if (wl_cfg_read(api, CFG_TAG, saved) == 1 && saved[0] <= 1u && saved[1] <= 2u) {
        g_values[0] = saved[0];
        g_values[1] = saved[1];
    }
    return wl_register_menu(api, &g_page);
}
