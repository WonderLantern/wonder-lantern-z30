/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.focal_length",
    .version = WL_VER(1, 1),
    .min_core_api = 5,
    .priority = 30,
    .required_caps = WL_CORE_FLAG_SERVICES,
    .name = "Focal Length Readout",
    .author = "Wonder Lantern"
);

/*
 * Enables widget 0x3B entry-0 show byte right before the stock focal-length
 * gate ("lv.focal_gate_call"; Z30 C 1.20: 0x1032AC58) so every CPU lens displays
 * its focal length in live view. Pointers outside main RAM are left alone.
 */
WL_IMPORT(focal_widget, "lv.widget_table", 0x3B * 4);      /* widget 0x3B's record pointer */
WL_IMPORT(focal_ram_lo, "mem.ram_lo", 0);
WL_IMPORT(focal_ram_hi, "mem.ram_hi", 0);
WL_IMPORT(focal_gate, "lv.widget_gate", 0);
WL_IMPORT(focal_resume, "lv.focal_gate_call", 8 + 1);     /* after the 8 replaced bytes */

__attribute__((naked, used))
static void focal_length_hook(void) {
    __asm__ volatile(
        "push {r1-r3}\n\t"
        "ldr  r2, =focal_ram_lo\n\t"
        "ldr  r2, [r2]\n\t"
        "ldr  r3, =focal_ram_hi\n\t"
        "ldr  r3, [r3]\n\t"
        "ldr  r0, =focal_widget\n\t"
        "ldr  r0, [r0]\n\t"
        "ldr  r0, [r0]\n\t"
        "cmp  r0, r2\n\t"
        "blo  1f\n\t"
        "cmp  r0, r3\n\t"
        "bhs  1f\n\t"
        "ldr  r0, [r0, #0x30]\n\t"
        "cmp  r0, r2\n\t"
        "blo  1f\n\t"
        "cmp  r0, r3\n\t"
        "bhs  1f\n\t"
        "movs r1, #1\n\t"
        "strb r1, [r0, #1]\n\t"
        "1:\n\t"
        "pop  {r1-r3}\n\t"
        "movs r0, #0x3B\n\t"
        "ldr  r12, =focal_gate\n\t"
        "ldr  r12, [r12]\n\t"
        "blx  r12\n\t"
        "cmp  r0, #0\n\t"
        "ldr  r12, =focal_resume\n\t"
        "ldr  r12, [r12]\n\t"
        "bx   r12\n\t"
    );
}

WL_MOD_SITE_JUMP(focal, "lv.focal_gate_call", 8u, focal_length_hook);

int wl_mod_init(const wl_core_api_t *api) {
    (void)api;
    return 1;
}
