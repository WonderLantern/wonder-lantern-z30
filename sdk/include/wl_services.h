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

#endif /* WL_SERVICES_H */
