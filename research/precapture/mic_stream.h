// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors, https://github.com/WonderLantern/wonder-lantern-z30
#ifndef WL_MIC_STREAM_H
#define WL_MIC_STREAM_H

#include <stdint.h>

struct queue;
typedef uint32_t (*edge_fn)(struct queue *, uint32_t, uint32_t, uint32_t);

struct sink {
    struct queue *queue;
    edge_fn edge;
};

enum { NO_EDGE = 0xfffffffeu, BAD_BLOCK = 0xffffffffu };

struct mic_config {
    uint32_t epoch, start_ms, block_frames, channels;
    uint32_t quiet, attack, settle, max_age_ms, deadline_ms;
};

// index and offset locate the first frame in the 10 ms grid anchored at start_ms.
struct mic_packet {
    uint32_t epoch, index, offset, frames, channels, received_ms;
    const int16_t *pcm;
};

struct mic_stream {
    struct mic_config cfg;
    struct sink out;
    uint32_t next, last_rx, partial, blocked_until, quiet, candidate, hint;
    uint64_t background, peak;
    int16_t pcm[2 * 960];
};

// One serialized consumer per burst. Input memory is borrowed only for mic_push.
uint32_t mic_begin(struct mic_stream *, const struct mic_config *, const struct sink *);
uint32_t mic_push(struct mic_stream *, const struct mic_packet *);
void mic_inhibit(struct mic_stream *, uint32_t epoch, uint32_t until_ms);
void mic_stop(struct mic_stream *, uint32_t epoch);

#endif
