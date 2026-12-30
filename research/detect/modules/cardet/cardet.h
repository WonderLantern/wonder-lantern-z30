/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Car detector for the Z30 CPU. See cardet.c and research/detect/cardet.py. */
#ifndef CARDET_H
#define CARDET_H
#include <stdint.h>

#define CARDET_IN_W     160
#define CARDET_IN_H     112
#define CARDET_GRID_W   20
#define CARDET_GRID_H   14
#define CARDET_MAX_CAND 72

/* Box in region pixels (the rw x rh area given to cardet_prep / cardet_run). score is the
 * object probability in Q16. */
struct cardet_box {
    int16_t x1, y1, x2, y2;
    uint16_t score, rsv;
};
_Static_assert(sizeof(struct cardet_box) == 12, "box layout");

/* Work buffer size for this model (0: model not usable). The buffer must be 8-aligned. */
uint32_t cardet_work_size(const uint8_t *model);
/* Scale the rw x rh region (row stride `stride`) into the input image at the start of work.
 * Returns 0 on success. */
int cardet_prep(const uint8_t *model, const uint8_t *src, uint32_t stride, uint32_t rw, uint32_t rh,
                uint8_t *work);
/* Run the network on the input image in work; returns the head (5 x 14 x 20 int32, Q8 logits)
 * inside work, or 0. */
int32_t *cardet_infer(const uint8_t *model, uint8_t *work);
/* Boxes above the model's threshold after peak picking and NMS, best first. Returns the count. */
int cardet_decode(const uint8_t *model, const int32_t *head, uint32_t rw, uint32_t rh,
                  struct cardet_box *out, uint32_t max_det);
/* prep + infer + decode. Returns the box count, or -1. */
int cardet_run(const uint8_t *model, const uint8_t *src, uint32_t stride, uint32_t rw, uint32_t rh,
               uint8_t *work, struct cardet_box *out, uint32_t max_det);

/* Inner loops (scalar in cardet.c, NEON in cardet_neon.c); identical results. */
void cardet_pw_accumulate(int32_t *acc, const uint8_t *in, const int8_t *w, uint32_t ic, uint32_t n);
void cardet_dw_plane(int32_t *acc, uint32_t as, const uint8_t *pad, uint32_t ps, const int8_t *k,
                     uint32_t oh, uint32_t ow, uint32_t s);
void cardet_requant_u8(uint8_t *out, const int32_t *acc, uint32_t n, int32_t m, int64_t b, uint32_t shift);
#endif
