// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors, https://github.com/WonderLantern/wonder-lantern-z30
#include "mic_stream.h"

_Static_assert(sizeof(struct mic_stream) <= 4096, "microphone state exceeds the lab page");

static void reset_detector(struct mic_stream *s) {
    s->quiet = s->candidate = s->hint = 0;
    s->background = s->peak = 0;
}

void mic_stop(struct mic_stream *s, uint32_t epoch) {
    if (!s || !epoch || s->cfg.epoch != epoch) return;
    s->cfg.epoch = 0;
    s->partial = 0;
    reset_detector(s);
    for (unsigned i = 0; i < 2 * 960; ++i) s->pcm[i] = 0;
}

uint32_t mic_begin(struct mic_stream *s, const struct mic_config *c, const struct sink *out) {
    if (!s) return BAD_BLOCK;
    s->cfg.epoch = 0;
    if (!c || !c->epoch || c->block_frames < 80 || c->block_frames > 960 ||
        c->channels < 1 || c->channels > 2 || !c->quiet || c->quiet >= c->attack ||
        c->attack > 32767 || !c->settle || c->settle > 100 || c->max_age_ms < 10 ||
        c->max_age_ms > c->deadline_ms || c->deadline_ms > 45 || !out || !out->queue || !out->edge)
        return BAD_BLOCK;
    s->cfg = *c;
    s->out = *out;
    s->next = s->last_rx = s->partial = s->blocked_until = 0;
    reset_detector(s);
    return 0;
}

void mic_inhibit(struct mic_stream *s, uint32_t epoch, uint32_t until_ms) {
    if (!s || !epoch || epoch != s->cfg.epoch) return;
    uint32_t until = until_ms - s->cfg.start_ms;
    if (until >= 0x80000000u || until <= s->blocked_until) return;
    s->blocked_until = until;
    reset_detector(s);
}

static uint64_t square(uint32_t x) {
    return (uint64_t)x * x;
}

static int32_t step(const int16_t *v, uint32_t i, uint32_t lag) {
    return (v[i] - v[i - lag]) >> 7;
}

// For a sinusoid the two neighbors sum to a constant times the center.
// Scale to 10 signed bits so the squared correlation fits in 64 bits.
static int broadband(const int16_t *v, uint32_t n, uint32_t channels, uint32_t lag) {
    uint32_t stride = ((n + 80) / 160) * channels;
    uint64_t center = 0, sides = 0;
    int64_t cross = 0;
    for (uint32_t i = lag + stride; i + stride < n * channels; i += channels) {
        int32_t x = step(v, i, lag);
        int32_t y = step(v, i - stride, lag) + step(v, i + stride, lag);
        center += x * x;
        sides += y * y;
        cross += x * y;
    }
    return center && 4 * (center * sides - (uint64_t)(cross * cross)) >= center * center;
}

static uint64_t energy(const struct mic_stream *s, uint32_t *sharp, uint64_t *first_half) {
    const struct mic_config *c = &s->cfg;
    uint32_t n = c->block_frames, lag = (n + 40) / 80;
    uint64_t best = 0;
    *sharp = 0;
    *first_half = 0;
    for (uint32_t ch = 0; ch < c->channels; ++ch) {
        int32_t sum = 0;
        uint64_t squares = 0, power = 0, early = 0, rising = 0;
        uint32_t active = 0, largest = 0;
        for (uint32_t i = 0; i < n; ++i) {
            uint32_t j = i * c->channels + ch;
            int32_t v = s->pcm[j];
            sum += v;
            squares += (uint32_t)(v * v);
            if (i < lag) continue;
            int32_t delta = v - s->pcm[j - lag * c->channels];
            uint32_t d = delta < 0 ? -delta : delta;
            if (i == n / 2) early = power;
            power += square(d);
            if (delta > 0) rising += square(d);
            active += d >= c->attack;
            if (d > largest) largest = d;
        }
        uint64_t ac = n * squares - (uint64_t)((int64_t)sum * sum);
        // One corrupt sample can account for two full-scale differences.
        uint32_t ok = power * n * 2 >= ac && active * 20 >= n && power >= 3 * square(largest);
        // A DC step from a channel or gain change puts nearly all its energy in one direction.
        if (8 * rising < power || 8 * (power - rising) < power) ok = 0;
        if (ok) ok = broadband(s->pcm + ch, n, c->channels, lag * c->channels);
        if (power > best || (power == best && ok && !*sharp)) {
            best = power;
            *sharp = ok;
            *first_half = early;
        }
    }
    return best;
}

static uint32_t observe(struct mic_stream *s, uint32_t tick) {
    const struct mic_config *c = &s->cfg;
    uint32_t sharp, n = c->block_frames;
    if (s->last_rx - tick > c->max_age_ms || tick < s->blocked_until) {
        reset_detector(s);
        return NO_EDGE;
    }
    uint64_t first_half, power = energy(s, &sharp, &first_half);
    uint64_t quiet_limit = square(c->quiet) * n;
    int late = 2 * first_half <= quiet_limit && power > quiet_limit;
    if (s->peak) {
        uint32_t age = s->last_rx - s->candidate;
        uint32_t ratio = s->peak >= square(30000) * n ? 7 : 6;
        if (age <= c->deadline_ms && power * 10 <= s->peak * ratio) {
            uint32_t epoch = c->epoch, boundary = c->start_ms + s->candidate;
            mic_stop(s, epoch);
            return s->out.edge(s->out.queue, epoch, boundary, 1);
        }
        if (tick - s->candidate >= 20 || age >= c->deadline_ms) reset_detector(s);
        else if (power > s->peak) s->peak = power;
    } else if (s->quiet >= c->settle && sharp && power >= square(c->attack) * n && power >= 9 * s->background) {
        s->candidate = s->hint ? s->hint : tick + (late ? 5 : 0);
        s->peak = power;
    } else if (s->quiet >= c->settle && !s->hint && late) {
        // A short onset at the tail can leave too few samples to classify until the next block.
        s->hint = tick + 5;
    } else {
        s->hint = 0;
        if (power > quiet_limit) s->quiet = 0;
        else if (s->quiet < c->settle) ++s->quiet;
        s->background = (s->background * 7 + power) >> 3;
    }
    return NO_EDGE;
}

uint32_t mic_push(struct mic_stream *s, const struct mic_packet *p) {
    if (!s || !p) return BAD_BLOCK;
    const struct mic_config *c = &s->cfg;
    if (!c->epoch || c->epoch != p->epoch) return NO_EDGE;
    uint32_t n = c->block_frames, channels = c->channels;
    if (!p->pcm || !p->frames || p->frames > 1024 || p->offset >= n || p->channels != channels)
        return BAD_BLOCK;
    uint64_t first = (uint64_t)p->index * n + p->offset, end = first + p->frames;
    uint32_t rx = p->received_ms - c->start_ms;
    if (first < s->next || end > UINT32_MAX || rx < s->last_rx || rx >= 0x80000000u ||
        (uint64_t)rx * n < end * 10) return NO_EDGE;
    if (first != s->next) {
        s->partial = 0;
        reset_detector(s);
    }
    s->next = (uint32_t)end;
    s->last_rx = rx;
    uint32_t pos = p->offset, tick = p->index * 10;
    const int16_t *src = p->pcm;
    for (uint32_t left = p->frames; left;) {
        uint32_t count = left < n - pos ? left : n - pos;
        if (pos == s->partial) {
            for (uint32_t i = 0; i < count * channels; ++i)
                s->pcm[pos * channels + i] = src[i];
            s->partial += count;
        }
        left -= count;
        src += count * channels;
        pos += count;
        if (pos == n) {
            if (s->partial == n) {
                uint32_t result = observe(s, tick);
                if (!s->cfg.epoch) return result;
            }
            s->partial = pos = 0;
            tick += 10;
        }
    }
    return NO_EDGE;
}
