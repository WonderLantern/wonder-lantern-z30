/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Puts our face detector, the stock one and all candidates of the detection hardware together on the camera.
 *
 * Before the stock whole-frame detection starts, its grey frame is also laid out as our network's input, if the last
 * run is over and F_EVERY detections have gone by. A task of its own on the second core, below every stock task,
 * runs the network and turns its output into boxes. When the stock list is complete, the newest boxes, the list and
 * the hardware's candidates of this frame are merged into places, each with one score. In mode F_ADD the places above
 * the threshold that stock does not have are appended to its list; what stock found always stays as it is. This comes
 * before stock picks a face for the coprocessor's eye network, so ours get eyes too; without an eye check, when the
 * list is published. A face that was reported a moment ago needs less of a score, so that it does not flicker.
 *
 * Whole numbers only, the same as research/detect/face/fusion.py, which makes the weights and is what the camera's
 * results are compared with. The limits of the hardware's levels are read from the firmware's copy of the
 * coprocessor's program (candidates.py explains them).
 */
#include "face_fuse.h"
#include "../dsp_log/z30_research.h"
#include "../qnn/qnn.h"

#define POOL_ALLOC ((void *(*)(uint32_t size, uint32_t flags))0x10211F4Du)
#define SLEEP_MS ((uint32_t (*)(uint32_t ms))0x1021994Bu)
#define TASK_BUILD ((uint32_t (*)(uint32_t *task, uint32_t entry, uint32_t *config))0x10219877u)
#define TASK_START ((uint32_t (*)(uint32_t *task))0x10199CD7u)
#define CORE 2u                          /* core mask, priority: as qnn_bench.c, below every live-view task */
#define PRIORITY 31u
#define STACK 8192u

#define STRIDE 384u
#define ROWS_IN 256u
#define GREY 0x6E6E6E6Eu                 /* outside the detector's window, as in training */
#define FOUND 0x1B8u
#define MOST 1024u
#define CELLS (16u * 24u + 8u * 12u)
#define TOP 100u
#define KEEP 30u
#define MERGED 64u
#define ROWS 128u
#define RECORDED 64u
#define FLOOR (-996)
#define NONE (-1536)
#define NO_LEVEL (-256)
#define WEIGHTS 6u
#define OLD 12u                          /* detections after which our boxes no longer count */
#define LISTED_MOST 24u
#define ADD_MOST 8u
#define ENTRY 0x38u
#define KNOWN 16u
#define KNOWN_FOR 6u                     /* detections */

/* The coprocessor's program in the firmware, and its tables. */
#define PROGRAM 0x105B4C4Cu
#define DATA 0xCE778u
#define T_ADAPTS (PROGRAM + 0x22E50u)    /* holds the table's address, less 0x40000000 it is an offset */
#define T_SIZE ((const uint16_t *)(PROGRAM + 0x23258u))
#define T_MARGIN ((const uint16_t *)(PROGRAM + 0x231F8u))
#define T_LEVELS ((const uint32_t *)(PROGRAM + DATA + 0x4F40u))
#define KINDS 28u
#define SIZES 25u

struct fusion {
    uint32_t magic, bytes;
    int32_t threshold;
    uint32_t ratio[2];                   /* stock's and our sizes to the face's, x 4096 */
    int32_t weight[WEIGHTS + 1];
    struct { int16_t offset, half; } byte[256];
};
#define FUSION_MAGIC 0x31554646u         /* "FFU1" */
_Static_assert(sizeof(struct fusion) == 48 + 1024, "fusion.py pack");

struct box { int32_t cx, cy, hw, hh, score; };
struct place { int32_t cx, cy, size, stock, points, ours, level, score; };
struct spot { int32_t cx, cy, size, level; };
_Static_assert(64u + KEEP * sizeof(struct box) + RECORDED * sizeof(struct place) <= FUSED, "record");

struct ours { uint32_t id, seen, hash, prep, run, decode, n; struct box box[KEEP]; };

struct fuse {
    volatile uint32_t *w;                /* header words */
    const struct qnn_model *model;
    const struct fusion *fusion;
    uint8_t *arena;
    volatile uint32_t busy;              /* the task has a frame */
    struct seen input;
    uint32_t input_seen, started, prep;
    volatile uint32_t newest;            /* which of ours[] */
    struct ours ours[2];
    uint32_t seen;                       /* detections since power-on */
    struct seen now;                     /* this detection */
    uint32_t space, hook;
    volatile uint32_t ready;
    uint32_t raw_n, spots, places, had, added;
    uint32_t raw[2u * MOST];
    struct spot spot[MOST];
    uint8_t gone[MOST];
    struct place place[ROWS];
    uint32_t counted;                    /* the last detection fuse_published looked at */
    uint32_t fresh;                      /* a whole-frame detection whose list we have not seen yet */
    struct { int32_t cx, cy, size; uint32_t seen; } known[KNOWN];      /* reported lately */
    uint16_t kept[MERGED];               /* into spot[] */
    uint16_t start[257], order[CELLS];   /* the task's */
    uint32_t task[32], config[8];
};

static struct fuse *F;

static uint32_t word(uint32_t a) { return *(const volatile uint32_t *)a; }
static int32_t larger(int32_t a, int32_t b) { return a > b ? a : b; }
static int32_t smaller(int32_t a, int32_t b) { return a < b ? a : b; }

/* --- our network, in its own task --- */

/* The detector's window of the frame as 96 x 64 cells of 4 x 4 pixels, grey around it. */
static void prepare(const struct seen *f, uint32_t *out)
{
    for (uint32_t i = 0; i < STRIDE * ROWS_IN / 4u; i++) out[i] = GREY;
    uint32_t y1 = (ROWS_IN - f->h) / 2u;
    for (uint32_t y = y1; y < y1 + f->h; y++) {
        const volatile uint32_t *s = (const volatile uint32_t *)(f->base + y * STRIDE + 32u), *e = s + f->w / 4u;
        uint32_t *d = out + ((y >> 2) * (STRIDE / 4u) + 8u) * 4u + (y & 3u);
        while (s < e) {
            register uint32_t a __asm__("r3"), b __asm__("r4"), c __asm__("r5"), g __asm__("r6");
            __asm__ volatile("ldmia %4!, {r3, r4, r5, r6}" : "=r"(a), "=r"(b), "=r"(c), "=r"(g), "+l"(s) :: "memory");
            d[0] = a; d[4] = b; d[8] = c; d[12] = g;
            d += 16;
        }
    }
}

/* The area two boxes share goes to *both; returns the area they cover together. */
static int32_t overlap(const struct box *a, const struct box *b, int32_t *both)
{
    int32_t w = smaller(a->cx + a->hw, b->cx + b->hw) - larger(a->cx - a->hw, b->cx - b->hw);
    int32_t h = smaller(a->cy + a->hh, b->cy + b->hh) - larger(a->cy - a->hh, b->cy - b->hh);
    *both = w > 0 && h > 0 ? w * h : 0;
    return 4 * a->hw * a->hh + 4 * b->hw * b->hh - *both;
}

static void decode(struct ours *o)
{
    const uint8_t *fine = F->arena + F->model->out[0], *coarse = F->arena + F->model->out[1];
    const uint32_t cells = 16u * 24u;
    uint16_t *start = F->start;
    for (uint32_t i = 0; i < 257u; i++) start[i] = 0;
    for (uint32_t i = 0; i < CELLS; i++) start[256u - (i < cells ? fine[8u * i] : coarse[8u * (i - cells)])]++;
    for (uint32_t i = 1; i < 257u; i++) start[i] = (uint16_t)(start[i] + start[i - 1u]);       /* 255 - v: first place */
    for (uint32_t i = 0; i < CELLS; i++) F->order[start[255u - (i < cells ? fine[8u * i] : coarse[8u * (i - cells)])]++] = (uint16_t)i;
    o->n = 0;
    for (uint32_t k = 0; k < TOP && o->n < KEEP; k++) {
        uint32_t i = F->order[k], c = i >= cells, at = c ? i - cells : i, columns = c ? 12u : 24u;
        const uint8_t *v = (c ? coarse : fine) + 8u * at;
        int32_t cell = c ? 512 : 256, scale = c ? 2 : 1, both;
        struct box b;
        b.score = (int32_t)((v[0] * 4096u + 127u) / 255u) - 2048;
        if (b.score <= FLOOR) break;
        b.cx = (int32_t)(at % columns) * cell + cell / 2 + F->fusion->byte[v[1]].offset * scale;
        b.cy = (int32_t)(at / columns) * cell + cell / 2 + F->fusion->byte[v[2]].offset * scale;
        b.hw = F->fusion->byte[v[3]].half * scale;
        b.hh = F->fusion->byte[v[4]].half * scale;
        uint32_t j = 0;
        for (; j < o->n; j++) {
            int32_t joint = overlap(&b, &o->box[j], &both);
            if (20 * both >= 9 * joint) break;
        }
        if (j == o->n) o->box[o->n++] = b;
    }
}

static void most(uint32_t which, uint32_t v)
{
    F->w[which] = v;
    if (v > F->w[which + 1u]) F->w[which + 1u] = v;
}

static void one_run(void)
{
    struct ours *o = &F->ours[!F->newest];
    uint32_t t = (uint32_t)time_us();
    o->id = F->input.id;
    o->seen = F->input_seen;
    o->prep = F->prep;
    qnn_run(F->model, F->arena, 0, F->model->nops);
    uint32_t t2 = (uint32_t)time_us();
    o->run = t2 - t;
    o->hash = qnn_hash(F->model, F->arena);
    decode(o);
    o->decode = (uint32_t)time_us() - t2;
    most(F_RUN, o->run);
    F->w[F_DECODE] = o->decode;
    barrier();
    F->newest = !F->newest;
    F->w[F_RUNS]++;
    barrier();
    F->busy = 0;
}

__attribute__((noinline, used)) static void fuse_task(uint32_t *task)
{
    (void)task;
    for (;;) {
        if (F->busy) {
            barrier();
            one_run();
        }
        SLEEP_MS(2);
    }
}

uint32_t fuse_start(volatile uint32_t *words, const void *model, const void *fusion)
{
    const struct qnn_model *m = model;
    const struct fusion *f = fusion;
    if (m->magic != QNN_MAGIC || f->magic != FUSION_MAGIC || m->out_len[0] != 16u * 24u * 8u || m->out_len[1] != 8u * 12u * 8u) {
        words[F_STATE] = 0xE0;
        return 0;
    }
    uint32_t head = (sizeof(struct fuse) + 63u) & ~63u;
    uint8_t *p = POOL_ALLOC(head + m->arena + 64u, 0);
    if (!p) {
        words[F_STATE] = 0xE1;
        return 0;
    }
    p = (uint8_t *)(((uintptr_t)p + 63u) & ~63u);
    for (uint32_t i = 0; i < head / 4u; i++) ((volatile uint32_t *)p)[i] = 0;
    F = (struct fuse *)p;
    F->w = words;
    F->model = m;
    F->fusion = f;
    F->arena = p + head;
    words[F_EVERY] = 3;
    words[F_THRESHOLD] = (uint32_t)f->threshold;
    words[F_HOLD] = 128;
#ifdef FUSE_ADD
    words[F_MODE] = F_ADD;               /* on from power-on */
#endif
    F->config[0] = CORE;
    F->config[1] = PRIORITY;
    F->config[2] = STACK;
    F->config[4] = 0x46464C57u;          /* "WLFFUSE" */
    F->config[5] = 0x00455355u;
    barrier();
    uint32_t rc = TASK_BUILD(F->task, (uint32_t)fuse_task | 1u, F->config);
    if (rc || (int32_t)F->task[0] <= 0) words[F_STATE] = 0xE2;
    else if (TASK_START(F->task)) words[F_STATE] = 0xE3;
    else words[F_STATE] = 1;
    return words[F_STATE] == 1u;
}

/* --- the stock detection's side --- */

static int on(void) { return F && F->w[F_STATE] == 1u && F->w[F_MODE] != F_OFF; }

void fuse_frame(const struct seen *f, uint32_t space)
{
    if (!on()) return;
    F->seen++;
    F->now = *f;
    F->fresh = 1;
    F->space = space;
    F->ready = 0;
    F->raw_n = 0;
    if (!f->base) return;
    if (F->busy) {
        F->w[F_LATE] += F->seen - F->started >= F->w[F_EVERY];
        return;
    }
    barrier();
    if (f->id ? F->ours[F->newest].id == f->id : F->seen - F->started < F->w[F_EVERY]) return;
    uint32_t t = (uint32_t)time_us();
    prepare(f, (uint32_t *)(F->arena + F->model->input));
    F->prep = (uint32_t)time_us() - t;
    most(F_PREP, F->prep);
    F->input = *f;
    F->input_seen = F->started = F->seen;
    barrier();
    F->busy = 1;
}

void fuse_reply(void) { if (F) F->ready = 1; }

void fuse_collect(void)
{
    if (!on() || !F->ready || !F->space) return;
    uint32_t n = word(F->space + FOUND), from = (F->space + 0x2CFu) & ~0xFFu;
    F->space = 0;
    if (n > MOST) return;
    for (uint32_t i = 0; i < 2u * n; i++) F->raw[i] = word(from + 4u * i);
    F->raw_n = n;
}

/* The candidates as squares with a level, the best of each place first; unsound lists count as empty. */
static void hardware(void)
{
    const uint8_t *adapts = (const uint8_t *)(PROGRAM + word(T_ADAPTS) - 0x40000000u);
    int32_t w = (int32_t)F->now.w, h = (int32_t)F->now.h;
    uint32_t n = F->raw_n;
    F->spots = 0;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t a = F->raw[2u * i], b = F->raw[2u * i + 1u], score = a & 0x3FFFFFu, kind = a >> 24 & 31u, step = b & 63u, level = 0;
        int32_t x = (int32_t)(b >> 12 & 1023u), y = (int32_t)(b >> 22), grow = 0;
        if (kind < 8u || kind >= KINDS || step >= SIZES) return;
        int32_t size = T_SIZE[step];
        if (x + size > w + 2 || y + size > h + 2) return;
        if (adapts[kind])
            grow = larger(smaller(smaller(smaller(x, y), smaller(w - x - size, h - y - size)), 2 * T_MARGIN[step]), 0);
        const uint32_t *limit = T_LEVELS + 10u * kind;
        while (level < 10u && score > limit[level]) level++;
        uint32_t low = level ? limit[level - 1u] : 0u, high = level < 10u ? limit[level] : 2u * limit[9];
        uint32_t part = score > low ? (score - low) * 256u / (high > low ? high - low : 1u) : 0u;
        struct spot *s = &F->spot[i];
        s->cx = (32 + x) * 16 + size * 8;
        s->cy = ((256 - h) / 2 + y) * 16 + size * 8;
        s->size = (size + 2 * grow) * 16;
        s->level = (int32_t)(level * 256u + (part > 255u ? 255u : part));
        F->gone[i] = 0;
    }
    for (; F->spots < MERGED && F->spots < n; F->spots++) {
        uint32_t best = n;
        for (uint32_t i = 0; i < n; i++)
            if (!F->gone[i] && (best == n || F->spot[i].level > F->spot[best].level)) best = i;
        if (best == n) return;
        struct spot s = F->spot[best];
        struct box a = { s.cx, s.cy, s.size / 2, s.size / 2, 0 };
        for (uint32_t i = 0; i < n; i++) {
            struct box b = { F->spot[i].cx, F->spot[i].cy, F->spot[i].size / 2, F->spot[i].size / 2, 0 };
            int32_t both, joint;
            if (F->gone[i]) continue;
            joint = overlap(&b, &a, &both);
            if (5 * both > 2 * joint) F->gone[i] = 1;
        }
        F->gone[best] = 1;
        F->kept[F->spots] = (uint16_t)best;
    }
}

static int alike(int32_t dx, int32_t dy, int32_t a, int32_t b)
{
    int32_t big = larger(a, b);
    return 4 * (dx * dx + dy * dy) < big * big && a < 2 * b && b < 2 * a;
}

static struct place *put(int32_t cx, int32_t cy, int32_t size)
{
    struct place *p = F->place, *end = p + F->places;
    for (; p < end; p++)
        if (alike(p->cx - cx, p->cy - cy, p->size, size)) return p;
    if (F->places == ROWS) return 0;
    F->places++;
    *p = (struct place){ cx, cy, size, 0, 0, NONE, NO_LEVEL, 0 };
    return p;
}

static uint32_t root(uint32_t v)
{
    uint32_t r = 0;
    for (uint32_t bit = 1u << 15; bit; bit >>= 1)
        if ((r + bit) * (r + bit) <= v) r += bit;
    return r;
}

static int32_t log2_of(int32_t size)
{
    uint32_t v = size < 1 ? 1u : (uint32_t)size, n = 31u - (uint32_t)__builtin_clz(v);
    return (int32_t)(n * 256u + (v * 256u >> n)) - 256;
}

static int32_t score_of(const struct place *p)
{
    const int32_t f[WEIGHTS + 1] = { p->stock * 256, p->points, p->ours, p->level, log2_of(p->size), p->level >= 0 ? 256 : 0, 256 };
    int64_t sum = 0;
    for (uint32_t i = 0; i < WEIGHTS + 1; i++) sum += (int64_t)F->fusion->weight[i] * f[i];
    return (int32_t)(sum >> 12);
}

/* Ours for this detection: of the same test picture, or recent. */
static const struct ours *boxes(void)
{
    const struct ours *o = &F->ours[F->newest];
    barrier();
    if (!o->seen || o->id != F->now.id || (!o->id && F->seen - o->seen > OLD)) return 0;
    return o;
}

static void places(uint32_t ctx)
{
    uint32_t t = (uint32_t)time_us(), n = word(ctx + 0x1C4u);
    const struct ours *o = boxes();
    int32_t rs = (int32_t)F->fusion->ratio[0], ro = (int32_t)F->fusion->ratio[1];
    F->places = F->added = 0;
    F->had = n;
    fuse_collect();
    if (n > LISTED_MOST) n = 0;
    for (uint32_t i = 0; i < n; i++) {
        const volatile int16_t *e = (const volatile int16_t *)(ctx + 0x1C8u + i * ENTRY);
        struct place *p = put(e[0] * 16, e[1] * 16, e[2] * 16 * rs >> 12);
        int32_t points = ((int32_t)(uint16_t)e[6] - 700) * 256;
        points = points >= 0 ? points / 100 : -((99 - points) / 100);            /* rounds down */
        if (!p) break;
        p->points = p->stock ? larger(p->points, points) : points;
        p->stock = 1;
    }
    hardware();
    F->raw_n = 0;
    F->w[F_CANDIDATES] = F->spots;
    for (uint32_t i = 0; i < F->spots; i++) {
        const struct spot *s = &F->spot[F->kept[i]];
        struct place *p = put(s->cx, s->cy, s->size * rs >> 12);
        if (p) p->level = larger(p->level, s->level);
    }
    int32_t x1 = 32 * 16, x2 = x1 + (int32_t)F->now.w * 16, y1 = (256 - (int32_t)F->now.h) / 2 * 16, y2 = y1 + (int32_t)F->now.h * 16;
    for (uint32_t i = 0; o && i < o->n; i++) {
        const struct box *b = &o->box[i];
        if (b->cx < x1 || b->cx > x2 || b->cy < y1 || b->cy > y2) continue;
        struct place *p = put(b->cx, b->cy, (int32_t)root((uint32_t)(4 * b->hw * b->hh)) * ro >> 12);
        if (p) p->ours = larger(p->ours, b->score);
    }
    for (uint32_t i = 0; i < F->places; i++) F->place[i].score = score_of(&F->place[i]);
    if (o && F->seen - o->seen > F->w[F_AGE_MAX]) F->w[F_AGE_MAX] = F->seen - o->seen;
    F->hook = (uint32_t)time_us() - t;
    most(F_HOOK, F->hook);
}

/* The coprocessor's eye network answered for entry i: the two eyes' scores, 0x100ACF3x and 0x100ACF5C. */
static uint32_t half(uint32_t a) { return *(const volatile uint16_t *)a; }
static int eyes(uint32_t ctx, uint32_t i)
{
    uint32_t entry = ctx + 0x1C8u + i * ENTRY;
    return half(entry + 0x2Cu) || half(entry + 0x36u);
}

int fuse_waits(void) { return on() && F->now.id && F->now.base && F->ours[F->newest].id != F->now.id; }

/* 0 state (1 with our boxes, 2 without)  1 id  2 hash of the network's output  3 boxes  4 places  5 hardware places
 * 6 stock faces  7 us in the hook  8 us laying out the frame  9 us running  10 us decoding  11 age in detections
 * 12 faces added  13 the first list entry with eyes, from 1  14, 15 its eyes' centres x | y << 16
 * then the boxes from word 16 on and the places after KEEP of them. */
void fuse_record(volatile uint32_t *to, uint32_t ctx)
{
    if (!on()) return;
    const struct ours *o = boxes();
    const uint32_t head[12] = { o ? 1 : 2, F->now.id, o ? o->hash : 0, o ? o->n : 0, F->places, F->spots, F->had, F->hook,
                                o ? o->prep : 0, o ? o->run : 0, o ? o->decode : 0, o ? F->seen - o->seen : 0 };
    for (uint32_t i = 0; i < 12u; i++) to[i] = head[i];
    to[12] = F->added;
    to[13] = to[14] = to[15] = 0;
    for (uint32_t i = 0; i < F->had + F->added && i < LISTED_MOST; i++) {
        if (!eyes(ctx, i)) continue;
        uint32_t entry = ctx + 0x1C8u + i * ENTRY;
        to[13] = i + 1u;
        to[14] = word(entry + 0x24u);
        to[15] = half(entry + 0x2Eu) | half(entry + 0x30u) << 16;
        break;
    }
    const uint32_t *from = o ? (const uint32_t *)o->box : 0;
    for (uint32_t i = 0; o && i < o->n * 5u; i++) to[16u + i] = from[i];
    from = (const uint32_t *)F->place;
    for (uint32_t i = 0; i < 8u * F->places && i < 8u * RECORDED; i++) to[16u + 5u * KEEP + i] = from[i];
}

/* The score a place needs: less when a face was reported there a moment ago. Test pictures stand for themselves. */
static int32_t needed(const struct place *p)
{
    int32_t t = (int32_t)F->w[F_THRESHOLD];
    for (uint32_t i = 0; !F->now.id && i < KNOWN; i++)
        if (F->known[i].seen && F->seen - F->known[i].seen <= KNOWN_FOR &&
            alike(p->cx - F->known[i].cx, p->cy - F->known[i].cy, p->size, F->known[i].size)) return t - (int32_t)F->w[F_HOLD];
    return t;
}

/* Every place that is on the list now, in the slot of the face it continues or in the oldest one. */
static void remember(void)
{
    for (uint32_t k = 0; !F->now.id && k < F->places; k++) {
        const struct place *p = &F->place[k];
        uint32_t at = 0;
        if (!p->stock) continue;
        for (uint32_t i = 0; i < KNOWN; i++) {
            if (F->known[i].seen && alike(p->cx - F->known[i].cx, p->cy - F->known[i].cy, p->size, F->known[i].size)) {
                at = i;
                break;
            }
            if (F->known[i].seen < F->known[at].seen) at = i;
        }
        F->known[at].cx = p->cx;
        F->known[at].cy = p->cy;
        F->known[at].size = p->size;
        F->known[at].seen = F->seen;
    }
}

/* What stock does not have goes behind its list, the surest first, shaped like the entry of an upright face. */
static void add(uint32_t ctx)
{
    if (F->w[F_MODE] != F_ADD || F->had > LISTED_MOST) return;
    volatile uint32_t *count = (volatile uint32_t *)(ctx + 0x1C4u);
    uint32_t n = F->had;
    while (F->added < ADD_MOST && n < LISTED_MOST) {
        struct place *best = 0;
        for (struct place *p = F->place; p < F->place + F->places; p++)
            if (!p->stock && p->score > needed(p) && (!best || p->score > best->score)) best = p;
        if (!best) break;
        uint32_t entry = ctx + 0x1C8u + n * ENTRY;
        volatile int16_t *e = (volatile int16_t *)entry;
        for (uint32_t i = 0; i < ENTRY / 4u; i++) ((volatile uint32_t *)entry)[i] = 0;
        e[0] = (int16_t)(best->cx >> 4);
        e[1] = (int16_t)(best->cy >> 4);
        e[2] = e[3] = (int16_t)(((uint32_t)best->size << 12) / F->fusion->ratio[0] >> 4);
        e[6] = 800;
        e[7] = e[8] = 1;
        F->w[F_STEADY] += best->score <= (int32_t)F->w[F_THRESHOLD];
        best->stock = 1;                 /* done */
        n++;
        F->added++;
    }
    if (!F->added) return;
    barrier();
    *count = n;
    F->w[F_ADDED] += F->added;
}

void fuse_list(uint32_t ctx)
{
    if (!on() || !F->fresh) return;      /* animals, or this list is done already */
    F->fresh = 0;
    places(ctx);
    add(ctx);
    remember();
}

void fuse_published(uint32_t ctx)
{
    if (!on() || !F->added || F->counted == F->seen) return;
    F->counted = F->seen;
    F->w[F_FILLED] += F->had == 0;
    for (uint32_t i = F->had; i < F->had + F->added; i++)
        if (eyes(ctx, i)) {
            F->w[F_EYES]++;
            break;
        }
}
