/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#include "wl_sdk.h"

/* Filled in by tools/build_mod.py (located by its two magic words). */
__attribute__((used, aligned(4)))
static volatile const wl_undo_desc_t __wl_undo = {WL_UNDO_MAGIC0, WL_UNDO_MAGIC1, 0u, 0u};

/* The mod's named hook sites and imports (sdk/linker/wl_mod.ld); also read by the build tools. */
extern wl_site_t __wl_sites_start[], __wl_sites_end[];
extern wl_import_t __wl_imports_start[], __wl_imports_end[];

__attribute__((used, aligned(4)))
static volatile const wl_link_desc_t __wl_link = {
    WL_LINK_MAGIC0, WL_LINK_MAGIC1, __wl_sites_start, __wl_sites_end, __wl_imports_start, __wl_imports_end,
};

/* Revert this mod's static EDITS (already applied by the Loader before INIT) and fail. */
static int wl_reject(const wl_loader_info_t *info, uint32_t tail_base) {
    uint32_t count = __wl_undo.count;
    if (count != 0u && info->apply_edits) {
        info->apply_edits((const void *)(tail_base + __wl_undo.offset), count, 0u);
    }
    return 0;
}

/* Thumb-2 jump to `target` in `len` bytes at `site` (as tools/build_mod.py / assembly.jump). */
static int wl_jump(uint8_t *out, uint32_t site, uint32_t target, uint32_t len) {
    uint32_t n = (site & 2u) ? 6u : 4u, i;
    if ((site & 1u) || len < n + 4u || ((len - n - 4u) & 1u)) {
        return 0;
    }
    out[0] = 0xDFu;                     /* ldr.w pc, [pc, #0] (aligned) / [pc, #4]; nop */
    out[1] = 0xF8u;
    out[2] = (site & 2u) ? 0x04u : 0x00u;
    out[3] = 0xF0u;
    if (n == 6u) {
        out[4] = 0x00u;
        out[5] = 0xBFu;
    }
    target |= 1u;
    for (i = 0; i < 4u; ++i) {
        out[n + i] = (uint8_t)(target >> (8u * i));
    }
    for (i = n + 4u; i < len; i += 2u) {
        out[i] = 0x00u;
        out[i + 1u] = 0xBFu;
    }
    return 1;
}

/*
 * Resolve WL_IMPORT / WL_MOD_SITE_* through Core's "wl.stock" service and prepare each
 * site's apply_edits record. Writes nothing to the firmware. 0 when a name is not
 * exported, a site does not hold its stock bytes, or a jump does not fit.
 */
static int wl_link(const wl_core_api_t *api) {
    const volatile wl_link_desc_t *d = &__wl_link;
    if (d->sites == d->sites_end && d->imports == d->imports_end) {
        return 1;
    }
    if (!WL_API_HAS(api, get_service) || !api->get_service) {
        return 0;
    }
    const wl_stock_ops_t *ops = (const wl_stock_ops_t *)api->get_service(wl_fnv1a_32(WL_SERVICE_STOCK), 1u);
    if (!ops || !ops->find || !ops->is_stock) {
        return 0;
    }
    for (wl_import_t *im = d->imports; im < d->imports_end; ++im) {
        const wl_stock_entry_t *e = ops->find(wl_fnv1a_32(im->name));
        if (!e) {
            return 0;
        }
        im->value = e->address + (uint32_t)im->addend;
    }
    for (wl_site_t *s = d->sites; s < d->sites_end; ++s) {
        const wl_stock_entry_t *e = ops->find(wl_fnv1a_32(s->name));
        uint32_t len = s->length, i;
        if (!e || !len || len > e->length || len > 16u || !ops->is_stock(e, len)) {
            return 0;                   /* not exported, too long, or already changed */
        }
        for (i = 0; i < len; ++i) {
            s->bytes[i] = e->stock[i];
        }
        s->address = e->address;
        s->size = (uint16_t)len;
        s->relocs = 0u;
        s->applied = 0u;
        uint8_t *put = &s->bytes[len];
        if (s->kind == WL_SITE_JUMP) {
            if (!wl_jump(put, e->address, (uint32_t)s->target, len)) {
                return 0;
            }
        } else if (s->kind == WL_SITE_PTR32 && len == 4u) {
            for (i = 0; i < 4u; ++i) {
                put[i] = (uint8_t)((uint32_t)s->target >> (8u * i));
            }
        } else {
            return 0;
        }
    }
    return 1;
}

/* Restore the stock bytes of every applied site. */
static void wl_sites_undo(const wl_loader_info_t *info) {
    const volatile wl_link_desc_t *d = &__wl_link;
    for (wl_site_t *s = d->sites; s < d->sites_end; ++s) {
        if (!s->applied) {
            continue;
        }
        for (uint32_t i = 0; i < s->size; ++i) {
            s->bytes[s->size + i] = s->bytes[i];
        }
        info->apply_edits(&s->address, 1u, 0u);
        s->applied = 0u;
    }
}

/* Write every prepared site (one apply_edits each); on failure restore what was written. */
static int wl_sites_apply(const wl_loader_info_t *info) {
    const volatile wl_link_desc_t *d = &__wl_link;
    for (wl_site_t *s = d->sites; s < d->sites_end; ++s) {
        if (!info->apply_edits || info->apply_edits(&s->address, 1u, 0u) != 0) {
            wl_sites_undo(info);
            return 0;
        }
        s->applied = 1u;
    }
    return 1;
}

/*
 * Standard entry stub pinned to offset 0 (.text.wl_entry) of every C Mod .PAT.
 *
 * Called by resident Loader v2.4+'s call_init(info, tail_base, tail_size).
 * Discovers wl_core_api_t via info->debug_cell_addr (+0x64 of debug_ptp state),
 * validates magic / ABI version / table size for the REQUIRED version (not this
 * SDK's sizeof), checks required_caps, resolves and writes the named hook sites
 * (Core API v5), and invokes wl_mod_init(api). Any rejection or a failed
 * wl_mod_init() reverts the mod's site and static edits.
 */
__attribute__((section(".text.wl_entry"), used))
int _wl_mod_entry(const wl_loader_info_t *info, uint32_t tail_base, uint32_t tail_size) {
    (void)tail_size;
    if (!info || info->abi < 2u || info->size < sizeof(wl_loader_info_t)) {
        return 0;
    }
    if (!info->debug_cell_addr) {
        return wl_reject(info, tail_base);
    }
    uint32_t dbg_state_addr = *(volatile const uint32_t *)info->debug_cell_addr;
    if (!dbg_state_addr) {
        return wl_reject(info, tail_base);
    }
    const wl_core_api_t *api = *(const wl_core_api_t *volatile const *)(dbg_state_addr + WL_DEBUG_STATE_CORE_OFF);
    if (!api || api->magic != WL_CORE_API_MAGIC) {
        return wl_reject(info, tail_base);
    }
    uint32_t need = wl_core_api_size_for(__wl_mod_meta.min_core_api);
    if (need == 0u || api->api_version < __wl_mod_meta.min_core_api || api->size < need) {
        return wl_reject(info, tail_base);
    }
    if ((api->core_flags & __wl_mod_meta.required_caps) != __wl_mod_meta.required_caps) {
        return wl_reject(info, tail_base);
    }
    if (!wl_link(api) || !wl_sites_apply(info)) {
        return wl_reject(info, tail_base);
    }
    if (wl_mod_init(api) != 1) {
        wl_sites_undo(info);
        return wl_reject(info, tail_base);
    }
    return 1;
}
