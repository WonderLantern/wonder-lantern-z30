/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Shared manual focus rangefinder of a Z30 C 1.20. See docs/mf-rangefinder-api.md. */
#ifndef MF_RANGEFINDER_H
#define MF_RANGEFINDER_H
#include <stdint.h>

enum mf_status {
    MF_INVALID,   /* no usable measurement, too old, or not in photo MF live view */
    MF_WEAK,      /* a measurement that may be shown, never used to release */
    MF_OUT,       /* reliable, out of focus */
    MF_PENDING,   /* reliable and near focus, first cycle */
    MF_CONFIRMED, /* reliable and near focus in consecutive cycles at one focus point */
    MF_BUSY       /* a new cycle is being published: keep the previous answer, read again */
};
struct mf_sample {
    uint32_t seq;     /* measurement cycle, 0 before the first one */
    uint32_t ms;      /* camera millisecond clock at the end of the measurement */
    uint32_t xy;      /* focus point cell, x | y << 16 */
    int32_t defocus;  /* signed stock units, 0 when invalid */
    uint32_t grade;   /* 0 and 1 reliable, 2 weak, 3 none */
    uint32_t status;  /* enum mf_status */
};
_Static_assert(sizeof(struct mf_sample) == 24, "MF rangefinder interface 1");
/* Any task. Never waits, writes only *out and returns out->status. */
typedef uint32_t (*mf_read_fn)(struct mf_sample *out);
#endif
