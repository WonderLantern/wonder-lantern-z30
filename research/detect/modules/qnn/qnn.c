/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* int8 inference engine for the camera's Cortex-A7, ARMv7 DSP instructions only (no NEON/VFP).
 *
 * Activations are uint8 with zero point 0, channels last, channel counts multiples of 4, even
 * pixel counts. Weights are int8 stored as int16 pairs in kernel order. Every convolution ends
 * in usat8((acc * M + B) >> 34); additions saturate, so both sides share one scale.
 * research/detect/qnn.py builds the models and holds the reference this must match byte for byte.
 * Freestanding, position independent, no global state.
 */
#include <arm_acle.h>
#include "qnn.h"

#define AT(m, off, type) ((const type *)((const uint8_t *)(m) + (off)))
typedef uint32_t __attribute__((may_alias)) word;

static void fill0(uint8_t *d, uint32_t n)
{
    for (word *p = (word *)d, *e = (word *)(d + n); p < e; p++)
        *p = 0;
}

static void copy(uint8_t *d, const uint8_t *s, uint32_t n)
{
    for (uint32_t i = 0; i < n; i += 4)
        *(word *)(d + i) = *(const word *)(s + i);
}

/* `in` behind a zero border of `p` pixels; returns the row stride. */
static uint32_t pad(uint8_t *d, const uint8_t *in, const struct qnn_op *o, uint32_t p)
{
    const uint32_t row = o->iw * o->ic, side = p * o->ic, ps = row + 2 * side;
    fill0(d, p * ps);
    d += p * ps;
    for (uint32_t y = 0; y < o->ih; y++, d += ps, in += row) {
        fill0(d, side);
        copy(d + side, in, row);
        fill0(d + side + row, side);
    }
    fill0(d, p * ps);
    return ps;
}

static void pw(const struct qnn_model *m, const struct qnn_op *o, uint8_t *arena)
{
    const uint8_t *in = arena + o->in;
    uint8_t *out = arena + o->out;
    for (uint32_t n = o->oh * o->ow; n; n -= 2, in += 2 * o->ic, out += 2 * o->oc)
        qnn_pw2(in, in + o->ic, AT(m, o->w, int16_t), AT(m, o->rq, struct qnn_rq), out, out + o->oc,
                o->ic / 4, o->oc / 2);
}

/* Full 3x3 convolution of a 4-channel input: gather each 36-byte window, then it is a 1x1. */
static void conv3(const struct qnn_model *m, const struct qnn_op *o, uint8_t *arena)
{
    uint8_t *buf = arena + m->scratch, *out = arena + o->out;
    const uint32_t ps = pad(buf, arena + o->in, o, 1);
    word win[2][9];
    uint32_t k = 0;
    for (uint32_t y = 0; y < o->oh; y++)
        for (uint32_t x = 0; x < o->ow; x++) {
            const uint8_t *p = buf + y * o->stride * ps + x * o->stride * 4;
            for (uint32_t r = 0; r < 3; r++, p += ps) {
                win[k][3 * r] = ((const word *)p)[0];
                win[k][3 * r + 1] = ((const word *)p)[1];
                win[k][3 * r + 2] = ((const word *)p)[2];
            }
            if (k ^= 1)
                continue;
            qnn_pw2((const uint8_t *)win[0], (const uint8_t *)win[1], AT(m, o->w, int16_t),
                    AT(m, o->rq, struct qnn_rq), out, out + o->oc, 9, o->oc / 2);
            out += 2 * o->oc;
        }
}

static void dw3(const struct qnn_model *m, const struct qnn_op *o, uint8_t *arena)
{
    uint8_t *buf = arena + m->scratch, *out = arena + o->out;
    const uint32_t ps = pad(buf, arena + o->in, o, o->dil);
    for (uint32_t y = 0; y < o->oh; y++)
        for (uint32_t x = 0; x < o->ow; x++, out += o->oc)
            qnn_dw4(buf + y * o->stride * ps + x * o->stride * o->ic, o->dil * o->ic, o->dil * ps,
                    AT(m, o->w, int16_t), AT(m, o->rq, struct qnn_rq), out, o->ic / 4);
}

static void add(const struct qnn_op *o, uint8_t *arena)
{
    const word *a = (const word *)(arena + o->in), *b = (const word *)(arena + o->in2);
    word *d = (word *)(arena + o->out);
    for (uint32_t n = o->oh * o->ow * o->oc / 4; n; n--)
        *d++ = __uqadd8(*a++, *b++);
}

/* in (oh x ow) + in2 (half size) at 2x nearest */
static void upadd(const struct qnn_op *o, uint8_t *arena)
{
    const word *a = (const word *)(arena + o->in), *b = (const word *)(arena + o->in2);
    word *d = (word *)(arena + o->out);
    const uint32_t c4 = o->oc / 4;
    for (uint32_t y = 0; y < o->oh; y++)
        for (uint32_t x = 0; x < o->ow; x++) {
            const word *s = b + ((y >> 1) * (o->ow >> 1) + (x >> 1)) * c4;
            for (uint32_t c = 0; c < c4; c++)
                *d++ = __uqadd8(*a++, s[c]);
        }
}

static inline word add_s4(word a, word b)
{
    word pos = __uqsub8(b, 0x80808080u);
    word neg = __uqsub8(0x80808080u, b);
    return __uqsub8(__uqadd8(a, pos), neg);
}

static void add_signed(const struct qnn_op *o, uint8_t *arena)
{
    const word *a = (const word *)(arena + o->in), *b = (const word *)(arena + o->in2);
    word *d = (word *)(arena + o->out);
    for (uint32_t n = o->oh * o->ow * o->oc / 4; n; n--)
        *d++ = add_s4(*a++, *b++);
}

static void upadd_signed(const struct qnn_op *o, uint8_t *arena)
{
    const word *a = (const word *)(arena + o->in), *b = (const word *)(arena + o->in2);
    word *d = (word *)(arena + o->out);
    const uint32_t c4 = o->oc / 4;
    for (uint32_t y = 0; y < o->oh; y++)
        for (uint32_t x = 0; x < o->ow; x++) {
            const word *s = b + ((y >> 1) * (o->ow >> 1) + (x >> 1)) * c4;
            for (uint32_t c = 0; c < c4; c++)
                *d++ = add_s4(*a++, s[c]);
        }
}

void qnn_run(const struct qnn_model *m, uint8_t *arena, uint32_t first, uint32_t last)
{
    for (const struct qnn_op *o = m->op + first; o < m->op + last; o++) {
        if (o->type == QNN_CONV3)
            conv3(m, o, arena);
        else if (o->type == QNN_DW3)
            dw3(m, o, arena);
        else if (o->type == QNN_PW)
            pw(m, o, arena);
        else if (o->type == QNN_ADD)
            add(o, arena);
        else if (o->type == QNN_UPADD)
            upadd(o, arena);
        else if (o->type == QNN_ADD_SIGNED)
            add_signed(o, arena);
        else if (o->type == QNN_UPADD_SIGNED)
            upadd_signed(o, arena);
    }
}

uint32_t qnn_hash(const struct qnn_model *m, const uint8_t *arena)
{
    uint32_t h = 2166136261u;
    for (uint32_t k = 0; k < 2; k++)
        for (uint32_t i = 0; i < m->out_len[k]; i++)
            h = (h ^ arena[m->out[k] + i]) * 16777619u;
    if (m->magic == QNN_MAGIC_V2 && m->nops) {
        const struct qnn_op *last = &m->op[m->nops - 1u];
        uint32_t len = (uint32_t)last->oh * last->ow * last->oc;
        for (uint32_t i = 0; i < len; i++)
            h = (h ^ arena[m->rsv + i]) * 16777619u;
    }
    return h;
}

static inline uint8_t mean4(const uint8_t *a, const uint8_t *b, uint32_t x)
{
    return (uint8_t)((a[x] + a[x + 1] + b[x] + b[x + 1] + 2) >> 2);
}

/* 8 source pixels give 3: the 2x2 mean at 0, 2 and 5 on both axes. */
void qnn_prep_frame(const uint8_t *src, uint32_t stride, uint8_t *out)
{
    for (uint32_t y = 0; y < 96; y++) {
        const uint8_t *a = src + (y * 8 / 3) * stride, *b = a + stride;
        uint8_t *d = out + (y >> 1) * 288 + (y & 1) * 2;
        for (uint32_t x = 0; x < 384; x += 16, d += 12) {
            d[0] = mean4(a, b, x);
            d[1] = mean4(a, b, x + 2);
            d[4] = mean4(a, b, x + 5);
            d[5] = mean4(a, b, x + 8);
            d[8] = mean4(a, b, x + 10);
            d[9] = mean4(a, b, x + 13);
        }
    }
}

static inline uint32_t clamp(int32_t v, int32_t hi)
{
    return (uint32_t)(v < 0 ? 0 : v > hi ? hi : v);
}

void qnn_prep_roi(const uint8_t *src, uint32_t stride, int32_t x, int32_t y, int32_t size, uint8_t *out)
{
    uint16_t col[48];
    const int32_t step = size * 256 / 48;
    for (int32_t i = 0; i < 48; i++)
        col[i] = (uint16_t)clamp(x + ((i * step + step / 2 - 128) >> 8), 382);
    for (int32_t j = 0; j < 48; j++) {
        const uint8_t *a = src + clamp(y + ((j * step + step / 2 - 128) >> 8), 254) * stride, *b = a + stride;
        uint8_t *d = out + (j >> 1) * 96 + (j & 1) * 2;
        for (uint32_t i = 0; i < 48; i += 2, d += 4) {
            d[0] = mean4(a, b, col[i]);
            d[1] = mean4(a, b, col[i + 1]);
        }
    }
}

void qnn_pack_window(const volatile uint32_t *src, uint32_t w, uint32_t h,
                     uint32_t *out, uint32_t compact)
{
    const uint32_t width = compact ? 320u : 384u, height = compact ? 224u : 256u;
    const uint32_t top = (256u - height) / 2u, left = compact ? 0u : 32u;
    if ((w != 288u && w != 320u) || h > 256u || h == 0 || (h & 1u)) return;
    const uint32_t y0 = h < height ? (height - h) / 2u : 0u;
    const uint32_t y1 = height - y0;
    /* A group of four complete rows occupies width consecutive words.
     * Clear only margins, except at partially covered groups. A full
     * 320x224 crop therefore needs no grey prefill at all. */
    if (left || width != w || y0) {
        for (uint32_t y = 0; y < height; y += 4) {
            uint32_t *p = out + (y >> 2) * width;
            uint32_t end = (y < y0 || y + 4 > y1) ? 0 : left + w;
            for (uint32_t j = 0; j < left && end; j++) p[j] = 0x6E6E6E6Eu;
            for (uint32_t j = end; j < width; j++) p[j] = 0x6E6E6E6Eu;
        }
    }
    for (uint32_t y = y0; y < y1; y++) {
        const volatile uint32_t *s = src + (y + top) * 96u + 8u, *e = s + w / 4u;
        uint32_t *d = out + (y >> 2) * width + left + (y & 3u);
        while (s < e) {
            register uint32_t a __asm__("r3"), b __asm__("r4"), c __asm__("r5"), g __asm__("r6");
            __asm__ volatile("ldmia %4!, {r3, r4, r5, r6}" : "=r"(a), "=r"(b), "=r"(c), "=r"(g), "+l"(s) :: "memory");
            d[0] = a; d[4] = b; d[8] = c; d[12] = g;
            d += 16;
        }
    }
}
