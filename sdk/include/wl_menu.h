/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef WL_MENU_H
#define WL_MENU_H

#include <stdint.h>

/*
 * Core API v3/v4: declarative menu controls (WL_CORE_FLAG_MENU).
 *
 * A mod never touches the stock menu objects. It hands Core one constant page
 * description during wl_mod_init(); Core draws it as the mod's settings page under
 * Extensions > Mods > <mod> (row 0 there is always Core's own row for the mod,
 * "name version" with its On / Off state, the mod's items follow) and routes the OK
 * button to get()/set().
 *
 *   PAGE   the wl_menu_page_t itself (title + items); nested pages are not
 *          supported (an item of kind WL_MENU_PAGE is rejected)
 *   ACTION OK calls set(id, 0)
 *   SWITCH value 0 / 1, shown Off / On; OK calls set(id, !get(id))
 *   CHOICE value 0 .. option_count-1, shown options[value]; OK steps to the next
 *          option (wrapping): set(id, (get(id) + 1) % option_count). v6 Core: OK
 *          starts adjusting (the value shows as "< value >"); up / down and the
 *          command dial then step it (set() on every step, wrapping) until OK again
 *
 * Item count: a v3 Core takes 1..4 items (WL_MENU_V3_MAX_ITEMS) and rejects more;
 * v4 takes up to WL_MENU_MAX_ITEMS. The page shows five rows; when the mod's row and
 * its items do not fit, it scrolls by a page like the Photo LUT page (up on the first
 * row / down on the last one, wrapping). A page with more than four items needs
 * .min_core_api = 4 (or a fallback page with four items registered when
 * wl_register_menu() of the long one returns 0).
 *
 * Strings are ASCII (labels up to WL_MENU_LABEL_MAX characters, options up to
 * WL_MENU_OPTION_MAX; longer ones are cut). A v6 Core also takes Chinese:
 * WL_TEXT("English", "简体", "繁體") gives a label / option for each menu language
 * (UTF-8 source; the Traditional text may be "" to reuse the Simplified one). Other
 * menu languages show the English text. Chinese labels fit about 15 characters and
 * options about 10; every character must be in the card font (GB2312 level 1 + Big5
 * level 1), which build_mod.py checks. A mod using WL_TEXT needs .min_core_api = 6.
 * get()/set() run in the camera's UI task
 * while the page is on screen: keep them short, never block, and persist your own
 * values (cfg_write). The page and everything it points to must stay valid until
 * power off (constants in the mod are). Registration is accepted only during
 * wl_mod_init(); a mod whose load fails loses its page with its other registrations.
 */

#define WL_MENU_ACTION 1u
#define WL_MENU_SWITCH 2u
#define WL_MENU_CHOICE 3u
#define WL_MENU_PAGE   4u   /* reserved: nested pages (rejected) */

#define WL_MENU_MAX_ITEMS    16u /* v4; v3 Cores take WL_MENU_V3_MAX_ITEMS */
#define WL_MENU_V3_MAX_ITEMS 4u
#define WL_MENU_MAX_OPTIONS  8u
#define WL_MENU_LABEL_MAX    24u
#define WL_MENU_OPTION_MAX   10u

/* One menu string in three languages (Core API v6): English, Simplified, Traditional
 * Chinese, joined by 0x1F. Use it for labels and options only. */
#define WL_TEXT(en, hans, hant) en "\x1f" hans "\x1f" hant

typedef struct wl_menu_item {
    uint8_t kind;                   /* WL_MENU_ACTION / SWITCH / CHOICE */
    uint8_t option_count;           /* CHOICE: 2..WL_MENU_MAX_OPTIONS, otherwise 0 */
    uint16_t id;                    /* mod-local id handed to get() / set() */
    const char *label;
    const char *const *options;     /* CHOICE: option_count labels, otherwise NULL */
} wl_menu_item_t;

typedef struct wl_menu_page {
    uint32_t size;                  /* sizeof(wl_menu_page_t) */
    const char *title;              /* not drawn: the page title is Core's fixed "Mods" */
    uint32_t item_count;            /* 1..WL_MENU_MAX_ITEMS (v3 Core: 1..4) */
    const wl_menu_item_t *items;
    uint32_t (*get)(uint16_t id, void *ctx);                /* SWITCH 0/1, CHOICE index */
    int (*set)(uint16_t id, uint32_t value, void *ctx);     /* 1 = applied */
    void *ctx;
} wl_menu_page_t;

_Static_assert(sizeof(wl_menu_item_t) == 12, "wl_menu_item_t must be 12 bytes");
_Static_assert(sizeof(wl_menu_page_t) == 28, "wl_menu_page_t must be 28 bytes");

#endif /* WL_MENU_H */
