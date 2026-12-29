/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* B31M v1 camera-side AWDL service. The caller supplies all driver operations. */
#include "awdl_worker.h"

static int same(const uint8_t *a, const uint8_t *b, unsigned n) {
    while (n--) if (*a++ != *b++) return 0;
    return 1;
}

/* Restrict management traffic to the exact follower TLV sequence from awdl_frame.c. */
static int follower(const uint8_t *p, unsigned n) {
    static const uint8_t fields[] = {4,73,5,21,6,9,7,8,12,15,16,7,18,41,20,12,21,2,24,40};
    if (n < 273 || !same(p+4, (const uint8_t *)"\xff\xff\xff\xff\xff\xff", 6) ||
        !same(p+24, (const uint8_t *)"\x7f\0\x17\xf2\x08\x10", 6) ||
        (p[30] != 0 && p[30] != 3) || p[31] || p[43] != 149) return 0;
    unsigned at = 40;
    for (unsigned i = 0; i < sizeof(fields); i += 2) {
        if (fields[i] == 16 && !p[30]) continue;
        if (fields[i] == 20 && n - at == 48) continue;
        unsigned next = at + 3 + fields[i+1];
        if (next > n || p[at] != fields[i] || p[at+1] != fields[i+1] || p[at+2]) return 0;
        at = next;
    }
    return at == n;
}

/* Keep validation out of the large stack frame to avoid Thumb-1 long branches. */
static __attribute__((noinline)) int permitted(const uint8_t *p, unsigned n) {
    static const uint8_t camera[] = {2,0x5a,0x33,0x30,1,1,0,0x25,0,0xff,0x94,0x73};
    static const uint8_t snap[] = {0,0,0xaa,0xaa,3,0,0x17,0xf2,8,0,3,4};
    static const uint8_t local[] = {0xfe,0x80,0,0,0,0,0,0,0,0x5a,0x33,0xff,0xfe,0x30,1,1};
    static const uint8_t ipv6[] = {0,0,0x86,0xdd,0x60,0,0,0};
    static const uint8_t mdns[] = {0xff,2,0,0,0,0,0,0,0,0,0,0,0,0,0,0xfb,0x14,0xe9,0x14,0xe9};
    if (p[1] || p[2] || p[3] || (p[22] & 15) || !same(p+10, camera, sizeof(camera))) return 0;
    if (p[0] == 0xd0) return follower(p, n);
    if (p[0] != 0x88 || n < 90 || !same(p+24, snap, sizeof(snap)) ||
        !same(p+38, ipv6, sizeof(ipv6)) ||
        n != 82u + p[46]*256u + p[47] || !same(p+50, local, 16)) return 0;
    if (p[48] == 17) return same(p+66, mdns, sizeof(mdns)) &&
        same(p+4, (const uint8_t *)"\x33\x33\0\0\0\xfb", 6);
    if (p[4] & 1 || !same(p+66, local, 8)) return 0;
    if (p[48] == 58) return n == 114 && p[82] == 136 && same(p+90, local, 16);
    return p[48] == 6 && n >= 102 && p[82] >= 192 && p[94] >= 80 && 82u + (p[94] >> 4)*4u <= n;
}

static int valid(volatile struct b31_header *h) {
    return h->magic == 0x4d313342 && h->abi == 0x10000;
}

int awdl_worker_poll(volatile struct b31_box *box, const struct awdl_worker_io *io) {
    if (!box || !io || !io->sync || !io->receive || !io->send) return -1;
    volatile struct b31_header *h = &box->h;
    if (!valid(h)) return -1;
    if (h->state != 1) return 0;
    ++h->heartbeat;
    uint32_t req = h->request, done = h->done;
    if (req == done) {
        io->sync(io->ctx);
        return 0;
    }
    h->state = 2;
    io->sync(io->ctx);
    uint32_t cmd = h->cmd, n = h->arg_len, out = 0;
    int result = -1;
    uint8_t buf[504];
    if (req == (done == UINT32_MAX ? 1 : done + 1)) {
        if (cmd == 1 && !n) {
            int got = io->receive(io->ctx, buf, sizeof(buf));
            if (got >= 0 && (unsigned)got <= sizeof(buf)) {
                result = 0;
                out = (unsigned)got;
            }
        } else if (cmd == 2 && n >= 24 && n <= sizeof(buf)) {
            for (unsigned i = 0; i < n; ++i) buf[i] = box->payload[i];
            if (permitted(buf, n) && io->send(io->ctx, buf, n) == 1) {
                result = 1;
                out = n;
            }
        }
    }
    if (!valid(h) || h->state != 2 || h->request != req || h->done != done) return -1;
    if (cmd == 1) for (unsigned i = 0; i < out; ++i) box->payload[i] = buf[i];
    h->out_len = out;
    h->result = result;
    io->sync(io->ctx);
    h->done = req;
    io->sync(io->ctx);
    h->state = 1;
    io->sync(io->ctx);
    return 1;
}
