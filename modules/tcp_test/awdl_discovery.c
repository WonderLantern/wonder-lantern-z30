/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* In-memory receive statistics. No transport, callbacks, persistence or transmission. */
#include "awdl_discovery.h"
#include "awdl_frame.h"

static void wipe(void *ptr, uint32_t size) {
    volatile uint8_t *p = ptr;
    while (size--) *p++ = 0;
}

void awdl_discovery_clear(struct awdl_discovery *d) {
    if (d) wipe(d, sizeof(*d));
}

static int same(const uint8_t *a, const uint8_t *b, uint32_t n) {
    while (n--) if (*a++ != *b++) return 0;
    return 1;
}

/* Only a fresh sync frame keeps a node active. Data traffic cannot extend it. */
static void expire(struct awdl_discovery *d, uint32_t now) {
    for (uint32_t i = 0; i < AWDL_DISCOVERY_SLOTS; i++) {
        struct awdl_observation *o = &d->slots[i];
        if (!o->active) continue;
        if (now - o->synced_ms >= AWDL_DISCOVERY_SYNC_MS) {
            wipe(o, sizeof(*o));
        } else if (o->service.ptr_ttl && now - o->aged_ms >= 1000u) {
            uint32_t elapsed = (now - o->aged_ms) / 1000u;
            o->aged_ms += 1000u * elapsed;
            awdl_mdns_age(&o->service, elapsed);
        }
    }
}

void awdl_discovery_counts(struct awdl_discovery *d, uint32_t now_ms, struct awdl_counts *out) {
    if (!out) return;
    out->frames = out->nodes = out->services = 0;
    if (!d) return;
    expire(d, now_ms);
    out->frames = d->frames;
    for (uint32_t i = 0; i < AWDL_DISCOVERY_SLOTS; i++) {
        const struct awdl_observation *o = &d->slots[i];
        if (!o->active) continue;
        out->nodes++;
        const struct awdl_service *s = &o->service;
        if (s->ptr_ttl && s->srv_ttl && s->aaaa_ttl && s->port && same(s->address, s->source, 16))
            out->services++;
    }
}

static int sync_frame(struct awdl_discovery *d, const uint8_t *frame, uint32_t len, uint32_t now) {
    static const uint8_t broadcast[6] = {255,255,255,255,255,255};
    struct awdl_peer peer;
    if (!awdl_action_decode(&peer, frame, len)) return -1;
    if (!same(frame + 4, broadcast, 6) || peer.period_tu != 16 || peer.presence_mode != 4 || peer.distance >= 10)
        return 0;
    struct awdl_observation *empty = 0;
    for (uint32_t i = 0; i < AWDL_DISCOVERY_SLOTS; i++) {
        struct awdl_observation *o = &d->slots[i];
        if (!o->active) empty = o;
        else if (same(o->mac, peer.mac, 6)) {
            o->synced_ms = now;
            return 1;
        }
    }
    if (!empty) return 0;  /* keep the current observations until they expire */
    for (uint32_t i = 0; i < 6; i++) empty->mac[i] = peer.mac[i];
    empty->synced_ms = now;
    empty->active = 1;
    return 1;
}

static uint32_t be16(const uint8_t *p) {
    return (uint32_t)p[0] << 8 | p[1];
}

static int udp_checksum(const uint8_t *ip, uint32_t length) {
    /* IPv6 pseudo-header plus the complete UDP datagram, including its check word. */
    uint32_t sum = 17 + length;
    for (uint32_t i = 8; i + 1 < 40 + length; i += 2) sum += be16(ip + i);
    if (length & 1) sum += (uint32_t)ip[39 + length] << 8;
    while (sum >> 16) sum = (sum & 0xFFFFu) + (sum >> 16);
    return sum == 0xFFFFu;
}

int awdl_discovery_receive(struct awdl_discovery *d, const uint8_t *frame, uint32_t len, uint32_t now_ms) {
    static const uint8_t group[16] = {0xFF,2,0,0,0,0,0,0,0,0,0,0,0,0,0,0xFB};
    static const uint8_t multicast[6] = {0x33,0x33,0,0,0,0xFB};
    static const uint8_t local[8] = {0xFE,0x80};
    if (!d || !frame || !len) return -1;
    expire(d, now_ms);
    if (d->frames != UINT32_MAX) d->frames++;
    if (len > 2346u) return -1;  /* no aggregation or jumbo frames in this transport */
    if (frame[0] == 0xD0) return sync_frame(d, frame, len, now_ms);
    if (frame[0] != 0x88 && frame[0] != 8) return 0;
    struct awdl_frame f;
    if (!awdl_frame_decode(&f, frame, len)) return -1;
    const uint8_t *ip = f.ip, *src = ip + 8, *udp = ip + 40;
    if (ip[6] != 17 || ip[7] != 255 || !same(src, local, 8) ||
        !same(ip + 24, group, 16) || !same(f.dst, multicast, 6)) return 0;
    uint32_t n = f.len - 40;
    if (n < 8 || be16(udp + 4) != n) return -1;
    if (be16(udp) != 5353 || be16(udp + 2) != 5353) return 0;
    if (n < 20 || !be16(udp + 6) || !udp_checksum(ip, n)) return -1;
    if ((be16(udp + 10) & 0xF80Fu) != 0x8000u) return 0;

    /* Require a prior sync from this MAC. Never assemble a service across
     * radios or count one link-local endpoint twice in the same interval. */
    struct awdl_observation *sender = 0;
    for (uint32_t i = 0; i < AWDL_DISCOVERY_SLOTS; i++) {
        struct awdl_observation *o = &d->slots[i];
        if (!o->active) continue;
        int matches = same(f.src, o->mac, 6);
        if (o->service.ptr_ttl && matches != same(src, o->service.source, 16)) return 0;
        if (matches) sender = o;
    }
    if (!sender) return 0;
    if (!sender->service.ptr_ttl) sender->aged_ms = now_ms;
    return awdl_mdns_receive(&sender->service, udp + 8, n - 8, src) < 0 ? -1 : 1;
}
