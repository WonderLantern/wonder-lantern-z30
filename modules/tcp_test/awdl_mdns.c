/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* RFC 6762 / 6763. Follow one PTR -> SRV -> AAAA chain from one link-local peer. */
#include "awdl_mdns.h"

enum { PTR = 12, AAAA = 28, SRV = 33, HEADER = 12, MAX_PACKET = 2048 };
static const uint8_t service[] = "\010_airdrop\004_tcp\005local";

static void copy(void *to, const void *from, uint32_t n) {
    uint8_t *d = to;
    const uint8_t *s = from;
    for (uint32_t i = 0; i < n; i++) d[i] = s[i];
}

static void clear(void *to, uint32_t n) {
    uint8_t *d = to;
    for (uint32_t i = 0; i < n; i++) d[i] = 0;
}

static int same_ip(const uint8_t *a, const uint8_t *b) {
    for (uint32_t i = 0; i < 16; i++) if (a[i] != b[i]) return 0;
    return 1;
}

static uint8_t lower(uint8_t c) {
    return c >= 'A' && c <= 'Z' ? c + 32 : c;
}

static int equal(const void *a, const void *b, uint32_t n) {
    const uint8_t *x = a, *y = b;
    for (uint32_t i = 0; i < n; i++) if (lower(x[i]) != lower(y[i])) return 0;
    return 1;
}

static uint32_t age(uint32_t ttl, uint32_t seconds) {
    return ttl > seconds ? ttl - seconds : 0;
}

void awdl_mdns_age(struct awdl_service *s, uint32_t seconds) {
    if (!s) return;
    s->ptr_ttl = age(s->ptr_ttl, seconds);
    if (!s->ptr_ttl) {
        clear(s, sizeof(*s));
        return;
    }
    s->srv_ttl = age(s->srv_ttl, seconds);
    if (!s->srv_ttl) {
        clear(s->host, sizeof(s->host));
        s->port = 0;
        s->aaaa_ttl = 0;
    }
    s->aaaa_ttl = age(s->aaaa_ttl, seconds);
    if (!s->aaaa_ttl) clear(s->address, sizeof(s->address));
}

uint32_t awdl_mdns_query(uint8_t *out, uint32_t cap, const struct awdl_service *s) {
    if (!out || (s && s->aaaa_ttl)) return 0;
    uint32_t type = !s || !s->ptr_ttl ? PTR : !s->srv_ttl ? SRV : AAAA;
    uint32_t n = 0, len = sizeof(service);
    if (type != PTR) {
        const char *text = type == SRV ? s->instance : s->host;
        uint32_t bound = type == SRV ? sizeof(s->instance) : sizeof(s->host);
        while (n < bound && text[n]) n++;
        if (!n || n == bound) return 0;
        len = type == SRV ? n + 1 + sizeof(service) : n + 2;
    }
    if (cap < HEADER + len + 4) return 0;
    clear(out, HEADER);
    out[5] = 1;  /* QDCOUNT */
    uint32_t at = HEADER;
    if (type == AAAA) {
        uint32_t start = at++;
        for (uint32_t i = 0; i <= n; i++) {
            if (i == n || s->host[i] == '.') {
                uint32_t size = at - start - 1;
                if (!size || size > 63) return 0;
                out[start] = (uint8_t)size;
                start = at++;
            } else out[at++] = (uint8_t)s->host[i];
        }
        out[start] = 0;
    } else {
        if (type == SRV) {
            out[at++] = (uint8_t)n;
            copy(out + at, s->instance, n);
            at += n;
        }
        copy(out + at, service, sizeof(service));
        at += sizeof(service);
    }
    out[at++] = 0;
    out[at++] = (uint8_t)type;
    out[at++] = 0;
    out[at++] = 1;  /* IN */
    return at;
}

static uint32_t be16(const uint8_t *p) {
    return ((uint32_t)p[0] << 8) | p[1];
}

struct packet {
    const uint8_t *data;
    uint32_t n;
    uint8_t labels[MAX_PACKET / 8];
    uint8_t name[129];  /* larger names are checked and skipped */
};

/* Keep DNS labels distinct, including literal dots in a service instance.
 * A compression pointer must land on a previously parsed label boundary.
 * The span allowed for each dereference strictly shrinks. */
static uint32_t decode(struct packet *p, uint32_t *offset, uint32_t end) {
    uint32_t start = *offset, at = start, used = 0, jumps = 0;
    while (at < end) {
        p->labels[at / 8] |= (uint8_t)(1u << (at % 8));
        uint32_t len = p->data[at++];
        if ((len & 0xC0u) == 0xC0u) {
            if (at == end || jumps >= 32) return 0;
            uint32_t target = ((len & 63u) << 8) | p->data[at++];
            if (target >= start || !(p->labels[target / 8] & (1u << (target % 8)))) return 0;
            if (!jumps) *offset = at;
            jumps++;
            end = start;
            start = at = target;
            continue;
        }
        if (len > 63 || len > end - at || used + len + 1 > 256) return 0;
        if (used + len < sizeof(p->name)) {
            p->name[used] = (uint8_t)len;
            copy(p->name + used + 1, p->data + at, len);
        }
        used += 1 + len;
        if (!len) {
            if (!jumps) *offset = at;
            return used;
        }
        at += len;
    }
    return 0;
}

/* RFC 6763 section 4.1.1: one UTF-8 label with no ASCII control characters. */
static int display_label(const uint8_t *text, uint32_t n) {
    for (uint32_t i = 0; i < n;) {
        uint8_t c = text[i++];
        if (c < 32 || c == 127) return 0;
        if (c < 128) continue;
        uint32_t more = c < 0xE0 ? 1 : c < 0xF0 ? 2 : 3;
        if (c < 0xC2 || c > 0xF4 || more > n - i) return 0;
        if ((c == 0xE0 && text[i] < 0xA0) || (c == 0xED && text[i] >= 0xA0) ||
            (c == 0xF0 && text[i] < 0x90) || (c == 0xF4 && text[i] >= 0x90)) return 0;
        while (more--) if ((text[i++] & 0xC0) != 0x80) return 0;
    }
    return 1;
}

static int instance(const uint8_t *name, uint32_t n, const struct awdl_service *s) {
    uint32_t len = name[0];
    if (!len || n != 1 + len + sizeof(service) || !equal(name + 1 + len, service, sizeof(service))) return 0;
    if (!display_label(name + 1, len)) return 0;
    return !s->ptr_ttl || (!s->instance[len] && equal(name + 1, s->instance, len));
}

/* Only accept local hostnames. Reject embedded label separators and characters
 * that cannot safely form a host. Convert in-place to a bounded dotted name. */
static int hostname(uint8_t *name, uint32_t n) {
    if (n < 9 || n > 129 || !equal(name + n - 7, "\005local", 7)) return 0;
    uint32_t at = 0, out = 0;
    while (name[at]) {
        uint32_t len = name[at++];
        if (out) name[out++] = '.';
        for (uint32_t i = 0; i < len; i++) {
            uint8_t c = name[at++];
            if (!((lower(c) >= 'a' && lower(c) <= 'z') || (c >= '0' && c <= '9') ||
                  (c == '-' && i && i + 1 < len))) return 0;
            name[out++] = c;
        }
    }
    name[out] = 0;
    return 1;
}

static int owner_matches(struct awdl_service *s, uint32_t type, uint8_t *name, uint32_t n) {
    if (type == PTR) return n == sizeof(service) && equal(name, service, n);
    if (type == SRV) return s->ptr_ttl && instance(name, n, s);
    return s->srv_ttl && hostname(name, n) && equal(name, s->host, n - 1);
}

/* Make a pass per missing dependency so unusual record order is harmless.
 * Parse every record, including ones we ignore, before committing any state. */
static int scan(struct packet *p, struct awdl_service *s, uint32_t wanted, const uint8_t *source) {
    const uint8_t *d = p->data;
    uint32_t at = HEADER, answers = be16(d + 6), authority = be16(d + 8), extra = be16(d + 10);
    int changed = 0;
    for (uint32_t i = 0; i < be16(d + 4); i++) {
        if (!decode(p, &at, p->n) || p->n - at < 4) return -1;
        at += 4;
    }
    for (uint32_t i = 0; i < answers + authority + extra; i++) {
        uint32_t len = decode(p, &at, p->n);
        if (!len || p->n - at < 10) return -1;
        uint32_t type = be16(d + at), cls = be16(d + at + 2);
        uint32_t ttl = (be16(d + at + 4) << 16) | be16(d + at + 6);
        if (ttl & 0x80000000u) ttl = 0;  /* RFC 2181 section 8 */
        uint32_t size = be16(d + at + 8);
        at += 10;
        if (size > p->n - at) return -1;
        int match = type == wanted && (cls & 0x7FFFu) == 1 && (i < answers || i >= answers + authority) &&
                    owner_matches(s, wanted, p->name, len);
        uint32_t end = at + size;
        if (type == PTR || type == SRV) {
            uint32_t target = at + (type == SRV ? 6 : 0);
            len = decode(p, &target, end);
            if (!len || target != end) return -1;
        } else if (type == AAAA && size != 16) return -1;

        if (match && type == PTR && instance(p->name, len, s)) {
            if (!ttl) clear(s, sizeof(*s));
            else if (!s->ptr_ttl) {
                copy(s->instance, p->name + 1, p->name[0]);
                s->instance[p->name[0]] = 0;
                copy(s->source, source, 16);
            }
            s->ptr_ttl = ttl;
            changed = 1;
        } else if (match && type == SRV && len == 1 && ttl) {
            s->srv_ttl = 0;  /* root target: service unavailable */
            changed = 1;
        } else if (match && type == SRV && hostname(p->name, len)) {
            uint32_t port = be16(d + at + 4);
            int same = s->port == port && equal(s->host, p->name, len - 1);
            if (port && changed && ttl && s->srv_ttl && !same) return -1;
            if (port && (same || (ttl && (!s->srv_ttl || (cls & 0x8000u))))) {
                if (!same) {
                    s->aaaa_ttl = 0;
                    clear(s->host, sizeof(s->host));
                }
                copy(s->host, p->name, len - 1);
                s->port = (uint16_t)port;
                s->srv_ttl = ttl;
                changed = 1;
            }
        } else if (match && type == AAAA && same_ip(d + at, source)) {
            copy(s->address, source, 16);
            s->aaaa_ttl = ttl;
            changed = 1;
        }
        at = end;
    }
    return at == p->n ? changed : -1;
}

int awdl_mdns_receive(struct awdl_service *s, const uint8_t *data, uint32_t n, const uint8_t source[16]) {
    if (!s || !data || !source || n < HEADER || n > MAX_PACKET) return -1;
    if (source[0] != 0xFE || source[1] != 0x80) return 0;
    for (uint32_t i = 2; i < 8; i++) if (source[i]) return 0;
    if (s->ptr_ttl && !same_ip(source, s->source)) return 0;
    if ((be16(data + 2) & 0xF80Fu) != 0x8000u) return 0;  /* standard successful response */
    struct packet p;
    p.data = data;
    p.n = n;
    clear(p.labels, sizeof(p.labels));
    struct awdl_service next;
    copy(&next, s, sizeof(next));
    int ptr = scan(&p, &next, PTR, source);
    if (ptr < 0) return -1;
    awdl_mdns_age(&next, 0);
    int srv = next.ptr_ttl ? scan(&p, &next, SRV, source) : 0;
    if (srv < 0) return -1;
    awdl_mdns_age(&next, 0);
    int addr = next.srv_ttl ? scan(&p, &next, AAAA, source) : 0;
    if (addr < 0) return -1;
    awdl_mdns_age(&next, 0);
    copy(s, &next, sizeof(next));
    return (ptr || srv || addr) && s->aaaa_ttl;
}
