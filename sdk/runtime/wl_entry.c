#include "wl_sdk.h"

/*
 * Standard entry stub pinned to offset 0 (.text.wl_entry) of every C Mod .PAT.
 *
 * Called by resident Loader v2.4's call_init(info, tail_base, tail_size).
 * Discovers wl_core_api_t via info->debug_cell_addr (+0x64 of debug_ptp state),
 * validates magic / ABI version / struct size, and invokes wl_mod_init(api).
 */
__attribute__((section(".text.wl_entry"), used))
int _wl_mod_entry(const wl_loader_info_t *info, uint32_t tail_base, uint32_t tail_size) {
    (void)tail_base;
    (void)tail_size;
    if (!info || info->abi < 2u || info->size < sizeof(wl_loader_info_t)) {
        return 0;
    }
    if (!info->debug_cell_addr) {
        return 0;
    }
    uint32_t dbg_state_addr = *(volatile const uint32_t *)info->debug_cell_addr;
    if (!dbg_state_addr) {
        return 0;
    }
    const wl_core_api_t *api = *(const wl_core_api_t *volatile const *)(dbg_state_addr + WL_DEBUG_STATE_CORE_OFF);
    if (!api || api->magic != WL_CORE_API_MAGIC) {
        return 0;
    }
    if (api->api_version < __wl_mod_meta.min_core_api || api->size < sizeof(wl_core_api_t)) {
        return 0;
    }
    if ((api->core_flags & __wl_mod_meta.required_caps) != __wl_mod_meta.required_caps) {
        return 0;
    }
    return wl_mod_init(api);
}
