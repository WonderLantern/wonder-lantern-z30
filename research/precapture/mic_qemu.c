// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors, https://github.com/WonderLantern/wonder-lantern-z30
#include "mic_stream.h"

// QEMU-only application. The generic loader starts in ARM state.
__asm__(".arm\n.global _start\n_start:\nldr sp, =0xc7900000\nldr r0, =run\nbx r0\n.ltorg\n.thumb\n");

uint32_t pc_size(void);
uint32_t pc_enable(struct queue *, uint32_t);
uint32_t pc_begin(struct queue *, uint32_t, uint32_t, const uint32_t *);
uint32_t pc_edge(struct queue *, uint32_t, uint32_t, uint32_t);

static volatile uint8_t *const uart = (volatile uint8_t *)0x2c090000;
static uint32_t boundary, calls;

static void send(uint32_t word) {
    for (int i = 0; i < 4; ++i) {
        uart[4] = word;
        word >>= 8;
    }
}

static uint32_t capture(struct queue *q, uint32_t epoch, uint32_t tick, uint32_t full) {
    ++calls;
    boundary = tick;
    return pc_edge(q, epoch, tick, full);
}

void run(void) {
    uart[1] = 1;
    extern const uint32_t fixtures[];
    const uint32_t *input = fixtures;
    const uint32_t config[] = {0xc2a00000, 4096, 300, 1};
    struct queue *q = (struct queue *)0xc2900000;
    struct mic_stream mic;
    const struct sink out = {q, capture};
    uint32_t cases = *input++;
    for (uint32_t i = 0; i < cases; ++i) {
        const struct mic_config *cfg = (const struct mic_config *)input;
        input += sizeof(*cfg) / 4;
        uint32_t count = *input++, decision = 0;
        boundary = calls = 0;
        for (uint32_t j = 0, n = pc_size(); j < n; ++j) ((uint8_t *)q)[j] = 0;
        uint32_t error = pc_enable(q, 1);
        error |= pc_begin(q, cfg->epoch, cfg->start_ms, config);
        error |= mic_begin(&mic, cfg, &out);
        for (uint32_t j = 0; j < count; ++j) {
            struct mic_packet p = {input[0], input[1], input[2], input[3], input[4], input[5],
                                   (const int16_t *)(input + 6)};
            input += 6 + (p.frames * p.channels + 1) / 2;
            uint32_t result = mic_push(&mic, &p);
            if (result == NO_EDGE) continue;
            error |= result;
            decision = p.received_ms - cfg->start_ms;
        }
        mic_stop(&mic, cfg->epoch);
        // A second edge must be refused exactly when the microphone already claimed the burst.
        if (pc_edge(q, cfg->epoch, cfg->start_ms, 0) != calls) error |= 0x100;
        send(error);
        send(calls);
        send(calls ? boundary - cfg->start_ms : 0);
        send(decision);
    }
    for (;;) __asm__ volatile("wfi");
}
