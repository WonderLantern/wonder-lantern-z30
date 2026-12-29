/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* IPv6 endpoint for one AWDL peer. No IPv4 socket, DNS server, gateway,
 * heap, packet forwarding or listeners. All protocol work runs on the worker. */
#include "awdl_link.h"
#include <string.h>

#define FIN 1u
#define SYN 2u
#define RST 4u
#define PSH 8u
#define ACK 16u
#ifdef WL_AWDL
#define MSS 384u    /* B31M v1: leave space for AWDL, IPv6 and TCP headers */
#else
#define MSS 896u    /* Generic 1 KiB transport */
#endif
#define TCP 6u
#define UDP 17u
#define ICMP6 58u
static const uint8_t mdns[16] = {0xff,2,0,0,0,0,0,0,0,0,0,0,0,0,0,0xfb};

static uint16_t get16(const uint8_t *p) {
    return (uint16_t)p[0] << 8 | p[1];
}
static uint32_t get32(const uint8_t *p) {
    return (uint32_t)get16(p) << 16 | get16(p + 2);
}
static void put16(uint8_t *p, uint16_t n) {
    p[0] = n >> 8;
    p[1] = n;
}
static void put32(uint8_t *p, uint32_t n) {
    put16(p, n >> 16);
    put16(p + 2, n);
}
static uint32_t now(struct awdl_link *s) {
    return s->io.now(s->io.device);
}

void awdl_init(struct awdl_link *s, const struct awdl_io *io, const uint8_t mac[6], const uint8_t seed[32]) {
    memset(s, 0, sizeof(*s));
    s->io = *io;
    memcpy(s->mac, mac, 6);
    s->local[0] = 0xfe;
    s->local[1] = 0x80;
    memcpy(s->local + 8, mac, 3);
    s->local[8] ^= 2;
    s->local[11] = 0xff;
    s->local[12] = 0xfe;
    memcpy(s->local + 13, mac + 3, 3);
    s->seq = get16(seed);
    s->mgmt = get16(seed + 8) & 4095;
    s->port = 49152 | get16(seed + 2);
    s->una = s->next = get32(seed + 4);
    s->mss = MSS;
    if ((mac[0] & 1) || !memcmp(mac, (uint8_t[6]){0}, 6)) s->failed = 1;
}

/* No extension headers are emitted. The upper-layer length fits in 16 bits. */
static uint16_t checksum(const uint8_t *ip) {
    uint32_t n = get16(ip + 4), sum = n + ip[6];
    for (uint32_t i = 8; i + 1 < 40 + n; i += 2) sum += get16(ip + i);
    if (n & 1) sum += (uint32_t)ip[39 + n] << 8;
    while (sum >> 16) sum = (sum & 65535) + (sum >> 16);
    return (uint16_t)~sum;
}

static int emit(struct awdl_link *s, uint32_t n) {
    if (!n || s->io.send(s->io.device, s->outgoing, n) != 1) {
        s->failed = 1;
        return 0;
    }
    ++s->seq;
    return 1;
}

static int send_ip(struct awdl_link *s, const uint8_t dst[16], uint8_t proto, uint16_t size) {
    uint8_t *p = s->ip;
    memset(p, 0, 40);
    p[0] = 0x60;
    put16(p + 4, size);
    p[6] = proto;
    p[7] = proto == TCP ? 64 : 255;
    memcpy(p + 8, s->local, 16);
    memcpy(p + 24, dst, 16);
    uint16_t sum = checksum(p);
    put16(p + 40 + (proto == TCP ? 16 : proto == UDP ? 6 : 2), proto == UDP && !sum ? 65535 : sum);
    uint8_t group[6] = {0x33, 0x33, dst[12], dst[13], dst[14], dst[15]};
    return emit(s, awdl_frame_encode(s->outgoing, sizeof(s->outgoing), s->mac,
                 dst[0] == 0xff ? group : s->peer.mac, s->seq, p, 40 + size));
}

static void query(struct awdl_link *s) {
    uint8_t *udp = s->ip + 40;
    uint32_t n = awdl_mdns_query(udp + 8, sizeof(s->ip) - 48, &s->service);
    if (!n) { s->failed = 1; return; }
    put16(udp, 5353);
    put16(udp + 2, 5353);
    put16(udp + 4, n + 8);
    put16(udp + 6, 0);
    send_ip(s, mdns, UDP, n + 8);
    s->queried = now(s);
}

/* Reply only to solicitations for our own address from the selected peer. */
static void neighbor(struct awdl_link *s, const uint8_t *ip, uint32_t n) {
    const uint8_t *ns = ip + 40;
    if (ip[7] != 255 || n < 24 || ns[0] != 135 || ns[1] || memcmp(ns + 8, s->local, 16)) return;
    uint8_t group[16] = {0xff,2,0,0,0,0,0,0,0,0,0,1,0xff,s->local[13],s->local[14],s->local[15]};
    if (memcmp(ip + 24, group, 16) && memcmp(ip + 24, s->local, 16)) return;
    for (uint32_t i = 24; i < n;) {
        if (i + 2 > n || !ns[i+1] || i + 8u * ns[i+1] > n) return;
        if (ns[i] == 1 && (ns[i+1] != 1 || memcmp(ns + i + 2, s->peer.mac, 6))) return;
        i += 8u * ns[i+1];
    }
    uint8_t *na = s->ip + 40;
    memset(na, 0, 32);
    na[0] = 136;
    na[4] = 0x60; /* solicited, override */
    memcpy(na + 8, s->local, 16);
    na[24] = 2;
    na[25] = 1;
    memcpy(na + 26, s->mac, 6);
    send_ip(s, ip + 8, ICMP6, 32);
}

static int segment(struct awdl_link *s, uint32_t seq, uint8_t flags, const uint8_t *data, uint16_t n) {
    uint8_t *p = s->ip + 40;
    uint32_t head = (flags & SYN) ? 24 : 20;
    memset(p, 0, head);
    put16(p, s->port);
    put16(p + 2, s->service.port);
    put32(p + 4, seq);
    put32(p + 8, s->ack);
    p[12] = head << 2;
    p[13] = flags;
    put16(p + 14, sizeof(s->queue) - s->received);
    if (flags & SYN) {
        p[20] = 2;
        p[21] = 4;
        put16(p + 22, MSS);
    }
    if (n) memcpy(p + head, data, n);
    return send_ip(s, s->remote, TCP, head + n);
}

static void input_tcp(struct awdl_link *s, const uint8_t *p, uint32_t n) {
    if (n < 20 || get16(p) != s->service.port || get16(p + 2) != s->port) return;
    uint32_t head = (p[12] >> 4) * 4u;
    if (head < 20 || head > n) return;
    uint32_t seq = get32(p + 4), ack = get32(p + 8);
    uint8_t flags = p[13];
    if (flags & RST) {
        if (s->connected ? seq == s->ack : ((flags & ACK) && ack == s->next)) s->failed = 1;
        return;
    }
    if (!(flags & ACK) || ack - s->una > s->next - s->una) return;
    if (!s->connected) {
        if (!(flags & SYN) || (flags & FIN) || ack != s->next || n != head) return;
        uint16_t mss = s->mss;
        for (uint32_t i = 20; i < head;) {
            if (!p[i]) break;
            if (p[i] == 1) { ++i; continue; }
            if (i + 2 > head || p[i+1] < 2 || i + p[i+1] > head) return;
            if (p[i] == 2) {
                if (p[i+1] != 4 || get16(p + i + 2) < 64) return;
                if (get16(p + i + 2) < mss) mss = get16(p + i + 2);
            }
            i += p[i+1];
        }
        s->mss = mss;
        s->ack = seq + 1;
        s->una = ack;
        s->window = get16(p + 14);
        s->connected = 1;
        segment(s, s->next, ACK, NULL, 0);
        return;
    }
    if (flags & SYN) {
        if (seq + 1 == s->ack) segment(s, s->next, ACK, NULL, 0);
        return;
    }
    /* Keep a cumulative ACK. Do not consume ACKs from out-of-window segments.
     * For overlap, append only the suffix we have not already delivered. */
    n -= head;
    uint32_t skip = s->ack - seq;
    if (skip <= n && !s->eof) {
        s->una = ack;
        s->window = get16(p + 14);
        if (n - skip <= sizeof(s->queue) - s->received) {
            memcpy(s->queue + s->received, p + head + skip, n - skip);
            s->received += n - skip;
            s->ack += n - skip;
            if (flags & FIN) { ++s->ack; s->eof = 1; }
        }
    }
    if (n || (flags & FIN) || skip > n) segment(s, s->next, ACK, NULL, 0);
}

/* Only follow peers heard on the current radio channel. Ignore other profiles
 * before taking a slot. A silent/non-AirDrop peer cannot monopolize discovery. */
static void action(struct awdl_link *s, uint32_t n, uint32_t t) {
    struct awdl_peer p;
    if (!awdl_action_decode(&p, s->incoming, n) || p.period_tu != 16 ||
        p.presence_mode != 4 || p.distance >= 10 || !memcmp(p.mac, s->mac, 6) ||
        !memcmp(p.master, s->mac, 6)) return;
    if (s->paired && memcmp(p.mac, s->peer.mac, 6)) {
        if (s->resolved || t - s->selected < 1500) return;
        s->paired = 0;
    }
    if (!s->paired) {
        memset(&s->service, 0, sizeof(s->service));
        s->queried = t - 500;
        s->advertised = t - 110;
        s->selected = s->aged = t;
        s->paired = 1;
    }
    s->synced = t;
    s->peer = p;
}

static void input(struct awdl_link *s, uint32_t n, uint32_t t) {
    struct awdl_frame f;
    if (s->incoming[0] == 0xd0) { action(s, n, t); return; }
    if (!s->paired || !awdl_frame_decode(&f, s->incoming, n) || memcmp(f.src, s->peer.mac, 6)) return;
    const uint8_t *ip = f.ip, *dst = ip + 24, *body = ip + 40;
    uint8_t group[6] = {0x33, 0x33, dst[12], dst[13], dst[14], dst[15]};
    if (memcmp(f.dst, dst[0] == 0xff ? group : s->mac, 6) ||
        (dst[0] != 0xff && memcmp(dst, s->local, 16)) ||
        ip[8] != 0xfe || ip[9] != 0x80 || !memcmp(ip + 8, s->local, 16) ||
        (s->resolved && memcmp(ip + 8, s->remote, 16)) || checksum(ip)) return;
    n = f.len - 40;
    if (ip[6] == ICMP6) {
        neighbor(s, ip, n);
    } else if (ip[6] == TCP && s->resolved && (s->connected || s->una != s->next) && dst[0] != 0xff) {
        input_tcp(s, body, n);
    } else if (!s->resolved && ip[6] == UDP && ip[7] == 255 && n >= 20 &&
               (dst[0] != 0xff || !memcmp(dst, mdns, 16)) && get16(body) == 5353 &&
               get16(body + 2) == 5353 && get16(body + 4) == n && get16(body + 6)) {
        int complete = awdl_mdns_receive(&s->service, body + 8, n - 8, ip + 8);
        if (complete == 1 && !memcmp(s->service.address, ip + 8, 16)) {
            memcpy(s->remote, s->service.address, 16);
            s->resolved = 1;
        }
    }
}

/* EAWs are 4 x 16 TU. The sender stays on 149 and waits for the peer to
 * return. For the common 16-entry profile multicast uses slot 0 or 10.
 * See the AWDL timing discussion in arXiv:1808.03156 and owl/src/schedule.c.
 * Legacy channel maps can name channel centres instead of primary channels. */
static int available(const struct awdl_link *s, uint32_t t, int multicast) {
    const struct awdl_peer *p = &s->peer;
    if (!p->channel_count) return 1;
    uint32_t age = t - s->synced;
    if (age >= 1500) return 0;
    uint32_t delay = p->phy_us - p->target_us;
    uint32_t tu = 64u - p->down_tu + ((age * 1000 + (delay < 65536 ? delay : 0)) >> 10);
    uint32_t slot = (p->aw_seq / 4 + tu / 64) % 16;
    if (multicast && slot != 0 && slot != 10) return 0;
    uint8_t channel = p->channels[slot % p->channel_count];
    return channel == 149 || (p->encoding == 1 && channel == 151);
}

static void tick(struct awdl_link *s) {
    int got = s->io.receive(s->io.device, s->incoming, sizeof(s->incoming));
    uint32_t t = now(s);
    if (got < 0 || (uint32_t)got > sizeof(s->incoming)) { s->failed = 1; return; }
    if (!s->resolved && s->paired && t - s->aged >= 1000) {
        uint32_t elapsed = (t - s->aged) / 1000;
        s->aged += elapsed * 1000;
        awdl_mdns_age(&s->service, elapsed);
    }
    if (got) input(s, (uint32_t)got, t);
    /* Reacquire timing from a fresh peer management frame before extrapolating
     * past a sync interval. A stalled clock must never produce bogus counters. */
    uint32_t age = t - s->synced;
    if (s->paired && age < 1500 && t - s->advertised >= 110 && !s->failed) {
        uint16_t data_seq = s->seq;
        s->seq = s->mgmt;
        if (emit(s, awdl_psf_encode(s->outgoing, sizeof(s->outgoing), s->mac, s->seq, &s->peer, age * 1000)))
            emit(s, awdl_action_encode(s->outgoing, sizeof(s->outgoing), s->mac, s->seq, &s->peer, age * 1000));
        s->mgmt = s->seq;
        s->seq = data_seq;
        s->advertised = t;
    }
    if (!s->failed && s->paired && !s->resolved && age < 1500 && t - s->queried >= 250 &&
        available(s, t, 1)) query(s);
    if (!got && !s->failed) s->io.idle(s->io.device);
}

int awdl_find(struct awdl_link *s, uint32_t timeout) {
    uint32_t start = now(s);
    while (!s->failed && !s->resolved && now(s) - start < timeout) tick(s);
    return s->resolved && !s->failed;
}

int awdl_connect(struct awdl_link *s) {
    if (s->failed || !s->resolved || s->connected) return 0;
    uint32_t seq = s->next;
    for (uint32_t i = 0; i < 5 && !s->failed; ++i) {
        uint32_t wait = now(s);
        while (!s->failed && !s->connected && !available(s, now(s), 0) && now(s) - wait < 2000) tick(s);
        if (s->connected) return !s->failed;
        if (s->failed || !available(s, now(s), 0)) break;
        s->next = seq + 1;
        if (i) ++s->retries;
        if (!segment(s, seq, SYN, NULL, 0)) break;
        uint32_t start = now(s);
        while (!s->failed && !s->connected && now(s) - start < (400u << i)) tick(s);
        if (s->connected) return !s->failed;
    }
    s->failed = 1;
    return 0;
}

/* The caller (TLS) keeps the record alive until the cumulative ACK. Four
 * segments maximum in flight. Re-send unacknowledged bytes on timeout. */
int awdl_write(struct awdl_link *s, const uint8_t *data, size_t n) {
    if (!s->connected || s->failed || s->eof || n > 65535 || s->next != s->una) return -1;
    uint32_t base = s->next, timer = now(s), last = base, attempts = 0;
    while (!s->failed && s->una - base < n) {
        if (s->eof) return -1;
        if (last != s->una) {
            attempts = 0;
            timer = now(s);
            last = s->una;
        }
        uint32_t pending = s->next - s->una;
        if (!available(s, now(s), 0)) {
            if (now(s) - timer > 3000) { s->failed = 1; break; }
            tick(s);
            continue;
        }
        if (now(s) - timer >= (300u << (attempts > 2 ? 2 : attempts))) {
            if (++attempts > 8) { s->failed = 1; break; }
            ++s->retries;
            /* With a closed window probe a single byte, even if no data was sent. */
            uint32_t remaining = !s->window || !pending ? 1 : pending < s->window ? pending : s->window;
            if (!pending) ++s->next;
            for (uint32_t seq = last; remaining && available(s, now(s), 0);) {
                uint32_t take = remaining < s->mss ? remaining : s->mss;
                if (!segment(s, seq, ACK | PSH, data + (seq - base), take)) return -1;
                remaining -= take;
                seq += take;
            }
            timer = now(s);
        } else if (pending < s->window && pending < 4u * s->mss && s->next - base < n) {
            uint32_t take = s->window - pending;
            if (take > s->mss) take = s->mss;
            if (take > 4u * s->mss - pending) take = 4u * s->mss - pending;
            if (take > n - (s->next - base)) take = n - (s->next - base);
            uint32_t seq = s->next;
            s->next += take;
            if (!segment(s, seq, ACK | PSH, data + (seq - base), take)) break;
            continue;
        }
        tick(s);
    }
    return s->failed ? -1 : (int)n;
}

int awdl_read(struct awdl_link *s, uint8_t *out, size_t n, uint32_t timeout) {
    if (!s->connected || s->failed || !n) return -1;
    uint32_t start = now(s);
    while (!s->received && !s->failed && !s->eof && now(s) - start < timeout) tick(s);
    if (!s->received || s->failed) return -1;
    if (n > s->received - s->used) n = s->received - s->used;
    memcpy(out, s->queue + s->used, n);
    s->used += n;
    if (s->used == s->received) {
        int reopen = sizeof(s->queue) - s->received < 2u * MSS;
        s->received = s->used = 0;
        if (reopen && !s->eof && !segment(s, s->next, ACK, NULL, 0)) return -1;
    }
    return (int)n;
}

void awdl_close(struct awdl_link *s) {
    if (s->connected && !s->failed) segment(s, s->next, FIN | ACK, NULL, 0);
    s->connected = 0;
}
