/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Car detector (Z30TinyDet v1, 160 x 112 grey -> 20 x 14 grid) for the camera's Cortex-A7.
 *
 * Integer only: uint8 activations, int8 weights, int32 accumulators, 64-bit fixed-point
 * requantization, table-driven decode. research/detect/cardet.py packs the model (CDT1) and
 * holds the reference these functions must match byte for byte.
 *
 * Freestanding, position independent, no global state: every call works on the model blob and
 * a caller-provided work buffer (cardet_work_size bytes, 8-aligned), so one copy can run in
 * any task. Nothing here touches camera memory beyond its arguments.
 */
#include "cardet.h"

#define NLAYERS   19
#define L_P3      10
#define L_FPN_IN  16
#define L_HEAD    18
#define SIG_N     256
#define SIG_LO    (-2048)
#define EXP_LO    (-640)
#define EXP_HI    1024
#define NMS_PCT   45
#define MAX_CAND  CARDET_MAX_CAND

struct hdr {
    char magic[4];
    uint32_t nlayers;
    uint16_t in_w, in_h;
    int32_t thr;
    uint32_t sig_off, exp_off, rsv[2];
    uint32_t layer_off[NLAYERS];
};

struct layer {
    uint16_t oc, ic;
    uint8_t k, stride, dw, shift;
    uint32_t w_off, m_off, b_off;
};

#define AT(model, off, type) ((const type *)((const uint8_t *)(model) + (off)))

static const struct layer *layer_at(const uint8_t *model, int i)
{
    return AT(model, ((const struct hdr *)model)->layer_off[i], struct layer);
}

static int model_ok(const uint8_t *model)
{
    const struct hdr *h = (const struct hdr *)model;
    return model && ((uintptr_t)model & 7) == 0 && h->magic[0] == 'C' && h->magic[1] == 'D' &&
           h->magic[2] == 'T' && h->magic[3] == '1' && h->nlayers == NLAYERS &&
           h->in_w == CARDET_IN_W && h->in_h == CARDET_IN_H;
}

/* Work buffer layout (all 8-aligned): input image | A | B | P3 | acc (int32) | head (int32) | pad.
 * 3x3 layers copy each input plane into `pad` with a zero border, so the inner loops (scalar
 * or NEON) need no bounds checks; acc rows are ACC_STRIDE(ow) wide so 8-lane stores stay in
 * the row. Lanes past ow read padding or stale bytes and are never requantized. */
#define SZ_IMG  (CARDET_IN_W * CARDET_IN_H)
#define SZ_ACT  (16 * 80 * 56)                    /* largest activation: stem output */
#define SZ_P3   (64 * 20 * 14)
#define SZ_ACC  (4 * 80 * 56)                     /* one output plane of int32 */
#define SZ_HEAD (4 * 5 * CARDET_GRID_W * CARDET_GRID_H)
#define SZ_PAD  (192 * 114 + 64)                  /* stem input 160 x 112 padded, + overread */
#define OFF_A   SZ_IMG
#define OFF_B   (OFF_A + SZ_ACT)
#define OFF_P3  (OFF_B + SZ_ACT)
#define OFF_ACC (OFF_P3 + SZ_P3)
#define OFF_HEAD (OFF_ACC + SZ_ACC)
#define OFF_PAD (OFF_HEAD + SZ_HEAD)
#define SZ_WORK (OFF_PAD + SZ_PAD)

#define ROUND_UP(v, a) (((v) + (a) - 1) / (a) * (a))
#define ACC_STRIDE(ow) ROUND_UP(ow, 8)
/* padded row stride: border + the widest 8-lane read (stride 2 reads 16 bytes at 2 * ox + 2) */
static uint32_t pad_stride(uint32_t w, uint32_t ow, uint32_t s)
{
    uint32_t need = s * ACC_STRIDE(ow) + 2 + 16;
    return ROUND_UP(need > w + 2 ? need : w + 2, 16);
}

uint32_t cardet_work_size(const uint8_t *model)
{
    if (!model_ok(model))
        return 0;
    /* every layer must fit the fixed buffers */
    uint32_t h = CARDET_IN_H, w = CARDET_IN_W;
    for (int i = 0; i < NLAYERS; i++) {
        const struct layer *l = layer_at(model, i);
        if (i == L_FPN_IN) { h = 14; w = 20; }
        uint32_t oh = (h + 2 * (l->k / 2) - l->k) / l->stride + 1;
        uint32_t ow = (w + 2 * (l->k / 2) - l->k) / l->stride + 1;
        if ((uint32_t)l->oc * oh * ow > SZ_ACT || oh * ACC_STRIDE(ow) * 4 > SZ_ACC)
            return 0;
        if (l->k == 3 && pad_stride(w, ow, l->stride) * (h + 2) + 64 > SZ_PAD)
            return 0;
        h = oh; w = ow;
    }
    return SZ_WORK;
}

/* Area average of the rw x rh region (row stride `stride`) into the 160 x 112 input image. */
int cardet_prep(const uint8_t *model, const uint8_t *src, uint32_t stride, uint32_t rw, uint32_t rh,
                uint8_t *work)
{
    if (!model_ok(model) || rw < CARDET_IN_W || rh < CARDET_IN_H || stride < rw)
        return 1;
    uint8_t *dst = work;
    uint32_t y0 = 0;
    for (uint32_t oy = 0; oy < CARDET_IN_H; oy++) {
        uint32_t y1 = (oy + 1) * rh / CARDET_IN_H;
        uint32_t x0 = 0;
        for (uint32_t ox = 0; ox < CARDET_IN_W; ox++) {
            uint32_t x1 = (ox + 1) * rw / CARDET_IN_W;
            uint32_t sum = 0;
            for (uint32_t y = y0; y < y1; y++) {
                const uint8_t *row = src + y * stride;
                for (uint32_t x = x0; x < x1; x++)
                    sum += row[x];
            }
            uint32_t n = (y1 - y0) * (x1 - x0);
            *dst++ = (uint8_t)((sum + n / 2) / n);
            x0 = x1;
        }
        y0 = y1;
    }
    return 0;
}

static inline int32_t requant(int32_t acc, int32_t m, int64_t b, int shift)
{
    return (int32_t)(((int64_t)acc * m + b) >> shift);
}

/* Copy an h x w plane into pad (row stride ps) behind a one-pixel zero border. */
static void pad_plane(uint8_t *pad, uint32_t ps, const uint8_t *src, uint32_t h, uint32_t w)
{
    uint32_t *z = (uint32_t *)pad;
    for (uint32_t i = 0; i < ps / 4; i++)
        z[i] = 0;
    z = (uint32_t *)(pad + (h + 1) * ps);
    for (uint32_t i = 0; i < ps / 4; i++)
        z[i] = 0;
    for (uint32_t y = 0; y < h; y++) {
        uint8_t *d = pad + (y + 1) * ps;
        const uint8_t *r = src + y * w;
        d[0] = 0;
        for (uint32_t x = 0; x < w; x++)
            d[x + 1] = r[x];
        d[w + 1] = 0;
    }
}

/* 3x3 convolution, padding 1: depthwise (one plane per channel) or the stem (one plane). */
static void conv3x3(const struct layer *l, const uint8_t *model, const uint8_t *in, uint32_t h,
                    uint32_t w, uint8_t *out, uint32_t oh, uint32_t ow, int32_t *acc, uint8_t *pad)
{
    const int8_t *wt = AT(model, l->w_off, int8_t);
    const int32_t *M = AT(model, l->m_off, int32_t);
    const int64_t *B = AT(model, l->b_off, int64_t);
    const uint32_t ps = pad_stride(w, ow, l->stride), as = ACC_STRIDE(ow);
    if (!l->dw)
        pad_plane(pad, ps, in, h, w);
    for (uint32_t c = 0; c < l->oc; c++) {
        if (l->dw)
            pad_plane(pad, ps, in + c * h * w, h, w);
        cardet_dw_plane(acc, as, pad, ps, wt + c * 9, oh, ow, l->stride);
        for (uint32_t y = 0; y < oh; y++)
            cardet_requant_u8(out + (c * oh + y) * ow, acc + y * as, ow, M[c], B[c], l->shift);
    }
}

#ifndef CARDET_NEON
static inline uint8_t clamp_u8(int32_t v)
{
    return v < 0 ? 0 : v > 255 ? 255 : (uint8_t)v;
}

void cardet_requant_u8(uint8_t *out, const int32_t *acc, uint32_t n, int32_t m, int64_t b, uint32_t shift)
{
    for (uint32_t p = 0; p < n; p++)
        out[p] = clamp_u8(requant(acc[p], m, b, (int)shift));
}

/* acc[y * as + x] = 3x3 window at (s*y, s*x) of the padded plane (row stride ps) . k */
void cardet_dw_plane(int32_t *acc, uint32_t as, const uint8_t *pad, uint32_t ps, const int8_t *k,
                     uint32_t oh, uint32_t ow, uint32_t s)
{
    for (uint32_t y = 0; y < oh; y++) {
        const uint8_t *r = pad + y * s * ps;
        for (uint32_t x = 0; x < ow; x++) {
            const uint8_t *p = r + x * s;
            acc[y * as + x] = p[0] * k[0] + p[1] * k[1] + p[2] * k[2]
                            + p[ps] * k[3] + p[ps + 1] * k[4] + p[ps + 2] * k[5]
                            + p[2 * ps] * k[6] + p[2 * ps + 1] * k[7] + p[2 * ps + 2] * k[8];
        }
    }
}
#endif

/* 1x1 convolution over n pixels: per output channel, accumulate input planes into acc. */
static void conv1x1(const struct layer *l, const uint8_t *model, const uint8_t *in, uint32_t n,
                    void *out, int32_t *acc, int head)
{
    const int8_t *wt = AT(model, l->w_off, int8_t);
    const int32_t *M = AT(model, l->m_off, int32_t);
    const int64_t *B = AT(model, l->b_off, int64_t);
    for (uint32_t oc = 0; oc < l->oc; oc++) {
        const int8_t *wr = wt + oc * l->ic;
        cardet_pw_accumulate(acc, in, wr, l->ic, n);
        const int32_t m = M[oc];
        const int64_t b = B[oc];
        if (head) {
            int32_t *o = (int32_t *)out + oc * n;
            for (uint32_t p = 0; p < n; p++)
                o[p] = requant(acc[p], m, b, l->shift);
        } else {
            cardet_requant_u8((uint8_t *)out + oc * n, acc, n, m, b, l->shift);
        }
    }
}

#ifndef CARDET_NEON
/* acc[p] = sum over ic of in[ic][p] * w[ic] */
void cardet_pw_accumulate(int32_t *acc, const uint8_t *in, const int8_t *w, uint32_t ic, uint32_t n)
{
    for (uint32_t p = 0; p < n; p++)
        acc[p] = 0;
    for (uint32_t c = 0; c < ic; c++) {
        const int32_t wc = w[c];
        const uint8_t *src = in + c * n;
        if (!wc)
            continue;
        for (uint32_t p = 0; p < n; p++)
            acc[p] += src[p] * wc;
    }
}
#endif

int32_t *cardet_infer(const uint8_t *model, uint8_t *work)
{
    if (!model_ok(model) || ((uintptr_t)work & 7))
        return 0;
    uint8_t *A = work + OFF_A, *Bf = work + OFF_B, *P3 = work + OFF_P3;
    int32_t *acc = (int32_t *)(work + OFF_ACC), *head = (int32_t *)(work + OFF_HEAD);
    uint8_t *pad = work + OFF_PAD;
    const uint8_t *in = work;
    uint8_t *out = A;
    uint32_t h = CARDET_IN_H, w = CARDET_IN_W;
    for (int i = 0; i < NLAYERS; i++) {
        const struct layer *l = layer_at(model, i);
        if (i == L_FPN_IN) {
            /* in = lateral projection (64 x 7 x 10); sum with P3 (64 x 14 x 20) at 2x nearest */
            uint32_t lh = h, lw = w;
            h = 14; w = 20;
            uint8_t *dst = (in == A) ? Bf : A;
            for (uint32_t c = 0; c < l->oc; c++)
                for (uint32_t y = 0; y < h; y++)
                    for (uint32_t x = 0; x < w; x++) {
                        int32_t t = P3[(c * h + y) * w + x] + in[(c * lh + (y >> 1)) * lw + (x >> 1)];
                        dst[(c * h + y) * w + x] = (uint8_t)((t >> 1) + (t & (t >> 1) & 1));
                    }
            in = dst;
        }
        uint32_t oh = (h + 2 * (l->k / 2) - l->k) / l->stride + 1;
        uint32_t ow = (w + 2 * (l->k / 2) - l->k) / l->stride + 1;
        if (i == L_HEAD)
            out = (uint8_t *)head;
        else if (i == L_P3)
            out = P3;
        else
            out = (in == A) ? Bf : A;
        if (l->k == 3)
            conv3x3(l, model, in, h, w, out, oh, ow, acc, pad);
        else
            conv1x1(l, model, in, oh * ow, out, acc, i == L_HEAD);
        in = out;
        h = oh; w = ow;
    }
    return head;
}

static int sig(const uint16_t *tab, int32_t v)
{
    int32_t i = (v - SIG_LO) >> 4;
    return tab[i < 0 ? 0 : i >= SIG_N ? SIG_N - 1 : i];
}

static int32_t ex(const uint32_t *tab, int32_t v)
{
    v = v < EXP_LO ? EXP_LO : v > EXP_HI ? EXP_HI : v;
    return (int32_t)tab[(v - EXP_LO) >> 4];
}

static int32_t clampi(int32_t v, int32_t hi)
{
    return v < 0 ? 0 : v > hi ? hi : v;
}

int cardet_decode(const uint8_t *model, const int32_t *head, uint32_t rw, uint32_t rh,
                  struct cardet_box *out, uint32_t max_det)
{
    if (!model_ok(model) || !head)
        return 0;
    const struct hdr *hd = (const struct hdr *)model;
    const uint16_t *st = AT(model, hd->sig_off, uint16_t);
    const uint32_t *et = AT(model, hd->exp_off, uint32_t);
    const int32_t n = CARDET_GRID_W * CARDET_GRID_H;
    const int32_t *obj = head, *tx = head + n, *ty = head + 2 * n, *tw = head + 3 * n, *th = head + 4 * n;
    struct cardet_box cand[MAX_CAND];
    uint16_t order[MAX_CAND];
    int nc = 0;
    for (int gy = 0; gy < CARDET_GRID_H; gy++)
        for (int gx = 0; gx < CARDET_GRID_W; gx++) {
            int i = gy * CARDET_GRID_W + gx;
            int32_t v = obj[i];
            if (v < hd->thr)
                continue;
            int peak = 1;
            for (int dy = -1; dy <= 1 && peak; dy++)
                for (int dx = -1; dx <= 1; dx++) {
                    int y = gy + dy, x = gx + dx;
                    if (y >= 0 && y < CARDET_GRID_H && x >= 0 && x < CARDET_GRID_W &&
                        obj[y * CARDET_GRID_W + x] > v) {
                        peak = 0;
                        break;
                    }
                }
            if (!peak || nc == MAX_CAND)
                continue;
            int32_t cx = ((gx << 16) + sig(st, tx[i])) >> 5;      /* Q8 input pixels */
            int32_t cy = ((gy << 16) + sig(st, ty[i])) >> 5;
            int32_t bw = ex(et, tw[i]) >> 1, bh = ex(et, th[i]) >> 1;
            const int32_t W8 = CARDET_IN_W << 8, H8 = CARDET_IN_H << 8;
            struct cardet_box *b = &cand[nc];
            b->x1 = (int16_t)((uint32_t)clampi(cx - bw, W8) * rw / (uint32_t)W8);
            b->y1 = (int16_t)((uint32_t)clampi(cy - bh, H8) * rh / (uint32_t)H8);
            b->x2 = (int16_t)((uint32_t)clampi(cx + bw, W8) * rw / (uint32_t)W8);
            b->y2 = (int16_t)((uint32_t)clampi(cy + bh, H8) * rh / (uint32_t)H8);
            b->score = (uint16_t)sig(st, v);
            b->rsv = 0;
            /* insertion by score, ties keep grid order */
            int j = nc++;
            while (j > 0 && cand[order[j - 1]].score < b->score) {
                order[j] = order[j - 1];
                j--;
            }
            order[j] = (uint16_t)(b - cand);
        }
    uint32_t kept = 0;
    for (int ci = 0; ci < nc && kept < max_det; ci++) {
        const struct cardet_box *b = &cand[order[ci]];
        int ok = 1;
        for (uint32_t k = 0; k < kept && ok; k++) {
            const struct cardet_box *o = &out[k];
            int32_t iw = (b->x2 < o->x2 ? b->x2 : o->x2) - (b->x1 > o->x1 ? b->x1 : o->x1);
            int32_t ih = (b->y2 < o->y2 ? b->y2 : o->y2) - (b->y1 > o->y1 ? b->y1 : o->y1);
            int32_t inter = (iw > 0 ? iw : 0) * (ih > 0 ? ih : 0);
            int32_t uni = (b->x2 - b->x1) * (b->y2 - b->y1) + (o->x2 - o->x1) * (o->y2 - o->y1) - inter;
            if (inter * 100 >= NMS_PCT * uni)
                ok = 0;
        }
        if (ok)
            out[kept++] = *b;
    }
    return (int)kept;
}

int cardet_run(const uint8_t *model, const uint8_t *src, uint32_t stride, uint32_t rw, uint32_t rh,
               uint8_t *work, struct cardet_box *out, uint32_t max_det)
{
    if (cardet_prep(model, src, stride, rw, rh, work))
        return -1;
    int32_t *head = cardet_infer(model, work);
    return head ? cardet_decode(model, head, rw, rh, out, max_det) : -1;
}
