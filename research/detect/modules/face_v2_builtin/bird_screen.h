/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
#include "screen_weights.h"

/* A complete empty response with a margin below SP_FLOOR arms the
 * low-cost presence network for this view. Its decision is only allowed
 * to keep the output empty. Every 4x4 block, including the border, must
 * still resemble the image being verified. */
static int screen_quiet(void)
{
    const uint8_t *levels[] = { B->arena+B->model->out[0], B->arena+B->model->out[1],
                                B->arena+B->model->rsv };
    struct hybrid_state *h = &B->hybrid;
    int strict = h->quiet && h->strict_screen;
    for (unsigned i=0; i<3; ++i) {
        unsigned n = 1120u >> (2*i);
        for (unsigned j=0; j<n; ++j) {
            int peak = levels[i][12*j];
            if (peak >= 115) return 0;
            strict |= peak >= 110;
        }
    }
    /* Keep the stricter bounds for the whole quiet interval. Check both
     * small-bird proposal gates from the last complete detection, even if
     * the current sliced scan contains only the backbone. */
    if (strict && (h->site[0].heat >= 116 || h->site[1].heat >= 110)) return 0;
    h->strict_screen = strict;
    return 1;
}

/* The mailbox is already packed in 4x4 tiles. Average all 16 pixels
 * and unshuffle 2x2 adjacent tiles directly into the network input. */
static int screen_score(struct hybrid_state *h)
{
    const struct qnn_model *m = (const struct qnn_model *)screen_net;
    uint8_t *out = B->eye_arena+m->input;
    const uint32_t *p = h->pixels, *q = h->snapshot;
    unsigned hi = 0;
    for (unsigned y=0; y<56; ++y) {
        uint8_t *row = out+160*(y>>1)+2*(y&1);
        for (unsigned x=0; x<80; ++x,p+=4,q+=4) {
            unsigned change = 0, sum = 8;
            for (unsigned k=0; k<4; ++k) {
                sum = __usada8(p[k],0,sum);
                change = __usada8(p[k],q[k],change);
            }
            if (change > hi) hi = change;
            row[4*(x>>1)+(x&1)] = (uint8_t)(sum>>4);
        }
    }
    if (hi > (h->strict_screen ? 80u : 270u)) return 256;
    qnn_run(m,B->eye_arena,0,m->nops);
    const uint8_t *scores = B->eye_arena+m->out[0];
    int score = 0;
    for (unsigned i=0; i<280; ++i)
        if (scores[4*i] > score) score = scores[4*i];
    return score;
}

static void screen_refresh(void)
{
    struct hybrid_state *h = &B->hybrid;
    static const uint8_t end[] = { 1, 2, 5, 8, 13, 19, 24, 29, 32, 33, 34 };
    if (!h->screen_part) qnn_input_dw3(B->model,B->arena,(const uint8_t *)h->snapshot);
    qnn_run(B->model,B->arena,end[h->screen_part],end[h->screen_part+1]);
    if (++h->screen_part == sizeof(end)-1) {
        bird_scores();
        h->screen_part = 0;
        h->quiet = screen_quiet() ? 2u : 0u;
        ++h->scans;
    }
}
