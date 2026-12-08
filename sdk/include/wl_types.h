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
    uint32_t required_caps; /* required WL_CORE_FLAG_* capability bits */
    char mod_id[24];        /* NUL-terminated ASCII id, e.g. "wl.demo" */
    char name[32];          /* NUL-terminated UTF-8 display name */
    char author[24];        /* NUL-terminated UTF-8 author */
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
            .required_caps = 0,                                                \
            __VA_ARGS__                                                        \
        }

/* Declarative static edit spec (extracted by tools/build_mod.py into .PAT Section 3). */
#define WL_EDIT_KIND_JUMP  1u /* Thumb-2 ldr.w pc,[pc,#0]; .word target|1 (+ NOP pad) */
#define WL_EDIT_KIND_PTR32 2u /* 32-bit pointer to target symbol */

typedef struct __attribute__((packed)) wl_edit_spec {
    uint32_t address;       /* runtime EG/RAM address to patch */
    uint8_t  kind;          /* WL_EDIT_KIND_* */
    uint8_t  length;        /* replacement byte length (<= 16) */
    uint16_t reserved;      /* 0 */
    uintptr_t target;       /* target symbol address in mod (relocated across 3 bases) */
    uint8_t  expected[16];  /* expected original stock bytes */
} wl_edit_spec_t;

_Static_assert(sizeof(wl_edit_spec_t) == 28, "wl_edit_spec_t must be 28 bytes");

#define WL_MOD_EDIT_JUMP(uid, addr, len, target_fn, ...)                       \
    static const wl_edit_spec_t __wl_edit_##uid                                \
        __attribute__((used, section(".wl_edits"), aligned(4))) = {            \
            .address = (uint32_t)(addr),                                       \
            .kind = WL_EDIT_KIND_JUMP,                                         \
            .length = (uint8_t)(len),                                          \
            .reserved = 0,                                                     \
            .target = (uintptr_t)(target_fn),                                  \
            .expected = { __VA_ARGS__ },                                       \
        }

#define WL_MOD_EDIT_PTR32(uid, addr, target_sym, ...)                          \
    static const wl_edit_spec_t __wl_edit_##uid                                \
        __attribute__((used, section(".wl_edits"), aligned(4))) = {            \
            .address = (uint32_t)(addr),                                       \
            .kind = WL_EDIT_KIND_PTR32,                                        \
            .length = 4u,                                                      \
            .reserved = 0,                                                     \
            .target = (uintptr_t)(target_sym),                                 \
            .expected = { __VA_ARGS__ },                                       \
        }

/*
 * Undo descriptor (one per mod, defined by sdk/runtime/wl_entry.c). tools/build_mod.py
 * appends, after the TAIL image, one resident apply_edits() record per static edit that
 * writes the expected stock bytes back, and fills offset/count here. The resident Loader
 * applies EDITS *before* INIT, so a mod rejected in INIT (core version, size, required_caps,
 * or wl_mod_init() == 0) reverts its own edits instead of leaving hooks live.
 */
#define WL_UNDO_MAGIC0 0x4E554C57u /* "WLUN" */
#define WL_UNDO_MAGIC1 0x31304F44u /* "DO01" */

typedef struct wl_undo_desc {
    uint32_t magic0;  /* WL_UNDO_MAGIC0 */
    uint32_t magic1;  /* WL_UNDO_MAGIC1 */
    uint32_t offset;  /* tail-relative offset of the undo records (filled by build_mod.py) */
    uint32_t count;   /* number of undo records, 0 when the mod has no static edits */
} wl_undo_desc_t;

#endif /* WL_TYPES_H */
