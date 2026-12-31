/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Our face detector next to the stock one: dsp_inject.c calls these when built with -DFUSE. */
#ifndef FACE_FUSE_H
#define FACE_FUSE_H
#include <stdint.h>

#define FUSED 2768u                      /* bytes fuse_record writes: 16 words, KEEP x 5, RECORDED x 8, the looks: 12 */

/* Words of the pool's header, from FUSE_WORDS on. */
#define FUSE_WORDS 40u
enum { F_MODE, F_EVERY, F_THRESHOLD, F_STATE, F_RUNS, F_PREP, F_PREP_MAX, F_RUN, F_RUN_MAX, F_DECODE, F_HOOK, F_HOOK_MAX,
       F_ADDED, F_LATE, F_AGE_MAX, F_CANDIDATES,
       F_HOLD,                          /* a face reported a moment ago stays with a score this much below the threshold */
       F_FILLED, F_EYES, F_STEADY,      /* detections with nothing but ours, with eyes on one of ours, kept by F_HOLD */
       F_LOOKS, F_LOOK, F_LOOK_MAX,     /* second looks, us for one */
       F_CUT_MAX,                       /* us in the hook to pick and copy them */
       F_WORDS };
_Static_assert(FUSE_WORDS + F_WORDS <= 64u, "the host's list follows");
/* Words before FUSE_WORDS. */
enum { F_SURE = -5,                      /* a new face must be found by so many runs of our network in a row */
       F_UNSURE,                        /* places above the threshold that wait for that */
       F_SHOTS, F_SHOTS_AT,             /* pictures taken of new faces since power-on; where they are in the pool */
       F_FOLLOW_MAX };                  /* us in the hook to move our boxes with the picture */
#define SHOTS 512u                       /* the newest ones: 16 words, SHOT x SHOT pixels */
#define SHOT 64u
#define SHOT_BYTES (64u + SHOT * SHOT)
enum { F_OFF, F_WATCH, F_ADD };          /* F_MODE (host): nothing, work out only, and add faces to the stock list */

struct seen { uint32_t base, w, h, id; };       /* a frame; id: of a test picture, 0 for the camera's own */

#ifdef BIRD_BUILTIN
uint32_t fuse_prepare(volatile uint32_t *words, const void *model, const void *fusion, const void *chooser,
                      const void *eye, void *shots);
void fuse_cancel(void);
uint32_t fuse_launch(void);
#else
uint32_t fuse_start(volatile uint32_t *words, const void *model, const void *fusion, const void *chooser,
                    const void *eye, void *shots);
#endif
void fuse_frame(const struct seen *f, uint32_t space);      /* the whole-frame command is about to go out */
void fuse_reply(void);                                      /* the coprocessor has finished it */
void fuse_collect(void);                                    /* before the next command: its candidates are still there */
void fuse_list(uint32_t ctx);                               /* the stock list is complete: work out and add, once */
void fuse_published(uint32_t ctx);                          /* publish entry, after fuse_list */
int fuse_waits(void);                                       /* our network is not through with this test picture yet */
void fuse_record(volatile uint32_t *to, uint32_t ctx);
#ifdef BIRD_BUILTIN
typedef int (*fuse_extra_step_fn)(void);
void fuse_pause(void);
void fuse_set_extra(fuse_extra_step_fn fn);
void fuse_get_shared(uint8_t **arena_out, uint32_t *arena_bytes,
                     uint8_t **eye_arena_out, uint32_t *eye_bytes,
                     volatile uint32_t **busy_out);
#endif
#endif
