#ifndef WL_TYPES_H
#define WL_TYPES_H

#include <stddef.h>
#include <stdint.h>

#define WL_VER(major, minor) ((((uint16_t)(major) & 0xFFu) << 8) | ((uint16_t)(minor) & 0xFFu))
#define WL_TAG(a, b, c, d) \
    (((uint32_t)(uint8_t)(a)) | ((uint32_t)(uint8_t)(b) << 8) | \
     ((uint32_t)(uint8_t)(c) << 16) | ((uint32_t)(uint8_t)(d) << 24))

#define WL_MOD_META_VERSION 1u

typedef struct __attribute__((packed)) wl_mod_meta {
    char magic[4];          /* "WLMD" */
    uint16_t meta_version;  /* WL_MOD_META_VERSION (1) */
    uint16_t version;       /* WL_VER(major, minor) */
    uint16_t min_core_api;  /* minimum required wl_core_api_t.api_version */
    uint8_t priority;       /* 0..255 (lower loads/runs earlier, default 50) */
    uint8_t flags;          /* reserved, 0 */
    char mod_id[24];        /* NUL-terminated ASCII id, e.g. "wl.demo" */
    char name[32];          /* NUL-terminated UTF-8 display name */
    char author[28];        /* NUL-terminated UTF-8 author */
} wl_mod_meta_t;

_Static_assert(sizeof(wl_mod_meta_t) == 96, "wl_mod_meta_t must be 96 bytes");

extern const wl_mod_meta_t __wl_mod_meta;

#define WL_MOD_META(...)                                                       \
    const wl_mod_meta_t __wl_mod_meta                                          \
        __attribute__((used, section(".wl_meta"), aligned(4))) = {             \
            .magic = {'W', 'L', 'M', 'D'},                                     \
            .meta_version = WL_MOD_META_VERSION,                               \
            .version = WL_VER(1, 0),                                           \
            .min_core_api = 1,                                                 \
            .priority = 50,                                                    \
            .flags = 0,                                                        \
            __VA_ARGS__                                                        \
        }

#endif /* WL_TYPES_H */
