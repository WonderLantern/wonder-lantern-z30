/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef Z30_AWDL_FRAME_H
#define Z30_AWDL_FRAME_H
#include <stdint.h>

/* All lengths include the 802.11 header and exclude radiotap, PHY metadata and FCS.
 * The data decoder borrows the IPv6 bytes. A decoded peer owns all its fields. */
struct awdl_frame {
    uint8_t src[6], dst[6];
    const uint8_t *ip;
    uint32_t len;
};

struct awdl_peer {
    uint8_t mac[6], master[6];
    uint8_t subtype, version, device_class, next_channel, master_channel, presence_mode;
    uint8_t encoding, channel_count;
    uint16_t down_tu, period_tu, aw_seq, remaining_tu;
    uint32_t phy_us, target_us, master_counter, master_metric, distance;
    uint8_t channels[16], channel_flags[16];  /* legacy flags or operating class */
};

#define AWDL_DATA_HEADER 42u
#define AWDL_ACTION_MAX 320u

int awdl_frame_decode(struct awdl_frame *f, const uint8_t *data, uint32_t n);
uint32_t awdl_frame_encode(uint8_t *out, uint32_t cap, const uint8_t src[6], const uint8_t dst[6],
                           uint16_t seq, const uint8_t *ip, uint32_t len);
int awdl_action_decode(struct awdl_peer *peer, const uint8_t *data, uint32_t n);

/* Single-channel (149) follower profile. Time is measured from peer frame reception.
 * Use separate sequence counters for management and QoS Data frames. */
uint32_t awdl_action_encode(uint8_t *out, uint32_t cap, const uint8_t src[6], uint16_t seq,
                            const struct awdl_peer *peer, uint32_t elapsed_us);
uint32_t awdl_psf_encode(uint8_t *out, uint32_t cap, const uint8_t src[6], uint16_t seq,
                         const struct awdl_peer *peer, uint32_t elapsed_us);
#endif
