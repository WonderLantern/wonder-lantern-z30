#include "wl_sdk.h"

WL_MOD_META(
    .mod_id = "wl.mtp_fast",
    .version = WL_VER(1, 0),
    .min_core_api = 1,
    .priority = 30,
    .name = "MTP Fast Transfer",
    .author = "Wonder Lantern"
);

/*
 * Holds one extra reference to the object's file record across stock
 * GetObjectPropList per-object builder (0x1059E1B8), avoiding repeated
 * directory queries and header parses for every property accessor.
 */
__attribute__((naked, used))
static void mtp_fast_wrapper(void) {
    __asm__ volatile(
        "push {r3-r7, lr}\n\t"
        "mov  r4, r0\n\t"
        "mov  r5, r1\n\t"
        "mov  r6, r2\n\t"
        "movs r7, #0\n\t"
        "lsrs r0, r4, #27\n\t"
        "cmp  r0, #2\n\t"
        "beq  1f\n\t"
        "cmp  r0, #7\n\t"
        "beq  1f\n\t"
        "ldr  r0, =0xC29BED5C\n\t"
        "ldr  r0, [r0]\n\t"
        "cmp  r0, #0\n\t"
        "bne  1f\n\t"
        "mov  r0, r4\n\t"
        "ldr  r12, =0x10336527\n\t"
        "blx  r12\n\t"
        "ldr  r12, =0x10461E41\n\t"
        "blx  r12\n\t"
        "mov  r7, r0\n\t"
        "1:\n\t"
        "mov  r0, r4\n\t"
        "mov  r1, r5\n\t"
        "mov  r2, r6\n\t"
        "bl   3f\n\t"
        "mov  r4, r0\n\t"
        "cmp  r7, #0\n\t"
        "beq  2f\n\t"
        "mov  r0, r7\n\t"
        "ldr  r12, =0x10461B21\n\t"
        "blx  r12\n\t"
        "2:\n\t"
        "mov  r0, r4\n\t"
        "pop  {r3-r7, pc}\n\t"
        "3:\n\t"
        ".byte 0x2d, 0xe9, 0xf0, 0x5f, 0x92, 0x46, 0x83, 0x46\n\t"
        "ldr  r12, =0x1059E1C1\n\t"
        "bx   r12\n\t"
    );
}

WL_MOD_EDIT_JUMP(mtp_fast, 0x1059E1B8u, 8u, mtp_fast_wrapper,
                 0x2d, 0xe9, 0xf0, 0x5f, 0x92, 0x46, 0x83, 0x46);

int wl_mod_init(const wl_core_api_t *api) {
    (void)api;
    return 1;
}
