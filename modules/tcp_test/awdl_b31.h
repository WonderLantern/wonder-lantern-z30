/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */

/* Z30 C1.20 main-core side of the single-owner B31M v1 transport described in
 * B3_1_CR4_CAVE_AND_BRIDGE_DESIGN. Requires an already running radio worker.
 * No loader, code patching, general command interface or v3 layout guesses.
 * Included by tcp_test.c to share the camera clock and cache primitives. */
#ifndef WL_AWDL_B31_H
#define WL_AWDL_B31_H
#include "awdl_link.h"
#include "awdl_b31_abi.h"

struct b31 {
    volatile struct b31_box *box;
    uint32_t seq;
    int unusable;
};

static int b31_valid(volatile struct b31_box *box) {
    CACHE_DISCARD((void *)box, 64);
    __asm__ volatile("dmb sy" ::: "memory");
    return box->h.magic == 0x4d313342 && box->h.abi == 0x10000;
}

static int b31_ready(volatile struct b31_box *box) {
    return b31_valid(box) && box->h.state == 1 && box->h.request == box->h.done;
}

static int b31_frame(struct b31 *b, uint8_t *rx, const uint8_t *tx, uint32_t n) {
    volatile struct b31_box *box = b->box;
    if (b->unusable || !b31_ready(box) || box->h.request != b->seq) return -1;
    if (tx) {
        if (n < 24 || n > 504) return -1;
        for (uint32_t i = 0; i < n; ++i) box->payload[i] = tx[i];
        CACHE_CLEAN((void *)box->payload, (n + 63) & ~63u);
    }
    box->h.cmd = tx ? 2 : 1;
    box->h.arg_len = tx ? n : 0;
    if (!++b->seq) ++b->seq;
    __asm__ volatile("dmb sy" ::: "memory");
    box->h.request = b->seq;
    CACHE_CLEAN((void *)box, 64);
    /* A timeout leaves ownership unknown. Never reissue a request in this
     * session after a transport error, even when it was just an RX poll. */
    b->unusable = 1;
    for (uint32_t i = 0; i < 200; ++i) {
        if (!b31_valid(box) || box->h.request != b->seq || box->h.state > 2 || !box->h.state) return -1;
        if (box->h.done == b->seq && box->h.state == 1) {
            uint32_t got = box->h.out_len;
            if (box->h.result < 0 || (tx ? box->h.result != 1 || got != n : got > 504 || got > n)) return -1;
            if (!tx && got) {
                CACHE_DISCARD((void *)box->payload, (got + 63) & ~63u);
                for (uint32_t j = 0; j < got; ++j) rx[j] = box->payload[j];
            }
            b->unusable = 0;
            return tx ? 1 : (int)got;
        }
        SLEEP_MS(1u);
    }
    return -1;
}

static int b31_receive(void *d, uint8_t *rx, uint32_t cap) {
    return b31_frame(d, rx, NULL, cap);
}

static int b31_send(void *d, const uint8_t *tx, uint32_t n) {
    return b31_frame(d, NULL, tx, n);
}

static uint32_t b31_now(void *d) {
    (void)d;
    return MS_CLOCK;
}

static void b31_idle(void *d) {
    (void)d;
    SLEEP_MS(2u);
}

static int b31_open(struct b31 *b, struct awdl_io *io) {
    volatile struct b31_box *box = (volatile struct b31_box *)0xC1210400u;
    if (!b31_ready(box)) return 0;
    uint32_t tick = box->h.heartbeat, seq = box->h.request;
    for (uint32_t i = 0; i < 20; ++i) {
        SLEEP_MS(5u);
        if (!b31_ready(box) || box->h.request != seq) return 0;
        if (tick != box->h.heartbeat) {
            *b = (struct b31){box, seq, 0};
            *io = (struct awdl_io){b, b31_receive, b31_send, b31_now, b31_idle};
            return 1;
        }
    }
    return 0;
}
#endif
