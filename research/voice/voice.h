// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors, https://github.com/WonderLantern/wonder-lantern-z30
#ifndef WL_VOICE_H
#define WL_VOICE_H

#include <stdint.h>

struct queue;
struct voice_sink {
    struct queue *queue;
    uint32_t (*edge)(struct queue *, uint32_t epoch, uint32_t tick, uint32_t full);
};

int voice_features(const int16_t *, uint32_t, uint8_t *);

struct workspace {
    int32_t score[3];
    uint8_t a[12*16*12], b[16*8*6];
};

struct utterance {
    const int16_t *pcm;
    uint32_t count, epoch, ready_ms, margin, confirmation;
};

struct active {
    uint32_t epoch, start_ms, now_ms, armed;
};

enum { IGNORE, SHOOT, CANCEL };

uint32_t voice_predict(const struct utterance *, struct workspace *);
uint32_t voice_replay(const struct utterance *, const struct active *, struct workspace *, const struct voice_sink *);

#endif
