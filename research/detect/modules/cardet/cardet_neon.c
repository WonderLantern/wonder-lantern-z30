/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* NEON inner loops for cardet.c (built with build.sh OUT neon). Same integer results as the
 * scalar code: uint8 inputs widen to int16 (exact, <= 255), products accumulate in int32. */
#include <arm_neon.h>
#include "cardet.h"

/* acc[p] = sum over ic of in[ic][p] * w[ic]. 16 pixels per pass in four int32x4 registers;
 * weights widen 8 at a time so each input plane costs one load, two widens and four
 * multiply-accumulates by lane. */
#define PW_STEP(wd, lane)                                                           do {                                                                                uint8x16_t v = vld1q_u8(src);                                                   int16x8_t lo = vreinterpretq_s16_u16(vmovl_u8(vget_low_u8(v)));                 int16x8_t hi = vreinterpretq_s16_u16(vmovl_u8(vget_high_u8(v)));                a0 = vmlal_lane_s16(a0, vget_low_s16(lo), wd, lane);                            a1 = vmlal_lane_s16(a1, vget_high_s16(lo), wd, lane);                           a2 = vmlal_lane_s16(a2, vget_low_s16(hi), wd, lane);                            a3 = vmlal_lane_s16(a3, vget_high_s16(hi), wd, lane);                           src += n;                                                                   } while (0)

void cardet_pw_accumulate(int32_t *acc, const uint8_t *in, const int8_t *w, uint32_t ic, uint32_t n)
{
    const uint32_t ic8 = ic & ~7u;
    uint32_t p = 0;
    for (; p + 16 <= n; p += 16) {
        int32x4_t a0 = vdupq_n_s32(0), a1 = a0, a2 = a0, a3 = a0;
        const uint8_t *src = in + p;
        uint32_t c = 0;
        for (; c < ic8; c += 8) {
            int16x8_t wv = vmovl_s8(vld1_s8(w + c));
            int16x4_t wl = vget_low_s16(wv), wh = vget_high_s16(wv);
            PW_STEP(wl, 0); PW_STEP(wl, 1); PW_STEP(wl, 2); PW_STEP(wl, 3);
            PW_STEP(wh, 0); PW_STEP(wh, 1); PW_STEP(wh, 2); PW_STEP(wh, 3);
        }
        for (; c < ic; c++) {
            int16x4_t wd = vdup_n_s16(w[c]);
            PW_STEP(wd, 0);
        }
        vst1q_s32(acc + p, a0);
        vst1q_s32(acc + p + 4, a1);
        vst1q_s32(acc + p + 8, a2);
        vst1q_s32(acc + p + 12, a3);
    }
    for (; p < n; p++) {
        int32_t s = 0;
        const uint8_t *src = in + p;
        for (uint32_t c = 0; c < ic; c++, src += n)
            s += *src * w[c];
        acc[p] = s;
    }
}

static inline int16x8_t widen(uint8x8_t v)
{
    return vreinterpretq_s16_u16(vmovl_u8(v));
}

/* 8 outputs per pass. Stride 1: three shifted loads per row. Stride 2: vld2 splits even / odd
 * columns (taps 0, 1) and a second vld2 two bytes on gives tap 2. */
void cardet_dw_plane(int32_t *acc, uint32_t as, const uint8_t *pad, uint32_t ps, const int8_t *k,
                     uint32_t oh, uint32_t ow, uint32_t s)
{
    for (uint32_t y = 0; y < oh; y++) {
        const uint8_t *r = pad + y * s * ps;
        int32_t *dst = acc + y * as;
        for (uint32_t x = 0; x < ow; x += 8) {
            int32x4_t a0 = vdupq_n_s32(0), a1 = a0;
            for (int dy = 0; dy < 3; dy++) {
                const uint8_t *p = r + dy * ps + x * s;
                int16x8_t t0, t1, t2;
                if (s == 1) {
                    t0 = widen(vld1_u8(p));
                    t1 = widen(vld1_u8(p + 1));
                    t2 = widen(vld1_u8(p + 2));
                } else {
                    uint8x8x2_t e = vld2_u8(p);
                    t0 = widen(e.val[0]);
                    t1 = widen(e.val[1]);
                    t2 = widen(vld2_u8(p + 2).val[0]);
                }
                const int8_t *kr = k + dy * 3;
                a0 = vmlal_n_s16(a0, vget_low_s16(t0), kr[0]);
                a1 = vmlal_n_s16(a1, vget_high_s16(t0), kr[0]);
                a0 = vmlal_n_s16(a0, vget_low_s16(t1), kr[1]);
                a1 = vmlal_n_s16(a1, vget_high_s16(t1), kr[1]);
                a0 = vmlal_n_s16(a0, vget_low_s16(t2), kr[2]);
                a1 = vmlal_n_s16(a1, vget_high_s16(t2), kr[2]);
            }
            vst1q_s32(dst + x, a0);
            vst1q_s32(dst + x + 4, a1);
        }
    }
}

/* out = clamp((acc * m + b) >> shift, 0, 255): 64-bit products, arithmetic shift (vshl by a
 * negative count), then saturating narrows (negative -> 0, > 255 -> 255). */
void cardet_requant_u8(uint8_t *out, const int32_t *acc, uint32_t n, int32_t m, int64_t b, uint32_t shift)
{
    const int32x2_t mv = vdup_n_s32(m);
    const int64x2_t bv = vdupq_n_s64(b), sv = vdupq_n_s64(-(int64_t)shift);
    uint32_t p = 0;
    for (; p + 8 <= n; p += 8) {
        int32x4_t x0 = vld1q_s32(acc + p), x1 = vld1q_s32(acc + p + 4);
        int64x2_t q0 = vshlq_s64(vaddq_s64(vmull_s32(vget_low_s32(x0), mv), bv), sv);
        int64x2_t q1 = vshlq_s64(vaddq_s64(vmull_s32(vget_high_s32(x0), mv), bv), sv);
        int64x2_t q2 = vshlq_s64(vaddq_s64(vmull_s32(vget_low_s32(x1), mv), bv), sv);
        int64x2_t q3 = vshlq_s64(vaddq_s64(vmull_s32(vget_high_s32(x1), mv), bv), sv);
        int32x4_t r0 = vcombine_s32(vmovn_s64(q0), vmovn_s64(q1));
        int32x4_t r1 = vcombine_s32(vmovn_s64(q2), vmovn_s64(q3));
        vst1_u8(out + p, vqmovn_u16(vcombine_u16(vqmovun_s32(r0), vqmovun_s32(r1))));
    }
    for (; p < n; p++) {
        int32_t v = (int32_t)(((int64_t)acc[p] * m + b) >> shift);
        out[p] = v < 0 ? 0 : v > 255 ? 255 : (uint8_t)v;
    }
}
