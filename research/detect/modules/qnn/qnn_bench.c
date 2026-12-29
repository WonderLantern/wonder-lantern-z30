/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Camera benchmark of the int8 engine (tools/build_qnn_bench.py, read with tools/qnn_bench.py).
 *
 * bench_load runs once when the card patch loads: it takes one block from the stock pool and
 * starts a task of its own on the second core, below every live-view, AF and card task. The task
 * sleeps 30 s, then runs CYCLES times three phases and stops for good:
 *   IDLE   5 s   no work, 1 ms sleeps (the camera's own rhythm)
 *   WHOLE 10 s   both networks from end to end, op by op, 100 ms pauses (cost of each op)
 *   PACED 20 s   every 33 ms a third of the detector and the whole ROI network (the real plan)
 * Input is a made-up frame in the block, so every run's outputs must hash to the value the
 * model carries. No stock data is read but the three frame words and the clocks, nothing is
 * written but the block, `window` and this core's cycle and event counters.
 */
#include "qnn.h"

#define POOL_ALLOC ((void *(*)(uint32_t size, uint32_t pool))0x10211F4Du)
#define TIME_US ((void (*)(uint64_t *out))0x101D8301u)
#define SLEEP_MS ((uint32_t (*)(uint32_t ms))0x1021994Bu)
#define TASK_BUILD ((uint32_t (*)(uint32_t *task, uint32_t entry, uint32_t *config))0x10219877u)
#define TASK_START ((uint32_t (*)(uint32_t *task))0x10199CD7u)
#define WORD(a) (*(volatile uint32_t *)(uintptr_t)(a))
#define barrier() __asm__ volatile("dmb ish" ::: "memory")

#define MAGIC 0x31424E51u            /* "QNB1" */
#define CORE 2u                      /* core mask: the second core, as features/photo/parallel.py */
#define PRIORITY 31u                 /* below its photo worker (29) and stock's scene detection (30) */
#define STACK 8192u
#define START_MS 30000u
#define CYCLES 4u
#define PERIOD_US 33333u
#define FRAME_W 384u
#define FRAME_H 256u
#define ROI_X 150
#define ROI_Y 60
#define ROI_SIZE 90
#define MAX_OPS 40u
#define EVENTS 3u

enum { IDLE, WHOLE, PACED, PHASES };
/* stat rows: ops of both networks, then these */
enum { S_PREP = MAX_OPS, S_ROI_PREP, S_DET, S_ROI, S_TICK, STATS };

struct stat { uint32_t n, cyc_min, us_min, us_max, us_sum, ev[EVENTS]; };   /* ev: of the cyc_min run */
struct phase {
    uint32_t kind, start_us, end_us, ticks, late, skipped, busy_us, busy_max, gap_max, bad;
    uint32_t frame[2][3], changes[3];
};
struct bench {
    uint32_t magic, bytes, state, cycle, phase_no, load_us, cpsr, mpidr, pmcr, rc, det_ops, roi_ops, runs, bad, stats, phases;
    uint32_t par[2];                 /* page attributes of the block and of the code */
    struct stat stat[STATS];
    struct phase phase[CYCLES * PHASES];
    uint32_t task[32], config[8];
    const struct qnn_model *det, *roi;
    uint8_t *frame, *det_arena, *roi_arena;
};
_Static_assert(sizeof(struct stat) == 32 && sizeof(struct phase) == 76, "tools/qnn_bench.py layout");

struct mark { uint32_t us, cyc, ev[EVENTS]; };

static const uint32_t FRAME_WORDS[3] = { 0xC23A9CB0u, 0xC23AA28Cu, 0xC237CAFCu };

static uint32_t now_us(void)
{
    uint64_t t = 0;
    TIME_US(&t);
    return (uint32_t)t;
}

static uint32_t irq_off(void)
{
    uint32_t cpsr;
    __asm__ volatile("mrs %0, cpsr\n\tcpsid i" : "=r"(cpsr)::"memory");
    return cpsr;
}

static void irq_restore(uint32_t cpsr)
{
    if (!(cpsr & 0x80u))
        __asm__ volatile("cpsie i" ::: "memory");
}

/* The photo pipeline's diagnostics use the same counters with the same first two events. */
static void pmu_on(struct bench *b)
{
    static const uint8_t event[EVENTS] = { 0x08, 0x03, 0x01 };     /* instructions, L1D, L1I refills */
    uint32_t cpsr = irq_off(), v;
    __asm__ volatile("mrc p15, 0, %0, c9, c12, 0" : "=r"(v));
    b->pmcr = v;
    __asm__ volatile("mcr p15, 0, %0, c9, c12, 0" :: "r"(v | 1u));
    for (uint32_t i = 0; i < EVENTS; i++) {
        __asm__ volatile("mcr p15, 0, %0, c9, c12, 5\n\tisb" :: "r"(i));
        __asm__ volatile("mcr p15, 0, %0, c9, c13, 1" :: "r"((uint32_t)event[i]));
    }
    __asm__ volatile("mcr p15, 0, %0, c9, c12, 1\n\tisb" :: "r"(0x80000007u));
    irq_restore(cpsr);
}

static void take(struct mark *m)
{
    m->us = now_us();
    uint32_t cpsr = irq_off();
    for (uint32_t i = 0; i < EVENTS; i++) {
        __asm__ volatile("mcr p15, 0, %0, c9, c12, 5\n\tisb" :: "r"(i));
        __asm__ volatile("mrc p15, 0, %0, c9, c13, 2" : "=r"(m->ev[i]));
    }
    __asm__ volatile("isb\n\tmrc p15, 0, %0, c9, c13, 0" : "=r"(m->cyc));
    irq_restore(cpsr);
}

static uint32_t note(struct stat *s, const struct mark *from)
{
    struct mark to;
    take(&to);
    uint32_t us = to.us - from->us, cyc = to.cyc - from->cyc;
    if (!s->n || cyc < s->cyc_min) {
        s->cyc_min = cyc;
        for (uint32_t i = 0; i < EVENTS; i++)
            s->ev[i] = to.ev[i] - from->ev[i];
    }
    if (!s->n || us < s->us_min)
        s->us_min = us;
    if (us > s->us_max)
        s->us_max = us;
    s->us_sum += us;
    s->n++;
    return us;
}

static void check(struct bench *b, struct phase *p, const struct qnn_model *m, const uint8_t *arena)
{
    b->runs++;
    if (qnn_hash(m, arena) != m->hash) {
        b->bad++;
        p->bad++;
    }
}

static void prep(struct bench *b, int roi)
{
    struct mark t;
    take(&t);
    if (roi)
        qnn_prep_roi(b->frame, FRAME_W, ROI_X, ROI_Y, ROI_SIZE, b->roi_arena + b->roi->input);
    else
        qnn_prep_frame(b->frame, FRAME_W, b->det_arena + b->det->input);
    note(&b->stat[roi ? S_ROI_PREP : S_PREP], &t);
}

static void by_op(const struct qnn_model *m, uint8_t *arena, struct stat *s)
{
    for (uint32_t i = 0; i < m->nops; i++) {
        struct mark t;
        take(&t);
        qnn_run(m, arena, i, i + 1);
        note(&s[i], &t);
    }
}

static void in_one(const struct qnn_model *m, uint8_t *arena, struct stat *s)
{
    struct mark t;
    take(&t);
    qnn_run(m, arena, 0, m->nops);
    note(s, &t);
}

static uint32_t work(struct bench *b, struct phase *p, uint32_t *step)
{
    struct mark t;
    uint32_t k = *step, us;
    take(&t);
    if (p->kind == WHOLE) {
        prep(b, 0);
        if (k)
            by_op(b->det, b->det_arena, b->stat);
        else
            in_one(b->det, b->det_arena, &b->stat[S_DET]);
        prep(b, 1);
        if (k)
            by_op(b->roi, b->roi_arena, b->stat + b->det->nops);
        else
            in_one(b->roi, b->roi_arena, &b->stat[S_ROI]);
        us = now_us() - t.us;
        check(b, p, b->det, b->det_arena);
        *step = !k;
    } else {
        if (!k)
            prep(b, 0);
        qnn_run(b->det, b->det_arena, k ? b->det->slice[k - 1] : 0, b->det->slice[k]);
        prep(b, 1);
        qnn_run(b->roi, b->roi_arena, 0, b->roi->nops);
        us = note(&b->stat[S_TICK], &t);
        if (k == 2)
            check(b, p, b->det, b->det_arena);
        *step = k == 2 ? 0 : k + 1;
    }
    check(b, p, b->roi, b->roi_arena);
    return us;
}

static void run_phase(struct bench *b, struct phase *p, uint32_t kind, uint32_t length_us)
{
    uint32_t last[3], step = 0;
    p->kind = kind;
    pmu_on(b);
    for (uint32_t i = 0; i < 3; i++)
        last[i] = p->frame[0][i] = WORD(FRAME_WORDS[i]);
    uint32_t start = now_us(), due = start, before = start;
    p->start_us = start;
    for (uint32_t t = start; t - start < length_us; t = now_us()) {
        if (t - before > p->gap_max)
            p->gap_max = t - before;
        before = t;
        for (uint32_t i = 0; i < 3; i++) {
            uint32_t v = WORD(FRAME_WORDS[i]);
            p->changes[i] += v != last[i];
            last[i] = v;
        }
        if (kind == IDLE) {
            p->ticks++;
            SLEEP_MS(1);
            continue;
        }
        if (kind == PACED && (int32_t)(t - due) < 0) {
            SLEEP_MS(1);
            continue;
        }
        if (kind == PACED) {
            if (t - due > 5000u)
                p->late++;
            for (due += PERIOD_US; t - due < 0x80000000u; due += PERIOD_US)
                p->skipped++;
        }
        uint32_t us = work(b, p, &step);
        p->ticks++;
        p->busy_us += us;
        if (us > p->busy_max)
            p->busy_max = us;
        SLEEP_MS(kind == WHOLE ? 100 : 1);
    }
    for (uint32_t i = 0; i < 3; i++)
        p->frame[1][i] = WORD(FRAME_WORDS[i]);
    p->end_us = now_us();
}

static uint32_t page(const void *p)
{
    uint32_t cpsr = irq_off(), par;
    __asm__ volatile("mcr p15, 0, %1, c7, c8, 0\n\tisb\n\tmrc p15, 0, %0, c7, c4, 0" : "=r"(par) : "r"(p));
    irq_restore(cpsr);
    return par;
}

static void make_frame(uint8_t *d)
{
    for (uint32_t y = 0; y < FRAME_H; y++)
        for (uint32_t x = 0; x < FRAME_W; x++)
            *d++ = (uint8_t)((x >> 1) + (y >> 1) + (((x >> 5) ^ (y >> 5)) & 1) * 60 +
                             (((x * 40503u + y * 30029u) * 2654435761u) >> 28));
}

__attribute__((noinline, used)) static void bench_task(uint32_t *task)
{
    static const uint32_t length[PHASES] = { 5000000u, 10000000u, 20000000u };
    struct bench *b = (struct bench *)((uint8_t *)task - __builtin_offsetof(struct bench, task));
    __asm__ volatile("mrs %0, cpsr" : "=r"(b->cpsr));
    __asm__ volatile("mrc p15, 0, %0, c0, c0, 5" : "=r"(b->mpidr));
    b->par[0] = page(b);
    b->par[1] = page((const void *)qnn_run);
    b->state = 1;
    make_frame(b->frame);
    SLEEP_MS(START_MS);
    b->state = 2;
    for (uint32_t c = 0; c < CYCLES; c++)
        for (uint32_t k = 0; k < PHASES; k++) {
            b->cycle = c;
            run_phase(b, &b->phase[c * PHASES + k], k, length[k]);
            barrier();
            b->phase_no++;
        }
    b->state = 3;
    for (;;)
        SLEEP_MS(1000);
}

/* window: two words in the patch the reader finds through the loader cell: {block, bytes}. */
__attribute__((section(".text.entry"), used))
uint32_t bench_load(volatile uint32_t *window, const struct qnn_model *det, const struct qnn_model *roi)
{
    if (window[0] || det->magic != QNN_MAGIC || roi->magic != QNN_MAGIC || det->nops + roi->nops > MAX_OPS)
        return 0;
    const uint32_t head = (sizeof(struct bench) + 63u) & ~63u;
    const uint32_t bytes = head + FRAME_W * FRAME_H + det->arena + roi->arena;
    uint8_t *p = POOL_ALLOC(bytes + 64u, 0);
    if (!p)
        return 0;
    p = (uint8_t *)(((uintptr_t)p + 63u) & ~63u);
    struct bench *b = (struct bench *)p;
    for (uint32_t i = 0; i < head / 4; i++)
        ((volatile uint32_t *)p)[i] = 0;
    b->bytes = sizeof(struct bench);
    b->det = det;
    b->roi = roi;
    b->det_ops = det->nops;
    b->roi_ops = roi->nops;
    b->stats = STATS;
    b->phases = CYCLES * PHASES;
    b->frame = p + head;
    b->det_arena = b->frame + FRAME_W * FRAME_H;
    b->roi_arena = b->det_arena + det->arena;
    b->load_us = now_us();
    b->config[0] = CORE;
    b->config[1] = PRIORITY;
    b->config[2] = STACK;
    b->config[4] = 0x512D4C57u;      /* "WL-QNNB" */
    b->config[5] = 0x00424E4Eu;
    b->magic = MAGIC;
    window[1] = sizeof(struct bench);
    barrier();
    window[0] = (uint32_t)p;
    b->rc = TASK_BUILD(b->task, (uint32_t)bench_task | 1u, b->config);
    if (b->rc || (int32_t)b->task[0] <= 0) {
        b->state = 0xE1;
        return 0;
    }
    b->rc = TASK_START(b->task);
    if (b->rc)
        b->state = 0xE2;
    return !b->rc;
}
