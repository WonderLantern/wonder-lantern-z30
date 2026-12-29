/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.wifi_5ghz",
    .version = WL_VER(1, 1),
    .min_core_api = 5,
    .priority = 30,
    .required_caps = WL_CORE_FLAG_SERVICES,
    .name = "Wi-Fi 5GHz Country Table",
    .author = "Wonder Lantern"
);

/*
 * Pure-C RAM copy of the 34-slot Wi-Fi country request table (Z30 C 1.20: stock
 * ROM 0x114A37BC). The layout is the Z30 C 1.20 one: a body whose table differs must
 * not export "wifi.country_table_ref". All 22 valid profiles (1..10, 14..25) request US/-1
 * while preserving every reserved slot and final index word.
 */
typedef struct {
    char country[4];
    int32_t revision;
    uint32_t index;
} wl_wifi_profile_t;

#define US_SLOT(i)  { {'U', 'S', 0, 0}, -1, (i) }
#define RSV_SLOT(i) { {0, 0, 0, 0},      0, (i) }

static const wl_wifi_profile_t g_wifi_profiles[34] __attribute__((used, aligned(4))) = {
    RSV_SLOT(0),
    US_SLOT(1),  US_SLOT(2),  US_SLOT(3),  US_SLOT(4),  US_SLOT(5),
    US_SLOT(6),  US_SLOT(7),  US_SLOT(8),  US_SLOT(9),  US_SLOT(10),
    RSV_SLOT(11), RSV_SLOT(12), RSV_SLOT(13),
    US_SLOT(14), US_SLOT(15), US_SLOT(16), US_SLOT(17), US_SLOT(18),
    US_SLOT(19), US_SLOT(20), US_SLOT(21), US_SLOT(22), US_SLOT(23),
    US_SLOT(24), US_SLOT(25),
    RSV_SLOT(26), RSV_SLOT(27), RSV_SLOT(28), RSV_SLOT(29),
    RSV_SLOT(30), RSV_SLOT(31), RSV_SLOT(32), RSV_SLOT(33),
};

/* Redirect the code literal that holds the table address (Z30 C 1.20: 0x101F51EC). */
WL_MOD_SITE_PTR32(wifi_tbl, "wifi.country_table_ref", g_wifi_profiles);

int wl_mod_init(const wl_core_api_t *api) {
    (void)api;
    return 1;
}
