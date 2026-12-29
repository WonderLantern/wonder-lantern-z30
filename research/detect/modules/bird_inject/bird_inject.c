/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Standalone USB image-injection benchmark module for BirdNet (b7m) + BirdEyeNet (be24).
 *
 * Accepts BOTH 0x92C0 (Animal) and 0x9100 (People) commands so the host can compare
 * stock detection (ideally in Animal mode) against the exact production bird_fuse.c engine.
 */
#include "../dsp_log/z30_research.h"
#include "../face_v2_builtin/bird_fuse.h"

#define POOL_ALLOC ((void *(*)(uint32_t size, uint32_t flags))0x10211F4Du)
#define SLEEP_MS ((uint32_t (*)(uint32_t ms))0x1021994Bu)
#define TASK_BUILD ((uint32_t (*)(uint32_t *task, uint32_t entry, uint32_t *config))0x10219877u)
#define TASK_START ((uint32_t (*)(uint32_t *task))0x10199CD7u)
#ifdef BIRD_REMOTE
#define DSP_CELL (window + 2)
#else
#define DSP_CELL ((volatile uint32_t *)0xC1832D40u)
#endif
#define WORK_AREA ((volatile uint32_t *)0xC18087D0u)
#define WORK_BYTES 0x1900000u
#define DRAM_LO 0x80100000u
#define DRAM_HI 0xEE000000u

#define STRIDE 384u
#define ROWS 256u
#define PICTURE (STRIDE * ROWS)
#define RESULT 512u
#define FRAMES 4u
#define HDR 0x100u
#define SLOT (PICTURE + FRAMES * RESULT)
#define SAMPLE 61u
#define AGAIN 60u
#define ITEMS 8u
#define ENTRY 0x38u

enum {
    SENT = 8, HOLD = 9, DONE = 10, SEEN = 11, REPLACED = 12,
    DAMAGED = 13, LAST_CMD = 14, BIRD_STATE = 15,
};

static struct {
    volatile uint32_t *h;
    uint32_t slots, step, hold, waiting, frame, cmd, again;
    uint32_t task[32], config[8];
} G;

static uint32_t rd(uint32_t a) { return *(const volatile uint32_t *)a; }
static uint32_t half(uint32_t a) { return *(const volatile uint16_t *)a; }
static int dram(uint32_t a, uint32_t n)
{
    return !(a & 3u) && a >= DRAM_LO && n <= DRAM_HI - DRAM_LO && a <= DRAM_HI - n;
}

static uint8_t *slot(void) { return (uint8_t *)G.h + HDR + (G.h[DONE] % G.slots) * SLOT; }
static volatile uint32_t *result(void) { return (volatile uint32_t *)(slot() + PICTURE + G.step * RESULT); }

static void copy16(uint32_t to, const uint8_t *from, uint32_t bytes)
{
    __asm__ volatile("1: ldmia %1!, {r3, r4, r5, r6}\n stmia %0!, {r3, r4, r5, r6}\n subs %2, #16\n bne 1b"
                     : "+l"(to), "+l"(from), "+l"(bytes) :: "r3", "r4", "r5", "r6", "cc", "memory");
}

static void next(void)
{
    G.waiting = 0u;
    if (++G.step < G.hold) return;
    G.step = 0u;
    barrier();
    G.h[DONE]++;
    barrier();
}

static uint32_t frame_of(uint32_t block, uint32_t *w, uint32_t *h)
{
    uint32_t addr = rd(block + 0x04u), stride = rd(block + 0x10u), area = *WORK_AREA, base;
    *w = rd(block + 0x1Cu);
    *h = rd(block + 0x18u);
    base = addr - 32u - (ROWS - *h) / 2u * STRIDE;
    if (stride != STRIDE || (*w != 320u && *w != 288u) || *h > ROWS || *h < 128u ||
        (*h & 1u) || (base & 0xFFu) || !dram(area, WORK_BYTES) ||
        base < area || base - area > WORK_BYTES - PICTURE)
        return 0u;
    return base;
}

__attribute__((noinline, used)) static void bird_task(uint32_t *task)
{
    (void)task;
    for (;;) {
        bird_task_step();
        SLEEP_MS(2u);
    }
}

static void replace(uint32_t cmd, uint32_t block)
{
    G.h[SEEN]++;
    G.h[LAST_CMD] = cmd;
    if (G.waiting) next();
    if (G.h[DONE] == G.h[SENT]) return;
    if (!dram(block, 0xECu)) return;
    uint32_t w = 0u, h = 0u, base = frame_of(block, &w, &h);
    if (!base) return;
    if (G.step == 0u) {
        uint32_t n = G.h[HOLD];
        G.hold = n < 1u ? 1u : n > FRAMES ? FRAMES : n;
        uint8_t *rs = slot() + PICTURE;
        for (uint32_t i = 0; i < FRAMES * RESULT / 4u; i++) ((volatile uint32_t *)rs)[i] = 0u;
    }
    uint64_t t = time_us();
    copy16(base, slot(), PICTURE);
    __asm__ volatile("dsb" ::: "memory");
    uint32_t took = (uint32_t)(time_us() - t);
    volatile uint32_t *r = result();
    r[1] = cmd;
    r[3] = w | (h << 16);
    r[4] = took;
    r[0] = 1u;
    G.frame = base;
    G.cmd = cmd;
    G.waiting = 1u;
    G.h[REPLACED]++;
    struct seen f = { base, w, h, G.h[DONE] + 1u };
    bird_frame(&f, BIRD_ANIMAL_ADD);
}

static void on_publish(uint32_t ctx)
{
    if (!G.waiting || !dram(ctx, 0x708u)) return;
    volatile uint32_t *r = result();
    const uint32_t *p = (const uint32_t *)slot();
    uint32_t bad = 0u;
    for (uint32_t i = 0; i < PICTURE / 4u; i += SAMPLE) bad += rd(G.frame + i * 4u) != p[i];
    r[2] = bad;
    if (bad) G.h[DAMAGED]++;

    uint32_t n = rd(ctx + 0x1C4u);
    if (n > 24u) n = 0u;
    uint32_t stock_eyes = 0u;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t entry = ctx + 0x1C8u + i * ENTRY;
        if (!stock_eyes && (half(entry + 0x2Cu) || half(entry + 0x36u))) stock_eyes = i + 1u;
        if (i < ITEMS) {
            r[8u + 2u * i] = half(entry + 0x00u) | (half(entry + 0x02u) << 16);
            r[9u + 2u * i] = half(entry + 0x04u) | (half(entry + 0x0Cu) << 16);
        }
    }
    r[5] = n;
    r[6] = stock_eyes;
    r[7] = rd(ctx + 0x1Cu) & 0xFFu;

    bird_publish(ctx, BIRD_ANIMAL_ADD);
    bird_inject_record(r + 24u, ctx, n, stock_eyes);

    if (G.step + 1u == G.hold && bird_inject_waits() && ++G.again < AGAIN) {
        G.waiting = 0u;
        return;
    }
    G.again = 0u;
    r[0] = 2u;
    next();
}

static void mailbox(uint32_t w0, uint32_t w1, uint32_t w2, uint32_t kind)
{
    (void)w2;
    if (kind == 0u) {
        if (w0 == 0x92C0u || w0 == 0x9100u) replace(w0, w1);
    } else if (kind == 2u) {
        on_publish(w0);
    }
}

__attribute__((section(".text.entry"), used))
uint32_t card_start(volatile uint32_t *window, const void *bird_model, const void *bird_eye_model)
{
    if (*DSP_CELL || G.h) return 0u;
    uint32_t bytes = 0u;
    void *pool = 0;
    for (uint32_t mib = 16u; mib >= 8u && !pool; mib -= 4u) pool = POOL_ALLOC(bytes = mib << 20, 0);
    if (!pool) return 0u;
    for (uint32_t i = 0; i < HDR / 4u; i++) ((volatile uint32_t *)pool)[i] = 0u;
    volatile uint32_t *h = pool;
    G.slots = (bytes - HDR) / SLOT;
    h[0] = 0x49445242u;                  /* "BRDI" */
    h[1] = 0x00314A4Eu;                  /* "NJ1\0" */
#ifdef BIRD_320
    h[1] = 0x00324A4Eu; /* BRDINJ2 */
#endif
#ifdef BIRD_TARGETED
    h[1] = 0x00334A4Eu; /* BRDINJ3 */
#endif
#if BIRD_INJECT_VERSION == 4
    h[1] = 0x00344A4Eu; /* BRDINJ4 */
#elif BIRD_INJECT_VERSION == 5
    h[1] = 0x00354A4Eu; /* BRDINJ5 */
#elif BIRD_INJECT_VERSION == 6
    h[1] = 0x00364A4Eu; /* BRDINJ6 */
#elif BIRD_INJECT_VERSION == 7
    h[1] = 0x00374A4Eu; /* BRDINJ7 */
#elif BIRD_INJECT_VERSION == 8
    h[1] = 0x00384A4Eu; /* BRDINJ8 */
#elif BIRD_INJECT_VERSION == 9
    h[1] = 0x00394A4Eu; /* BRDINJ9 */
#elif BIRD_INJECT_VERSION == 10
    h[1] = 0x00414A4Eu; /* BRDINJA */
#elif BIRD_INJECT_VERSION == 11
    h[1] = 0x00424A4Eu; /* BRDINJB */
#elif BIRD_INJECT_VERSION == 12
    h[1] = 0x00434A4Eu; /* BRDINJC */
#elif BIRD_INJECT_VERSION == 13
    h[1] = 0x00444A4Eu; /* BRDINJD */
#elif BIRD_INJECT_VERSION == 14
    h[1] = 0x00454A4Eu; /* BRDINJE */
#elif BIRD_INJECT_VERSION == 15
    h[1] = 0x00464A4Eu; /* BRDINJF */
#elif BIRD_INJECT_VERSION == 16
    h[1] = 0x00474A4Eu; /* BRDINJG */
#elif BIRD_INJECT_VERSION == 17
    h[1] = 0x00484A4Eu; /* BRDINJH */
#elif BIRD_INJECT_VERSION == 18
    h[1] = 0x00494A4Eu; /* BRDINJI */
#elif BIRD_INJECT_VERSION == 19
    h[1] = 0x004A4A4Eu; /* BRDINJJ */
#elif BIRD_INJECT_VERSION == 21
    h[1] = 0x004C4A4Eu; /* BRDINJL */
#elif BIRD_INJECT_VERSION == 20
    h[1] = 0x004B4A4Eu; /* BRDINJK */
#endif
    h[2] = G.slots;
    h[3] = SLOT;
    h[4] = HDR;
    h[5] = PICTURE;
    h[6] = RESULT;
    h[7] = FRAMES;
    h[HOLD] = 4u;
    G.h = h;

    uint8_t *arena = POOL_ALLOC(226368u + 25280u + 128u, 0);
    if (!arena) {
        h[BIRD_STATE] = 0xE1u;
        return 0u;
    }
    uint8_t *a_aligned = (uint8_t *)(((uintptr_t)arena + 63u) & ~63u);
    uint8_t *e_aligned = a_aligned + 226368u;
    if (!bird_init(bird_model, bird_eye_model, a_aligned, e_aligned)) {
        h[BIRD_STATE] = 0xE2u;
        return 0u;
    }

    G.config[0] = 0u;                    /* any idle core */
    G.config[1] = 33u;                   /* below live view, detection, USB and storage */
    G.config[2] = 8192u;
    G.config[4] = 0x44524942u;           /* "BIRD" */
    G.config[5] = 0x00545354u;           /* "TST\0" */
    barrier();
    uint32_t rc = TASK_BUILD(G.task, (uint32_t)bird_task | 1u, G.config);
    if (rc || (int32_t)G.task[0] <= 0) {
        h[BIRD_STATE] = 0xE3u;
        return 0u;
    }
    if (TASK_START(G.task)) {
        h[BIRD_STATE] = 0xE4u;
        return 0u;
    }
    h[BIRD_STATE] = 1u;
    barrier();
    window[1] = bytes;
    barrier();
    window[0] = (uint32_t)pool;
    barrier();
    *DSP_CELL = (uint32_t)mailbox | 1u;
    barrier();
    return 1u;
}
