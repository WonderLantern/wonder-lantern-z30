/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef WL_AWDL_LINK_H
#define WL_AWDL_LINK_H
#include "awdl_frame.h"
#include "awdl_mdns.h"
#include <stddef.h>

/* Single peer, one outbound AirDrop session. Backend returns a single complete
 * AWDL MPDU without radiotap/FCS, 0 for empty, negative for a driver fault.
 * Transmit must copy before returning 1. No borrowed buffers survive a call. */
struct awdl_io {
    void *device;
    int (*receive)(void *device, uint8_t *frame, uint32_t cap);
    int (*send)(void *device, const uint8_t *frame, uint32_t len);
    uint32_t (*now)(void *device);  /* monotonic milliseconds, wraps */
    void (*idle)(void *device);
};

struct awdl_link {
    struct awdl_io io;
    struct awdl_peer peer;
    struct awdl_service service;
    uint8_t mac[6], local[16], remote[16];
    uint16_t seq, port, mss, window, mgmt;
    uint32_t selected, aged;
    uint32_t synced, advertised, queried, una, next, ack;
    uint32_t retries, received, used;
    uint8_t paired, resolved, connected, eof, failed;
    uint8_t incoming[1536], outgoing[1536], ip[1440], queue[8192];
};

void awdl_init(struct awdl_link *s, const struct awdl_io *io, const uint8_t mac[6], const uint8_t seed[32]);
int awdl_find(struct awdl_link *s, uint32_t timeout);
int awdl_connect(struct awdl_link *s);
int awdl_write(struct awdl_link *s, const uint8_t *data, size_t n);
int awdl_read(struct awdl_link *s, uint8_t *out, size_t n, uint32_t timeout);
void awdl_close(struct awdl_link *s);
#endif
