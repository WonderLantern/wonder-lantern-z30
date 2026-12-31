/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Pure-integer BirdNet (b7m, QNN2) + BirdEyeNet (be24, QNN1) runtime for Z30. */
#ifndef BIRD_FUSE_H
#define BIRD_FUSE_H
#include <stdint.h>
#include "../face_fuse/face_fuse.h"

enum { BIRD_OFF = 0, BIRD_ANIMAL_ADD = 1, BIRD_ONLY = 2 };

#ifndef BIRD_EVERY_DEFAULT
#define BIRD_EVERY_DEFAULT 4u
#endif
#ifndef BIRD_SURE_DEFAULT
#define BIRD_SURE_DEFAULT 2u
#endif

uint32_t bird_init(const void *bird_model, const void *bird_eye_model,
                   uint8_t *shared_arena, uint8_t *shared_eye_arena);
#if defined(BIRD_FLOW) && defined(BIRD_BUILTIN)
void bird_monitor(volatile uint32_t *words);
void bird_profile(uint32_t profile);
#endif
#ifdef BIRD_BUILTIN
void bird_pause(void);
void bird_cancel(void);
#endif
void bird_frame(const struct seen *f, uint32_t mode);
void bird_publish(uint32_t ctx, uint32_t mode);
int bird_task_step(void);
int bird_busy(void);
#ifdef BIRD_INJECT
int bird_inject_waits(void);
void bird_inject_record(volatile uint32_t *to, uint32_t ctx, uint32_t stock_had, uint32_t stock_eyes);
#endif
#endif
