// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors, https://github.com/WonderLantern/wonder-lantern-z30
#include <stdint.h>
#include "cosine.h"

enum { SIZE = 256, BANDS = 24, STEPS = 32, HOP = 160, MAX_HOPS = 400 };

static uint32_t band_log(uint64_t x) {
    if (!x) return 0;
    uint32_t n = 0;
    while (x >= 8) { x >>= 1; ++n; }
    return 4 * n + (uint32_t)x;
}

static void spectrum(const int16_t *samples, uint8_t *out) {
    static const uint8_t edges[BANDS + 1] = {
        1,2,3,4,5,6,7,8,10,12,14,16,19,22,26,30,35,41,48,56,65,76,89,104,121
    };
    int32_t re[SIZE], im[SIZE];
    for (unsigned i = 0, j = 0; i < SIZE; ++i) {
        int32_t hann = 32767 - cosine[i];
        re[j] = (samples[i] * hann) >> 16;
        im[j] = 0;
        unsigned mask = SIZE / 2;
        while (j & mask) { j ^= mask; mask >>= 1; }
        j |= mask;
    }
    for (unsigned half = 1, step = SIZE / 2; half < SIZE; half <<= 1, step >>= 1) {
        for (unsigned i = 0; i < SIZE; i += 2 * half) {
            for (unsigned j = 0; j < half; ++j) {
                unsigned a = i+j, b = a+half;
                int64_t c = cosine[j * step], s = cosine[j * step + SIZE / 4];
                int32_t r = (c * re[b] - s * im[b]) >> 15;
                int32_t t = (c * im[b] + s * re[b]) >> 15;
                re[b] = re[a]-r; im[b] = im[a]-t;
                re[a] += r; im[a] += t;
            }
        }
    }
    for (unsigned k = 0; k < BANDS; ++k) {
        uint64_t p = 0;
        for (unsigned i = edges[k]; i < edges[k+1]; ++i)
            p += (int64_t)re[i]*re[i] + (int64_t)im[i]*im[i];
        out[k] = (uint8_t)band_log(p);
    }
}

int voice_features(const int16_t *pcm, uint32_t count, uint8_t *out) {
    if (!pcm || !out || count < 12*HOP || count > MAX_HOPS*HOP) return 0;
    uint32_t energy[MAX_HOPS], frames = count / HOP;
    uint32_t floor = UINT32_MAX, peak = 0, rolling = 0;
    for (unsigned i = 0; i < frames; ++i) {
        uint32_t power = 0;
        for (unsigned j = 0; j < HOP; ++j) {
            int32_t v = pcm[i*HOP+j] >> 4;
            power += (uint32_t)(v*v);
        }
        energy[i] = power >> 8;
        if (energy[i] > peak) peak = energy[i];
        rolling += energy[i];
        if (i >= 5) rolling -= energy[i-5];
        if (i >= 4 && rolling < floor) floor = rolling;
    }
    uint32_t threshold = peak / 500;
    if (threshold < floor) threshold = floor;
    if (threshold < 12) threshold = 12;
    if (peak < threshold) return 0;
    uint32_t left = 0, right = frames;
    while (energy[left] < threshold) ++left;
    while (energy[right-1] < threshold) --right;
    if (right-left < 12 || right-left > 300) return 0;
    // Sample the complete utterance. Cropping a negation can turn it into a shutter command.
    uint32_t start = left * HOP, width = (right-left)*HOP - SIZE;
    for (unsigned t = 0; t < STEPS; ++t)
        spectrum(pcm + start + (width * t) / (STEPS-1), out + t * BANDS);
    uint8_t top = 0;
    for (unsigned i = 0; i < STEPS*BANDS; ++i)
        if (out[i] > top) top = out[i];
    for (unsigned i = 0; i < STEPS*BANDS; ++i) {
        int value = 72 + out[i] - top;
        out[i] = value > 0 ? value : 0;
    }
    return 1;
}
