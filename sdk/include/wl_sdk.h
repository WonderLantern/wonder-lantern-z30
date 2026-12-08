#ifndef WL_SDK_H
#define WL_SDK_H

#include "wl_types.h"
#include "wl_camera.h"

/* Resident Loader v2.4 service table (matches loader.INFO_FIELDS, 14 words). */
typedef struct wl_loader_info {
    uint32_t abi;
    uint32_t size;
    int (*sync)(uint32_t addr, uint32_t len);
    uint32_t cell_addr;
    void *(*pool_alloc)(uint32_t size, uint32_t flags);
    int (*pool_free)(void *ptr);
    uint32_t version_code;
    uint32_t resident_id;
    uint32_t cjk_font_table;
    uint32_t (*crc32)(const void *data, uint32_t len);
    int (*apply_edits)(const void *records, uint32_t count, uint32_t delta);
    int (*load_file)(const char *path, uint32_t diag_out[4]);
    const void *symbols;
    uint32_t debug_cell_addr;
} wl_loader_info_t;

_Static_assert(sizeof(wl_loader_info_t) == 56, "wl_loader_info_t must be 56 bytes");

/* Resident symbol table layout ({u32 count, (u32 fnv1a_hash, u32 addr, u32 size)*}). */
typedef struct wl_sym_entry {
    uint32_t hash;
    uint32_t addr;
    uint32_t size;
} wl_sym_entry_t;

typedef struct wl_sym_table {
    uint32_t count;
    wl_sym_entry_t entries[];
} wl_sym_table_t;

/* Core API v1 table exported by Z30/WL.PATCH via *(u32*)info->debug_cell_addr + 0x64. */
#define WL_CORE_API_MAGIC       0x50414C57u /* "WLAP" */
#define WL_CORE_API_VERSION     1u
#define WL_DEBUG_STATE_CORE_OFF 0x64u       /* offset in debug_ptp 104-byte state block */

#define WL_CORE_FLAG_CFG        (1u << 0)
#define WL_CORE_FLAG_TICK_BUS   (1u << 1)
#define WL_CORE_FLAG_OVERLAY    (1u << 2)
#define WL_CORE_FLAG_PTP_EXT    (1u << 3)
/* bit 4 was WL_CORE_FLAG_CRASH_SKIP in Phase 2; runtime state now lives in core_status. */

/* wl_core_api_t.core_status bits (runtime state, never a capability to require). */
#define WL_CORE_STATUS_CRASH_SKIP (1u << 0) /* .BOOTING guard tripped: MODS.LST skipped this boot */
#define WL_CORE_STATUS_SEALED     (1u << 1) /* registration closed: buses published after MODS.LST */

/* Size of wl_core_api_t as published by each api_version (tables only grow at the tail). */
#define WL_CORE_API_V1_SIZE 48u

typedef void (*wl_tick_fn_t)(void *ctx);
typedef void (*wl_overlay_fn_t)(void *ctx);
typedef void *(*wl_ptp_fn_t)(uint32_t opcode, void *ctx);

typedef struct wl_core_api {
    uint32_t magic;                                           /* WL_CORE_API_MAGIC */
    uint32_t api_version;                                     /* 1 */
    uint32_t size;                                            /* sizeof(wl_core_api_t) = 48 */
    const wl_loader_info_t *loader_info;                      /* resident Loader v2.4 INFO */
    int (*cfg_read)(uint32_t tag, uint32_t out4[4]);          /* NULL if WL.CFG unavailable */
    int (*cfg_write)(uint32_t tag, const uint32_t in4[4]);    /* NULL if WL.CFG unavailable */
    int (*register_tick)(uint32_t period_ms, wl_tick_fn_t fn, void *ctx);
    int (*register_overlay)(uint32_t priority, wl_overlay_fn_t fn, void *ctx);
    int (*ptp_register)(uint32_t opcode, wl_ptp_fn_t fn, void *ctx);
    uint32_t mod_count;                                       /* loaded mods counter */
    uint32_t core_flags;                                      /* WL_CORE_FLAG_* bitmask */
    uint32_t core_status;                                     /* WL_CORE_STATUS_* bitmask */
} wl_core_api_t;

_Static_assert(sizeof(wl_core_api_t) == 48, "wl_core_api_t must be 48 bytes");

/*
 * Minimum table size a Core advertising `version` must publish, or 0 if this SDK
 * does not know that version. Mods check against the version they REQUIRE
 * (meta.min_core_api), never against sizeof(wl_core_api_t) of the SDK they were
 * built with, so a mod built with a newer SDK still loads on an older Core.
 */
static inline uint32_t wl_core_api_size_for(uint32_t version) {
    switch (version) {
    case 0u:
    case 1u:
        return WL_CORE_API_V1_SIZE;
    default:
        return 0u;
    }
}

/*
 * True when the Core table actually contains `field`. Every access to a field that
 * is newer than meta.min_core_api must be guarded by this (or a wl_* helper).
 */
#define WL_API_HAS(api, field)                                                      ((api) != NULL &&                                                                (api)->size >= offsetof(wl_core_api_t, field) + sizeof(((const wl_core_api_t *)0)->field))

/* Every C Mod implements this entry point. Return 1 on success, 0 on failure. */
int wl_mod_init(const wl_core_api_t *api);

#include "wl_hooks.h"

#endif /* WL_SDK_H */
