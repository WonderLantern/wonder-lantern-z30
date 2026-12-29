/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef WL_AWDL_B31_ABI_H
#define WL_AWDL_B31_ABI_H
#include <stddef.h>
#include <stdint.h>

struct b31_header {
    uint32_t magic, abi, state, heartbeat, cmd, arg_len, request, done, out_len;
    int32_t result;
};
struct b31_box {
    struct b31_header h;
    uint8_t reserved[128 - sizeof(struct b31_header)], payload[512];
};
_Static_assert(offsetof(struct b31_box, payload) == 0x80, "B31M v1 payload");
_Static_assert(offsetof(struct b31_header, done) == 0x1c, "B31M v1 completion");
_Static_assert(sizeof(struct b31_box) == 640, "B31M v1 size");
#endif
