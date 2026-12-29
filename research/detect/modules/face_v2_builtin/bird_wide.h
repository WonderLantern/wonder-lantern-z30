/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Sparse 80px context. Keep feature order in sync with wide_data.py. */
#include "scene_weights.h"

/* Only called on uncertain small candidates. All reductions are integer. */
static int32_t wide_scene(void)
{
#if defined(BIRD_HYBRID) && defined(BIRD_LAZY_HEADS)
    /* This uncommon verifier uses statistics of every geometry channel. */
    qnn_run(B->model,B->arena,34,37);
#endif
    const uint8_t *p = B->arena + B->model->op[35].in;
    int16_t a[228];
    for (int c = 0; c < 24; ++c) {
        int sum = 0, hi = 0, sq = 0, dy = 0, dx = 0;
        for (int i = 0; i < 280; ++i) {
            const uint8_t *d = p + 24*i + c;
            int v = *d;
            sum += v;
            hi = b_max(v,hi);
            sq += v*v;
            if (i >= 20) dy += b_max(v-d[-480],d[-480]-v);
            if (i%20) dx += b_max(v-d[-24],d[-24]-v);
        }
        a[c] = sum/280;
        a[c+24] = hi;
        a[c+48] = sq/(280*64);
        a[c+72] = dy/260;
        a[c+96] = dx/266;
    }
    for (int k = 0; k < 3; ++k) {
        int n = 1120 >> (2*k);
        p = B->arena + (k == 2 ? B->model->rsv : B->model->out[k]);
        for (int j = 0; j < 12; ++j) {
            int hi = 0, lo = 255, sum = 0;
            for (int i = 0; i < n; ++i) {
                int v = p[i*12+j];
                sum += v;
                hi = b_max(hi,v);
                if (v < lo) lo = v;
            }
            a[120+k*36+j] = hi;
            a[132+k*36+j] = lo;
            a[144+k*36+j] = sum/n;
        }
    }
    int score = SCENE_BIAS;
    for (int i = 0; i < 20; ++i) {
        int s = scene_b[i];
        for (int j = 0; j < 228; ++j) s += a[j]*scene_w[228*i+j];
        score += b_clamp(s >> 8,0,192)*scene_v[i];
    }
    return score;
}

static void wide_candidates(const uint16_t *cell, const uint16_t *x, const uint16_t *y,
                            const uint8_t *pick, const uint8_t *sub, const uint8_t heat[4][4],
                            const uint8_t *rank, uint8_t *out)
{
    const struct qnn_model *m = (const struct qnn_model *)wide_data;
    const uint8_t *p3 = B->arena + B->model->op[34].in;
    const uint8_t *p4 = B->arena + B->model->op[35].in;
    uint8_t *dst = B->eye_arena + m->input;
    int sum_s = 0, sum_z = 0, sum_v = 0;
    for (int i = 0; i < 4; ++i) {
        sum_s += heat[i][sub[pick[i]]];
        sum_z += rank[4*i];
        sum_v += rank[4*i+1];
    }
    for (int i = 0; i < 4; ++i) {
        int k = pick[i], col = cell[k]%40, row = cell[k]/40;
        p2_features(dst, cell[k]);
        dst += 240;
        for (int j = 0; j < 4; ++j) *dst++ = b_clamp(4*heat[i][j]-312, 0, 255);
        for (int a = -3; a <= 3; a += 3)
            for (int b = -3; b <= 3; b += 3) {
                if (!(a || b)) continue;
                int j = 40*b_clamp(row+a,0,27) + b_clamp(col+b,0,39);
                __builtin_memcpy(dst, p3 + j*20, 20);
                dst += 20;
            }
        for (int a = -2; a <= 2; a += 2)
            for (int b = -2; b <= 2; b += 2) {
                if (a*a+b*b != 4) continue;
                int j = 20*b_clamp(row/2+a,0,13) + b_clamp(col/2+b,0,19);
                __builtin_memcpy(dst, p4 + j*24, 24);
                dst += 24;
            }
        int close40 = 0, close80 = 0;
        for (int j = 0; j < 4; ++j) {
            if (i == j) continue;
            int dx = x[k]-x[pick[j]], dy = y[k]-y[pick[j]], d = dx*dx+dy*dy;
            if (d <= 1600) close40 += 64;
            if (d <= 6400) close80 += 64;
        }
        int s = heat[i][sub[k]], z = rank[4*i], v = rank[4*i+1];
        *dst++ = b_clamp(2*(4*s-sum_s)+128,0,255);
        *dst++ = b_clamp(2*(4*z-sum_z)+128,0,255);
        *dst++ = b_clamp(2*(4*v-sum_v)+128,0,255);
        *dst++ = close40;
        *dst++ = close80;
        *dst++ = b_clamp(4*s-360,0,255);
        *dst++ = b_clamp(4*z-352,0,255);
        *dst++ = b_clamp(2*v-80,0,255);
    }
    qnn_run(m, B->eye_arena, 0, m->nops);
    __builtin_memcpy(out, B->eye_arena + m->out[0], 16);
}

/* Interleave two pixel-unshuffled views, preserving native eye coordinates. */
static const uint8_t *pair_check(int cx, int cy, int *gate, int *pos)
{
    const struct qnn_model *m = (const struct qnn_model *)pair_data;
    uint8_t *dst = B->eye_arena + m->input;
    rank_crop(cx, cy, dst);
    /* Expand from the end so the source and destination can share the arena. */
    for (int j = 255; j >= 0; --j) {
        if (j) __builtin_memcpy(dst+8*j, dst+4*j, 4);
        const int x = cx-32+(j%16)*4, y = cy-32+(j/16)*4;
        for (int i = 0; i < 4; ++i) {
            int a = x+(i%2)*2, b = y+(i/2)*2;
            int total = b_then_px(B->then,a,b)+b_then_px(B->then,a+1,b)
                      + b_then_px(B->then,a,b+1)+b_then_px(B->then,a+1,b+1);
            dst[8*j+4+i] = (total+2)/4;
        }
    }
    qnn_run(m, B->eye_arena, 0, m->nops);
    const uint8_t *h = B->eye_arena + m->out[0];
    int sum = 8, at = 0;
    for (int j = 0; j < 16; ++j) {
        sum += h[j*4+3];
        if (h[j*4] > h[at*4]) at = j;
    }
    *gate = sum >> 4;
    *pos = at;
    return h;
}
