/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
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
 * Named stock addresses (Core API v5, "wl.stock"). Instead of a Z30 address, a mod names
 * what it needs; the camera's Core exports the address for its own firmware and the SDK
 * entry stub fills these in before wl_mod_init() (a mod using them needs
 * .min_core_api = 5 and WL_CORE_FLAG_SERVICES in .required_caps).
 *
 *   WL_IMPORT(var, "name", addend)
 *       var.value = address of "name" + addend. Read it from C (var.value) or from asm:
 *       "ldr r12, =var" then "ldr r12, [r12]". Use the addend for the instruction after
 *       a site's replaced bytes (site + length, plus 1 for Thumb) to resume stock code.
 *   WL_MOD_SITE_JUMP(uid, "site", length, fn)
 *       Replace the first `length` bytes of hook site "site" with a jump to fn (Thumb-2
 *       ldr.w pc; 8 bytes when the site is word aligned, else 10; NOPs pad the rest).
 *   WL_MOD_SITE_PTR32(uid, "site", symbol)
 *       Replace the 4-byte word at "site" (e.g. a code literal) with &symbol.
 *
 * Every site's bytes are checked against the stock bytes the Core exports before
 * anything is written: a different firmware, or a site another patch already changed,
 * refuses the mod untouched. A mod refused later (wl_mod_init() != 1) restores them.
 */
#define WL_SITE_JUMP  1u
#define WL_SITE_PTR32 2u

typedef struct wl_import {
    uint32_t value;         /* filled by the entry stub */
    const char *name;       /* exported name, e.g. "prop.read_flag" */
    int32_t addend;
} wl_import_t;

typedef struct wl_site {
    const char *name;       /* exported hook site */
    uintptr_t target;       /* function (JUMP) or object (PTR32) the site is pointed at */
    uint8_t kind;           /* WL_SITE_JUMP / WL_SITE_PTR32 */
    uint8_t length;         /* bytes replaced: at most the site's stock length (<= 16) */
    uint16_t applied;       /* entry stub: 1 while the edit is live */
    /* entry stub: one resident apply_edits() record (address, size, 0 relocs, stock, new) */
    uint32_t address;
    uint16_t size;
    uint16_t relocs;
    uint8_t bytes[32];
} wl_site_t;

_Static_assert(sizeof(wl_import_t) == 12, "wl_import_t must be 12 bytes");
_Static_assert(sizeof(wl_site_t) == 52, "wl_site_t must be 52 bytes");

#define WL_IMPORT(var, name_str, add)                                          \
    static wl_import_t var                                                     \
        __attribute__((used, section(".wl_imports"), aligned(4))) = {          \
            0u, (name_str), (int32_t)(add)}

#define WL_MOD_SITE_JUMP(uid, name_str, len, target_fn)                        \
    static wl_site_t __wl_site_##uid                                           \
        __attribute__((used, section(".wl_sites"), aligned(4))) = {            \
            .name = (name_str), .target = (uintptr_t)(target_fn),              \
            .kind = WL_SITE_JUMP, .length = (uint8_t)(len)}

#define WL_MOD_SITE_PTR32(uid, name_str, target_sym)                           \
    static wl_site_t __wl_site_##uid                                           \
        __attribute__((used, section(".wl_sites"), aligned(4))) = {            \
            .name = (name_str), .target = (uintptr_t)(target_sym),             \
            .kind = WL_SITE_PTR32, .length = 4u}

/* Where the entry stub (and tools/build_mod.py / card.mod_links) find them. */
#define WL_LINK_MAGIC0 0x4B4C4C57u /* "WLLK" */
#define WL_LINK_MAGIC1 0x31304953u /* "SI01" */

typedef struct wl_link_desc {
    uint32_t magic0;
    uint32_t magic1;
    wl_site_t *sites;
    wl_site_t *sites_end;
    wl_import_t *imports;
    wl_import_t *imports_end;
} wl_link_desc_t;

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
