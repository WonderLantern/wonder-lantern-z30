/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AirDrop over a pinned TLS connection, independent of the route to the peer. */
#include "airdrop_tls.h"
#include "quickshare.h"
#include <string.h>

static uint32_t be16(const uint8_t *p) {
    return (uint32_t)p[0] * 256u + p[1];
}

static int nonzero(const uint8_t *p, size_t n) {
    uint8_t any = 0;
    while (n--) any |= *p++;
    return any != 0;
}

/* tools/airdrop_peer.py provisions the public key of the selected receiver. */
int ad_address(struct ad_session *s, uint32_t size, uint8_t addr[16]) {
    uint8_t *p = s->config;
#ifdef WL_AWDL
    if (size < 78 || memcmp(p, "WAD2", 4) || nonzero(p + 4, 6)) return 0;
#else
    if (size < 78 || memcmp(p, "WAD1", 4) || !be16(p + 8) || !p[4] || p[4] >= 224) return 0;
#endif
    uint32_t pk = be16(p + 10), cert = be16(p + 12);
    if (!cert || cert > 1024 || size != 78 + pk + cert || !nonzero(p + 14, 32) || !nonzero(p + 46, 32)) return 0;
    if (pk == 65) {
        if (p[78] != 4 || !nonzero(p + 79, 64)) return 0;
    } else if ((pk != 256 && pk != 384 && pk != 512) || !(p[78] & 128) || !(p[77 + pk] & 1)) return 0;
    if (p[78 + pk] != 0x30) return 0;
    memset(addr, 0, 16);
#ifndef WL_AWDL
    addr[0] = 16;
    addr[1] = 2;
    memcpy(addr + 2, p + 8, 2);
    memcpy(addr + 4, p + 4, 4);
#endif
    return 1;
}

static int transmit(void *ctx, const uint8_t *data, size_t n) {
#ifdef WL_AWDL
    return awdl_write(&((struct ad_session *)ctx)->direct, data, n);
#else
    return link_send(ctx, 1, data, n) ? (int)n : -1;
#endif
}

int ad_read(void *ctx, uint8_t *out, uint32_t n) {
    struct ad_session *s = ctx;
    if (!link_file(s->link, out, n)) return 0;
    s->read_bytes += n;
    link_say(s->link, "Sending KiB", (int32_t)(s->read_bytes >> 10), 1);
    return 1;
}

int ad_write(void *ctx, const uint8_t *data, uint32_t n) {
    struct ad_session *s = ctx;
    return br_sslio_write_all(&s->io, data, n) == 0;
}

static int literal(struct ad_session *s, const char *text) {
    return ad_write(s, (const uint8_t *)text, strlen(text));
}

static int decimal(struct ad_session *s, uint32_t n) {
    uint8_t buf[10];
    uint32_t at = sizeof(buf);
    do {
        buf[--at] = '0' + n % 10u;
        n /= 10u;
    } while (n);
    return ad_write(s, buf + at, sizeof(buf) - at);
}

static int post(struct ad_session *s, const char *path, uint32_t len, int upload) {
    if (!len || !literal(s, "POST /") || !literal(s, path) || !literal(s, " HTTP/1.1\r\nHost: ")) return 0;
#ifdef WL_AWDL
    char host[43], *p = host;
    *p++ = '[';
    for (uint32_t i = 0; i < 16; ++i) {
        uint8_t v = s->direct.remote[i];
        if (i && !(i & 1)) *p++ = ':';
        *p++ = "0123456789abcdef"[v >> 4];
        *p++ = "0123456789abcdef"[v & 15];
    }
    *p++ = ']';
    *p++ = ':';
    *p = 0;
    if (!literal(s, host)) return 0;
    uint16_t port = s->direct.service.port;
#else
    for (uint32_t i = 4; i < 8; ++i) {
        if (!decimal(s, s->config[i]) || !literal(s, i == 7 ? ":" : ".")) return 0;
    }
    uint16_t port = be16(s->config + 8);
#endif
    if (!decimal(s, port) ||
        !literal(s, "\r\nUser-Agent: AirDrop/1.0\r\nConnection: keep-alive\r\nAccept: */*\r\nContent-Type: application/"))
        return 0;
    if (upload) {
        if (!literal(s, "x-cpio\r\nTotalBytes: ") || !decimal(s, len)) return 0;
    } else if (!literal(s, "octet-stream")) return 0;
    return literal(s, "\r\nContent-Length: ") && decimal(s, len) && literal(s, "\r\n\r\n");
}

/* Consume exactly one response. Bound both metadata and decoded body. A truncated
 * reply, two lengths or an unknown framing must never authorize the upload. */
static int line(struct ad_session *s, char *out, uint32_t *budget) {
    for (uint32_t i = 0; i < 1024 && *budget; ++i) {
        --*budget;
        if (br_sslio_read_all(&s->io, out + i, 1)) return -1;
        if (out[i] == '\n') {
            if (!i || out[i - 1] != '\r') return -1;
            out[i - 1] = 0;
            return (int)i - 1;
        }
        if (!out[i] || (i && out[i - 1] == '\r')) return -1;
    }
    return -1;
}

static int same(const char *a, const char *lower) {
    while (*lower) {
        char c = *a++;
        if (c >= 'A' && c <= 'Z') c += 32;
        if (c != *lower++) return 0;
    }
    return !*a;
}

static int number(const char *str, int base) {
    int n = 0;
    if (!*str) return -1;
    while (*str) {
        int c = *str++;
        if (c >= '0' && c <= '9') c -= '0';
        else if (c >= 'a' && c <= 'f') c -= 'a' - 10;
        else if (c >= 'A' && c <= 'F') c -= 'A' - 10;
        else return -1;
        n = n * base + c;
        if (c >= base || n > 65536) return -1;
    }
    return n;
}

static int response(struct ad_session *s, int discover) {
    char *h = (char *)s->buf;
    uint32_t budget = 8192;
    int length = -1, chunked = 0;
    if (br_sslio_flush(&s->io) || line(s, h, &budget) < 12 || memcmp(h, "HTTP/1.", 7) ||
        (h[7] != '1' && h[7] != '0') || h[8] != ' ' || (h[12] && h[12] != ' ')) return 0;
    h[12] = 0;
    int code = number(h + 9, 10);
    if (code != 200) return code >= 100 && code <= 599 ? code : 0;
    for (;;) {
        int n = line(s, h, &budget);
        if (n < 0) return 0;
        if (!n) break;
        char *v = strchr(h, ':');
        if (!v || v == h || h[0] <= ' ' || v[-1] <= ' ') return 0;
        *v++ = 0;
        while (*v == ' ' || *v == '\t') ++v;
        while (h + n > v && (h[n - 1] == ' ' || h[n - 1] == '\t')) h[--n] = 0;
        if (same(h, "content-length")) {
            if (chunked || length >= 0 || (length = number(v, 10)) < 0) return 0;
        } else if (same(h, "transfer-encoding")) {
            if (chunked || length >= 0 || !same(v, "chunked")) return 0;
            chunked = 1;
        }
    }
    int total = 0;
    uint8_t prefix[8];
    do {
        if (chunked) {
            if (line(s, h, &budget) <= 0) return 0;
            length = number(h, 16);
        }
        if (length < 0 || length > 65536 - total) return 0;
        int last = !length;
        while (length) {
            int part = length > 4096 ? 4096 : length;
            if (br_sslio_read_all(&s->io, h, part)) return 0;
            for (int i = 0; i < part && total + i < 8; ++i) prefix[total + i] = (uint8_t)h[i];
            total += part;
            length -= part;
        }
        if (chunked && line(s, h, &budget) != 0) return 0;
        if (last) break;
    } while (chunked);
    if (discover && (total < 40 || memcmp(prefix, "bplist00", 8))) return 0;
    return 200;
}

static int accepted(struct ad_session *s, int step) {
    int code = response(s, step == 0);
    if (code == 200) return 1;
    if (code) link_say(s->link, step == 0 ? "Discover HTTP" : step == 1 ? "Ask HTTP" : "Upload HTTP", code, 1);
    else link_say(s->link, step == 0 ? "Discover failed" : step == 1 ? "No acceptance" : "No upload reply", 0, 0);
    return 0;
}

static void configure(struct ad_session *s) {
    static const uint16_t suites[] = {
        BR_TLS_ECDHE_ECDSA_WITH_CHACHA20_POLY1305_SHA256, BR_TLS_ECDHE_ECDSA_WITH_AES_128_GCM_SHA256,
        BR_TLS_ECDHE_RSA_WITH_CHACHA20_POLY1305_SHA256, BR_TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256
    };
    br_ssl_engine_context *engine = &s->client.eng;
    br_ssl_client_zero(&s->client);
    br_ssl_engine_set_versions(engine, BR_TLS12, BR_TLS12);
    br_ssl_engine_set_suites(engine, suites, sizeof(suites) / sizeof(suites[0]));
    br_ssl_engine_set_all_flags(engine, BR_OPT_NO_RENEGOTIATION);
    br_ssl_engine_set_hash(engine, br_sha256_ID, &br_sha256_vtable);
    br_ssl_engine_set_prf_sha256(engine, &br_tls12_sha256_prf);
    br_ssl_engine_set_default_aes_gcm(engine);
    br_ssl_engine_set_default_chapol(engine);
    br_ssl_engine_set_default_ecdsa(engine);
    br_ssl_engine_set_default_rsavrfy(engine);
    uint8_t *p = s->config + 78;
    uint32_t n = be16(s->config + 10);
    if (n == 65) {
        br_ec_public_key peer = {BR_EC_secp256r1, p, n};
        br_x509_knownkey_init_ec(&s->peer, &peer, BR_KEYTYPE_SIGN);
    } else {
        static const uint8_t exp[] = {1, 0, 1};
        br_rsa_public_key peer = {p, n, (uint8_t *)exp, sizeof(exp)};
        br_x509_knownkey_init_rsa(&s->peer, &peer, BR_KEYTYPE_SIGN);
    }
    br_ssl_engine_set_x509(engine, &s->peer.vtable);
    br_ssl_engine_set_buffer(engine, s->tls, sizeof(s->tls), 0);
    br_ssl_engine_inject_entropy(engine, s->config + 14, 32);
    br_ssl_engine_inject_entropy(engine, s->seed, sizeof(s->seed));
}

void ad_transfer(struct ad_session *s, void *link, const struct ad_file *file) {
    uint32_t length = ad_upload_size(file);
    if (!length) {
        link_say(link, "Invalid file", 0, 0);
        return;
    }
    s->link = link;
    s->read_bytes = 0;
    s->timeout = 30000;
    s->started = link_now();
    link_say(link, "AirDrop TLS", 0, 0);
    configure(s);
    br_ec_private_key key = {BR_EC_secp256r1, s->config + 46, 32};
    br_x509_certificate cert = {s->config + 78 + be16(s->config + 10), be16(s->config + 12)};
    br_ssl_client_set_single_ec(&s->client, &cert, 1, &key, BR_KEYTYPE_SIGN, BR_KEYTYPE_EC,
        br_ssl_engine_get_ec(&s->client.eng), &br_ecdsa_i31_sign_asn1);
#ifdef WL_AWDL
    void *sender = s;
#else
    void *sender = link;
#endif
    br_sslio_init(&s->io, &s->client.eng, ad_socket_read, link, transmit, sender);
    if (!br_ssl_client_reset(&s->client, NULL, 0) || br_sslio_flush(&s->io)) {
        link_say(link, "AirDrop TLS err", br_ssl_engine_last_error(&s->client.eng), 1);
        return;
    }
    /* Derive a per-pairing identifier from the public certificate only. */
    char id[13];
    struct sha256 hash;
    uint8_t digest[32];
    sha256_start(&hash);
    sha256_add(&hash, cert.data, cert.data_len);
    sha256_end(&hash, digest);
    for (uint32_t i = 0; i < 12; ++i) id[i] = "0123456789abcdef"[digest[i] & 15];
    id[12] = 0;
    for (int i = 0; i < 3; ++i) {
        s->started = link_now();
        s->timeout = i == 1 ? 120000 : 30000;
        link_say(link, i == 0 ? "Discover" : i == 1 ? "Wait for accept" : "Sending", 0, 0);
        if (i < 2) {
            uint32_t n = i ? ad_ask(s->buf, sizeof(s->buf), file, id) : ad_discover(s->buf, sizeof(s->buf));
            if (!post(s, i ? "Ask" : "Discover", n, 0) || !ad_write(s, s->buf, n)) {
                link_say(link, "Request failed", 0, 0);
                return;
            }
        } else {
            if (!post(s, "Upload", length, 1) || !ad_upload(s, file, s->buf, sizeof(s->buf))) {
                link_say(link, "Upload failed", 0, 0);
                return;
            }
            s->started = link_now();
        }
        if (!accepted(s, i)) return;
    }
    link_say(link, "OK: AirDrop HTTP 200", 0, 0);
    /* Send close_notify, without waiting for another application response. */
    br_ssl_engine_close(&s->client.eng);
    if (br_ssl_engine_current_state(&s->client.eng) & BR_SSL_SENDREC) {
        size_t n;
        const uint8_t *data = br_ssl_engine_sendrec_buf(&s->client.eng, &n);
        transmit(sender, data, n);
    }
}
