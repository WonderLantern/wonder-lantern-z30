/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef Z30_AIRDROP_TLS_H
#define Z30_AIRDROP_TLS_H
#include "airdrop.h"
#include <bearssl.h>
#ifdef WL_AWDL
#include "awdl_link.h"
#endif

/* Only one transfer runs at a time. This fits in the Quick Share workspace. */
struct ad_session {
    br_ssl_client_context client;
    br_x509_knownkey_context peer;
    br_sslio_context io;
    void *link;
#ifdef WL_AWDL
    struct awdl_link direct;
#endif
    uint32_t read_bytes, started, timeout;
    uint8_t seed[32];
    uint8_t config[78 + 512 + 1024 + 1];       /* one extra byte to detect truncation */
    uint8_t tls[BR_SSL_BUFSIZE_MONO];
    uint8_t buf[8192] __attribute__((aligned(64)));
};

HIDDEN int ad_address(struct ad_session *s, uint32_t size, uint8_t addr[16]);
HIDDEN void ad_transfer(struct ad_session *s, void *link, const struct ad_file *file);
HIDDEN int ad_socket_read(void *link, uint8_t *out, size_t n);
#endif
