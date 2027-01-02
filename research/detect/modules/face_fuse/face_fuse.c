/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Puts our face detector, the stock one and all candidates of the detection hardware together on the camera.
 *
 * Before the stock whole-frame detection starts, its grey frame is also laid out as our network's input, if the last
 * run is over and F_EVERY detections have gone by. A task of its own on whichever core is idle, below the stock ones,
 * runs the network and turns its output into boxes. When the stock list is complete, the newest boxes, the list and
 * the hardware's candidates of this frame are merged into places, each with one score. In mode F_ADD the places above
 * the threshold that stock does not have are appended to its list; what stock found always stays as it is. This comes
 * before stock picks a face for the coprocessor's eye network, so ours get eyes too; without an eye check, when the
 * list is published. A new face has to be found by F_SURE runs of our network in a row; one that was reported a moment
 * ago needs less of a score, so that it does not flicker. Our boxes are of a frame some detections ago: the best are looked
 * for in the present one by their picture, and one that is not found again is not added. A small picture of every new face, stock's too, is kept for the
 * host (fusion.py shots).
 *
 * With a chooser, small faces that stock does not have need a second look: each time our network has new boxes, the best
 * of those places are copied out of the frame, no more, since stock waits for that; the task scales each and runs a
 * second, smaller network on it, and from the next detection on that answer goes into the place's score. A small place
 * nobody looked at is not added.
 *
 * Whole numbers only, the same as research/detect/face/fusion.py, which makes the weights and is what the camera's
 * results are compared with. The limits of the hardware's levels are read from the firmware's copy of the
 * coprocessor's program (candidates.py explains them).
 */
#include "face_fuse.h"
#include "../dsp_log/z30_research.h"
#include "../qnn/qnn.h"

#define POOL_ALLOC ((void *(*)(uint32_t size, uint32_t flags))0x10211F4Du)
#define POOL_FREE ((uint32_t (*)(void *))0x10211F5Fu)
#define SLEEP_MS ((uint32_t (*)(uint32_t ms))0x1021994Bu)
#define TASK_BUILD ((uint32_t (*)(uint32_t *task, uint32_t entry, uint32_t *config))0x10219877u)
#define TASK_START ((uint32_t (*)(uint32_t *task))0x10199CD7u)
#define CORE 0u                          /* any, like stock's GRAPHIC: on the second one SCN_DTCT and SCN_ANLZ (30) are in the way */
#define PRIORITY 33u                     /* below live view, detection, USB and storage */
#define STACK 8192u

#define STRIDE 384u
#define ROWS_IN 256u
#define GREY 0x6E6E6E6Eu                 /* outside the detector's window, as in training */
#define FOUND 0x1B8u
#define MOST 1024u
#define CELLS (16u * 24u + 8u * 12u)
#define CELLS_V2 (32u * 48u + 16u * 24u + 8u * 12u)
#ifndef FUSE_EYE_MAX
#define FUSE_EYE_MAX 2u
#endif
#define EYE_MAX FUSE_EYE_MAX
#ifndef FUSE_EVERY_DEFAULT
#define FUSE_EVERY_DEFAULT 3u
#endif
#define EYE_CTX_4096 5734u               /* 1.4x face side in Q12 */
#define EYE_VIS_THR 142u                 /* sigmoid(~0.66), calibrated for mirrored two-pass scores */
#define TOP 100u
#define KEEP 30u
#define MERGED 64u
#define ROWS 128u
#define RECORDED 64u
#define FLOOR (-996)
#define NONE (-1536)
#define NO_LEVEL (-256)
#define WEIGHTS 6u
#define OLD 24u                          /* detections after which our boxes no longer count */
#define LISTED_MOST 24u
#define ADD_MOST 8u
#define ENTRY 0x38u
#define KNOWN 16u
#define UNSEEN (-25600)                  /* the score of a small place nobody looked at */
#define SIDE 48u
#define CELL ((3u * 6u + 3u) * 8u)       /* the answer in the second network's output of 6 x 6 cells */
#define PIECE 64u                        /* no cut-out is larger in the frame, neighbours included */
#define PIECE_STRIDE 96u                 /* whole groups of 16 bytes around it */
#define ASKED_MOST 5u
#define ANSWERS 16u
#define KNOWN_FOR 6u                     /* detections */
#define NEW_LARGE 480                    /* a new face this large, which gets no second look, needs this much from our network */
#define NEW_OURS (-307)
#define NEW_AFTER 30u                    /* detections after which a face counts as a new one for the pictures */
#define MAYBE_FOR 24u
#define PATH 32u                         /* so many detections of the picture's way are kept, more than NEW_AFTER */
#define FOLLOW 6u                        /* our best boxes that are looked for in each frame, with scores above this */
#define FOLLOW_ABOVE (-512)
#define GRID 16u
#define FACE_EDGE 4                      /* the inner 8 x 8 are the face */
#define REACH 8                          /* steps of 1/8 face */
#define AROUND 36u                       /* GRID + 2 * REACH and a word to shift from */
enum { NOT_TRIED, FOUND_IT, LOST };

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
struct chooser {
    uint32_t magic, bytes, looks, below;
    int32_t threshold;
    uint32_t context;                    /* the cut-out's side to the face's, x 4096 */
    int32_t weight[4];                   /* x 4096: first score, the look's, log2 of the size, 1 */
    uint32_t rsv[6];
    uint8_t network[];
};
#define CHOOSER_MAGIC 0x31534843u        /* "CHS1" */
_Static_assert(sizeof(struct chooser) == 64, "fusion.py pack_chooser");
_Static_assert(sizeof(struct fusion) == 48 + 1024, "fusion.py pack");

struct box { int32_t cx, cy, hw, hh, score; };
struct place { int32_t cx, cy, size, stock, points, ours, level, score; };
struct way { int32_t x, y; };             /* pixels */
struct spot { int32_t cx, cy, size, level; };
struct answer { int32_t cx, cy, size, score; uint32_t id; volatile uint32_t seen; };   /* seen: 0 while it is written */
struct eye_ans { int32_t cx, cy, size, ex1, ey1, ex2, ey2; uint32_t vis, id; volatile uint32_t seen; };
#define LOOKS_AT (64u + KEEP * sizeof(struct box) + RECORDED * sizeof(struct place))
_Static_assert(LOOKS_AT + 8u + ASKED_MOST * 8u <= FUSED, "record");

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
    struct { int32_t cx, cy, size; uint32_t seen, mine; } known[KNOWN];      /* reported lately */
    struct { int32_t cx, cy, size; uint32_t seen, run, runs; } maybe[KNOWN];   /* above the threshold lately */
    uint32_t run;                        /* the detection whose boxes of ours count now, 0 without any */
    uint8_t sure[ROWS], mine[ROWS];      /* places: may be added; were */
    uint8_t loose[ROWS], from[ROWS];     /* places: only a box of ours that was not looked for; the box found there, + 1 */
    uint8_t *shots, *then[2];            /* the frames of ours[], as the network's input */
    struct way path[PATH], move[KEEP];   /* the picture's, detection by detection; of the newest boxes since their frame */
    uint32_t whole;                      /* the whole picture was found again in the last frame */
    uint32_t followed;                   /* the boxes (their detection) move and found are for */
    uint8_t found[KEEP];
    uint32_t copied, copied_w, copied_h; /* the detection rows of copy[] are of */
    uint32_t copied_row[ROWS_IN];        /* this row was copied in that detection */
    uint8_t *copy;                       /* this frame as our network would see it, row by row when they are needed */
    uint32_t pattern[GRID * GRID / 4u], around[AROUND * AROUND / 4u];
    const struct chooser *chooser;
    const struct qnn_model *second;
    uint8_t *second_arena, *pieces;      /* ASKED_MOST squares of the frame, as copy_piece leaves them */
    volatile uint32_t asked;             /* so many of ask[] and pieces wait for the task */
    uint32_t asked_w, asked_h;           /* the detector's window then */
    struct answer ask[ASKED_MOST], answer[ANSWERS];
    uint32_t asked_for, complete;        /* the boxes (their detection) whose places were asked for; nothing more to come */
    uint32_t looks, cut_us, look_place[ASKED_MOST];
    int32_t look_score[ASKED_MOST];
    const struct qnn_model *eye;
    uint8_t *eye_arena;
    struct eye_ans eye_ans[EYE_MAX];
#ifdef BIRD_BUILTIN
    uint32_t arena_bytes, eye_arena_bytes;
    fuse_extra_step_fn extra;
#endif
    uint16_t kept[MERGED];               /* into spot[] */
    uint16_t start[257], order[CELLS_V2]; /* the task's */
};

static struct fuse *F;
static void *allocation;
/* The RTOS may retain its control block even if starting the task fails. */
static uint32_t task[32], config[8], attempted;

static uint32_t word(uint32_t a) { return *(const volatile uint32_t *)a; }
static int32_t larger(int32_t a, int32_t b) { return a > b ? a : b; }
static int32_t smaller(int32_t a, int32_t b) { return a < b ? a : b; }

/* --- our network, in its own task --- */

/* The detector's window of the frame as 96 x 64 cells of 4 x 4 pixels, grey around it. */
static void prepare(const struct seen *f, uint32_t *out)
{
    qnn_pack_window((const volatile uint32_t *)f->base, f->w, f->h, out, 0u);
}

/* The area two boxes share goes to *both; returns the area they cover together. */
static int32_t overlap(const struct box *a, const struct box *b, int32_t *both)
{
    int32_t w = smaller(a->cx + a->hw, b->cx + b->hw) - larger(a->cx - a->hw, b->cx - b->hw);
    int32_t h = smaller(a->cy + a->hh, b->cy + b->hh) - larger(a->cy - a->hh, b->cy - b->hh);
    *both = w > 0 && h > 0 ? w * h : 0;
    return 4 * a->hw * a->hh + 4 * b->hw * b->hh - *both;
}

static void decode_v2(struct ours *o)
{
    const uint8_t *h8 = F->arena + F->model->out[0];
    const uint8_t *h16 = F->arena + F->model->out[1];
    const uint8_t *h32 = F->arena + F->model->rsv;
    const uint32_t n8 = 32u * 48u, n16 = 16u * 24u;
    uint16_t *start = F->start;
    for (uint32_t i = 0; i < 257u; i++) start[i] = 0;
    for (uint32_t i = 0; i < CELLS_V2; i++) {
        uint32_t s = i < n8 ? h8[12u * i] : i < n8 + n16 ? h16[12u * (i - n8)] : h32[12u * (i - n8 - n16)];
        start[256u - s]++;
    }
    for (uint32_t i = 1; i < 257u; i++) start[i] = (uint16_t)(start[i] + start[i - 1u]);
    for (uint32_t i = 0; i < CELLS_V2; i++) {
        uint32_t s = i < n8 ? h8[12u * i] : i < n8 + n16 ? h16[12u * (i - n8)] : h32[12u * (i - n8 - n16)];
        F->order[start[255u - s]++] = (uint16_t)i;
    }
    o->n = 0;
    for (uint32_t k = 0; k < TOP && o->n < KEEP; k++) {
        uint32_t i = F->order[k], scale_id = i < n8 ? 0u : i < n8 + n16 ? 1u : 2u;
        uint32_t at = scale_id == 0u ? i : scale_id == 1u ? i - n8 : i - n8 - n16;
        uint32_t columns = scale_id == 0u ? 48u : scale_id == 1u ? 24u : 12u;
        const uint8_t *v = (scale_id == 0u ? h8 : scale_id == 1u ? h16 : h32) + 12u * at;
        int32_t cell = scale_id == 0u ? 128 : scale_id == 1u ? 256 : 512, both;
        int32_t dx = F->fusion->byte[v[1]].offset, dy = F->fusion->byte[v[2]].offset;
        int32_t hw = F->fusion->byte[v[3]].half, hh = F->fusion->byte[v[4]].half;
        if (scale_id == 0u) {
            dx >>= 1; dy >>= 1; hw >>= 1; hh >>= 1;
        } else if (scale_id == 2u) {
            dx <<= 1; dy <<= 1; hw <<= 1; hh <<= 1;
        }
        struct box b;
        b.score = (int32_t)((v[0] * 4096u + 127u) / 255u) - 2048;
        if (b.score <= FLOOR) break;
        b.cx = (int32_t)(at % columns) * cell + cell / 2 + dx;
        b.cy = (int32_t)(at / columns) * cell + cell / 2 + dy;
        b.hw = hw;
        b.hh = hh;
        uint32_t j = 0;
        for (; j < o->n; j++) {
            int32_t joint = overlap(&b, &o->box[j], &both);
            if (20 * both >= 9 * joint) break;
        }
        if (j == o->n) o->box[o->n++] = b;
    }
}

static void decode(struct ours *o)
{
    if (F->model->magic == QNN_MAGIC_V2) {
        decode_v2(o);
        return;
    }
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

static uint32_t root(uint32_t v);
static int32_t inside(int32_t v, uint32_t size);

static inline uint8_t then_px(const uint8_t *then, int32_t x, int32_t y)
{
    uint32_t u = (uint32_t)inside(x, STRIDE), v = (uint32_t)inside(y, ROWS_IN);
    return then[((v >> 2) * (STRIDE / 4u) + (u >> 2)) * 16u + (v & 3u) * 4u + (u & 3u)];
}

/* Bilinearly crops a square (cx16, cy16, side16) from 4x4-packed `then` into SIDE x SIDE (24x24x4). */
static void scale_from_then(const uint8_t *then, int32_t cx16, int32_t cy16, int32_t side16, uint8_t *out, int flip_x)
{
    int32_t step = (side16 << 12) / (int32_t)SIDE;
    int32_t x0 = (2 * cx16 - side16) * 2048 + step / 2 - 32768;
    int32_t y = (2 * cy16 - side16) * 2048 + step / 2 - 32768;
    for (uint32_t j = 0; j < SIDE; j++, y += step) {
        int32_t iy = y >> 16;
        uint32_t fy = (uint32_t)(y >> 8) & 255u;
        int32_t x = x0;
        uint8_t *to = out + (j >> 1) * SIDE * 2u + (j & 1u) * 2u;
        for (uint32_t i = 0; i < SIDE; i++, x += step) {
            int32_t ix = x >> 16;
            uint32_t fx = (uint32_t)(x >> 8) & 255u;
            uint32_t p00 = then_px(then, ix, iy);
            uint32_t p01 = then_px(then, ix + 1, iy);
            uint32_t p10 = then_px(then, ix, iy + 1);
            uint32_t p11 = then_px(then, ix + 1, iy + 1);
            uint32_t top = p00 * (256u - fx) + p01 * fx;
            uint32_t bot = p10 * (256u - fx) + p11 * fx;
            uint32_t dest = flip_x ? SIDE - 1u - i : i;
            to[((dest >> 1) * 4u) + (dest & 1u)] = (uint8_t)((top * (256u - fy) + bot * fy + 32768u) >> 16);
        }
    }
}

static void run_eyes(const struct ours *o, const uint8_t *then)
{
    uint32_t n = 0;
    for (uint32_t i = 0; i < o->n && n < EYE_MAX; i++) {
        const struct box *b = &o->box[i];
        if (b->score < -256) break;
        int32_t size16 = (int32_t)root((uint32_t)(4 * b->hw * b->hh)) * (int32_t)F->fusion->ratio[1] >> 12;
        if (size16 < 16 * 16) continue;
        int32_t side16 = (int32_t)((uint32_t)size16 * EYE_CTX_4096 >> 12);
        if (side16 < 8 * 16) side16 = 8 * 16;
        scale_from_then(then, b->cx, b->cy, side16, F->eye_arena + F->eye->input, 0);
        qnn_run(F->eye, F->eye_arena, 0, F->eye->nops);
        const uint8_t *h = F->eye_arena + F->eye->out[0];
        uint32_t first[6];
        for (uint32_t c = 0; c < 6u; c++) {
            uint32_t sum = h[(2u * 6u + 2u) * 8u + c] + h[(2u * 6u + 3u) * 8u + c]
                         + h[(3u * 6u + 2u) * 8u + c] + h[(3u * 6u + 3u) * 8u + c];
            first[c] = (sum + 2u) >> 2;
        }

        scale_from_then(then, b->cx, b->cy, side16, F->eye_arena + F->eye->input, 1);
        qnn_run(F->eye, F->eye_arena, 0, F->eye->nops);
        h = F->eye_arena + F->eye->out[0];
        uint32_t second[6], avg[6];
        for (uint32_t c = 0; c < 6u; c++) {
            uint32_t sum = h[(2u * 6u + 2u) * 8u + c] + h[(2u * 6u + 3u) * 8u + c]
                         + h[(3u * 6u + 2u) * 8u + c] + h[(3u * 6u + 3u) * 8u + c];
            second[c] = (sum + 2u) >> 2;
        }
        avg[0] = (first[0] + 255u - second[2] + 1u) >> 1;
        avg[1] = (first[1] + second[3] + 1u) >> 1;
        avg[2] = (first[2] + 255u - second[0] + 1u) >> 1;
        avg[3] = (first[3] + second[1] + 1u) >> 1;
        avg[4] = (first[4] + second[5] + 1u) >> 1;
        avg[5] = (first[5] + second[4] + 1u) >> 1;
        struct eye_ans *a = &F->eye_ans[n++];
        a->seen = 0;
        barrier();
        a->cx = b->cx;
        a->cy = b->cy;
        a->size = size16;
        a->ex1 = b->cx + (side16 * ((int32_t)avg[0] * 12 - 1530)) / 2550;
        a->ey1 = b->cy + (side16 * ((int32_t)avg[1] * 12 - 1530)) / 2550;
        a->ex2 = b->cx + (side16 * ((int32_t)avg[2] * 12 - 1530)) / 2550;
        a->ey2 = b->cy + (side16 * ((int32_t)avg[3] * 12 - 1530)) / 2550;
        a->vis = (avg[4] >= EYE_VIS_THR ? 1u : 0u) | (avg[5] >= EYE_VIS_THR ? 2u : 0u);
        a->id = o->id;
        barrier();
        a->seen = o->seen;
    }
    for (; n < EYE_MAX; n++) F->eye_ans[n].seen = 0;
}

static void one_run(void)
{
    struct ours *o = &F->ours[!F->newest];
    uint32_t t = (uint32_t)time_us();
    o->id = F->input.id;
    o->seen = F->input_seen;
    o->prep = F->prep;
    const uint32_t *from = (const uint32_t *)(F->arena + F->model->input);
    uint32_t *to = (uint32_t *)F->then[!F->newest];
    for (uint32_t i = 0; (!o->id || F->eye) && i < STRIDE * ROWS_IN / 4u; i++) to[i] = from[i];
    qnn_run(F->model, F->arena, 0, F->model->nops);
    uint32_t t2 = (uint32_t)time_us();
    o->run = t2 - t;
#ifndef BIRD_BUILTIN
    o->hash = qnn_hash(F->model, F->arena);   /* diagnostic injection only */
#endif
    decode(o);
    o->decode = (uint32_t)time_us() - t2;
    if (F->eye && F->w[F_MODE] == F_ADD) run_eyes(o, F->then[!F->newest]);
    most(F_RUN, o->run);
    F->w[F_DECODE] = o->decode;
    barrier();
    F->newest = !F->newest;
    F->w[F_RUNS]++;
    barrier();
    F->busy = 0;
}

static int alike(int32_t dx, int32_t dy, int32_t a, int32_t b)
{
    int32_t big = larger(a, b);
    return 4 * (dx * dx + dy * dy) < big * big && a < 2 * b && b < 2 * a;
}

/* The square of the frame around a place that becomes SIDE x SIDE pixels, in 1/65536 pixel. */
struct square { int32_t x, y, step, left, top, columns, rows; };

static struct square square_of(const struct answer *q)
{
    int32_t side = (int32_t)((uint32_t)q->size * F->chooser->context >> 12), step = (side << 12) / (int32_t)SIDE;
    int32_t x = (2 * q->cx - side) * 2048 + step / 2 - 32768, y = (2 * q->cy - side) * 2048 + step / 2 - 32768;
    int32_t left = x >> 16, top = y >> 16, last = (int32_t)(SIDE - 1u) * step;
    return (struct square){ x, y, step, left, top, ((x + last) >> 16) - left + 2, ((y + last) >> 16) - top + 2 };
}

static int32_t inside(int32_t v, uint32_t size) { return smaller(larger(v, 0), (int32_t)size - 1); }

/* Stock waits for this one: only the pixels as they are, the part of the square that is in the frame. */
static void copy_piece(const struct answer *q, uint32_t base, uint8_t *to)
{
    const struct square c = square_of(q);
    uint32_t from = (uint32_t)inside(c.left, STRIDE) & ~15u, groups = (((uint32_t)inside(c.left + c.columns - 1, STRIDE) - from) >> 4) + 1u;
    uint32_t last = (uint32_t)inside(c.top + c.rows - 1, ROWS_IN);
    for (uint32_t row = (uint32_t)inside(c.top, ROWS_IN); row <= last; row++, to += PIECE_STRIDE) {
        const volatile uint32_t *s = (const volatile uint32_t *)(base + row * STRIDE + from);
        uint32_t *d = (uint32_t *)to;
        for (uint32_t i = 0; i < groups; i++)
            __asm__ volatile("ldmia %0!, {r3, r4, r5, r6}\n stmia %1!, {r3, r4, r5, r6}" : "+l"(s), "+l"(d) :: "r3", "r4", "r5", "r6", "memory");
    }
}

/* One row of the frame at SIDE places, x 256; grey outside the detector's window, as our network sees it. */
static void across(const struct square *c, const uint8_t *piece, int32_t row, uint16_t *out)
{
    int32_t y1 = (int32_t)(ROWS_IN - F->asked_h) / 2, x2 = 32 + (int32_t)F->asked_w, from = inside(c->left, STRIDE) & ~15;
    uint8_t line[PIECE];
    row = inside(row, ROWS_IN);
    const uint8_t *s = piece + (uint32_t)(row - inside(c->top, ROWS_IN)) * PIECE_STRIDE;
    int seen = row >= y1 && row < y1 + (int32_t)F->asked_h;
    for (int32_t i = 0; i < c->columns; i++) {
        int32_t column = inside(c->left + i, STRIDE);
        line[i] = seen && column >= 32 && column < x2 ? s[column - from] : (uint8_t)GREY;
    }
    int32_t at = c->x - c->left * 65536;
    for (uint32_t i = 0; i < SIDE; i++, at += c->step) {
        const uint8_t *q = line + (at >> 16);
        uint32_t f = (uint32_t)(at >> 8) & 255u;
        out[i] = (uint16_t)(q[0] * (256u - f) + q[1] * f);
    }
}

/* SIDE x SIDE pixels with straight lines between those of the frame in 1/256; 2 x 2 pixels become 4 channels. */
static void scale(const struct answer *q, const uint8_t *piece, uint8_t *out)
{
    const struct square c = square_of(q);
    uint16_t rows[2][SIDE], *above = rows[0], *below = rows[1];
    int32_t y = c.y, have = c.top;
    across(&c, piece, have, above);
    across(&c, piece, have + 1, below);
    for (uint32_t j = 0; j < SIDE; j++, y += c.step) {
        for (; have < y >> 16; have++) {
            uint16_t *next = above;
            above = below;
            below = next;
            across(&c, piece, have + 2, below);
        }
        uint32_t f = (uint32_t)(y >> 8) & 255u;
        uint8_t *to = out + (j >> 1) * SIDE * 2u + (j & 1u) * 2u;
        for (uint32_t i = 0; i < SIDE; i += 2u, to += 4) {
            to[0] = (uint8_t)((above[i] * (256u - f) + below[i] * f + 32768u) >> 16);
            to[1] = (uint8_t)((above[i + 1u] * (256u - f) + below[i + 1u] * f + 32768u) >> 16);
        }
    }
}

static void look_all(void)
{
    for (uint32_t k = 0; k < F->asked; k++) {
        const struct answer *q = &F->ask[k];
        uint32_t t = (uint32_t)time_us(), at = 0;
        scale(q, F->pieces + k * PIECE * PIECE_STRIDE, F->second_arena + F->second->input);
        qnn_run(F->second, F->second_arena, 0, F->second->nops);
        for (uint32_t i = 0; i < ANSWERS; i++) {
            const struct answer *a = &F->answer[i];
            if (a->seen && a->id == q->id && alike(a->cx - q->cx, a->cy - q->cy, a->size, q->size)) {
                at = i;
                break;
            }
            if (a->seen < F->answer[at].seen) at = i;
        }
        struct answer *a = &F->answer[at];
        a->seen = 0;
        barrier();
        a->cx = q->cx;
        a->cy = q->cy;
        a->size = q->size;
        a->score = (int32_t)((F->second_arena[F->second->out[0] + CELL] * 4096u + 127u) / 255u) - 2048;
        a->id = q->id;
        barrier();
        a->seen = q->seen;
        most(F_LOOK, (uint32_t)time_us() - t);
        F->w[F_LOOKS]++;
    }
    barrier();
    F->asked = 0;
}

__attribute__((noinline, used)) static void fuse_task(uint32_t *task)
{
    (void)task;
    for (;;) {
        int extra_active = 0;
        if (F->asked) {
            barrier();
            look_all();
        }
        if (F->busy) {
            barrier();
            one_run();
        }
#ifdef BIRD_BUILTIN
        if (F->extra) extra_active = F->extra();
#endif
        SLEEP_MS((F->w[F_MODE] == F_OFF && !extra_active) ? 20u : 2u);
    }
}

#ifdef BIRD_BUILTIN
/* Only the mailbox writes seen. Advance past every retention interval,
 * including late answers still being computed by the worker. Do not clear
 * buffers or busy flags owned by the worker during a mode switch. */
void fuse_pause(void)
{
    if (!F) return;
    _Static_assert(PATH > OLD && PATH > MAYBE_FOR && PATH > NEW_AFTER && PATH > KNOWN_FOR, "expiration");
    F->seen += PATH;
    F->started = F->seen;
    F->fresh = F->ready = F->space = F->raw_n = 0;
}

void fuse_set_extra(fuse_extra_step_fn fn)
{
    if (F) F->extra = fn;
}

void fuse_get_shared(uint8_t **arena_out, uint32_t *arena_bytes,
                     uint8_t **eye_arena_out, uint32_t *eye_bytes,
                     volatile uint32_t **busy_out)
{
    if (!F) return;
    if (arena_out) *arena_out = F->arena;
    if (arena_bytes) *arena_bytes = F->arena_bytes;
    if (eye_arena_out) *eye_arena_out = F->eye_arena;
    if (eye_bytes) *eye_bytes = F->eye_arena_bytes;
    if (busy_out) *busy_out = &F->busy;
}
#endif

#ifndef BIRD_BUILTIN
static
#endif
uint32_t fuse_prepare(volatile uint32_t *words, const void *model, const void *fusion, const void *chooser,
                      const void *eye, void *shots)
{
    if (F || attempted) return 0;
    const struct qnn_model *m = model;
    const struct fusion *f = fusion;
#ifdef BIRD_BUILTIN
    int bird_only = (m == 0);
#else
    int bird_only = 0;
#endif
    int ok_v1 = m && m->magic == QNN_MAGIC && m->out_len[0] == 16u * 24u * 8u && m->out_len[1] == 8u * 12u * 8u;
    int ok_v2 = m && m->magic == QNN_MAGIC_V2 && m->nops > 0u && m->out_len[0] == 32u * 48u * 12u &&
                m->out_len[1] == 16u * 24u * 12u && m->op[m->nops - 1u].oh == 8u &&
                m->op[m->nops - 1u].ow == 12u && m->op[m->nops - 1u].oc == 12u;
    if (!bird_only && ((!ok_v1 && !ok_v2) || !f || f->magic != FUSION_MAGIC)) {
        words[F_STATE] = 0xE0;
        return 0;
    }
    const struct chooser *c = bird_only ? 0 : chooser;
    const struct qnn_model *second = c ? (const struct qnn_model *)c->network : 0;
    if (c && (c->magic != CHOOSER_MAGIC || c->looks > ASKED_MOST || second->magic != QNN_MAGIC || second->out_len[0] != 6u * 6u * 8u ||
              (c->below * c->context >> 16) + 3u > PIECE)) {
        words[F_STATE] = 0xE4;
        return 0;
    }
    const struct qnn_model *e = bird_only ? 0 : eye;
    if (e && (e->magic != QNN_MAGIC || e->out_len[0] != 6u * 6u * 8u)) {
        words[F_STATE] = 0xE5;
        return 0;
    }
    uint32_t head = (sizeof(struct fuse) + 63u) & ~63u;
    uint32_t arena = m ? ((m->arena + 63u) & ~63u) : 226368u;
    uint32_t pieces = c ? ASKED_MOST * PIECE * PIECE_STRIDE : 0u;
    uint32_t s_arena = c ? (second->arena + 63u) & ~63u : 0u;
    uint32_t e_arena = e ? (e->arena + 63u) & ~63u : 0u;
#ifdef BIRD_BUILTIN
    if (arena < 226368u) arena = 226368u;
    if (e_arena < 25280u) e_arena = 25280u;
    uint32_t then_bytes = bird_only ? 0u : (3u * STRIDE * ROWS_IN);
#else
    uint32_t then_bytes = 3u * STRIDE * ROWS_IN;
#endif
    uint8_t *p = POOL_ALLOC(head + arena + pieces + s_arena + e_arena + then_bytes + 64u, 0);
    if (!p) {
        words[F_STATE] = 0xE1;
        return 0;
    }
    allocation = p;
    p = (uint8_t *)(((uintptr_t)p + 63u) & ~63u);
    for (uint32_t i = 0; i < head / 4u; i++) ((volatile uint32_t *)p)[i] = 0;
    F = (struct fuse *)p;
    F->w = words;
    F->model = m;
    F->fusion = f;
    F->arena = p + head;
    F->chooser = c;
    F->eye = e;
    F->shots = shots;
    if (then_bytes) {
        F->then[0] = F->arena + arena + pieces + s_arena + e_arena;
        F->then[1] = F->then[0] + STRIDE * ROWS_IN;
        F->copy = F->then[1] + STRIDE * ROWS_IN;
    }
    F->second = second;
    F->pieces = F->arena + arena;
    F->second_arena = F->pieces + pieces;        /* pieces is a multiple of 64 */
    F->eye_arena = F->second_arena + s_arena;
#ifdef BIRD_BUILTIN
    F->arena_bytes = arena;
    F->eye_arena_bytes = e_arena;
#endif
    words[F_EVERY] = FUSE_EVERY_DEFAULT;
    words[F_THRESHOLD] = (uint32_t)(c ? c->threshold : (f ? f->threshold : 0));
    words[F_HOLD] = 51;
    words[F_SURE] = 2;
#ifdef FUSE_ADD
    words[F_MODE] = F_ADD;               /* on from power-on */
#endif
    return 1;
}

/* Only before TASK_START succeeds. The aligned F is not the pool handle. */
void fuse_cancel(void)
{
    F = 0;
    POOL_FREE(allocation);
    allocation = 0;
}

uint32_t fuse_launch(void)
{
    volatile uint32_t *words = F->w;
    attempted = 1;
    config[0] = CORE;
    config[1] = PRIORITY;
    config[2] = STACK;
    config[4] = 0x46464C57u;          /* "WLFFUSE" */
    config[5] = 0x00455355u;
    barrier();
    uint32_t rc = TASK_BUILD(task, (uint32_t)fuse_task | 1u, config);
    if (rc || (int32_t)task[0] <= 0) words[F_STATE] = 0xE2;
    else if (TASK_START(task)) words[F_STATE] = 0xE3;
    else {
        words[F_STATE] = 1;
        return 1;
    }
    fuse_cancel();
    return 0;
}

#ifndef BIRD_BUILTIN
uint32_t fuse_start(volatile uint32_t *words, const void *model, const void *fusion, const void *chooser,
                    const void *eye, void *shots)
{
    return fuse_prepare(words, model, fusion, chooser, eye, shots) && fuse_launch();
}
#endif

/* --- the stock detection's side --- */

static int on(void) { return F && F->model && F->w[F_STATE] == 1u && F->w[F_MODE] != F_OFF; }

void fuse_frame(const struct seen *f, uint32_t space)
{
    if (!on()) return;
    F->seen++;
    F->path[F->seen % PATH] = F->path[(F->seen - 1u) % PATH];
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

/* A place of the detection `seen` in this frame, if the whole picture moved since. */
static void since(uint32_t seen, int32_t *x, int32_t *y)
{
    if (F->seen - seen >= PATH) return;
    *x += (F->path[F->seen % PATH].x - F->path[seen % PATH].x) * 16;
    *y += (F->path[F->seen % PATH].y - F->path[seen % PATH].y) * 16;
}

/* Row y of this frame as our network would see it. The frame is not cached: each row is read once, in large pieces. */
static const uint8_t *row_of(int32_t y)
{
    uint32_t row = (uint32_t)inside(y, ROWS_IN), y1 = (ROWS_IN - F->now.h) / 2u;
    uint8_t *to = F->copy + row * STRIDE;
    if (F->copied != F->seen) {
        F->copied = F->seen;
        if (F->copied_w != F->now.w || F->copied_h != F->now.h) {
            for (uint32_t i = 0; i < STRIDE * ROWS_IN / 4u; i++) ((uint32_t *)F->copy)[i] = GREY;
            F->copied_w = F->now.w;
            F->copied_h = F->now.h;
        }
    }
    if (F->copied_row[row] == F->seen || row < y1 || row >= y1 + F->now.h) return to;
    F->copied_row[row] = F->seen;
    uint32_t s = F->now.base + row * STRIDE + 32u, n = F->now.w / 32u;
    uint8_t *d = to + 32;
    for (; n; n--)
        __asm__ volatile("ldmia %0!, {r3, r4, r5, r6, r8, r9, r10, r12}\n stmia %1!, {r3, r4, r5, r6, r8, r9, r10, r12}"
                         : "+r"(s), "+r"(d) :: "r3", "r4", "r5", "r6", "r8", "r9", "r10", "r12", "memory");
    for (n = (F->now.w & 31u) / 4u; n; n--, s += 4u, d += 4) *(uint32_t *)d = word(s);
    return to;
}

static uint32_t differ(uint32_t a, uint32_t b, uint32_t sum)
{
    __asm__("usada8 %0, %1, %2, %0" : "+r"(sum) : "r"(a), "r"(b));
    return sum;
}

/* Finds the box in this frame by its picture, GRID x GRID pixels of the frame our network saw. *at: the way it moved, in
 * pixels, where the search starts. 0 when nothing there is alike. Only pixels of the detector's window count: the grey
 * around it stays where it is. `edge` of them on each side do not either: for a face only the face itself, since what is
 * behind it stays when it goes away. */
static int find(const struct box *b, const uint8_t *then, struct way *at, int32_t reach, int32_t edge)
{
    int32_t s = larger(larger(b->hw, b->hh) >> 6, 1), n = (int32_t)GRID;
    int32_t x = (b->cx >> 4) - n / 2 * s + s / 2, y = (b->cy >> 4) - n / 2 * s + s / 2;
    uint8_t *t = (uint8_t *)F->pattern, *r = (uint8_t *)F->around;
    int32_t y1 = (int32_t)(ROWS_IN - F->now.h) / 2, y2 = y1 + (int32_t)F->now.h, x2 = 32 + (int32_t)F->now.w;
    uint32_t sum = 0, contrast = 0, mask[GRID / 4u] = { 0 }, across = 0, down = 0, first = (uint32_t)edge;
    for (int32_t i = edge; i < n - edge; i++) {
        if (x + i * s >= 32 && x + i * s < x2) {
            mask[i >> 2] |= 255u << ((uint32_t)i & 3u) * 8u;
            across++;
        }
        if (y + i * s < y1) first++;
        else if (y + i * s < y2) down++;
    }
    if (across * down * 2u < (uint32_t)((n - 2 * edge) * (n - 2 * edge))) return 0;
    for (int32_t j = 0; j < n; j++)
        for (int32_t i = 0; i < n; i++) {
            uint32_t u = (uint32_t)inside(x + i * s, STRIDE), v = (uint32_t)inside(y + j * s, ROWS_IN);
            int in = (mask[i >> 2] >> ((uint32_t)i & 3u) * 8u & 1u) && (uint32_t)j - first < down;
            sum += *t++ = in ? then[((v >> 2) * (STRIDE / 4u) + (u >> 2)) * 16u + (v & 3u) * 4u + (u & 3u)] : 0;
        }
    uint32_t mean = (sum + across * down / 2u) / (across * down);
    for (uint32_t i = first * (GRID / 4u); i < (first + down) * (GRID / 4u); i++)
        contrast = differ(F->pattern[i], mean * 0x01010101u & mask[i % (GRID / 4u)], contrast);
    if (contrast < 3u * across * down) return 0;
    int32_t column[GRID + 2 * REACH];
    for (int32_t i = 0; i < n + 2 * reach; i++) column[i] = inside(x + at->x + (i - reach) * s, STRIDE);
    for (int32_t j = 0; j < n + 2 * reach; j++, r += AROUND) {
        const uint8_t *q = row_of(y + at->y + (j - reach) * s);
        for (int32_t i = 0; i < n + 2 * reach; i++) r[i] = q[column[i]];
    }
    uint32_t best = ~0u;
    int32_t bx = reach, by = reach;
    for (int32_t k = -1; k < (2 * reach + 1) * (2 * reach + 1); k++) {           /* first where we expect it */
        int32_t i = k < 0 ? reach : k % (2 * reach + 1), j = k < 0 ? reach : k / (2 * reach + 1);
        const uint32_t *w = F->pattern + first * (GRID / 4u), *a = F->around + ((uint32_t)j + first) * (AROUND / 4u) + ((uint32_t)i >> 2);
        uint32_t shift = ((uint32_t)i & 3u) * 8u, v = 0;
        for (uint32_t row = 0; row < down && v < best; row++, a += AROUND / 4u, w += GRID / 4u)
            for (uint32_t c = 0; c < GRID / 4u; c++) v = differ(w[c], (a[c] >> shift | a[c + 1u] << 1 << (31u - shift)) & mask[c], v);
        if (v < best) {
            best = v;
            bx = i;
            by = j;
        }
    }
    at->x += (bx - reach) * s;
    at->y += (by - reach) * s;
    for (int32_t d = s / 2; d; d /= 2) {
        const struct way from = *at;
        for (uint32_t side = 0; side < 4u; side++) {
            int32_t ax = from.x + (side == 0 ? -d : side == 1u ? d : 0), ay = from.y + (side == 2u ? -d : side == 3u ? d : 0);
            uint32_t v = 0;
            t = (uint8_t *)F->pattern + first * GRID;
            for (int32_t i = 0; i < n; i++) column[i] = inside(x + ax + i * s, STRIDE);
            for (int32_t j = (int32_t)first; j < (int32_t)(first + down) && v < best; j++, t += GRID) {
                const uint8_t *q = row_of(y + ay + j * s);
                uint32_t line[GRID / 4u];
                for (int32_t i = 0; i < n; i++) ((uint8_t *)line)[i] = q[column[i]];
                for (uint32_t c = 0; c < GRID / 4u; c++) v = differ(((uint32_t *)t)[c], line[c] & mask[c], v);
            }
            if (v < best) {
                best = v;
                *at = (struct way){ ax, ay };
            }
        }
    }
    return 2u * best <= contrast;
}

static int32_t middle(int32_t *v, uint32_t n)
{
    for (uint32_t i = 1; i < n; i++)
        for (uint32_t k = i; k && v[k] < v[k - 1u]; k--) {
            int32_t t = v[k];
            v[k] = v[k - 1u];
            v[k - 1u] = t;
        }
    return v[(n - 1u) / 2u];
}

/* Our boxes are some detections old: where are they in this frame? First the way of the whole picture, from the middle
 * third of it; then the surest boxes are looked for near there, and the others go with the picture. */
static void follow(const struct ours *o)
{
    if (!o || F->now.id || !F->now.base) return;
    uint32_t t = (uint32_t)time_us(), n = 0, again = F->followed == o->seen;
    struct way *here = &F->path[F->seen % PATH], then = F->path[o->seen % PATH];
    struct way last = { here->x - then.x, here->y - then.y }, guess = last;      /* as far as the last detection */
    static const struct box middle_part = { 192 * 16, 128 * 16, 512, 512, 0 };
    uint32_t whole = (uint32_t)find(&middle_part, F->then[F->newest], &guess, again && F->whole ? REACH / 2 : REACH, 0);
    if (!whole) guess = last;
    F->whole = whole;
    int32_t xs[FOLLOW], ys[FOLLOW];
    for (uint32_t i = 0; i < o->n; i++) {
        int known = again && F->found[i] == FOUND_IT;
        F->move[i] = known ? (struct way){ F->move[i].x + guess.x - last.x, F->move[i].y + guess.y - last.y } : guess;
        F->found[i] = NOT_TRIED;
        if (i >= FOLLOW || o->box[i].score <= FOLLOW_ABOVE) continue;
        F->found[i] = find(&o->box[i], F->then[F->newest], &F->move[i], known ? REACH / 2 : REACH, FACE_EDGE) ? FOUND_IT : LOST;
        if (F->found[i] == LOST) continue;
        xs[n] = F->move[i].x;
        ys[n++] = F->move[i].y;
    }
    F->followed = o->seen;
    if (n && !whole) guess = (struct way){ middle(xs, n), middle(ys, n) };
    *here = (struct way){ then.x + guess.x, then.y + guess.y };
    for (uint32_t i = 0; i < o->n; i++)
        if (F->found[i] != FOUND_IT) F->move[i] = guess;
    t = (uint32_t)time_us() - t;
    if (t > F->w[F_FOLLOW_MAX]) F->w[F_FOLLOW_MAX] = t;          /* not most(): that takes two words, and F_MODE is next */
}

/* The newest second look at this place, for this test picture or a moment ago. */
static const struct answer *answer_for(const struct place *p)
{
    const struct answer *best = 0;
    for (const struct answer *a = F->answer; a < F->answer + ANSWERS; a++) {
        uint32_t seen = a->seen;
        barrier();
        int32_t x = a->cx, y = a->cy;
        if (!seen || a->id != F->now.id || (!a->id && F->seen - seen > OLD)) continue;
        since(seen, &x, &y);
        if (!alike(p->cx - x, p->cy - y, p->size, a->size)) continue;
        if (!best || seen > best->seen) best = a;
    }
    return best;
}

static int doubtful(const struct place *p) { return !p->stock && p->size < (int32_t)F->chooser->below; }

/* Asks for looks once for every run of our network, and puts what is known of small places into their scores. */
static void choose(const struct ours *o)
{
    const struct chooser *c = F->chooser;
    int ready = !F->asked && F->now.base;
    F->looks = 0;
    F->complete = o != 0;
    if (!c) return;
    if (o && F->asked_for != o->seen) {
        uint32_t t = (uint32_t)time_us(), n = 0, taken[ASKED_MOST];
        while (ready && n < c->looks) {
            uint32_t best = ROWS;
            for (uint32_t i = 0; i < F->places; i++) {
                uint32_t k = 0;
                while (k < n && taken[k] != i) k++;
                if (k == n && doubtful(&F->place[i]) && (best == ROWS || F->place[i].score > F->place[best].score)) best = i;
            }
            if (best == ROWS) break;
            const struct place *p = &F->place[best];
            F->ask[n] = (struct answer){ p->cx, p->cy, p->size, 0, F->now.id, F->seen };
            copy_piece(&F->ask[n], F->now.base, F->pieces + n * PIECE * PIECE_STRIDE);
            taken[n++] = best;
        }
        if (ready) {
            F->asked_for = o->seen;
            F->asked_w = F->now.w;
            F->asked_h = F->now.h;
            F->cut_us = (uint32_t)time_us() - t;
            if (F->cut_us > F->w[F_CUT_MAX]) F->w[F_CUT_MAX] = F->cut_us;
            barrier();
            F->asked = n;
        }
        F->complete = ready && !n;
    } else if (o && !ready) F->complete = 0;
    for (uint32_t i = 0; i < F->places; i++) {
        struct place *p = &F->place[i];
        if (!doubtful(p)) continue;
        const struct answer *a = answer_for(p);
        if (!a) {
            p->score = UNSEEN;
            continue;
        }
        if (F->looks < ASKED_MOST) {
            F->look_place[F->looks] = i;
            F->look_score[F->looks++] = a->score;
        }
        p->score = (int32_t)(((int64_t)c->weight[0] * p->score + (int64_t)c->weight[1] * a->score + (int64_t)c->weight[2] * log2_of(p->size) +
                              (int64_t)c->weight[3] * 256) >> 12);
    }
}

static void places(uint32_t ctx)
{
    uint32_t t = (uint32_t)time_us(), n = word(ctx + 0x1C4u);
    const struct ours *o = boxes();
    int32_t rs = (int32_t)F->fusion->ratio[0], ro = (int32_t)F->fusion->ratio[1];
    F->places = F->added = 0;
    F->had = n;
    for (uint32_t i = 0; i < ROWS; i++) F->loose[i] = F->from[i] = 0;
    follow(o);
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
        int32_t cx = b->cx, cy = b->cy;
        uint32_t before_it = F->places;
        if (!F->now.id) {
            if (F->found[i] == LOST) continue;
            cx += F->move[i].x * 16;
            cy += F->move[i].y * 16;
        }
        if (cx < x1 || cx > x2 || cy < y1 || cy > y2) continue;
        struct place *p = put(cx, cy, (int32_t)root((uint32_t)(4 * b->hw * b->hh)) * ro >> 12);
        if (!p) continue;
        uint32_t k = (uint32_t)(p - F->place);
        if (F->now.id || F->found[i] == FOUND_IT) {
            F->loose[k] = 0;
            if (!F->from[k]) F->from[k] = (uint8_t)(i + 1u);
        } else if (F->places > before_it) F->loose[k] = 1;
        p->ours = larger(p->ours, b->score);
    }
    for (uint32_t i = 0; i < F->places; i++) F->place[i].score = score_of(&F->place[i]);
    choose(o);
    F->run = o ? o->seen : 0;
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

int fuse_waits(void) { return on() && F->now.id && F->now.base && !F->complete; }

/* 0 state (1 with our boxes, 2 without)  1 id  2 hash of the network's output  3 boxes  4 places  5 hardware places
 * 6 stock faces  7 us in the hook  8 us laying out the frame  9 us running  10 us decoding  11 age in detections
 * 12 faces added  13 the first list entry with eyes, from 1  14, 15 its eyes' centres x | y << 16
 * then the boxes from word 16 on, the places after KEEP of them, and after RECORDED of those the looks that counted: how
 * many, us to cut the last ones out, then place and score of each. */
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
    to += LOOKS_AT / 4u;
    to[0] = F->looks;
    to[1] = F->cut_us;
    for (uint32_t i = 0; i < F->looks; i++) {
        to[2u + 2u * i] = F->look_place[i];
        to[3u + 2u * i] = (uint32_t)F->look_score[i];
    }
}

/* The face on the list at most `ago` detections ago that p continues, or -1. */
static int32_t before(const struct place *p, uint32_t ago)
{
    for (uint32_t i = 0; i < KNOWN; i++) {
        int32_t x = F->known[i].cx, y = F->known[i].cy;
        if (!F->known[i].seen || F->seen - F->known[i].seen > ago) continue;
        since(F->known[i].seen, &x, &y);
        if (alike(p->cx - x, p->cy - y, p->size, F->known[i].size)) return (int32_t)i;
    }
    return -1;
}

/* The score a place needs: less when a face was reported there a moment ago. Test pictures stand for themselves. */
static int32_t needed(const struct place *p)
{
    int32_t t = (int32_t)F->w[F_THRESHOLD];
    return !F->now.id && before(p, KNOWN_FOR) >= 0 ? t - (int32_t)F->w[F_HOLD] : t;
}

/* Which places may be added: test pictures as they are, a face reported a moment ago, one that F_SURE runs agree on.
 * Never one that only a box of ours stands for that was not found again in this frame. */
static void confirm(void)
{
    F->w[F_UNSURE] = 0;
    for (uint32_t k = 0; k < F->places; k++) {
        const struct place *p = &F->place[k];
        F->mine[k] = 0;
        F->sure[k] = !F->loose[k] && (F->now.id || F->w[F_SURE] < 2u || before(p, KNOWN_FOR) >= 0);
        if (F->sure[k] || F->loose[k] || p->stock || p->score <= (int32_t)F->w[F_THRESHOLD]) continue;
        if (p->size >= NEW_LARGE && p->ours <= NEW_OURS) continue;
        uint32_t at = 0, found = 0;
        for (uint32_t i = 0; i < KNOWN && !found; i++) {
            int32_t x = F->maybe[i].cx, y = F->maybe[i].cy;
            if (F->maybe[i].seen) since(F->maybe[i].seen, &x, &y);
            if (F->maybe[i].seen && F->seen - F->maybe[i].seen <= MAYBE_FOR && alike(p->cx - x, p->cy - y, p->size, F->maybe[i].size)) {
                at = i;
                found = 1;
            } else if (F->maybe[i].seen < F->maybe[at].seen) at = i;
        }
        F->maybe[at].runs = found ? F->maybe[at].runs + (F->maybe[at].run != F->run) : 1u;
        F->maybe[at].run = F->run;
        F->maybe[at].seen = F->seen;
        F->maybe[at].cx = p->cx;
        F->maybe[at].cy = p->cy;
        F->maybe[at].size = p->size;
        F->sure[k] = F->maybe[at].runs >= F->w[F_SURE];
        F->w[F_UNSURE] += !F->sure[k];
    }
}

/* Pictures of the faces that are new on the list, and of ours where stock's face went away, 2.5 times their size around
 * them. Two for a detection at most. */
static void shoot(void)
{
    if (!F->shots) return;
    uint32_t taken = 0;
    for (uint32_t k = 0; !F->now.id && F->now.base && k < F->places && taken < 2u; k++) {
        const struct place *p = &F->place[k];
        int32_t was = p->stock ? before(p, NEW_AFTER) : 0;
        if (!p->stock || (was >= 0 && (!F->mine[k] || F->known[was].mine))) continue;
        uint32_t n = F->w[F_SHOTS], b = F->from[k];
        uint8_t *to = F->shots + n % SHOTS * SHOT_BYTES;
        const struct answer *a = F->chooser ? answer_for(p) : 0;
        int32_t *head = (int32_t *)to, side = p->size * 5 / 2;
        head[0] = 0;
        head[1] = (int32_t)F->seen;
        head[2] = !F->mine[k] ? 1 : was < 0 ? 2 : 3;
        head[3] = p->cx;
        head[4] = p->cy;
        head[5] = p->size;
        head[6] = p->points;
        head[7] = p->ours;
        head[8] = p->level;
        head[9] = p->score;
        head[10] = a ? a->score : UNSEEN;
        head[11] = F->run ? (int32_t)(F->seen - F->run) : -1;
        head[12] = (int32_t)F->had;
        head[13] = (int32_t)F->w[F_THRESHOLD];
        head[14] = b ? F->move[b - 1u].x : 0;
        head[15] = b ? F->move[b - 1u].y : 0;
        to += 64;
        for (int32_t y = 0; y < (int32_t)SHOT; y++) {
            const volatile uint8_t *s = (const volatile uint8_t *)(F->now.base + (uint32_t)inside((p->cy - side / 2 + side * y / (int32_t)SHOT) >> 4, ROWS_IN) * STRIDE);
            for (int32_t x = 0; x < (int32_t)SHOT; x++) *to++ = s[inside((p->cx - side / 2 + side * x / (int32_t)SHOT) >> 4, STRIDE)];
        }
        barrier();
        head[0] = (int32_t)n + 1;
        F->w[F_SHOTS] = n + 1u;
        taken++;
    }
}

/* Every place that is on the list now, in the slot of the face it continues or in the oldest one. */
static void remember(void)
{
    for (uint32_t k = 0; !F->now.id && k < F->places; k++) {
        const struct place *p = &F->place[k];
        if (!p->stock) continue;
        int32_t was = before(p, NEW_AFTER);
        uint32_t at = was < 0 ? 0u : (uint32_t)was;
        for (uint32_t i = 0; was < 0 && i < KNOWN; i++)
            if (F->known[i].seen < F->known[at].seen) at = i;
        F->known[at].cx = p->cx;
        F->known[at].cy = p->cy;
        F->known[at].size = p->size;
        F->known[at].seen = F->seen;
        F->known[at].mine = F->mine[k];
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
            if (!p->stock && F->sure[p - F->place] && p->score > needed(p) && (!best || p->score > best->score)) best = p;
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
        F->mine[best - F->place] = 1;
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
    confirm();
    add(ctx);
    shoot();
    remember();
}

static void fill_eyes(uint32_t ctx)
{
    uint32_t total = F->had + F->added;
    if (total > LISTED_MOST) total = LISTED_MOST;
    for (uint32_t i = 0; i < total; i++) {
        if (eyes(ctx, i)) continue;
        uint32_t entry = ctx + 0x1C8u + i * ENTRY;
        volatile int16_t *e = (volatile int16_t *)entry;
        int32_t fx = e[0], fy = e[1], fw = e[2];
        int32_t cx16 = fx * 16, cy16 = fy * 16;
        int32_t size16 = fw * 16 * (int32_t)F->fusion->ratio[0] >> 12;
        for (uint32_t k = 0; k < EYE_MAX; k++) {
            const struct eye_ans *a = &F->eye_ans[k];
            uint32_t seen = a->seen;
            barrier();
            if (!seen || !a->vis || a->id != F->now.id || (!a->id && F->seen - seen > OLD)) continue;
            int32_t ax = a->cx, ay = a->cy;
            int32_t dx = 0, dy = 0;
            if (!F->now.id) {
                since(seen, &dx, &dy);
                ax += dx; ay += dy;
            }
            if (!alike(cx16 - ax, cy16 - ay, size16, a->size)) continue;
            int32_t half_w = fw / 2 + 2;
            int32_t px1 = (a->ex1 + dx + 8) >> 4, py1 = (a->ey1 + dy + 8) >> 4;
            int32_t px2 = (a->ex2 + dx + 8) >> 4, py2 = (a->ey2 + dy + 8) >> 4;
            int v1 = (a->vis & 1u) && px1 >= fx - half_w && px1 <= fx + half_w && py1 >= fy - half_w && py1 <= fy + half_w;
            int v2 = (a->vis & 2u) && px2 >= fx - half_w && px2 <= fx + half_w && py2 >= fy - half_w && py2 <= fy + half_w;
            if (!v1 && !v2) continue;
            int32_t esize = fw / 5;
            if (esize < 6) esize = 6;
            if (esize > 32) esize = 32;
            *(volatile uint32_t *)(entry + 0x20u) = 0;
            if (v1) {
                e[0x24u / 2u] = (int16_t)inside(px1, STRIDE);
                e[0x26u / 2u] = (int16_t)inside(py1, ROWS_IN);
                e[0x28u / 2u] = (int16_t)esize;
                e[0x2Au / 2u] = (int16_t)esize;
                e[0x2Cu / 2u] = 800;
            } else {
                for (uint32_t j = 0x24u / 2u; j <= 0x2Cu / 2u; j++) e[j] = 0;
            }
            if (v2) {
                e[0x2Eu / 2u] = (int16_t)inside(px2, STRIDE);
                e[0x30u / 2u] = (int16_t)inside(py2, ROWS_IN);
                e[0x32u / 2u] = (int16_t)esize;
                e[0x34u / 2u] = (int16_t)esize;
                e[0x36u / 2u] = 800;
            } else {
                for (uint32_t j = 0x2Eu / 2u; j <= 0x36u / 2u; j++) e[j] = 0;
            }
            break;
        }
    }
}

void fuse_published(uint32_t ctx)
{
    if (!on() || F->counted == F->seen) return;
    F->counted = F->seen;
    if (F->eye && F->w[F_MODE] == F_ADD) fill_eyes(ctx);
    if (!F->added) return;
    F->w[F_FILLED] += F->had == 0;
    for (uint32_t i = F->had; i < F->had + F->added; i++)
        if (eyes(ctx, i)) {
            F->w[F_EYES]++;
            break;
        }
}
