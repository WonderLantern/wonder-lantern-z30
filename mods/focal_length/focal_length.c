#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.focal_length",
    .version = WL_VER(1, 0),
    .min_core_api = 1,
    .priority = 30,
    .name = "Focal Length Readout",
    .author = "Wonder Lantern"
);

/*
 * Enables widget 0x3B entry-0 show byte right before the stock focal-length
 * gate (0x1032AC58) so every CPU lens displays its focal length in live view.
 */
__attribute__((naked, used))
static void focal_length_hook(void) {
    __asm__ volatile(
        "push {r1-r3}\n\t"
        "ldr  r0, =0x1073F91C\n\t"
        "ldr  r0, [r0]\n\t"
        "ldr  r1, =0xC1800000\n\t"
        "cmp  r0, r1\n\t"
        "blo  1f\n\t"
        "ldr  r1, =0xC3000000\n\t"
        "cmp  r0, r1\n\t"
        "bhs  1f\n\t"
        "ldr  r0, [r0, #0x30]\n\t"
        "ldr  r1, =0xC1800000\n\t"
        "cmp  r0, r1\n\t"
        "blo  1f\n\t"
        "ldr  r1, =0xC3000000\n\t"
        "cmp  r0, r1\n\t"
        "bhs  1f\n\t"
        "movs r1, #1\n\t"
        "strb r1, [r0, #1]\n\t"
        "1:\n\t"
        "pop  {r1-r3}\n\t"
        "movs r0, #0x3B\n\t"
        "ldr  r12, =0x10326239\n\t"
        "blx  r12\n\t"
        "cmp  r0, #0\n\t"
        "ldr  pc, =0x1032AC61\n\t"
    );
}

WL_MOD_EDIT_JUMP(focal, 0x1032AC58u, 8u, focal_length_hook,
                 0x3b, 0x20, 0xfb, 0xf7, 0xed, 0xfa, 0x00, 0x28);

int wl_mod_init(const wl_core_api_t *api) {
    (void)api;
    return 1;
}
