#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.m900",
    .version = WL_VER(1, 0),
    .min_core_api = 1,
    .priority = 30,
    .name = "M900 Extended Shutter",
    .author = "Wonder Lantern"
);

/*
 * Stock getter at 0x100F303C:
 *   push {r3, r4, r5, lr}  (38 b5)
 *   mov  r4, r1            (0c 46)
 *   movs r1, #0            (00 21)
 *   str  r1, [r4]          (21 60)
 * Intercepts property key 0x11A3 (extended M-mode shutter up to 900 s) and
 * reports it as enabled (1) without modifying stored NVRAM settings.
 */
__attribute__((naked, used))
static void m900_read_hook(void) {
    __asm__ volatile(
        "movw r3, #0x11A3\n\t"
        "cmp  r0, r3\n\t"
        "bne  1f\n\t"
        "movs r0, #1\n\t"
        "str  r0, [r1]\n\t"
        "bx   lr\n\t"
        "1:\n\t"
        ".byte 0x38, 0xb5, 0x0c, 0x46, 0x00, 0x21, 0x21, 0x60\n\t"
        "ldr  r3, =0x100F3045\n\t"
        "bx   r3\n\t"
    );
}

WL_MOD_EDIT_JUMP(m900, 0x100F303Cu, 8u, m900_read_hook,
                 0x38, 0xb5, 0x0c, 0x46, 0x00, 0x21, 0x21, 0x60);

int wl_mod_init(const wl_core_api_t *api) {
    (void)api;
    return 1;
}
