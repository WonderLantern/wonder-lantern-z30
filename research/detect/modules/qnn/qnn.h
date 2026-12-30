/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* int8 inference for the Cortex-A7 without NEON/VFP. See qnn.c and research/detect/qnn.py. */
#ifndef QNN_H
#define QNN_H
#include <stdint.h>
#pragma GCC visibility push(hidden)      /* no GOT for addresses */

enum { QNN_CONV3 = 1, QNN_DW3, QNN_PW, QNN_ADD, QNN_UPADD, QNN_ADD_SIGNED, QNN_UPADD_SIGNED };

struct qnn_op {
    uint8_t type, stride, dil, rsv;
    uint16_t ic, oc, ih, iw, oh, ow;
    uint32_t in, in2, out;           /* arena offsets */
    uint32_t w, rq;                  /* model offsets */
};
_Static_assert(sizeof(struct qnn_op) == 36, "qnn.py OP");

struct qnn_model {
    uint32_t magic, bytes, nops, arena, input, scratch, slice[3], out[2], out_len[2], macs, hash, rsv;
    struct qnn_op op[];
};
_Static_assert(sizeof(struct qnn_model) == 64, "qnn.py HEAD");
#define QNN_MAGIC 0x314E4E51u        /* "QNN1" */
#define QNN_MAGIC_V2 0x324E4E51u     /* "QNN2" (3 outputs; 3rd offset in rsv, length from last op) */

/* Two pixels of a 1x1 convolution, all output channels (qnn_pw2.S). */
struct qnn_rq { int32_t m; uint32_t lo; int32_t hi; };
void qnn_pw2(const uint8_t *a, const uint8_t *b, const int16_t *w, const struct qnn_rq *rq,
             uint8_t *oa, uint8_t *ob, uint32_t ic4, uint32_t oc2);
/* One output pixel of a 3x3 depthwise convolution (qnn_dw4.S). */
void qnn_dw4(const uint8_t *p, uint32_t dx, uint32_t dy, const int16_t *w, const struct qnn_rq *rq,
             uint8_t *out, uint32_t n4);

/* Run ops [first, last) of the model on the 8-aligned arena. */
void qnn_run(const struct qnn_model *m, uint8_t *arena, uint32_t first, uint32_t last);
#ifdef BIRD_HYBRID
/* Run op 0 directly from a packed, word-aligned image outside the arena.
 * Only for a DW3 stem with no other consumers of the input tensor. */
void qnn_input_dw3(const struct qnn_model *m, uint8_t *arena, const uint8_t *input);
/* Score channel of a 12-output pointwise head with 20 or 24 inputs.
 * Geometry is left untouched until the decoder requests a pair of cells. */
void qnn_scores12(const struct qnn_model *m, uint8_t *arena, uint32_t index);
#endif
/* Hash of the model's outputs (compared with m->hash for the test frame). */
uint32_t qnn_hash(const struct qnn_model *m, const uint8_t *arena);
/* Z30 detector window, packed as 4x4 cells. Source is 384x256 with
 * active pixels at x=32, vertically centered. Compact uses a 320x224 crop. */
void qnn_pack_window(const volatile uint32_t *src, uint32_t w, uint32_t h,
                     uint32_t *out, uint32_t compact);
/* The whole 384 x 256 frame -> 144 x 96, space-to-depth (72 x 48 x 4). */
void qnn_prep_frame(const uint8_t *src, uint32_t stride, uint8_t *out);
/* The square of `size` pixels at (x, y), clamped to the frame -> 48 x 48 (24 x 24 x 4). */
void qnn_prep_roi(const uint8_t *src, uint32_t stride, int32_t x, int32_t y, int32_t size, uint8_t *out);
#pragma GCC visibility pop
#endif
