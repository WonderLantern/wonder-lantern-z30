/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef Z30_AWDL_MDNS_H
#define Z30_AWDL_MDNS_H
#include <stdint.h>

/* One zero-initialized slot per peer. The first AirDrop PTR pins the source.
 * instance is one DNS label, host is the SRV target without its final dot.
 * Only a matching AAAA populates address. port is in host byte order. */
struct awdl_service {
    char instance[64];
    char host[128];
    uint8_t address[16];
    uint16_t port;
    uint8_t source[16];
    uint32_t ptr_ttl, srv_ttl, aaaa_ttl;
};

/* DNS payloads only. The caller handles the IPv6/UDP envelope and interface.
 * Query the first missing record, returning zero if complete or out of space. */
__attribute__((visibility("hidden")))
uint32_t awdl_mdns_query(uint8_t *out, uint32_t cap, const struct awdl_service *s);

/* 1: complete matching service, 0: incomplete or unrelated, -1: malformed or
 * beyond this unfragmented transport's 2048-byte limit. No changes on error. */
__attribute__((visibility("hidden")))
int awdl_mdns_receive(struct awdl_service *s, const uint8_t *data, uint32_t n, const uint8_t source[16]);

/* Pass elapsed whole seconds from the caller's monotonic clock between polls. */
__attribute__((visibility("hidden")))
void awdl_mdns_age(struct awdl_service *s, uint32_t seconds);
#endif
