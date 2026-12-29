/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Stride-4 luma skip connection and sparse subpixel classification on the
 * frozen b7m pyramid. Included only by the opt-in bird diagnostic build. */
#define P2_COUNT 12u
#ifdef BIRD_INJECT
#define P2_TRACE(i, v) (o->p2[i] = (v))
#else
#define P2_TRACE(i, v) ((void)0)
#endif

static void p2_features(uint8_t *out, uint32_t cell)
{
    int x = cell % 40u, y = cell / 40u;
    const uint8_t *p3 = B->arena + B->model->op[34].in;
    const uint8_t *p4 = B->arena + B->model->op[35].in;
    for (int j = -1; j <= 1; ++j) {
        for (int i = -1; i <= 1; ++i) {
            int pos = b_clamp(y+j, 0, 27)*40 + b_clamp(x+i, 0, 39);
            __builtin_memcpy(out, p3 + 20*pos, 20);
            out += 20;
        }
    }
    __builtin_memcpy(out, p4 + 24*((y/2)*20+x/2), 24);
    out += 24;
    int total = 0;
    for (int j = -2; j <= 3; ++j) {
        for (int i = -2; i <= 3; ++i) {
            int pos = b_clamp(2*y+j, 0, 55)*80 + b_clamp(2*x+i, 0, 79);
            const uint8_t *px = B->then + 16*pos;
            uint32_t sum = 0;
            for (int k = 0; k < 16; ++k) sum += px[k];
            *out = (uint8_t)((sum+8)>>4);
            total += *out++;
        }
    }
    int bias = 128 - (total+18)/36;
    for (int i = -36; i < 0; ++i) out[i] = (uint8_t)b_clamp(out[i]+bias, 0, 255);
}

static int p2_agrees(const struct bird_det *d, int x, int y, int size)
{
    int dx = d->cx - x, dy = d->cy - y;
    return dx*dx + dy*dy <= size*size*64;
}

static void p2_refine(struct bird_out *o, uint32_t primary)
{
    for (unsigned i = 0; i < 4; ++i) P2_TRACE(i, 0);
    if (primary) {
        unsigned d = 0;
        while (d < o->n && (o->det[d].eye_ok || o->det[d].size > 48*16)) ++d;
        if (d == o->n) return;
    }
    /* The main decode has already stably sorted the three scales. */
    const uint8_t *s8 = B->arena + B->model->out[0];
    uint16_t top[P2_COUNT];
    uint32_t n = 0;
    for (uint32_t j = 0; j < CELLS_V2 && n < P2_COUNT; ++j) {
        unsigned cell = B->order[j];
        if (cell >= 40u*28u) continue;
        if (!n && s8[cell*12] < 116) {
            if (!primary) o->n = 0;
            return;
        }
        top[n++] = (uint16_t)cell;
    }
    if (n != P2_COUNT) return;
    const struct qnn_model *m = (const struct qnn_model *)p2_data;
    for (unsigned i = 0; i < P2_COUNT; ++i)
        p2_features(B->eye_arena + m->input + i*240, top[i]);
    qnn_run(m, B->eye_arena, 0, m->nops);
    const uint8_t *h = B->eye_arena + m->out[0];
    int best = -1, rank = 0, sub = 0;
    for (int i = 0; i < (int)P2_COUNT; ++i)
        for (int j = 0; j < 4; ++j)
            if (h[i*8+j] > best) { best = h[i*8+j]; rank = i; sub = j; }
    int ties = 0;
    for (int j = 0; j < 4; ++j) ties += h[rank*8+j] == best;
    int size = b_clamp((h[rank*8+4]*64+127)/255, 14, 52);
    int x = top[rank]%40*8 + sub%2*4 + 2;
    int y = top[rank]/40*8 + sub/2*4 + 2;
    P2_TRACE(0, best + 256*rank);
    P2_TRACE(1, x + 256*y + 65536*size);
    if (!(best >= 120 && size <= 32 && ties == 1) && !(o->n && best >= 127 && size <= 44)) {
        if (!primary) o->n = 0;
        return;
    }
    m = (const struct qnn_model *)local_data;
    int span = size*32;
    b_scale_from_then(B->then, x*16, y*16, span, B->eye_arena + m->input, 32);
    qnn_run(m, B->eye_arena, 0, m->nops);
    h = B->eye_arena + m->out[0];
    int g = 8, at = 0;
    for (int j = 0; j < 16; ++j) {
        g += h[j*4+3];
        if (h[j*4] > h[at*4]) at = j;
    }
    g >>= 4;
    int peak = h[at*4];
    P2_TRACE(2, g + 256*peak);
    int cx = (x+BX)*16, cy = (y+BY)*16;
    if (!primary) {
        int keep = o->n && best >= 127 && (g >= 144 || best >= 132) && size <= 44 &&
                   p2_agrees(&o->det[0], cx, cy, size);
        if (!keep) {
            int score = g + 2*(best-120) + b_clamp(32-size, 0, 16);
            o->n = 0;
            if (best < 120 || size > 32 || score < 180 || g < 160 ||
                ties != 1 || (rank >= 2 && peak < 130)) return;
            struct bird_det *d = &o->det[o->n++];
            d->cx = cx;
            d->cy = cy;
            d->size = b_max(256, size*16);
            d->score = best;
            d->is_bird = g;
            d->ex = d->ey = 0;
            d->eye_ok = 0;
        }
    }
    if (peak < 120 || g < 144) return;
    for (unsigned i = 0; i < o->n; ++i) {
        struct bird_det *d = &o->det[i];
        if (d->eye_ok || d->size > 48*16 || !p2_agrees(d, cx, cy, size)) continue;
        int32_t ex = x*16 + (h[at*4+1]*4-510+(at%4*2-3)*255)*span/2040;
        int32_t ey = y*16 + (h[at*4+2]*4-510+(at/4*2-3)*255)*span/2040;
        pupil_refine_span(&ex, &ey, b_max(128, span/6));
        d->ex = ex + BX*16;
        d->ey = ey + BY*16;
        d->eye_ok = 1;
        P2_TRACE(3, 1);
        break;
    }
}
#undef P2_TRACE
