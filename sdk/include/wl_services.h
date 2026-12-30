/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef WL_SERVICES_H
#define WL_SERVICES_H

/*
 * Named services returned by api->get_service(wl_fnv1a_32(name), min_version).
 * Every table starts with {version, size}; fields are only ever appended. These
 * replace the fixed Z30 addresses of wl_camera.h so one .PAT binary can run on
 * every body whose Core implements the service.
 */

#define WL_SERVICE_CAMERA "wl.camera"
#define WL_SERVICE_FILE   "wl.file"
#define WL_SERVICE_DRAW   "wl.draw"
#define WL_SERVICE_STOCK  "wl.stock"   /* Core API v5: what this body exports by name */

typedef struct wl_camera_ops {
    uint32_t version;                   /* 1 */
    uint32_t size;
    uint32_t (*ms)(void);               /* millisecond system clock */
    uint32_t (*ui_phase)(void);         /* 0 early boot, 1/2 UI active */
    uint32_t (*view_kind)(void);        /* 0 photo live view */
    int (*is_photo_liveview)(void);     /* photo live view on the OSD, no setting page over it */
} wl_camera_ops_t;

typedef struct wl_file_ops {
    uint32_t version;                   /* 1 */
    uint32_t size;
    /* Read up to `max` bytes of `path` (e.g. "A:\\Z30\\MODS\\BIRD.BIN") into `buf`
     * (cache maintained per 256 KiB chunk, so lease memory is fine). Returns 1 and
     * *got, or 0 when the file cannot be opened or read. Blocking: call from init or
     * a tick, never from the JPEG or overlay bus. */
    int (*read)(const char *path, void *buf, uint32_t max, uint32_t *got);
} wl_file_ops_t;

typedef struct wl_draw_ops {
    uint32_t version;                   /* 1 */
    uint32_t size;
    /* Only valid inside an overlay callback while is_photo_liveview(). y grows down. */
    void (*fill_rect)(int32_t x, int32_t y, int32_t w, int32_t h, uint32_t rgba);
    void (*clear_rect)(int32_t x, int32_t y, int32_t w, int32_t h);
    /* RGBA8888 pixels, 256-byte aligned, w % 16 == 0, h % 8 == 0. Returns 0 if rejected. */
    int (*draw_image)(const void *pixels, int32_t w, int32_t h, int32_t x, int32_t y);
} wl_draw_ops_t;

/*
 * "wl.stock" (Core API v5): the stock addresses this camera's Core exports by name
 * (its CameraProfile, src/z30_extensions/platform/profile.py "exports"). A mod never
 * calls this itself: declare what it needs with WL_IMPORT / WL_MOD_SITE_* (wl_types.h)
 * and the SDK entry stub resolves them before wl_mod_init(). The same .PAT then runs on
 * every body that exports those names; on one that does not, it is refused untouched.
 */
typedef struct wl_stock_entry {
    uint32_t hash;          /* wl_fnv1a_32(name) */
    uint32_t address;       /* hook site, function (Thumb bit set), data address or value */
    uint32_t length;        /* hook site: stock byte count (1..16); 0 for a plain value */
    uint8_t stock[16];      /* hook site: what the unmodified firmware holds there */
} wl_stock_entry_t;

typedef struct wl_stock_ops {
    uint32_t version;                   /* 1 */
    uint32_t size;
    const wl_stock_entry_t *(*find)(uint32_t name_hash);    /* NULL: not exported here */
    /* 1 when the hook site still holds its first `length` stock bytes (read where the
     * loader writes, e.g. the code's writable DRAM alias); 0 if changed or not a site. */
    int (*is_stock)(const wl_stock_entry_t *entry, uint32_t length);
} wl_stock_ops_t;

#endif /* WL_SERVICES_H */
