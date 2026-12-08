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

#endif /* WL_HOOKS_H */
