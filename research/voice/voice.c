// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors, https://github.com/WonderLantern/wonder-lantern-z30
#include "voice.h"
#include "weights.h"

static void conv(const uint8_t *input, uint8_t *output, unsigned h, unsigned w,
                 unsigned nc, unsigned size, const int8_t *weight, const int32_t *bias, unsigned shift) {
    for (unsigned k = 0; k < size; ++k) {
        for (unsigned y = 0; y < h; y += 2) {
            for (unsigned x = 0; x < w; x += 2) {
                int32_t sum = bias[k];
                for (unsigned c = 0; c < nc; ++c) {
                    const int8_t *kernel = weight + (k*nc+c)*9;
                    for (unsigned i = 0; i < 3; ++i) {
                        unsigned row = y+i-1;
                        if (row >= h) continue;
                        const uint8_t *line = input + (c*h+row)*w;
                        for (unsigned j = 0; j < 3; ++j) {
                            unsigned col = x+j-1;
                            if (col < w) sum += line[col] * kernel[3*i+j];
                        }
                    }
                }
                int32_t r = (sum + (1 << (shift-1))) >> shift;
                *output++ = r > 192 ? 192 : (r < 0 ? 0 : r);
            }
        }
    }
}

uint32_t voice_predict(const struct utterance *u, struct workspace *m) {
    m->score[0] = m->score[1] = m->score[2] = 0;
    if (!u->margin || !voice_features(u->pcm, u->count, m->b)) return IGNORE;
    conv(m->b, m->a, 32, 24, 1, 12, w0, b0, SHIFT0);
    conv(m->a, m->b, 16, 12, 12, 16, w1, b1, SHIFT1);
    conv(m->b, m->a, 8, 6, 16, 24, w2, b2, SHIFT2);
    unsigned best = 0;
    for (unsigned k = 0; k < 3; ++k) {
        int32_t total = b3[k];
        for (unsigned i = 0; i < 288; ++i) total += m->a[i]*w3[k*288+i];
        m->score[k] = (total + (1 << (SHIFT3-1))) >> SHIFT3;
        if (m->score[k] > m->score[best]) best = k;
    }
    for (unsigned i = 0; i < 3; ++i)
        if (i != best && (uint32_t)(m->score[best]-m->score[i]) < u->margin) return IGNORE;
    return best;
}

uint32_t voice_replay(const struct utterance *u, const struct active *live,
                      struct workspace *m, const struct voice_sink *out) {
    if (!u || !live || !m || !out || !out->queue || !out->edge) return UINT32_MAX;
    if (live->armed != 1 || !live->epoch || u->epoch != live->epoch) return VOICE_NO_EDGE;
    if (u->confirmation != SHOOT && u->confirmation != CANCEL) return VOICE_NO_EDGE;
    uint32_t elapsed = u->ready_ms - live->start_ms;
    // Backdating a speech decision to word onset could claim frames the queue already discarded.
    if (elapsed >= 0x7fffffffu || (uint64_t)elapsed * 16 < u->count || live->now_ms - u->ready_ms > 45)
        return VOICE_NO_EDGE;
    uint32_t action = voice_predict(u, m);
    if (action != u->confirmation) return VOICE_NO_EDGE;
    return out->edge(out->queue, live->epoch, u->ready_ms, action == SHOOT);
}
