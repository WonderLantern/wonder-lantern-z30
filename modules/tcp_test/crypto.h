/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* The few algorithms Quick Share needs, written for the camera: small, no library, no static data
 * that changes. tests/test_quickshare_c.py compares them with the "cryptography" package. */
#ifndef CRYPTO_H
#define CRYPTO_H
#ifdef WL_AIRDROP
#include <stdint.h>   /* Same types as the TLS library. */
#else
typedef unsigned int uint32_t;
typedef int int32_t;
typedef unsigned char uint8_t;
typedef unsigned short uint16_t;
typedef unsigned long long uint64_t;
#endif
#define HIDDEN __attribute__((visibility("hidden")))

struct sha256 {
    uint32_t h[8], size;
    uint8_t block[64];
};
struct hmac {
    struct sha256 inner;
    uint8_t outer_key[64];
};
struct aes {
    uint8_t key[240];                   /* 15 round keys */
};

HIDDEN void sha256_start(struct sha256 *c);
HIDDEN void sha256_add(struct sha256 *c, const void *data, uint32_t size);
HIDDEN void sha256_end(struct sha256 *c, uint8_t out[32]);
HIDDEN void sha512(const uint8_t *data, uint32_t size, uint8_t out[64]);
HIDDEN void hmac_start(struct hmac *c, const uint8_t *key, uint32_t size);     /* size up to 64 */
HIDDEN void hmac_end(struct hmac *c, uint8_t out[32]);          /* data goes to sha256_add(&c->inner) */
HIDDEN void aes256_key(struct aes *c, const uint8_t key[32]);
HIDDEN void aes256_cbc(const struct aes *c, const uint8_t iv[16], uint8_t *data, uint32_t size, int encrypt);
/* Big-endian coordinates. secret must be in 2^254 .. 2^255 - 1; 0 when point is not on the curve. */
HIDDEN int p256_multiply(const uint8_t secret[32], const uint8_t point[64], uint8_t out[64]);
HIDDEN extern const uint8_t p256_base[64];
#endif
