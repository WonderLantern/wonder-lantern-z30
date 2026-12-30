/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.video_rot",
    .version = WL_VER(1, 1),
    .min_core_api = 5,
    .priority = 30,
    .required_caps = WL_CORE_FLAG_SERVICES,
    .name = "Video Rotation Latch",
    .author = "Wonder Lantern"
);

/*
 * Hooks the movie mux context configure ("video.mux_configure") to latch the
 * native orientation into the context's tkhd matrix slot, and the header's matrix
 * copy ("video.matrix_copy") to copy from that slot instead of the shared stock one.
 */
WL_IMPORT(vrot_orientation, "video.orientation", 0);
WL_IMPORT(vrot_memcpy, "libc.memcpy_arm", 0);
WL_IMPORT(vrot_configure_body, "video.mux_configure", 10 + 1);   /* after the 10 replaced bytes */
WL_IMPORT(vrot_configure_error, "video.mux_configure_error", 0);
WL_IMPORT(vrot_stock_matrix, "video.stock_matrix", 0);
WL_IMPORT(vrot_copy_resume, "video.matrix_copy", 10 + 1);

/* Four 36-byte MP4 tkhd rotation matrices for native pose IDs 0, 1, 2, 3 (0/90/270/180 deg). */
static const uint8_t g_pose_matrices[4][36] __attribute__((used, aligned(4))) = {
    { /* 0 deg */
      0x00,0x01,0x00,0x00, 0x00,0x00,0x00,0x00, 0x00,0x00,0x00,0x00,
      0x00,0x00,0x00,0x00, 0x00,0x01,0x00,0x00, 0x00,0x00,0x00,0x00,
      0x00,0x00,0x00,0x00, 0x00,0x00,0x00,0x00, 0x40,0x00,0x00,0x00 },
    { /* 90 deg */
      0x00,0x00,0x00,0x00, 0xff,0xff,0x00,0x00, 0x00,0x00,0x00,0x00,
      0x00,0x01,0x00,0x00, 0x00,0x00,0x00,0x00, 0x00,0x00,0x00,0x00,
      0x00,0x00,0x00,0x00, 0x00,0x00,0x00,0x00, 0x40,0x00,0x00,0x00 },
    { /* 270 deg */
      0x00,0x00,0x00,0x00, 0x00,0x01,0x00,0x00, 0x00,0x00,0x00,0x00,
      0xff,0xff,0x00,0x00, 0x00,0x00,0x00,0x00, 0x00,0x00,0x00,0x00,
      0x00,0x00,0x00,0x00, 0x00,0x00,0x00,0x00, 0x40,0x00,0x00,0x00 },
    { /* 180 deg */
      0xff,0xff,0x00,0x00, 0x00,0x00,0x00,0x00, 0x00,0x00,0x00,0x00,
      0x00,0x00,0x00,0x00, 0xff,0xff,0x00,0x00, 0x00,0x00,0x00,0x00,
      0x00,0x00,0x00,0x00, 0x00,0x00,0x00,0x00, 0x40,0x00,0x00,0x00 },
};

__attribute__((naked, used))
static void video_rot_configure(void) {
    __asm__ volatile(
        "push {r3-r7, lr}\n\t"
        "mov  r4, r0\n\t"
        "bl   2f\n\t"
        "mov  r6, r0\n\t"
        "cmp  r6, #0\n\t"
        "bne  1f\n\t"
        "ldr  r12, =vrot_orientation\n\t"
        "ldr  r12, [r12]\n\t"
        "blx  r12\n\t"
        "cmp  r0, #3\n\t"
        "bls  0f\n\t"
        "movs r0, #0\n\t"
        "0:\n\t"
        "movs r1, #36\n\t"
        "mul  r0, r0, r1\n\t"
        "ldr  r1, =g_pose_matrices\n\t"
        "add  r1, r1, r0\n\t"
        "addw r0, r4, #0x109\n\t"
        "movs r2, #36\n\t"
        "ldr  r12, =vrot_memcpy\n\t"
        "ldr  r12, [r12]\n\t"
        "blx  r12\n\t"
        "1:\n\t"
        "mov  r0, r6\n\t"
        "pop  {r3-r7, pc}\n\t"
        "2:\n\t"
        "push {r4-r8, lr}\n\t"
        "cbz  r0, 3f\n\t"
        "cbz  r1, 3f\n\t"
        "ldr  r2, [r1]\n\t"
        "ldr  r12, =vrot_configure_body\n\t"
        "ldr  r12, [r12]\n\t"
        "bx   r12\n\t"
        "3:\n\t"
        "ldr  r12, =vrot_configure_error\n\t"
        "ldr  r12, [r12]\n\t"
        "bx   r12\n\t"
    );
}

__attribute__((naked, used))
static void video_rot_copy(void) {
    __asm__ volatile(
        "cbz  r4, 1f\n\t"
        "addw r1, r4, #0x109\n\t"
        "b    2f\n\t"
        "1:\n\t"
        "ldr  r1, =vrot_stock_matrix\n\t"
        "ldr  r1, [r1]\n\t"
        "2:\n\t"
        "add  r0, sp, #0x2c\n\t"
        "ldr  r12, =vrot_memcpy\n\t"
        "ldr  r12, [r12]\n\t"
        "blx  r12\n\t"
        "ldr  r12, =vrot_copy_resume\n\t"
        "ldr  r12, [r12]\n\t"
        "bx   r12\n\t"
    );
}

WL_MOD_SITE_JUMP(vrot_cfg, "video.mux_configure", 10u, video_rot_configure);
WL_MOD_SITE_JUMP(vrot_cpy, "video.matrix_copy", 10u, video_rot_copy);

int wl_mod_init(const wl_core_api_t *api) {
    (void)api;
    return 1;
}
