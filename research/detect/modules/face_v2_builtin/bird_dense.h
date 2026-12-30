/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Independent 80x56 heatmap using frozen P3 plus four stride-4 luma cells.
 * The dense model reuses the main model's dead convolution workspace.
 */
#ifdef BIRD_INJECT
#define DENSE_TRACE(i, v) (o->dense[i] = (v))
#else
#define DENSE_TRACE(i, v) ((void)0)
#endif

static inline int dense_mean(const uint8_t *src)
{
    uint32_t a[4];
    __builtin_memcpy(a, src, sizeof(a));
    uint32_t sum = 8;
    for (int j = 0; j < 4; ++j)
        sum = __usada8(a[j], 0, sum);
    return (int)(sum >> 4);
}

static void dense_refine(struct bird_out *o)
{
    const struct qnn_model *m = (const struct qnn_model *)dense_data;
    const uint8_t *p3 = B->arena + B->model->op[34].in;
    uint8_t *arena = B->arena + B->model->scratch;
    uint8_t *dst = arena + m->input;
    for (unsigned row = 0; row < 28; ++row) {
        for (unsigned col = 0; col < 40; ++col) {
            const uint8_t *px = B->then + (row*80 + col)*32;
            int a = dense_mean(px), b = dense_mean(px+16);
            int c = dense_mean(px+1280), d = dense_mean(px+1296);
            int bias = 128 - ((a+b+c+d+2)>>2);
            __builtin_memcpy(dst, p3, 20);
            dst[20] = b_clamp(a+bias, 0, 255);
            dst[21] = b_clamp(b+bias, 0, 255);
            dst[22] = b_clamp(c+bias, 0, 255);
            dst[23] = b_clamp(d+bias, 0, 255);
            dst += 24;
            p3 += 20;
        }
    }
    qnn_run(m, arena, 0, m->nops);
    const uint8_t *h = arena + m->out[0];
    unsigned j = 0;
    for (unsigned i = 1; i < 4480; ++i)
        if (h[i] > h[j]) j = i;
    int s = h[j], x = (j/4)%40*8 + j%2*4 + 2, y = j/160*8 + j%4/2*4 + 2;
    DENSE_TRACE(0, j);
    DENSE_TRACE(1, s);
    DENSE_TRACE(2, 0);
    DENSE_TRACE(3, 0);
    if (s < 119) return;
    int cx = (x+BX)*16, cy = (y+BY)*16;
    unsigned slot = 0;
    while (slot < o->n && (o->det[slot].eye_ok || o->det[slot].size > 48*16 ||
           !p2_agrees(&o->det[slot], cx, cy, 24))) ++slot;
    if (o->n && slot == o->n) return;

    /* Spend at most one native-resolution verification per frame. */
    m = (const struct qnn_model *)native_data;
    b_scale_from_then(B->then, x*16, y*16, 512, B->eye_arena + m->input, 32);
    qnn_run(m, B->eye_arena, 0, m->nops);
    h = B->eye_arena + m->out[0];
    int at = 0, g = 8;
    for (int i = 0; i < 16; ++i) {
        g += h[i*4+3];
        if (h[i*4] > h[at*4]) at = i;
    }
    g >>= 4;
    int peak = h[at*4];
    DENSE_TRACE(2, g + 256*peak);
    struct bird_det *d = &o->det[slot];
    int rescue = !o->n;
    if (rescue) {
        /* Give weak, eye-supported peaks near the optical axis a second chance. */
        int r2 = (x-160)*(x-160) + (y-112)*(y-112);
        if (g < 176 && !(r2 <= 48*48 && g >= 160 && peak + g >= 278)) return;
        d->cx = cx;
        d->cy = cy;
        d->size = 24*16;
        d->score = s;
        d->is_bird = g;
        d->ex = d->ey = 0;
        d->eye_ok = 0;
        o->n = 1;
        DENSE_TRACE(3, 1);
    }
    if (peak < 108 || g < 132) return;
    int32_t ex = x*16 + (h[at*4+1]*4-510+(at%4*2-3)*255)*512/2040;
    int32_t ey = y*16 + (h[at*4+2]*4-510+(at/4*2-3)*255)*512/2040;
    pupil_refine_span(&ex, &ey, 128);
    d->ex = ex + BX*16;
    d->ey = ey + BY*16;
    d->eye_ok = 1;
    DENSE_TRACE(3, 2 + rescue);
}
#undef DENSE_TRACE
