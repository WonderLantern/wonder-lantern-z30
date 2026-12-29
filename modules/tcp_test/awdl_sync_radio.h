/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef WL_SYNC_RADIO_H
#define WL_SYNC_RADIO_H
#include <stdint.h>
#define SYNC_149 0xd095u
#define SYNC_6   0x1006u

struct sync_radio {
    /* One cache line published after the stock start returns. */
    uint32_t stage, mode, requested;
    int32_t probe, down, band, set, up, read, hw, filter, listen;
    uint32_t selected, hw_channel, target, scanning;
    /* One cache line published before the stock stop. No payload or addresses. */
    uint32_t finished, total, psf, mif;
    int32_t poll, quiet, release, hw_end;
    uint32_t final_channel, final_target, final_scan, ios_nodes, ios_frames, reserved[3];
};
_Static_assert(sizeof(struct sync_radio) == 128, "AWDL counter ABI");
#endif
