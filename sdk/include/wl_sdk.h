/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef WL_SDK_H
#define WL_SDK_H

#include "wl_types.h"
#include "wl_camera.h"

/* Resident Loader v2.4+ service table (matches loader.INFO_FIELDS, 14 words). */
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
#define WL_CORE_API_VERSION     8u
#define WL_DEBUG_STATE_CORE_OFF 0x64u       /* offset in debug_ptp 104-byte state block */

#define WL_CORE_FLAG_CFG        (1u << 0)
#define WL_CORE_FLAG_TICK_BUS   (1u << 1)
#define WL_CORE_FLAG_OVERLAY    (1u << 2)
#define WL_CORE_FLAG_PTP_EXT    (1u << 3)
/* bit 4 was WL_CORE_FLAG_CRASH_SKIP in Phase 2 (now core_status); never reused. */
#define WL_CORE_FLAG_JPEG_PRE   (1u << 5)   /* v2: register_jpeg_pre (pre-JPEG pixel bus) */
#define WL_CORE_FLAG_LEASE      (1u << 6)   /* v2: lease_* (shared image-pool leases) */
#define WL_CORE_FLAG_SERVICES   (1u << 7)   /* v2: get_service ("wl.camera", "wl.file"; v5 "wl.stock") */
#define WL_CORE_FLAG_DRAW       (1u << 8)   /* v2: get_service("wl.draw") inside overlay callbacks */
#define WL_CORE_FLAG_MENU       (1u << 9)   /* v3: register_menu (declarative page in Extensions > Mods) */

/* wl_core_api_t.core_status bits (runtime state, never a capability to require). */
#define WL_CORE_STATUS_CRASH_SKIP (1u << 0) /* .BOOTING guard tripped: MODS.LST skipped this boot */
#define WL_CORE_STATUS_SEALED     (1u << 1) /* registration closed: buses published after MODS.LST */

/* Size of wl_core_api_t as published by each api_version (tables only grow at the tail). */
#define WL_CORE_API_V1_SIZE 48u
#define WL_CORE_API_V2_SIZE 72u
#define WL_CORE_API_V3_SIZE 76u
#define WL_CORE_API_V4_SIZE 76u   /* v4 adds no field: register_menu takes up to 16 items */
#define WL_CORE_API_V5_SIZE 76u   /* v5 adds no field: the "wl.stock" service (named addresses) */
#define WL_CORE_API_V6_SIZE 76u   /* v6 adds no field: WL_TEXT menu strings, OK-then-dial CHOICE */
#define WL_CORE_API_V7_SIZE 80u   /* v7 adds hook_add (shared hooks on stock code) */
#define WL_CORE_API_V8_SIZE 84u   /* v8 adds service_add (services published by mods) */

/*
 * Shared hooks (Core API v7). A hook runs FN before the stock instructions at SITE; any
 * number of mods (and WL.PATCH built-ins) can hook the same site, in priority order (lower
 * first). The first client of a site makes Core replace its LENGTH stock bytes with a jump
 * to a Core trampoline, which saves {r0-r12, lr}, calls the chain, restores the registers
 * (as the callbacks left them in REGS) and runs the displaced instructions (the replay,
 * made by tools/build_mod.py from EXPECTED; at most 56 bytes), then the after-chain, before
 * going on at SITE + LENGTH.
 *
 *   regs[0..12] = r0..r12, regs[13] = lr; the hooked code's sp is (uint32_t)&regs[14].
 *
 * Declare a site with WL_HOOK(name, site, length, expected bytes...) and join it in
 * wl_mod_init() with wl_hook_add(api, &name, fn, ctx, priority). PRIORITY | WL_HOOK_AFTER
 * runs FN after the displaced instructions instead (regs as they left them; lr is the
 * hooked code's lr). LENGTH is 8 for a
 * 4-aligned site, else 10; the window must hold whole instructions with no branch.
 */
#define WL_HOOK_MAGIC 0x4B484C57u     /* "WLHK" */
#define WL_HOOK_REPLAY 64u
#define WL_HOOK_AFTER 0x80000000u     /* priority flag: run after the displaced instructions */
typedef void (*wl_hook_fn_t)(uint32_t *regs, void *ctx);
typedef struct wl_hook {
    uint32_t magic;                   /* WL_HOOK_MAGIC */
    uint32_t site;                    /* stock address (Thumb code, even) */
    uint16_t length;                  /* bytes replaced: 8 or 10 */
    uint16_t replay_length;           /* filled by tools/build_mod.py */
    uint8_t expected[12];             /* the stock bytes */
    uint8_t replay[WL_HOOK_REPLAY];   /* filled by tools/build_mod.py */
} wl_hook_t;
_Static_assert(sizeof(wl_hook_t) == 88, "wl_hook_t must be 88 bytes");

#define WL_HOOK(name, site_addr, len, ...)                                     \
    static const wl_hook_t name __attribute__((used, section(".wl_hooks"), aligned(4))) = { \
        WL_HOOK_MAGIC, (uint32_t)(site_addr), (uint16_t)(len), 0u, { __VA_ARGS__ }, { 0 } }

typedef void (*wl_tick_fn_t)(void *ctx);
typedef void (*wl_overlay_fn_t)(void *ctx);
typedef void *(*wl_ptp_fn_t)(uint32_t opcode, void *ctx);

/* ---- v2: pre-JPEG pixel bus ------------------------------------------------------ */

#define WL_PIX_NV16 1u  /* Y plane + interleaved CbCr plane, 4:2:2 (chroma rows = height) */
#define WL_PIX_NV12 2u  /* Y plane + interleaved CbCr plane, 4:2:0 (chroma rows = (height+1)/2) */

#define WL_JPEG_SITE_MAIN    0u /* main image of the shot */
#define WL_JPEG_SITE_SECOND  1u /* second main image (e.g. RAW+JPEG second encode) */
#define WL_JPEG_SITE_DERIVED 2u /* derived encodes (previews / thumbnails): 2, 3, 4 */

/*
 * One frame on its way into the stock JPEG encoder. Core cleans+invalidates the
 * cache over every plane row before the callback and cleans it afterwards, so the
 * callback just reads/writes y[] and c[] with the CPU. raw_* are body-specific.
 */
typedef struct wl_jpeg_frame {
    uint32_t size;          /* sizeof(wl_jpeg_frame_t) */
    uint32_t format;        /* WL_PIX_NV16 / WL_PIX_NV12 */
    uint32_t width;
    uint32_t height;
    uint8_t *y;             /* luma plane */
    uint8_t *c;             /* interleaved chroma plane */
    uint32_t y_stride;      /* bytes per luma row (>= width) */
    uint32_t c_stride;      /* bytes per chroma row (>= width) */
    uint32_t site;          /* WL_JPEG_SITE_* */
    void *raw_args;         /* body-specific encoder arguments (do not parse in portable mods) */
    void *raw_capture;      /* body-specific capture context */
} wl_jpeg_frame_t;

typedef void (*wl_jpeg_pre_fn_t)(const wl_jpeg_frame_t *frame, void *ctx);

/*
 * Built-in clients run at fixed priorities (lower runs first); pick a mod priority
 * between them to place it in the chain: skin soften 10, soft focus 20, photo LUT 30,
 * film grain 40, date stamp 50 (the date stamp should stay last: >= 60 draws over it).
 */
#define WL_JPEG_PRIO_SKIN_SOFTEN 10u
#define WL_JPEG_PRIO_SOFT_FOCUS  20u
#define WL_JPEG_PRIO_PHOTO_LUT   30u
#define WL_JPEG_PRIO_FILM_GRAIN  40u
#define WL_JPEG_PRIO_DATE_STAMP  50u

/* ---- v2: image-pool leases ------------------------------------------------------- */

/*
 * Public head of a Core-owned lease record. `base` is valid only between a
 * successful lease_acquire() and the matching lease_release(); outside that window
 * the stock pool teardown (mode switch) may reclaim the memory at any time. When
 * `generation` changed since you last filled the buffer, its contents are gone.
 */
typedef struct wl_lease {
    void *volatile base;            /* NULL while not allocated */
    uint32_t bytes;                 /* requested size */
    volatile uint32_t generation;   /* +1 on every new allocation */
    uint32_t reserved;
} wl_lease_t;

/* Called (stock teardown context, must not block) after Core reclaimed the memory. */
typedef void (*wl_lease_release_fn_t)(wl_lease_t *lease, void *ctx);

#include "wl_menu.h"

typedef struct wl_core_api {
    uint32_t magic;                                           /* WL_CORE_API_MAGIC */
    uint32_t api_version;                                     /* 1 */
    uint32_t size;                                            /* sizeof(wl_core_api_t) = 48 */
    const wl_loader_info_t *loader_info;                      /* resident Loader v2.4+ INFO */
    int (*cfg_read)(uint32_t tag, uint32_t out4[4]);          /* NULL if WL.CFG unavailable */
    int (*cfg_write)(uint32_t tag, const uint32_t in4[4]);    /* NULL if WL.CFG unavailable */
    int (*register_tick)(uint32_t period_ms, wl_tick_fn_t fn, void *ctx);
    int (*register_overlay)(uint32_t priority, wl_overlay_fn_t fn, void *ctx);
    int (*ptp_register)(uint32_t opcode, wl_ptp_fn_t fn, void *ctx);
    uint32_t mod_count;                                       /* loaded mods counter */
    uint32_t core_flags;                                      /* WL_CORE_FLAG_* bitmask */
    uint32_t core_status;                                     /* WL_CORE_STATUS_* bitmask */
    /* ---- v2 (api_version >= 2, size >= WL_CORE_API_V2_SIZE) ---- */
    int (*register_jpeg_pre)(uint32_t priority, wl_jpeg_pre_fn_t fn, void *ctx);
    const void *(*get_service)(uint32_t name_hash, uint32_t min_version);   /* NULL if absent */
    wl_lease_t *(*lease_create)(uint32_t bytes, wl_lease_release_fn_t on_release, void *ctx);
    void *(*lease_acquire)(wl_lease_t *lease);   /* base (allocates if needed) or NULL; locks */
    void (*lease_release)(wl_lease_t *lease);    /* unlock after acquire */
    int (*lease_free)(wl_lease_t *lease);        /* give the memory back now (record stays) */
    /* ---- v3 (api_version >= 3, size >= WL_CORE_API_V3_SIZE) ---- */
    int (*register_menu)(const wl_menu_page_t *page);   /* one page per mod, during wl_mod_init */
    /* ---- v7 (api_version >= 7, size >= WL_CORE_API_V7_SIZE) ---- */
    int (*hook_add)(const wl_hook_t *hook, wl_hook_fn_t fn, void *ctx, uint32_t priority);
    /* ---- v8 (api_version >= 8, size >= WL_CORE_API_V8_SIZE) ---- */
    int (*service_add)(uint32_t name_hash, const void *table);   /* table's first word: its version */
} wl_core_api_t;

_Static_assert(sizeof(wl_core_api_t) == WL_CORE_API_V8_SIZE, "wl_core_api_t must be 84 bytes");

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
    case 2u:
        return WL_CORE_API_V2_SIZE;
    case 3u:
        return WL_CORE_API_V3_SIZE;
    case 4u:
        return WL_CORE_API_V4_SIZE;
    case 5u:
        return WL_CORE_API_V5_SIZE;
    case 6u:
        return WL_CORE_API_V6_SIZE;
    case 7u:
        return WL_CORE_API_V7_SIZE;
    case 8u:
        return WL_CORE_API_V8_SIZE;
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

#include "wl_services.h"
#include "wl_hooks.h"

#endif /* WL_SDK_H */
