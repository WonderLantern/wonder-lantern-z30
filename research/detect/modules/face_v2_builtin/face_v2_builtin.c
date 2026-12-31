/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Unified built-in FaceNetV2 (v2_9m + chooser + eye_e16) & BirdNet (b7m + be24) wrapper for WL.PATCH.
 *
 * Uses the exact real Z30 coprocessor command block layout (0x100AD0CA):
 *   +0x04 window top-left address, +0x10 stride (384), +0x18 height, +0x1C width.
 * Zero 4-16 MiB USB pool, zero 2 MiB shots buffer; both models share one 226 KB arena,
 * one eye arena, and one background WLFFUSE task.
 */
#include "../dsp_log/z30_research.h"
#include "../face_fuse/face_fuse.h"
#include "bird_fuse.h"
#include "../qnn/qnn.h"

#define WORK_AREA ((volatile uint32_t *)0xC18087D0u)
#define WORK_BYTES 0x1900000u
#define DRAM_LO 0x80100000u
#define DRAM_HI 0xEE000000u
#define STRIDE 384u
#define ROWS 256u
#define PICTURE (STRIDE * ROWS)
#define WORKSPACE 0x28000u

typedef uint32_t (*choice_fn_t)(void);

struct face_v2_cfg {
    volatile uint32_t *cell;
    choice_fn_t face_choice;
    const void *face_model;
    const void *face_fusion;
    const void *face_chooser;
    const void *face_eye;
    choice_fn_t bird_choice;
    const void *bird_model;
    const void *bird_eye;
};

static volatile uint32_t g_words[64];
static volatile uint32_t *g_face_busy;
static choice_fn_t g_face_choice;
static choice_fn_t g_bird_choice;
static uint32_t g_face_ready;
static uint32_t g_bird_ready;
static uint32_t g_frame_bird;
static uint32_t g_started;
#ifdef BIRD_FLOW
static volatile uint32_t *g_face_monitor;
#endif

static uint32_t rd(uint32_t a) { return *(const volatile uint32_t *)a; }

static int dram(uint32_t a, uint32_t n)
{
    return !(a & 3u) && a >= DRAM_LO && n <= DRAM_HI - DRAM_LO && a <= DRAM_HI - n;
}

/* Matches real Z30 firmware 0x100AD0CA / dsp_inject.c for both 0x9100 (People) and 0x92C0 (Animal). */
static uint32_t frame_of(uint32_t block, uint32_t *w, uint32_t *h)
{
    uint32_t addr = rd(block + 0x04u), stride = rd(block + 0x10u), area = *WORK_AREA, base;
    *w = rd(block + 0x1Cu);
    *h = rd(block + 0x18u);
    base = addr - 32u - (ROWS - *h) / 2u * STRIDE;
    if (stride != STRIDE || (*w != 320u && *w != 288u) || *h > ROWS || *h < 128u ||
        (*h & 1u) || (base & 0xFFu) || !dram(area, WORK_BYTES) ||
        base < area || base - area > WORK_BYTES - PICTURE)
        return 0;
    return base;
}

static void mailbox(uint32_t w0, uint32_t w1, uint32_t w2, uint32_t kind)
{
    (void)w2;
    if (kind == 0u) {
        if (g_face_ready) fuse_collect();
#ifdef BIRD_FLOW
        if (g_face_monitor) {
            g_face_monitor[0] = g_words[FUSE_WORDS + F_RUNS];
            g_face_monitor[1] = g_words[FUSE_WORDS + F_RUN];
        }
#endif
        if (w0 == 0x9100u || w0 == 0x92C0u) {
            uint32_t bmode = (g_bird_ready && g_bird_choice) ? g_bird_choice() : 0u;
#ifdef BIRD_FLOW
            bird_profile(bmode);
            bmode = bmode >= 2u && bmode <= 4u ? BIRD_ONLY : BIRD_OFF;
#endif
            uint32_t fon = (g_face_ready && g_face_choice) ? g_face_choice() : 0u;
            int use_bird = (bmode == BIRD_ONLY) || (bmode == BIRD_ANIMAL_ADD && w0 == 0x92C0u);
            if (g_frame_bird && !use_bird) bird_pause();
            if (g_face_ready && g_words[FUSE_WORDS + F_MODE] != F_OFF &&
                (use_bird || w0 != 0x9100u || !fon)) fuse_pause();
            if (use_bird) {
                g_words[FUSE_WORDS + F_MODE] = F_OFF;
                g_frame_bird = bmode;
                if (!(g_face_busy && *g_face_busy) && dram(w1, 0xECu)) {
                    struct seen f = { 0, 0, 0, 0 };
                    f.base = frame_of(w1, &f.w, &f.h);
                    bird_frame(&f, bmode);
                }
            } else if (w0 == 0x9100u && fon) {
                g_frame_bird = 0u;
                g_words[FUSE_WORDS + F_MODE] = F_ADD;
                if (!bird_busy() && dram(w1, 0xECu)) {
                    struct seen f = { 0, 0, 0, 0 };
                    f.base = frame_of(w1, &f.w, &f.h);
                    uint32_t space = rd(w1 + 0xC4u);
                    fuse_frame(&f, dram(space, WORKSPACE) ? space : 0u);
                }
            } else {
                g_frame_bird = 0u;
                g_words[FUSE_WORDS + F_MODE] = F_OFF;
            }
        }
    } else if (kind == 1u) {
        if (w0 == 0x1100u && g_face_ready) fuse_reply();
    } else if (kind == 2u) {
        if (dram(w0, 0x708u)) {
            if (g_frame_bird) {
                bird_publish(w0, g_frame_bird);
            } else if (g_face_ready) {
                fuse_list(w0);
                fuse_published(w0);
            }
        }
    } else if (kind == 3u) {
        if (!g_frame_bird && g_face_ready && dram(w0, 0x708u)) fuse_list(w0);
    }
}

static int bird_step_tramp(void) { return bird_task_step(); }

__attribute__((section(".text.entry"), used))
uint32_t face_v2_start(const struct face_v2_cfg *cfg)
{
    if (g_started || !cfg || !cfg->cell || *cfg->cell) return 0;
    if (!cfg->face_model && (!cfg->bird_model || !cfg->bird_eye)) return 0;
    for (uint32_t i = 0; i < 64u; i++) g_words[i] = 0;
    g_face_choice = cfg->face_choice;
    g_bird_choice = cfg->bird_choice;
    uint32_t ok = fuse_prepare(g_words + FUSE_WORDS, cfg->face_model, cfg->face_fusion,
                               cfg->face_chooser, cfg->face_eye, 0);
    if (!ok) return 0;
    g_face_ready = (cfg->face_model != 0);
    g_words[FUSE_WORDS + F_MODE] = F_OFF;
    uint8_t *shared_arena = 0, *shared_eye_arena = 0;
    uint32_t a_bytes = 0, e_bytes = 0;
    fuse_get_shared(&shared_arena, &a_bytes, &shared_eye_arena, &e_bytes, &g_face_busy);
    if (cfg->bird_model && cfg->bird_eye) {
        if (((const struct qnn_model *)cfg->bird_model)->arena <= a_bytes &&
            ((const struct qnn_model *)cfg->bird_eye)->arena <= e_bytes &&
            bird_init(cfg->bird_model, cfg->bird_eye, shared_arena, shared_eye_arena)) {
#ifdef BIRD_FLOW
            bird_monitor(cfg->cell + 1);
            if (g_face_ready) g_face_monitor = cfg->cell + 6;
#endif
            g_bird_ready = 1u;
            fuse_set_extra(bird_step_tramp);
        } else if (!g_face_ready) {
            fuse_cancel();
            g_face_busy = 0;
            return 0;
        }
    }
    if (!fuse_launch()) {
        if (g_bird_ready) bird_cancel();
        g_face_busy = 0;
        g_bird_ready = g_face_ready = 0;
        return 0;
    }
    g_started = 1u;
    barrier();
    *cfg->cell = (uint32_t)mailbox | 1u;
    barrier();
    return 1u;
}
