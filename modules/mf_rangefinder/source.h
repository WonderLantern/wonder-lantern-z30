/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Private to the rangefinder: what the hooks in features/photo/mf_rangefinder.py store. */
#ifndef MF_SOURCE_H
#define MF_SOURCE_H
#include "mf_rangefinder.h"
#include <stddef.h>
typedef uint32_t u32;
typedef volatile u32 vu;

/* Filled around the stock stage 12 and its decision function. */
struct mf_stage {
    u32 gen, frame, rc, native;            /* native: the stock result word M+1B4 */
    u32 applied;                           /* 0 no decision, 1 stock tolerance, 2 trial tolerance */
    u32 residual, grade, tolerance, condition, decision_rc, compared, verdict;
};
struct mf_source {
    u32 generation, ms, defocus, grade, frame;  /* odd generation: measurement being stored */
    u32 stage_seq;                              /* odd: stage 12 running */
    struct mf_stage stage;
    struct mf_sample latest;
};
_Static_assert(offsetof(struct mf_source, stage) == 24, "hook offsets");
_Static_assert(offsetof(struct mf_source, latest) == 72, "hook offsets");
_Static_assert(sizeof(struct mf_source) == 96, "hook offsets");

/* One finished cycle. The judgement reads nothing else, so that logs can be replayed. */
struct mf_cycle {
    u32 usable;                            /* right mode, and memory still shows this cycle */
    u32 gen, now, ms, frame, defocus, grade;
    u32 cell, main_xy;                     /* the focus point, and the point of the main result */
    u32 point_ok, point_xy, point_defocus, point_kind;
    struct mf_stage stage;
};
_Static_assert(sizeof(struct mf_cycle) == 100, "replay layout");
#endif
