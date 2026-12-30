// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors, https://github.com/WonderLantern/wonder-lantern-z30
#include <stdint.h>

struct queue;
typedef uint32_t (*edge_fn)(struct queue *, uint32_t, uint32_t, uint32_t);

struct gate {
    uint32_t epoch, start, previous_plus_one, quiet;
};

struct rule {
    uint32_t low, high, quiet_blocks, period_ms, max_age_ms;
};

struct block {
    uint32_t epoch, tick, received, frames, channels;
    const int16_t *pcm;
};

struct sink {
    struct queue *queue;
    edge_fn edge;
};

enum { NO_EDGE = 0xfffffffeu, BAD_BLOCK = 0xffffffffu };

static uint64_t channel_power(const struct block *b, uint32_t channel) {
    int32_t sum = 0;
    uint64_t squares = 0;
    for (uint32_t i = 0; i < b->frames; ++i) {
        int32_t sample = b->pcm[i * b->channels + channel];
        sum += sample;
        squares += (uint32_t)(sample * sample);
    }
    return b->frames * squares - (uint64_t)((int64_t)sum * sum);
}

static uint64_t boundary(uint32_t level, uint32_t frames) {
    uint32_t scaled = level * frames;
    return (uint64_t)scaled * scaled;
}

uint32_t audio_push(struct gate *g, const struct rule *r, const struct block *b, const struct sink *out) {
    if (!g->epoch || g->epoch != b->epoch) return NO_EDGE;
    if (!b->pcm || b->channels < 1 || b->channels > 2 || b->frames < 80 || b->frames > 960 ||
        r->period_ms != 10 || !r->quiet_blocks || r->low >= r->high || r->high > 32767 ||
        r->max_age_ms < r->period_ms || r->max_age_ms >= 0x80000000u || !out->queue || !out->edge)
        return BAD_BLOCK;

    uint32_t age = b->received - b->tick, elapsed = b->tick - g->start;
    if (age < r->period_ms || age > r->max_age_ms || elapsed >= 0x7fffffffu ||
        elapsed + 1 <= g->previous_plus_one) return NO_EDGE;
    if (g->previous_plus_one && elapsed + 1 - g->previous_plus_one != r->period_ms)
        g->quiet = 0;
    g->previous_plus_one = elapsed + 1;

    uint64_t peak = channel_power(b, 0);
    if (b->channels == 2) {
        uint64_t right = channel_power(b, 1);
        if (right > peak) peak = right;
    }
    // Compare squared values before rounding. floor(RMS) <= low iff power < (low+1)^2.
    if (g->quiet < r->quiet_blocks) {
        g->quiet = peak < boundary(r->low + 1, b->frames) ? g->quiet + 1 : 0;
        return NO_EDGE;
    }
    if (peak < boundary(r->high, b->frames)) return NO_EDGE;
    g->epoch = 0;
    return out->edge(out->queue, b->epoch, b->tick, 1);
}
