/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#include "crypto.h"

/* The compiler calls this one by itself. */
HIDDEN void *memset(void *to, int value, __SIZE_TYPE__ size) {
    volatile uint8_t *p = to;
    while (size--) *p++ = (uint8_t)value;
    return to;
}

/* SHA-512's constants; SHA-256 uses the upper half of the first 64, and of the start values. */
static const uint64_t round_constants[80] = {
    0x428A2F98D728AE22ull, 0x7137449123EF65CDull, 0xB5C0FBCFEC4D3B2Full, 0xE9B5DBA58189DBBCull,
    0x3956C25BF348B538ull, 0x59F111F1B605D019ull, 0x923F82A4AF194F9Bull, 0xAB1C5ED5DA6D8118ull,
    0xD807AA98A3030242ull, 0x12835B0145706FBEull, 0x243185BE4EE4B28Cull, 0x550C7DC3D5FFB4E2ull,
    0x72BE5D74F27B896Full, 0x80DEB1FE3B1696B1ull, 0x9BDC06A725C71235ull, 0xC19BF174CF692694ull,
    0xE49B69C19EF14AD2ull, 0xEFBE4786384F25E3ull, 0x0FC19DC68B8CD5B5ull, 0x240CA1CC77AC9C65ull,
    0x2DE92C6F592B0275ull, 0x4A7484AA6EA6E483ull, 0x5CB0A9DCBD41FBD4ull, 0x76F988DA831153B5ull,
    0x983E5152EE66DFABull, 0xA831C66D2DB43210ull, 0xB00327C898FB213Full, 0xBF597FC7BEEF0EE4ull,
    0xC6E00BF33DA88FC2ull, 0xD5A79147930AA725ull, 0x06CA6351E003826Full, 0x142929670A0E6E70ull,
    0x27B70A8546D22FFCull, 0x2E1B21385C26C926ull, 0x4D2C6DFC5AC42AEDull, 0x53380D139D95B3DFull,
    0x650A73548BAF63DEull, 0x766A0ABB3C77B2A8ull, 0x81C2C92E47EDAEE6ull, 0x92722C851482353Bull,
    0xA2BFE8A14CF10364ull, 0xA81A664BBC423001ull, 0xC24B8B70D0F89791ull, 0xC76C51A30654BE30ull,
    0xD192E819D6EF5218ull, 0xD69906245565A910ull, 0xF40E35855771202Aull, 0x106AA07032BBD1B8ull,
    0x19A4C116B8D2D0C8ull, 0x1E376C085141AB53ull, 0x2748774CDF8EEB99ull, 0x34B0BCB5E19B48A8ull,
    0x391C0CB3C5C95A63ull, 0x4ED8AA4AE3418ACBull, 0x5B9CCA4F7763E373ull, 0x682E6FF3D6B2B8A3ull,
    0x748F82EE5DEFB2FCull, 0x78A5636F43172F60ull, 0x84C87814A1F0AB72ull, 0x8CC702081A6439ECull,
    0x90BEFFFA23631E28ull, 0xA4506CEBDE82BDE9ull, 0xBEF9A3F7B2C67915ull, 0xC67178F2E372532Bull,
    0xCA273ECEEA26619Cull, 0xD186B8C721C0C207ull, 0xEADA7DD6CDE0EB1Eull, 0xF57D4F7FEE6ED178ull,
    0x06F067AA72176FBAull, 0x0A637DC5A2C898A6ull, 0x113F9804BEF90DAEull, 0x1B710B35131C471Bull,
    0x28DB77F523047D84ull, 0x32CAAB7B40C72493ull, 0x3C9EBE0A15C9BEBCull, 0x431D67C49C100D4Cull,
    0x4CC5D4BECB3E42B6ull, 0x597F299CFC657E2Aull, 0x5FCB6FAB3AD6FAECull, 0x6C44198C4A475817ull};
static const uint64_t start_values[8] = {
    0x6A09E667F3BCC908ull, 0xBB67AE8584CAA73Bull, 0x3C6EF372FE94F82Bull, 0xA54FF53A5F1D36F1ull,
    0x510E527FADE682D1ull, 0x9B05688C2B3E6C1Full, 0x1F83D9ABFB41BD6Bull, 0x5BE0CD19137E2179ull};

static uint32_t right32(uint32_t v, uint32_t n) { return v >> n | v << (32u - n); }
static uint64_t right64(uint64_t v, uint32_t n) { return v >> n | v << (64u - n); }

static void sha256_block(uint32_t h[8], const uint8_t *p) {
    uint32_t w[16], v[8];
    for (uint32_t i = 0; i < 8u; ++i) v[i] = h[i];
    for (uint32_t i = 0; i < 64u; ++i) {
        uint32_t *x = &w[i & 15u];
        if (i < 16u) {
            *x = (uint32_t)p[4u * i] << 24 | (uint32_t)p[4u * i + 1u] << 16 | (uint32_t)p[4u * i + 2u] << 8 | p[4u * i + 3u];
        } else {
            uint32_t a = w[(i + 1u) & 15u], b = w[(i + 14u) & 15u];
            *x += w[(i + 9u) & 15u] + (right32(a, 7) ^ right32(a, 18) ^ a >> 3) + (right32(b, 17) ^ right32(b, 19) ^ b >> 10);
        }
        uint32_t t = v[7] + (right32(v[4], 6) ^ right32(v[4], 11) ^ right32(v[4], 25)) + ((v[4] & v[5]) ^ (~v[4] & v[6])) +
                     (uint32_t)(round_constants[i] >> 32) + *x;
        uint32_t u = (right32(v[0], 2) ^ right32(v[0], 13) ^ right32(v[0], 22)) + ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
        for (uint32_t k = 7; k; --k) v[k] = v[k - 1u];
        v[4] += t;
        v[0] = t + u;
    }
    for (uint32_t i = 0; i < 8u; ++i) h[i] += v[i];
}

void sha256_start(struct sha256 *c) {
    for (uint32_t i = 0; i < 8u; ++i) c->h[i] = (uint32_t)(start_values[i] >> 32);
    c->size = 0;
}

void sha256_add(struct sha256 *c, const void *data, uint32_t size) {
    const uint8_t *p = data;
    while (size--) {
        c->block[c->size++ & 63u] = *p++;
        if (!(c->size & 63u)) sha256_block(c->h, c->block);
    }
}

void sha256_end(struct sha256 *c, uint8_t out[32]) {
    static const uint8_t end[1] = {0x80}, zero[1] = {0};
    uint32_t bits = c->size << 3;       /* never more than 512 MB here */
    uint8_t size[8] = {0, 0, 0, (uint8_t)(c->size >> 29), (uint8_t)(bits >> 24), (uint8_t)(bits >> 16), (uint8_t)(bits >> 8), (uint8_t)bits};
    sha256_add(c, end, 1);
    while ((c->size & 63u) != 56u) sha256_add(c, zero, 1);
    sha256_add(c, size, 8);
    for (uint32_t i = 0; i < 32u; ++i) out[i] = (uint8_t)(c->h[i / 4u] >> (24u - 8u * (i & 3u)));
}

void sha512(const uint8_t *data, uint32_t size, uint8_t out[64]) {
    uint64_t h[8], w[16], v[8];
    uint32_t total = (size + 17u + 127u) & ~127u;
    for (uint32_t i = 0; i < 8u; ++i) h[i] = start_values[i];
    for (uint32_t at = 0; at < total; at += 128u) {
        for (uint32_t i = 0; i < 8u; ++i) v[i] = h[i];
        for (uint32_t i = 0; i < 80u; ++i) {
            uint64_t *x = &w[i & 15u];
            if (i < 16u) {
                *x = 0;
                for (uint32_t k = at + 8u * i; k < at + 8u * i + 8u; ++k)
                    *x = *x << 8 | (k < size ? data[k] : k == size ? 0x80u : k >= total - 4u ? (uint8_t)(size << 3 >> (8u * (total - 1u - k))) : 0u);
            } else {
                uint64_t a = w[(i + 1u) & 15u], b = w[(i + 14u) & 15u];
                *x += w[(i + 9u) & 15u] + (right64(a, 1) ^ right64(a, 8) ^ a >> 7) + (right64(b, 19) ^ right64(b, 61) ^ b >> 6);
            }
            uint64_t t = v[7] + (right64(v[4], 14) ^ right64(v[4], 18) ^ right64(v[4], 41)) + ((v[4] & v[5]) ^ (~v[4] & v[6])) +
                         round_constants[i] + *x;
            uint64_t u = (right64(v[0], 28) ^ right64(v[0], 34) ^ right64(v[0], 39)) + ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
            for (uint32_t k = 7; k; --k) v[k] = v[k - 1u];
            v[4] += t;
            v[0] = t + u;
        }
        for (uint32_t i = 0; i < 8u; ++i) h[i] += v[i];
    }
    for (uint32_t i = 0; i < 64u; ++i) out[i] = (uint8_t)(h[i / 8u] >> (56u - 8u * (i & 7u)));
}

void hmac_start(struct hmac *c, const uint8_t *key, uint32_t size) {
    uint8_t pad[64];
    for (uint32_t i = 0; i < 64u; ++i) {
        uint8_t k = i < size ? key[i] : 0u;
        pad[i] = k ^ 0x36u;
        c->outer_key[i] = k ^ 0x5Cu;
    }
    sha256_start(&c->inner);
    sha256_add(&c->inner, pad, 64);
}

void hmac_end(struct hmac *c, uint8_t out[32]) {
    uint8_t inner[32];
    sha256_end(&c->inner, inner);
    sha256_start(&c->inner);
    sha256_add(&c->inner, c->outer_key, 64);
    sha256_add(&c->inner, inner, 32);
    sha256_end(&c->inner, out);
}

static const uint8_t box[256] = {
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16};
static const uint8_t box_back[256] = {
    0x52, 0x09, 0x6A, 0xD5, 0x30, 0x36, 0xA5, 0x38, 0xBF, 0x40, 0xA3, 0x9E, 0x81, 0xF3, 0xD7, 0xFB,
    0x7C, 0xE3, 0x39, 0x82, 0x9B, 0x2F, 0xFF, 0x87, 0x34, 0x8E, 0x43, 0x44, 0xC4, 0xDE, 0xE9, 0xCB,
    0x54, 0x7B, 0x94, 0x32, 0xA6, 0xC2, 0x23, 0x3D, 0xEE, 0x4C, 0x95, 0x0B, 0x42, 0xFA, 0xC3, 0x4E,
    0x08, 0x2E, 0xA1, 0x66, 0x28, 0xD9, 0x24, 0xB2, 0x76, 0x5B, 0xA2, 0x49, 0x6D, 0x8B, 0xD1, 0x25,
    0x72, 0xF8, 0xF6, 0x64, 0x86, 0x68, 0x98, 0x16, 0xD4, 0xA4, 0x5C, 0xCC, 0x5D, 0x65, 0xB6, 0x92,
    0x6C, 0x70, 0x48, 0x50, 0xFD, 0xED, 0xB9, 0xDA, 0x5E, 0x15, 0x46, 0x57, 0xA7, 0x8D, 0x9D, 0x84,
    0x90, 0xD8, 0xAB, 0x00, 0x8C, 0xBC, 0xD3, 0x0A, 0xF7, 0xE4, 0x58, 0x05, 0xB8, 0xB3, 0x45, 0x06,
    0xD0, 0x2C, 0x1E, 0x8F, 0xCA, 0x3F, 0x0F, 0x02, 0xC1, 0xAF, 0xBD, 0x03, 0x01, 0x13, 0x8A, 0x6B,
    0x3A, 0x91, 0x11, 0x41, 0x4F, 0x67, 0xDC, 0xEA, 0x97, 0xF2, 0xCF, 0xCE, 0xF0, 0xB4, 0xE6, 0x73,
    0x96, 0xAC, 0x74, 0x22, 0xE7, 0xAD, 0x35, 0x85, 0xE2, 0xF9, 0x37, 0xE8, 0x1C, 0x75, 0xDF, 0x6E,
    0x47, 0xF1, 0x1A, 0x71, 0x1D, 0x29, 0xC5, 0x89, 0x6F, 0xB7, 0x62, 0x0E, 0xAA, 0x18, 0xBE, 0x1B,
    0xFC, 0x56, 0x3E, 0x4B, 0xC6, 0xD2, 0x79, 0x20, 0x9A, 0xDB, 0xC0, 0xFE, 0x78, 0xCD, 0x5A, 0xF4,
    0x1F, 0xDD, 0xA8, 0x33, 0x88, 0x07, 0xC7, 0x31, 0xB1, 0x12, 0x10, 0x59, 0x27, 0x80, 0xEC, 0x5F,
    0x60, 0x51, 0x7F, 0xA9, 0x19, 0xB5, 0x4A, 0x0D, 0x2D, 0xE5, 0x7A, 0x9F, 0x93, 0xC9, 0x9C, 0xEF,
    0xA0, 0xE0, 0x3B, 0x4D, 0xAE, 0x2A, 0xF5, 0xB0, 0xC8, 0xEB, 0xBB, 0x3C, 0x83, 0x53, 0x99, 0x61,
    0x17, 0x2B, 0x04, 0x7E, 0xBA, 0x77, 0xD6, 0x26, 0xE1, 0x69, 0x14, 0x63, 0x55, 0x21, 0x0C, 0x7D};

static uint8_t twice(uint8_t v) { return (uint8_t)(v << 1 ^ (v >> 7) * 0x1Bu); }

void aes256_key(struct aes *c, const uint8_t key[32]) {
    uint8_t *k = c->key, round = 1;
    for (uint32_t i = 0; i < 32u; ++i) k[i] = key[i];
    for (uint32_t i = 32; i < 240u; i += 4u) {
        uint8_t t[4] = {k[i - 4u], k[i - 3u], k[i - 2u], k[i - 1u]};
        if (!(i & 31u)) {
            uint8_t first = t[0];
            t[0] = box[t[1]] ^ round;
            t[1] = box[t[2]];
            t[2] = box[t[3]];
            t[3] = box[first];
            round = twice(round);
        } else if ((i & 31u) == 16u) {
            for (uint32_t n = 0; n < 4u; ++n) t[n] = box[t[n]];
        }
        for (uint32_t n = 0; n < 4u; ++n) k[i + n] = k[i + n - 32u] ^ t[n];
    }
}

static void add_key(uint8_t s[16], const uint8_t *key) {
    for (uint32_t i = 0; i < 16u; ++i) s[i] ^= key[i];
}

static void mix(uint8_t s[16]) {
    for (uint32_t c = 0; c < 16u; c += 4u) {
        uint8_t first = s[c], all = s[c] ^ s[c + 1u] ^ s[c + 2u] ^ s[c + 3u];
        for (uint32_t r = c; r < c + 4u; ++r) s[r] ^= all ^ twice((uint8_t)(s[r] ^ (r < c + 3u ? s[r + 1u] : first)));
    }
}

static void aes_encrypt(const struct aes *a, uint8_t s[16]) {
    uint8_t t[16];
    add_key(s, a->key);
    for (uint32_t round = 1; round <= 14u; ++round) {
        for (uint32_t i = 0; i < 16u; ++i) t[i] = box[s[(i + 4u * (i & 3u)) & 15u]];
        for (uint32_t i = 0; i < 16u; ++i) s[i] = t[i];
        if (round < 14u) mix(s);
        add_key(s, a->key + 16u * round);
    }
}

static void aes_decrypt(const struct aes *a, uint8_t s[16]) {
    uint8_t t[16];
    for (uint32_t round = 14; round; --round) {
        add_key(s, a->key + 16u * round);
        if (round < 14u) for (uint32_t n = 0; n < 3u; ++n) mix(s);      /* four times are none */
        for (uint32_t i = 0; i < 16u; ++i) t[(i + 4u * (i & 3u)) & 15u] = box_back[s[i]];
        for (uint32_t i = 0; i < 16u; ++i) s[i] = t[i];
    }
    add_key(s, a->key);
}

void aes256_cbc(const struct aes *c, const uint8_t iv[16], uint8_t *data, uint32_t size, int encrypt) {
    uint8_t chain[16], next[16];
    for (uint32_t i = 0; i < 16u; ++i) chain[i] = iv[i];
    for (; size >= 16u; data += 16, size -= 16u) {
        if (encrypt) {
            add_key(data, chain);
            aes_encrypt(c, data);
        }
        for (uint32_t i = 0; i < 16u; ++i) next[i] = data[i];
        if (!encrypt) {
            aes_decrypt(c, data);
            add_key(data, chain);
        }
        for (uint32_t i = 0; i < 16u; ++i) chain[i] = next[i];
    }
}

/* P-256. Field elements: eight words, lowest first, times 2^256 (Montgomery). */
typedef uint32_t fe[8];
static const fe prime = {0xFFFFFFFFu, 0xFFFFFFFFu, 0xFFFFFFFFu, 0, 0, 0, 1, 0xFFFFFFFFu};
static const fe square_of_r = {3, 0, 0xFFFFFFFFu, 0xFFFFFFFBu, 0xFFFFFFFEu, 0xFFFFFFFFu, 0xFFFFFFFDu, 4};
static const fe curve_b = {0x27D2604Bu, 0x3BCE3C3Eu, 0xCC53B0F6u, 0x651D06B0u, 0x769886BCu, 0xB3EBBD55u, 0xAA3A93E7u, 0x5AC635D8u};
const uint8_t p256_base[64] = {
    0x6B, 0x17, 0xD1, 0xF2, 0xE1, 0x2C, 0x42, 0x47, 0xF8, 0xBC, 0xE6, 0xE5, 0x63, 0xA4, 0x40, 0xF2,
    0x77, 0x03, 0x7D, 0x81, 0x2D, 0xEB, 0x33, 0xA0, 0xF4, 0xA1, 0x39, 0x45, 0xD8, 0x98, 0xC2, 0x96,
    0x4F, 0xE3, 0x42, 0xE2, 0xFE, 0x1A, 0x7F, 0x9B, 0x8E, 0xE7, 0xEB, 0x4A, 0x7C, 0x0F, 0x9E, 0x16,
    0x2B, 0xCE, 0x33, 0x57, 0x6B, 0x31, 0x5E, 0xCE, 0xCB, 0xB6, 0x40, 0x68, 0x37, 0xBF, 0x51, 0xF5};

/* r = v - prime when v (with its ninth word) is not below it. */
static void reduce(uint32_t *r, const uint32_t *v, uint32_t ninth) {
    uint32_t t[8], borrow = 0, keep;
    for (uint32_t i = 0; i < 8u; ++i) {
        uint64_t d = (uint64_t)v[i] - prime[i] - borrow;
        t[i] = (uint32_t)d;
        borrow = (uint32_t)(d >> 32) & 1u;
    }
    keep = 0u - (borrow & (ninth ^ 1u));
    for (uint32_t i = 0; i < 8u; ++i) r[i] = (v[i] & keep) | (t[i] & ~keep);
}

static void fe_add(uint32_t *r, const uint32_t *a, const uint32_t *b) {
    uint32_t t[8];
    uint64_t c = 0;
    for (uint32_t i = 0; i < 8u; ++i) {
        c += (uint64_t)a[i] + b[i];
        t[i] = (uint32_t)c;
        c >>= 32;
    }
    reduce(r, t, (uint32_t)c);
}

static void fe_sub(uint32_t *r, const uint32_t *a, const uint32_t *b) {
    uint32_t borrow = 0, mask;
    uint64_t c = 0;
    for (uint32_t i = 0; i < 8u; ++i) {
        uint64_t d = (uint64_t)a[i] - b[i] - borrow;
        r[i] = (uint32_t)d;
        borrow = (uint32_t)(d >> 32) & 1u;
    }
    mask = 0u - borrow;
    for (uint32_t i = 0; i < 8u; ++i) {
        c += (uint64_t)r[i] + (prime[i] & mask);
        r[i] = (uint32_t)c;
        c >>= 32;
    }
}

static void fe_mul(uint32_t *r, const uint32_t *a, const uint32_t *b) {
    uint32_t t[10] = {0};
    for (uint32_t i = 0; i < 8u; ++i) {
        uint64_t c = 0;
        uint32_t m;
        for (uint32_t k = 0; k < 8u; ++k) {
            c += (uint64_t)a[k] * b[i] + t[k];
            t[k] = (uint32_t)c;
            c >>= 32;
        }
        c += t[8];
        t[8] = (uint32_t)c;
        t[9] = (uint32_t)(c >> 32);
        m = t[0];                       /* -1 / prime is 1 modulo 2^32 */
        c = ((uint64_t)m * prime[0] + t[0]) >> 32;
        for (uint32_t k = 1; k < 8u; ++k) {
            c += (uint64_t)m * prime[k] + t[k];
            t[k - 1u] = (uint32_t)c;
            c >>= 32;
        }
        c += t[8];
        t[7] = (uint32_t)c;
        t[8] = t[9] + (uint32_t)(c >> 32);
    }
    reduce(r, t, t[8]);
}

static void fe_load(uint32_t *r, const uint8_t *big_endian) {
    for (uint32_t i = 0; i < 8u; ++i) {
        const uint8_t *p = big_endian + 28u - 4u * i;
        r[i] = (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3];
    }
}

static int below_prime(const uint32_t *v) {
    uint32_t borrow = 0;
    for (uint32_t i = 0; i < 8u; ++i) borrow = (uint32_t)(((uint64_t)v[i] - prime[i] - borrow) >> 32) & 1u;
    return (int)borrow;
}

struct point { fe x, y, z; };          /* x / z^2, y / z^3 */

static void twice_point(struct point *p) {
    fe delta, gamma, beta, alpha, t;
    fe_mul(delta, p->z, p->z);
    fe_mul(gamma, p->y, p->y);
    fe_mul(beta, p->x, gamma);
    fe_sub(t, p->x, delta);
    fe_add(alpha, p->x, delta);
    fe_mul(alpha, alpha, t);
    fe_add(t, alpha, alpha);
    fe_add(alpha, alpha, t);
    fe_add(t, p->y, p->z);
    fe_mul(t, t, t);
    fe_sub(t, t, gamma);
    fe_sub(p->z, t, delta);
    fe_add(beta, beta, beta);
    fe_add(beta, beta, beta);           /* 4 beta */
    fe_mul(p->x, alpha, alpha);
    fe_sub(p->x, p->x, beta);
    fe_sub(p->x, p->x, beta);
    fe_sub(t, beta, p->x);
    fe_mul(t, alpha, t);
    fe_mul(gamma, gamma, gamma);
    for (uint32_t i = 0; i < 3u; ++i) fe_add(gamma, gamma, gamma);
    fe_sub(p->y, t, gamma);
}

/* p + (x, y); the two are never equal or opposite with the multipliers used here. */
static void add_point(struct point *r, const struct point *p, const uint32_t *x, const uint32_t *y) {
    fe zz, h, s, hh, hhh, v;
    fe_mul(zz, p->z, p->z);
    fe_mul(h, x, zz);
    fe_sub(h, h, p->x);
    fe_mul(s, y, zz);
    fe_mul(s, s, p->z);
    fe_sub(s, s, p->y);
    fe_mul(hh, h, h);
    fe_mul(hhh, h, hh);
    fe_mul(v, p->x, hh);
    fe_mul(zz, p->y, hhh);
    fe_mul(r->z, p->z, h);
    fe_mul(r->x, s, s);
    fe_sub(r->x, r->x, hhh);
    fe_sub(r->x, r->x, v);
    fe_sub(r->x, r->x, v);
    fe_sub(v, v, r->x);
    fe_mul(v, s, v);
    fe_sub(r->y, v, zz);
}

int p256_multiply(const uint8_t secret[32], const uint8_t point[64], uint8_t out[64]) {
    static const fe one = {1};
    struct point p, sum;
    fe x, y, t, u;
    fe_load(x, point);
    fe_load(y, point + 32);
    if (!below_prime(x) || !below_prime(y)) return 0;
    fe_mul(x, x, square_of_r);
    fe_mul(y, y, square_of_r);
    /* y^2 = x^3 - 3x + b */
    fe_mul(t, x, x);
    fe_mul(t, t, x);
    for (uint32_t i = 0; i < 3u; ++i) fe_sub(t, t, x);
    fe_mul(u, curve_b, square_of_r);
    fe_add(t, t, u);
    fe_mul(u, y, y);
    for (uint32_t i = 0; i < 8u; ++i) if (t[i] != u[i]) return 0;

    for (uint32_t i = 0; i < 8u; ++i) {
        p.x[i] = x[i];
        p.y[i] = y[i];
    }
    fe_mul(p.z, one, square_of_r);
    /* Bit 254 is the first one; both ways are computed for each of the others. */
    for (uint32_t bit = 254; bit--;) {
        uint32_t mask = 0u - (secret[31u - bit / 8u] >> (bit & 7u) & 1u);
        twice_point(&p);
        add_point(&sum, &p, x, y);
        for (uint32_t i = 0; i < 24u; ++i) ((uint32_t *)&p)[i] ^= (((uint32_t *)&p)[i] ^ ((uint32_t *)&sum)[i]) & mask;
    }
    /* 1 / z = z^(prime - 2) */
    for (uint32_t i = 0; i < 8u; ++i) t[i] = p.z[i];
    for (uint32_t bit = 255; bit--;) {
        fe_mul(t, t, t);
        if ((bit < 32u ? prime[0] - 2u : prime[bit / 32u]) >> (bit & 31u) & 1u) fe_mul(t, t, p.z);
    }
    fe_mul(u, t, t);
    fe_mul(x, p.x, u);
    fe_mul(u, u, t);
    fe_mul(y, p.y, u);
    fe_mul(x, x, one);
    fe_mul(y, y, one);
    for (uint32_t i = 0; i < 32u; ++i) {
        out[31u - i] = (uint8_t)(x[i / 4u] >> (8u * (i & 3u)));
        out[63u - i] = (uint8_t)(y[i / 4u] >> (8u * (i & 3u)));
    }
    return 1;
}
