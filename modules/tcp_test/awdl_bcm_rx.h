/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef WL_AWDL_BCM_RX_H
#define WL_AWDL_BCM_RX_H

#include <stdint.h>

#define RX_PROGRAM_SIZE 2048u
#define RX_SLOTS 8u
#define RX_LIMIT 1088u
#define RX_CHANNEL_6 0x1006u
#define RX_CHANNEL_149 0xd095u

/* ARM926 owns all writes after power-on. Keep each writer on its own lines. */
struct rx_setup {
    uint32_t stage, mode;
    int32_t mask_read, mask_set, mask_check;
    uint32_t subscribed, original, requested, channel;
    int32_t chan_read, chan_set, chan_check;
    uint32_t mpc_before, mpc_after;
    int32_t mpc_result;
    uint32_t legacy;
};
struct rx_stats {
    uint32_t events, published, rejected;
    uint32_t completions, tx_status, cookie_ok, reserved[10];
};
struct rx_announce {
    uint32_t enabled, attempted;
    int32_t addr_result, result;
    uint32_t reserved[12];
};
struct rx_slot {
    uint32_t sequence, length, reserved[14];
    uint8_t mpdu[RX_LIMIT];
};
struct rx_mailbox {
    struct rx_setup setup;
    struct rx_stats stats;
    struct rx_slot slots[RX_SLOTS];
    struct rx_announce tx;
};
_Static_assert(sizeof(struct rx_slot) == 1152 && sizeof(struct rx_mailbox) == 9408, "BCM RX ABI");
#endif
