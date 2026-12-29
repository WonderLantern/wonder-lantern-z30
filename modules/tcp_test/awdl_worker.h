/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#ifndef WL_AWDL_WORKER_H
#define WL_AWDL_WORKER_H
#include "awdl_b31_abi.h"

/* The adapter owns an aligned, uncached mailbox with one producer and one
 * non-reentrant poller. sync must order reads and drain pending writes on
 * the actual platform. No callback retains its buffer after returning. */
struct awdl_worker_io {
    void *ctx;
    void (*sync)(void *);
    int (*receive)(void *, uint8_t *, uint32_t capacity); /* bytes, zero idle, negative error */
    int (*send)(void *, const uint8_t *, uint32_t size); /* exactly 1 for success */
};

/* One already initialized B31M v1 box. 1 completed, 0 idle/busy, -1 invalid or ownership lost. */
int awdl_worker_poll(volatile struct b31_box *box, const struct awdl_worker_io *io);
#endif
