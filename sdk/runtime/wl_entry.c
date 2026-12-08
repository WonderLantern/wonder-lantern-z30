#include "wl_sdk.h"

/* Filled in by tools/build_mod.py (located by its two magic words). */
__attribute__((used, aligned(4)))
static volatile const wl_undo_desc_t __wl_undo = {WL_UNDO_MAGIC0, WL_UNDO_MAGIC1, 0u, 0u};

/* Revert this mod's static EDITS (already applied by the Loader before INIT) and fail. */
static int wl_reject(const wl_loader_info_t *info, uint32_t tail_base) {
    uint32_t count = __wl_undo.count;
    if (count != 0u && info->apply_edits) {
        info->apply_edits((const void *)(tail_base + __wl_undo.offset), count, 0u);
    }
    return 0;
}

/*
 * Standard entry stub pinned to offset 0 (.text.wl_entry) of every C Mod .PAT.
 *
 * Called by resident Loader v2.4's call_init(info, tail_base, tail_size).
 * Discovers wl_core_api_t via info->debug_cell_addr (+0x64 of debug_ptp state),
 * validates magic / ABI version / table size for the REQUIRED version (not this
 * SDK's sizeof), checks required_caps, and invokes wl_mod_init(api). Any rejection
 * or a failed wl_mod_init() reverts the mod's static edits.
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
    if (wl_mod_init(api) != 1) {
        return wl_reject(info, tail_base);
    }
    return 1;
}
