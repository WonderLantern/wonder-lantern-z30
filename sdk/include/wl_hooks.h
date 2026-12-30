/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef WL_HOOKS_H
#define WL_HOOKS_H

/* Convenience helpers for wl_core_api_t and resident symbol lookup. */

static inline uint32_t wl_fnv1a_32(const char *name) {
    uint32_t h = 0x811C9DC5u;
    while (*name) {
        h ^= (uint8_t)(*name++);
        h *= 0x01000193u;
    }
    return h;
}

static inline uint32_t wl_lookup_symbol(const wl_core_api_t *api, const char *name, uint32_t *size_out) {
    if (!WL_API_HAS(api, loader_info) || !api->loader_info || !api->loader_info->symbols) {
        return 0u;
    }
    const wl_sym_table_t *tbl = (const wl_sym_table_t *)api->loader_info->symbols;
    uint32_t h = wl_fnv1a_32(name);
    for (uint32_t i = 0; i < tbl->count; ++i) {
        if (tbl->entries[i].hash == h) {
            if (size_out) {
                *size_out = tbl->entries[i].size;
            }
            return tbl->entries[i].addr;
        }
    }
    return 0u;
}

static inline int wl_register_tick(const wl_core_api_t *api, uint32_t period_ms, wl_tick_fn_t fn, void *ctx) {
    if (!WL_API_HAS(api, register_tick) || !api->register_tick) {
        return 0;
    }
    return api->register_tick(period_ms, fn, ctx);
}

static inline int wl_register_overlay(const wl_core_api_t *api, uint32_t priority, wl_overlay_fn_t fn, void *ctx) {
    if (!WL_API_HAS(api, register_overlay) || !api->register_overlay) {
        return 0;
    }
    return api->register_overlay(priority, fn, ctx);
}

static inline int wl_cfg_read(const wl_core_api_t *api, uint32_t tag, uint32_t out4[4]) {
    if (!WL_API_HAS(api, cfg_read) || !api->cfg_read) {
        return 0;
    }
    return api->cfg_read(tag, out4);
}

static inline int wl_cfg_write(const wl_core_api_t *api, uint32_t tag, const uint32_t in4[4]) {
    if (!WL_API_HAS(api, cfg_write) || !api->cfg_write) {
        return 0;
    }
    return api->cfg_write(tag, in4);
}

static inline int wl_ptp_register(const wl_core_api_t *api, uint32_t opcode, wl_ptp_fn_t fn, void *ctx) {
    if (!WL_API_HAS(api, ptp_register) || !api->ptp_register) {
        return 0;
    }
    return api->ptp_register(opcode, fn, ctx);
}

/* ---- v2 helpers: all return 0 / NULL on a Core without the feature ---- */

/* v7: chain FN on a WL_HOOK site (see wl_sdk.h). 0: no v7 Core, sealed, site taken, no slot. */
static inline int wl_hook_add(const wl_core_api_t *api, const wl_hook_t *hook, wl_hook_fn_t fn, void *ctx,
                              uint32_t priority) {
    if (!WL_API_HAS(api, hook_add) || !api->hook_add) {
        return 0;
    }
    return api->hook_add(hook, fn, ctx, priority);
}

/* v8: publish TABLE as service NAME for other mods (their wl_get_service(api, NAME, version)).
 * TABLE's first word is its version; it must stay valid (static, in the mod). Call it in
 * wl_mod_init(): mods loaded later (MODS.LST order) see it during their own init, every mod
 * after the seal. 0: no v8 Core, sealed, name taken (Core's "wl.*" names included), or full. */
static inline int wl_service_add(const wl_core_api_t *api, const char *name, const void *table) {
    if (!WL_API_HAS(api, service_add) || !api->service_add) {
        return 0;
    }
    return api->service_add(wl_fnv1a_32(name), table);
}

static inline int wl_register_jpeg_pre(const wl_core_api_t *api, uint32_t priority, wl_jpeg_pre_fn_t fn, void *ctx) {
    if (!WL_API_HAS(api, register_jpeg_pre) || !api->register_jpeg_pre) {
        return 0;
    }
    return api->register_jpeg_pre(priority, fn, ctx);
}

static inline const void *wl_get_service(const wl_core_api_t *api, const char *name, uint32_t min_version) {
    if (!WL_API_HAS(api, get_service) || !api->get_service) {
        return NULL;
    }
    return api->get_service(wl_fnv1a_32(name), min_version);
}

static inline wl_lease_t *wl_lease_create(const wl_core_api_t *api, uint32_t bytes,
                                          wl_lease_release_fn_t on_release, void *ctx) {
    if (!WL_API_HAS(api, lease_create) || !api->lease_create) {
        return NULL;
    }
    return api->lease_create(bytes, on_release, ctx);
}

/* v3: the mod's settings page under Extensions > Mods (see wl_menu.h; over 4 items: v4). */
static inline int wl_register_menu(const wl_core_api_t *api, const wl_menu_page_t *page) {
    if (!WL_API_HAS(api, register_menu) || !api->register_menu || !(api->core_flags & WL_CORE_FLAG_MENU)) {
        return 0;
    }
    return api->register_menu(page);
}

#endif /* WL_HOOKS_H */
