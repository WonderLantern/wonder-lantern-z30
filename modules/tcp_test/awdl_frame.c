/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AirDrop link framing, in memory only. D36 reports D16 §1 and D25 §1 give the
 * 42-byte QoS prefix and single-stream MIF profile. Timing and field layouts:
 * https://arxiv.org/abs/1808.03156 (sections 5 and 6)
 * https://github.com/seemoo-lab/owl/blob/master/src/frame.h
 * https://github.com/t4t5/owly/blob/main/docs/SPEC.md (section 3). */
#include "awdl_frame.h"

static const uint8_t bssid[6] = {0, 0x25, 0, 0xff, 0x94, 0x73};
static const uint8_t broadcast[6] = {255, 255, 255, 255, 255, 255};
static const uint8_t vendor[6] = {0x7f, 0, 0x17, 0xf2, 8, 0x10};
static const uint8_t snap[10] = {0xaa, 0xaa, 3, 0, 0x17, 0xf2, 8, 0, 3, 4};

/* TLVs are byte packed. Even the 32-bit timestamps may be unaligned in a receive slot. */
static uint16_t le16(const uint8_t *p) {
    return p[0] | (uint16_t)p[1] << 8;
}

static uint32_t le32(const uint8_t *p) {
    return le16(p) | (uint32_t)le16(p + 2) << 16;
}

static void put16(uint8_t *p, uint16_t n) {
    p[0] = (uint8_t)n;
    p[1] = (uint8_t)(n >> 8);
}

static void put32(uint8_t *p, uint32_t n) {
    put16(p, (uint16_t)n);
    put16(p + 2, (uint16_t)(n >> 16));
}

static void copy(uint8_t *out, const uint8_t *p, uint32_t n) {
    for (uint32_t i = 0; i < n; ++i) out[i] = p[i];
}

static int same(const uint8_t *a, const uint8_t *b, uint32_t n) {
    for (uint32_t i = 0; i < n; ++i) if (a[i] != b[i]) return 0;
    return 1;
}

static int unicast(const uint8_t *mac) {
    return mac && !(mac[0] & 1u) && (le32(mac) || le16(mac + 4));
}

static int valid_header(const uint8_t *p) {
    /* No distribution system, fragmentation or protected body. Retry is allowed. */
    return !(p[1] & 0x47u) && !(p[22] & 15u) && unicast(p + 10) && same(p + 16, bssid, 6);
}

static void mac_header(uint8_t *p, uint8_t kind, const uint8_t *src, const uint8_t *dst, uint16_t seq) {
    put32(p, kind);
    copy(p + 4, dst, 6);
    copy(p + 10, src, 6);
    copy(p + 16, bssid, 6);
    put16(p + 22, (uint16_t)(seq << 4));
}

static int ipv6(const uint8_t *ip, uint32_t n) {
    return ip && n >= 40 && ip[0] >> 4 == 6 && n == 40u + ((uint32_t)ip[4] << 8) + ip[5];
}

int awdl_frame_decode(struct awdl_frame *f, const uint8_t *data, uint32_t n) {
    if (!data || !f || n < 80 || !valid_header(data)) return 0;
    uint32_t h = 24;
    if (data[0] == 0x88) {
        if (data[24] & 0x80u) return 0;  /* A-MSDU has multiple bodies */
        h += (data[1] & 0x80u) ? 6 : 2; /* optional HT Control */
    } else if (data[0] != 8) return 0;
    const uint8_t *p = data + h;
    if (!same(p, snap, sizeof(snap)) || p[12] || p[13] || p[14] != 0x86 || p[15] != 0xdd) return 0;
    if (!ipv6(p + 16, n - h - 16)) return 0;
    copy(f->src, data + 10, 6);
    copy(f->dst, data + 4, 6);
    f->ip = p + 16;
    f->len = n - h - 16;
    return 1;
}

uint32_t awdl_frame_encode(uint8_t *out, uint32_t cap, const uint8_t src[6], const uint8_t dst[6],
                           uint16_t seq, const uint8_t *ip, uint32_t len) {
    if (!out || !unicast(src) || !dst || cap < AWDL_DATA_HEADER || len > cap - AWDL_DATA_HEADER ||
        !ipv6(ip, len)) return 0;
    mac_header(out, 0x88, src, dst, seq);
    put16(out + 24, 0);                 /* TID 0, normal ACK */
    copy(out + 26, snap, sizeof(snap));
    put16(out + 36, seq);
    put32(out + 38, 0xdd860000u);       /* pad, big-endian IPv6 EtherType */
    if (ip != out + AWDL_DATA_HEADER) copy(out + AWDL_DATA_HEADER, ip, len);
    return AWDL_DATA_HEADER + len;
}

/* A second, standalone channel list takes precedence over the one embedded in SYNC.
 * Keep legacy channel numbers as received (e.g. 151 is not a primary channel). */
static int channels(struct awdl_peer *p, const uint8_t *v, uint32_t n) {
    if (n < 6 || v[0] >= 16 || (v[1] != 0 && v[1] != 1 && v[1] != 3)) return 0;
    uint32_t count = v[0] + 1u, stride = v[1] ? 2u : 1u;
    if (n < 6 + count * stride) return 0;
    p->channel_count = (uint8_t)count;
    p->encoding = v[1];
    v += 6;
    for (uint32_t i = 0; i < count; ++i, v += stride) {
        p->channels[i] = v[p->encoding == 1];
        p->channel_flags[i] = p->encoding ? v[p->encoding == 3] : 0;
    }
    return 1;
}

int awdl_action_decode(struct awdl_peer *peer, const uint8_t *data, uint32_t n) {
    if (!data || !peer || n < 40 || data[0] != 0xd0 || !valid_header(data) ||
        !same(data + 24, vendor, 6) || (data[30] != 0 && data[30] != 3)) return 0;
    struct awdl_peer p;
    for (uint32_t i = 0; i < sizeof(p); ++i) ((uint8_t *)&p)[i] = 0;
    copy(p.mac, data + 10, 6);
    p.subtype = data[30];
    p.phy_us = le32(data + 32);
    p.target_us = le32(data + 36);
    const uint8_t *sync = 0, *legacy = 0, *election = 0;
    uint32_t sync_size = 0, at = 40;
    while (n - at >= 3) {
        uint8_t type = data[at];
        uint32_t size = le16(data + at + 1);
        at += 3;
        if (size > n - at) return 0;
        const uint8_t *v = data + at;
        if (type == 4) {
            if (sync || size < 31) return 0;
            sync = v;
            sync_size = size;
        } else if (type == 5) {
            if (legacy || size < 19) return 0;
            legacy = v;
        } else if (type == 0x12) {
            if (p.channel_count || !channels(&p, v, size)) return 0;
        } else if (type == 0x15) {
            if (size < 2) return 0;
            p.version = v[0];
            p.device_class = v[1];
        } else if (type == 0x18) {
            if (election || size < 40) return 0;
            election = v;
        }
        at += size;
    }
    while (at < n) if (data[at++]) return 0;   /* only zero padding may follow the last TLV */
    if (!sync) return 0;
    p.next_channel = sync[0];
    p.down_tu = le16(sync + 1);
    p.master_channel = sync[3];
    p.period_tu = le16(sync + 5);
    p.remaining_tu = le16(sync + 15);
    p.presence_mode = sync[27];
    p.aw_seq = le16(sync + 29);
    if (!p.period_tu || !p.presence_mode || p.down_tu > p.period_tu * p.presence_mode) return 0;
    if (!p.channel_count && sync_size > 33 && !channels(&p, sync + 33, sync_size - 33)) return 0;
    if (election) {
        copy(p.master, election, 6);
        p.master_counter = le32(election + 12);
        p.distance = le32(election + 16);
        p.master_metric = le32(election + 20);
    } else if (legacy) {
        copy(p.master, legacy + 5, 6);
        p.distance = legacy[3];
        p.master_metric = le32(legacy + 11);
    } else {
        copy(p.master, sync + 21, 6);
    }
    if (!unicast(p.master)) return 0;
    copy((uint8_t *)peer, (const uint8_t *)&p, sizeof(p));
    return 1;
}

static uint8_t *tlv(uint8_t **at, uint8_t type, uint8_t size) {
    uint8_t *p = *at;
    p[0] = type;
    put16(p + 1, size);
    *at = p + 3 + size;
    return p + 3;
}

static uint32_t advertise(uint8_t *out, uint32_t cap, const uint8_t *src, uint16_t seq,
                          const struct awdl_peer *peer, uint32_t elapsed_us, int mif) {
    if (!out || !unicast(src) || !peer || !unicast(peer->mac) || !unicast(peer->master) ||
        same(src, peer->mac, 6) || same(src, peer->master, 6) || peer->distance >= 10 ||
        peer->period_tu != 16 || peer->presence_mode != 4 || peer->down_tu > 64 ||
        elapsed_us >= 96u * 16u * 1024u) return 0;
    /* Only name a complete path in Sync Tree when directly following the master. */
    int direct = same(peer->mac, peer->master, 6);
    uint32_t size = 273u + (mif ? 10u : 0u) + (direct ? 15u : 0u);
    if (cap < size) return 0;
    /* The down-counter counts to a four-AW boundary. A TU is 1024 us. */
    uint32_t delay = peer->phy_us - peer->target_us;
    uint32_t tu = 64u - peer->down_tu + ((elapsed_us + (delay < 65536u ? delay : 0u)) >> 10);
    uint16_t aw = (uint16_t)((peer->aw_seq & 0xfffcu) + tu / 16u);
    uint32_t phase = tu % 64u;
    for (uint32_t i = 0; i < size; ++i) out[i] = 0;
    mac_header(out, 0xd0, src, broadcast, seq);
    copy(out + 24, vendor, 6);
    out[30] = mif ? 3 : 0;
    put32(out + 32, peer->phy_us + elapsed_us);
    put32(out + 36, peer->phy_us + elapsed_us);
    uint8_t *at = out + 40;
    uint8_t *s = tlv(&at, 4, 73);
    s[0] = 149;
    put16(s + 1, (uint16_t)(64u - phase));
    s[3] = peer->master_channel;
    put16(s + 5, 16);
    put16(s + 7, 110);
    put16(s + 9, 0x1800);
    put16(s + 11, 16);
    put16(s + 13, 16);
    if (phase < 16) put16(s + 15, (uint16_t)(16 - phase));
    put32(s + 17, 0x03030303u);
    copy(s + 21, peer->master, 6);
    s[27] = 4;
    put16(s + 29, aw);
    put16(s + 31, aw);
    /* 16 slots, opclass encoding, four AWs each, all on this radio's fixed channel. */
    put32(s + 33, 0x0300030fu);
    put16(s + 37, 0xffff);
    for (unsigned i = 0; i < 16; ++i) put16(s + 39 + i * 2, 0x8095);
    uint8_t *v = tlv(&at, 5, 21);
    v[3] = (uint8_t)(peer->distance + 1);
    copy(v + 5, peer->master, 6);
    put32(v + 11, peer->master_metric);
    /* Low follower metric, no election or locally generated master counter. */
    put32(v + 15, 1);
    tlv(&at, 6, 9);
    v = tlv(&at, 7, 8);
    put32(v + 2, 0xff1b11ceu);
    v = tlv(&at, 12, 15);
    put16(v, 0x8f24);
    v[2] = 'C';
    v[3] = 'N';
    v[5] = 4;
    copy(v + 7, src, 6);
    if (mif) copy(tlv(&at, 16, 7), (const uint8_t *)"\003\003z30\300\014", 7);
    copy(tlv(&at, 18, 41), s + 33, 38);
    if (direct) {
        v = tlv(&at, 20, 12);
        copy(v, src, 6);
        copy(v + 6, peer->master, 6);
    }
    put16(tlv(&at, 21, 2), 0x0134);
    v = tlv(&at, 24, 40);
    copy(v, peer->master, 6);
    copy(v + 6, peer->mac, 6);
    put32(v + 12, peer->master_counter);
    put32(v + 16, peer->distance + 1);
    put32(v + 20, peer->master_metric);
    put32(v + 24, 1);
    return size;
}

uint32_t awdl_action_encode(uint8_t *out, uint32_t cap, const uint8_t src[6], uint16_t seq,
                            const struct awdl_peer *peer, uint32_t elapsed_us) {
    return advertise(out, cap, src, seq, peer, elapsed_us, 1);
}

uint32_t awdl_psf_encode(uint8_t *out, uint32_t cap, const uint8_t src[6], uint16_t seq,
                         const struct awdl_peer *peer, uint32_t elapsed_us) {
    return advertise(out, cap, src, seq, peer, elapsed_us, 0);
}
