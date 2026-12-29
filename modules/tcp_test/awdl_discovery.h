/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef WL_AWDL_DISCOVERY_H
#define WL_AWDL_DISCOVERY_H
#include "awdl_mdns.h"

#define AWDL_DISCOVERY_SLOTS 8u
#define AWDL_DISCOVERY_SYNC_MS 1500u

/* Only these aggregate values may leave the receiver. A service is a
 * currently resolved AirDrop endpoint. Neither count identifies a device type. */
struct awdl_counts {
    uint32_t frames;    /* nonempty input frames, including ignored or malformed frames */
    uint32_t nodes;     /* distinct active sync senders, capped at AWDL_DISCOVERY_SLOTS */
    uint32_t services;  /* at most one complete PTR/SRV/AAAA chain per active sender */
};

/* Private scratch, never log or persist. Zero-initialize once and clear on every exit. */
struct awdl_observation {
    struct awdl_service service;
    uint32_t synced_ms, aged_ms;
    uint8_t mac[6], active;
};
struct awdl_discovery {
    uint32_t frames;
    struct awdl_observation slots[AWDL_DISCOVERY_SLOTS];
};

/* Accept only prefiltered AWDL MPDUs without radiotap or FCS. Return 1 for an
 * accepted sync frame or multicast mDNS response, 0 for ignored input, -1 for
 * a malformed frame. Use counts, never this return code, to report services. */
__attribute__((visibility("hidden")))
int awdl_discovery_receive(struct awdl_discovery *d, const uint8_t *frame, uint32_t len, uint32_t now_ms);
__attribute__((visibility("hidden")))
void awdl_discovery_counts(struct awdl_discovery *d, uint32_t now_ms, struct awdl_counts *out);
__attribute__((visibility("hidden")))
void awdl_discovery_clear(struct awdl_discovery *d);
#endif
