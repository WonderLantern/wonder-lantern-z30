/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Our face detector next to the stock one: dsp_inject.c calls these when built with -DFUSE. */
#ifndef FACE_FUSE_H
#define FACE_FUSE_H
#include <stdint.h>

#define FUSED 2720u                      /* bytes fuse_record writes: 16 words, KEEP x 5, RECORDED x 8 */

/* Words of the pool's header, from FUSE_WORDS on. */
#define FUSE_WORDS 40u
enum { F_MODE, F_EVERY, F_THRESHOLD, F_STATE, F_RUNS, F_PREP, F_PREP_MAX, F_RUN, F_RUN_MAX, F_DECODE, F_HOOK, F_HOOK_MAX,
       F_ADDED, F_LATE, F_AGE_MAX, F_CANDIDATES,
       F_HOLD,                          /* a face reported a moment ago stays with a score this much below the threshold */
       F_FILLED, F_EYES, F_STEADY,      /* detections with nothing but ours, with eyes on one of ours, kept by F_HOLD */
       F_WORDS };
enum { F_OFF, F_WATCH, F_ADD };          /* F_MODE (host): nothing, work out only, and add faces to the stock list */

struct seen { uint32_t base, w, h, id; };       /* a frame; id: of a test picture, 0 for the camera's own */

uint32_t fuse_start(volatile uint32_t *words, const void *model, const void *fusion);
void fuse_frame(const struct seen *f, uint32_t space);      /* the whole-frame command is about to go out */
void fuse_reply(void);                                      /* the coprocessor has finished it */
void fuse_collect(void);                                    /* before the next command: its candidates are still there */
void fuse_list(uint32_t ctx);                               /* the stock list is complete: work out and add, once */
void fuse_published(uint32_t ctx);                          /* publish entry, after fuse_list */
int fuse_waits(void);                                       /* our network is not through with this test picture yet */
void fuse_record(volatile uint32_t *to, uint32_t ctx);
#endif
