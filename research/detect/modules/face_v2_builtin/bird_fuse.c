/* SPDX-License-Identifier: MIT
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Pure-integer two-stage bird + bird-eye detector for Nikon Z30 (EXPEED 6, no NEON/VFP).
 *
 * Stage 1 (BirdNet b7m, QNN2 3-head 12-ch) detects body, head, and rough eye across
 * 384 x 256 grayscale frames packed as 96 x 64 x 16 cells.
 * Stage 2 (BirdEyeNet be24, QNN1 48 x 48 8-ch) refines the bird head + eye and runs
 * an is_bird classification gate to suppress non-bird false positives.
 *
 * Reuses face_fuse's shared QNN arena, eye arena, and background WLFFUSE RTOS task.
 */
#include "bird_fuse.h"
#include "../dsp_log/z30_research.h"
#include "../qnn/qnn.h"

#define POOL_ALLOC ((void *(*)(uint32_t size, uint32_t flags))0x10211F4Du)

#define STRIDE 384u
#define ROWS_IN 256u
#define GREY 0x6E6E6E6Eu
#define CELLS_V2 (32u * 48u + 16u * 24u + 8u * 12u)
#define BIRD_TOP 64u
#define BIRD_KEEP 6u
#define BIRD_STAGE2_MAX 2u
#define BIRD_PUB_MAX 4u
#define BIRD_TRACK 4u
#define LISTED_MOST 24u
#define ENTRY 0x38u
#define SIDE 48u
#define CTX_4096 6554u                   /* 1.6x head side in Q12 */
#define BIRD_NEW_THR 128u                /* sweet spot from 250-img Z30 COCO val2017 sweep (prob >= 0.51) */
#define BIRD_HOLD_THR 124u               /* hysteresis while locked (prob >= 0.44) */
#define BIRD_GATE_NEW 160u               /* be24 is_bird gate (prob >= 0.88) */
#define BIRD_GATE_HOLD 140u              /* hysteresis while locked (prob >= 0.68) */
#define BIRD_EYE_VIS_THR 128u
#define BIRD_HEAD_VIS_THR 110u
#define BIRD_OLD 20u                     /* detections after which boxes expire */
#define BIRD_HOLD_FOR 6u                 /* detections to hold relaxed threshold */
#define BIRD_MAYBE_FOR 20u

static const uint16_t EXP_BIRD_Q8[256] = {
    57u, 58u, 59u, 60u, 61u, 62u, 63u, 64u, 65u, 66u, 67u, 68u, 69u, 70u, 71u, 72u,
    73u, 75u, 76u, 77u, 78u, 79u, 81u, 82u, 83u, 85u, 86u, 87u, 89u, 90u, 91u, 93u,
    94u, 96u, 97u, 99u, 100u, 102u, 104u, 105u, 107u, 109u, 110u, 112u, 114u, 116u, 118u, 119u,
    121u, 123u, 125u, 127u, 129u, 131u, 133u, 135u, 137u, 140u, 142u, 144u, 146u, 149u, 151u, 153u,
    156u, 158u, 161u, 163u, 166u, 169u, 171u, 174u, 177u, 180u, 182u, 185u, 188u, 191u, 194u, 197u,
    200u, 204u, 207u, 210u, 213u, 217u, 220u, 224u, 227u, 231u, 234u, 238u, 242u, 246u, 250u, 254u,
    258u, 262u, 266u, 270u, 274u, 279u, 283u, 287u, 292u, 297u, 301u, 306u, 311u, 316u, 321u, 326u,
    331u, 336u, 342u, 347u, 352u, 358u, 364u, 369u, 375u, 381u, 387u, 393u, 400u, 406u, 412u, 419u,
    425u, 432u, 439u, 446u, 453u, 460u, 467u, 475u, 482u, 490u, 498u, 506u, 514u, 522u, 530u, 538u,
    547u, 555u, 564u, 573u, 582u, 591u, 601u, 610u, 620u, 630u, 640u, 650u, 660u, 670u, 681u, 692u,
    703u, 714u, 725u, 737u, 748u, 760u, 772u, 784u, 797u, 809u, 822u, 835u, 848u, 862u, 875u, 889u,
    903u, 917u, 932u, 947u, 962u, 977u, 992u, 1008u, 1024u, 1040u, 1057u, 1073u, 1090u, 1108u, 1125u, 1143u,
    1161u, 1179u, 1198u, 1217u, 1236u, 1256u, 1275u, 1296u, 1316u, 1337u, 1358u, 1380u, 1401u, 1423u, 1446u, 1469u,
    1492u, 1516u, 1540u, 1564u, 1589u, 1614u, 1639u, 1665u, 1692u, 1718u, 1745u, 1773u, 1801u, 1830u, 1859u, 1888u,
    1918u, 1948u, 1979u, 2010u, 2042u, 2074u, 2107u, 2140u, 2174u, 2209u, 2243u, 2279u, 2315u, 2352u, 2389u, 2426u,
    2465u, 2504u, 2543u, 2584u, 2624u, 2666u, 2708u, 2751u, 2794u, 2839u, 2883u, 2929u, 2975u, 3022u, 3070u, 3119u,
};

static const uint16_t EXP_BEYE_Q10[256] = {
    460u, 463u, 466u, 469u, 472u, 475u, 478u, 481u, 484u, 487u, 490u, 493u, 496u, 499u, 502u, 506u,
    509u, 512u, 515u, 518u, 522u, 525u, 528u, 532u, 535u, 538u, 542u, 545u, 548u, 552u, 555u, 559u,
    562u, 566u, 570u, 573u, 577u, 580u, 584u, 588u, 591u, 595u, 599u, 603u, 606u, 610u, 614u, 618u,
    622u, 626u, 630u, 634u, 638u, 642u, 646u, 650u, 654u, 658u, 662u, 666u, 670u, 675u, 679u, 683u,
    687u, 692u, 696u, 701u, 705u, 709u, 714u, 718u, 723u, 727u, 732u, 737u, 741u, 746u, 751u, 755u,
    760u, 765u, 770u, 775u, 779u, 784u, 789u, 794u, 799u, 804u, 809u, 814u, 820u, 825u, 830u, 835u,
    840u, 846u, 851u, 856u, 862u, 867u, 873u, 878u, 884u, 889u, 895u, 900u, 906u, 912u, 918u, 923u,
    929u, 935u, 941u, 947u, 953u, 959u, 965u, 971u, 977u, 983u, 989u, 995u, 1002u, 1008u, 1014u, 1021u,
    1027u, 1034u, 1040u, 1047u, 1053u, 1060u, 1067u, 1073u, 1080u, 1087u, 1094u, 1101u, 1108u, 1115u, 1122u, 1129u,
    1136u, 1143u, 1150u, 1157u, 1165u, 1172u, 1179u, 1187u, 1194u, 1202u, 1209u, 1217u, 1225u, 1232u, 1240u, 1248u,
    1256u, 1264u, 1271u, 1279u, 1288u, 1296u, 1304u, 1312u, 1320u, 1329u, 1337u, 1345u, 1354u, 1362u, 1371u, 1380u,
    1388u, 1397u, 1406u, 1415u, 1424u, 1432u, 1441u, 1451u, 1460u, 1469u, 1478u, 1487u, 1497u, 1506u, 1516u, 1525u,
    1535u, 1544u, 1554u, 1564u, 1574u, 1584u, 1594u, 1604u, 1614u, 1624u, 1634u, 1645u, 1655u, 1665u, 1676u, 1686u,
    1697u, 1708u, 1718u, 1729u, 1740u, 1751u, 1762u, 1773u, 1784u, 1796u, 1807u, 1818u, 1830u, 1841u, 1853u, 1864u,
    1876u, 1888u, 1900u, 1912u, 1924u, 1936u, 1948u, 1960u, 1973u, 1985u, 1998u, 2010u, 2023u, 2036u, 2048u, 2061u,
    2074u, 2087u, 2100u, 2114u, 2127u, 2140u, 2154u, 2167u, 2181u, 2195u, 2209u, 2222u, 2236u, 2251u, 2265u, 2279u,
};

struct bird_cand {
    int32_t cx, cy, hw, hh;
    int32_t hcx, hcy, hs;
    int32_t ex, ey;
    uint32_t score, evis, hvis;
};

struct bird_det {
    int32_t cx, cy, size;
    int32_t ex, ey;
    uint32_t score, is_bird, eye_ok;
};

struct bird_out {
    uint32_t seen, n;
#ifdef BIRD_INJECT
    uint32_t id, hash, run_us, eye_us, s1_n;
#endif
    struct bird_det det[BIRD_PUB_MAX];
};

struct bird_state {
    const struct qnn_model *model;
    const struct qnn_model *eye;
    uint8_t *arena;
    uint8_t *eye_arena;
    volatile uint32_t busy;
    volatile uint32_t active;
    volatile uint32_t newest;
    uint32_t seen, started, input_seen, runs;
#ifdef BIRD_INJECT
    uint32_t input_id, now_id, hook_us, last_added, last_eyes;
#endif
    struct bird_out out[2];
    struct { int32_t cx, cy, size; uint32_t seen; } known[BIRD_TRACK];
    struct { int32_t cx, cy, size; uint32_t seen, run, runs; } maybe[BIRD_TRACK];
    struct bird_cand cand[BIRD_KEEP];
    uint16_t start[257], order[CELLS_V2];
    uint8_t then[STRIDE * ROWS_IN];
};

static struct bird_state *B;

static int32_t b_max(int32_t a, int32_t b) { return a > b ? a : b; }
static int32_t b_min(int32_t a, int32_t b) { return a < b ? a : b; }
static int32_t b_clamp(int32_t v, int32_t lo, int32_t hi) { return v < lo ? lo : v > hi ? hi : v; }

static uint32_t b_root(uint32_t v)
{
    uint32_t r = 0;
    for (uint32_t bit = 1u << 15; bit; bit >>= 1)
        if ((r + bit) * (r + bit) <= v) r += bit;
    return r;
}

static int b_alike(int32_t dx, int32_t dy, int32_t a, int32_t b)
{
    int32_t big = b_max(a, b);
    return 4 * (dx * dx + dy * dy) < big * big && a < 2 * b && b < 2 * a;
}

static int32_t b_overlap(const struct bird_cand *a, const struct bird_cand *b, int32_t *both)
{
    int32_t w = b_min(a->cx + a->hw, b->cx + b->hw) - b_max(a->cx - a->hw, b->cx - b->hw);
    int32_t h = b_min(a->cy + a->hh, b->cy + b->hh) - b_max(a->cy - a->hh, b->cy - b->hh);
    *both = w > 0 && h > 0 ? w * h : 0;
    return 4 * a->hw * a->hh + 4 * b->hw * b->hh - *both;
}

static void b_prepare(const struct seen *f, uint32_t *out)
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

static inline uint8_t b_then_px(const uint8_t *then, int32_t x, int32_t y)
{
    uint32_t u = (uint32_t)b_clamp(x, 0, (int32_t)STRIDE - 1);
    uint32_t v = (uint32_t)b_clamp(y, 0, (int32_t)ROWS_IN - 1);
    return then[((v >> 2) * (STRIDE / 4u) + (u >> 2)) * 16u + (v & 3u) * 4u + (u & 3u)];
}

static void b_scale_from_then(const uint8_t *then, int32_t cx16, int32_t cy16, int32_t side16, uint8_t *out)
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
            uint32_t p00 = b_then_px(then, ix, iy);
            uint32_t p01 = b_then_px(then, ix + 1, iy);
            uint32_t p10 = b_then_px(then, ix, iy + 1);
            uint32_t p11 = b_then_px(then, ix + 1, iy + 1);
            uint32_t top = p00 * (256u - fx) + p01 * fx;
            uint32_t bot = p10 * (256u - fx) + p11 * fx;
            to[((i >> 1) * 4u) + (i & 1u)] = (uint8_t)((top * (256u - fy) + bot * fy + 32768u) >> 16);
        }
    }
}

static uint32_t decode_birds(void)
{
    const uint8_t *h8 = B->arena + B->model->out[0];
    const uint8_t *h16 = B->arena + B->model->out[1];
    const uint8_t *h32 = B->arena + B->model->rsv;
    const uint32_t n8 = 32u * 48u, n16 = 16u * 24u;
    uint16_t *start = B->start;
    for (uint32_t i = 0; i < 257u; i++) start[i] = 0;
    for (uint32_t i = 0; i < CELLS_V2; i++) {
        uint32_t s = i < n8 ? h8[12u * i] : i < n8 + n16 ? h16[12u * (i - n8)] : h32[12u * (i - n8 - n16)];
        start[256u - s]++;
    }
    for (uint32_t i = 1; i < 257u; i++) start[i] = (uint16_t)(start[i] + start[i - 1u]);
    for (uint32_t i = 0; i < CELLS_V2; i++) {
        uint32_t s = i < n8 ? h8[12u * i] : i < n8 + n16 ? h16[12u * (i - n8)] : h32[12u * (i - n8 - n16)];
        B->order[start[255u - s]++] = (uint16_t)i;
    }
    uint32_t n = 0;
    for (uint32_t k = 0; k < BIRD_TOP && n < BIRD_KEEP; k++) {
        uint32_t i = B->order[k], scale_id = i < n8 ? 0u : i < n8 + n16 ? 1u : 2u;
        uint32_t at = scale_id == 0u ? i : scale_id == 1u ? i - n8 : i - n8 - n16;
        uint32_t cols = scale_id == 0u ? 48u : scale_id == 1u ? 24u : 12u;
        const uint8_t *v = (scale_id == 0u ? h8 : scale_id == 1u ? h16 : h32) + 12u * at;
        if (v[0] < BIRD_HOLD_THR) break;
        int32_t cell = scale_id == 0u ? 128 : scale_id == 1u ? 256 : 512;
        int32_t ox = (int32_t)(at % cols) * cell + cell / 2;
        int32_t oy = (int32_t)(at / cols) * cell + cell / 2;
        struct bird_cand c;
        c.cx = ox + ((int32_t)v[1] * 4 - 510) * cell / 255;
        c.cy = oy + ((int32_t)v[2] * 4 - 510) * cell / 255;
        c.hw = ((cell * (int32_t)EXP_BIRD_Q8[v[3]]) >> 8) >> 1;
        c.hh = ((cell * (int32_t)EXP_BIRD_Q8[v[4]]) >> 8) >> 1;
        if (c.hw < 4 * 16) c.hw = 4 * 16;
        if (c.hh < 4 * 16) c.hh = 4 * 16;
        c.hcx = ox + ((int32_t)v[5] * 8 - 1020) * cell / 255;
        c.hcy = oy + ((int32_t)v[6] * 8 - 1020) * cell / 255;
        c.hs = (cell * (int32_t)EXP_BIRD_Q8[v[7]]) >> 8;
        if (c.hs < 6 * 16) c.hs = 6 * 16;
        c.ex = ox + ((int32_t)v[8] * 8 - 1020) * cell / 255;
        c.ey = oy + ((int32_t)v[9] * 8 - 1020) * cell / 255;
        c.score = v[0];
        c.evis = v[10];
        c.hvis = v[11];
        uint32_t j = 0;
        for (; j < n; j++) {
            int32_t both, joint = b_overlap(&c, &B->cand[j], &both);
            if (20 * both >= 9 * joint) break;
        }
        if (j == n) B->cand[n++] = c;
    }
    return n;
}

static void refine_birds(uint32_t nc, struct bird_out *o)
{
    o->n = 0;
    o->seen = B->input_seen;
    uint32_t tried = 0;
    for (uint32_t i = 0; i < nc && tried < BIRD_STAGE2_MAX && o->n < BIRD_PUB_MAX; i++) {
        const struct bird_cand *c = &B->cand[i];
        int32_t side = (int32_t)(((uint32_t)c->hs * CTX_4096) >> 12);
        if (side < 8 * 16) side = 8 * 16;
        b_scale_from_then(B->then, c->hcx, c->hcy, side, B->eye_arena + B->eye->input);
        qnn_run(B->eye, B->eye_arena, 0, B->eye->nops);
        tried++;
        const uint8_t *h = B->eye_arena + B->eye->out[0];
        uint32_t avg[7];
        for (uint32_t ch = 0; ch < 7u; ch++) {
            uint32_t s = h[(2u * 6u + 2u) * 8u + ch] + h[(2u * 6u + 3u) * 8u + ch]
                       + h[(3u * 6u + 2u) * 8u + ch] + h[(3u * 6u + 3u) * 8u + ch];
            avg[ch] = (s + 2u) >> 2;
        }
        if (avg[6] < BIRD_GATE_HOLD) continue;
        int32_t rhcx = c->hcx + (side * ((int32_t)avg[3] * 10 - 1275)) / 2550;
        int32_t rhcy = c->hcy + (side * ((int32_t)avg[4] * 10 - 1275)) / 2550;
        int32_t rhs = (int32_t)((((uint32_t)side * EXP_BEYE_Q10[avg[5]]) >> 10) * 10u / 16u);
        int32_t ex = c->hcx + (side * ((int32_t)avg[0] * 12 - 1530)) / 2550;
        int32_t ey = c->hcy + (side * ((int32_t)avg[1] * 12 - 1530)) / 2550;
        int use_head = (c->hvis >= BIRD_HEAD_VIS_THR);
        int32_t bsz = (int32_t)b_root((uint32_t)(4 * c->hw * c->hh));
        struct bird_det *d = &o->det[o->n++];
        d->cx = use_head ? rhcx : c->cx;
        d->cy = use_head ? rhcy : c->cy;
        d->size = b_clamp(use_head ? rhs : bsz, 16 * 16, 180 * 16);
        d->ex = ex;
        d->ey = ey;
        d->score = c->score;
        d->is_bird = avg[6];
        d->eye_ok = (avg[2] >= BIRD_EYE_VIS_THR);
    }
}

static int b_known_idx(const struct bird_det *d)
{
    for (uint32_t i = 0; i < BIRD_TRACK; i++) {
        if (!B->known[i].seen || B->seen - B->known[i].seen > BIRD_HOLD_FOR) continue;
        if (b_alike(d->cx - B->known[i].cx, d->cy - B->known[i].cy, d->size, B->known[i].size))
            return (int)i;
    }
    return -1;
}

uint32_t bird_init(const void *bird_model, const void *bird_eye_model,
                   uint8_t *shared_arena, uint8_t *shared_eye_arena)
{
    const struct qnn_model *m = bird_model;
    const struct qnn_model *e = bird_eye_model;
    if (!m || !e || !shared_arena || !shared_eye_arena) return 0;
    if (m->magic != QNN_MAGIC_V2 || m->nops == 0u ||
        m->out_len[0] != 32u * 48u * 12u || m->out_len[1] != 16u * 24u * 12u ||
        m->op[m->nops - 1u].oh != 8u || m->op[m->nops - 1u].ow != 12u || m->op[m->nops - 1u].oc != 12u)
        return 0;
    if (e->magic != QNN_MAGIC || e->out_len[0] != 6u * 6u * 8u)
        return 0;
    uint32_t sz = (sizeof(struct bird_state) + 63u) & ~63u;
    uint8_t *p = POOL_ALLOC(sz + 64u, 0);
    if (!p) return 0;
    p = (uint8_t *)(((uintptr_t)p + 63u) & ~63u);
    for (uint32_t i = 0; i < sz / 4u; i++) ((volatile uint32_t *)p)[i] = 0;
    B = (struct bird_state *)p;
    B->model = m;
    B->eye = e;
    B->arena = shared_arena;
    B->eye_arena = shared_eye_arena;
    return 1u;
}

void bird_frame(const struct seen *f, uint32_t mode)
{
    if (!B || mode == BIRD_OFF) return;
    B->active = 1u;
    B->seen++;
#ifdef BIRD_INJECT
    B->now_id = f ? f->id : 0u;
#endif
    if (!f || !f->base) return;
    if (B->busy) return;
    barrier();
#ifdef BIRD_INJECT
    if (f->id ? B->out[B->newest].id == f->id : B->seen - B->started < BIRD_EVERY_DEFAULT) return;
#else
    if (B->seen - B->started < BIRD_EVERY_DEFAULT) return;
#endif
    b_prepare(f, (uint32_t *)(B->arena + B->model->input));
    B->input_seen = B->started = B->seen;
#ifdef BIRD_INJECT
    B->input_id = f->id;
#endif
    barrier();
    B->busy = 1u;
}

int bird_busy(void)
{
    return B && B->busy;
}

int bird_task_step(void)
{
    if (!B) return 0;
    if (!B->busy) return (int)B->active;
    barrier();
    const uint32_t *from = (const uint32_t *)(B->arena + B->model->input);
    uint32_t *to = (uint32_t *)B->then;
    for (uint32_t i = 0; i < STRIDE * ROWS_IN / 4u; i++) to[i] = from[i];
#ifdef BIRD_INJECT
    uint32_t t0 = (uint32_t)time_us();
#endif
    qnn_run(B->model, B->arena, 0, B->model->nops);
#ifdef BIRD_INJECT
    uint32_t t1 = (uint32_t)time_us();
    uint32_t h = qnn_hash(B->model, B->arena);
#endif
    uint32_t nc = decode_birds();
    struct bird_out *o = &B->out[!B->newest];
    refine_birds(nc, o);
#ifdef BIRD_INJECT
    uint32_t t2 = (uint32_t)time_us();
    o->id = B->input_id;
    o->hash = h;
    o->run_us = t1 - t0;
    o->eye_us = t2 - t1;
    o->s1_n = nc;
#endif
    barrier();
    B->newest = !B->newest;
    B->runs++;
    barrier();
    B->busy = 0u;
    return 1;
}

void bird_publish(uint32_t ctx, uint32_t mode)
{
    if (!B || mode == BIRD_OFF) return;
#ifdef BIRD_INJECT
    uint32_t t0 = (uint32_t)time_us();
    B->last_added = 0u;
    B->last_eyes = 0u;
    B->hook_us = 0u;
#endif
    if (!(*(const volatile uint8_t *)(ctx + 0x1Cu) & 1u)) return;
    volatile uint32_t *count = (volatile uint32_t *)(ctx + 0x1C4u);
    if (mode == BIRD_ONLY) *count = 0u;
    uint32_t n = *count;
    if (n > LISTED_MOST) n = 0u;
    const struct bird_out *o = &B->out[B->newest];
    barrier();
#ifdef BIRD_INJECT
    if (!o->seen || (B->now_id ? o->id != B->now_id : B->seen - o->seen > BIRD_OLD)) return;
    uint32_t eyes_added = 0u;
#else
    if (!o->seen || B->seen - o->seen > BIRD_OLD) return;
#endif
    uint32_t added = 0u;
    for (uint32_t k = 0; k < o->n && n < LISTED_MOST; k++) {
        const struct bird_det *d = &o->det[k];
        int was = b_known_idx(d);
        int ok = 0;
#ifdef BIRD_INJECT
        if (B->now_id) {
            /* Single injected picture stands for itself using exact sweet-spot new-detection gates. */
            ok = (d->score >= BIRD_NEW_THR && d->is_bird >= BIRD_GATE_NEW);
        } else
#endif
        if (was >= 0) {
            ok = (d->score >= BIRD_HOLD_THR && d->is_bird >= BIRD_GATE_HOLD);
        } else if (d->score >= BIRD_NEW_THR && d->is_bird >= BIRD_GATE_NEW) {
            uint32_t at = 0, found = 0;
            for (uint32_t i = 0; i < BIRD_TRACK && !found; i++) {
                if (B->maybe[i].seen && B->seen - B->maybe[i].seen <= BIRD_MAYBE_FOR &&
                    b_alike(d->cx - B->maybe[i].cx, d->cy - B->maybe[i].cy, d->size, B->maybe[i].size)) {
                    at = i;
                    found = 1u;
                } else if (B->maybe[i].seen < B->maybe[at].seen) {
                    at = i;
                }
            }
            B->maybe[at].runs = found ? B->maybe[at].runs + (B->maybe[at].run != o->seen) : 1u;
            B->maybe[at].run = o->seen;
            B->maybe[at].seen = B->seen;
            B->maybe[at].cx = d->cx;
            B->maybe[at].cy = d->cy;
            B->maybe[at].size = d->size;
            ok = (B->maybe[at].runs >= BIRD_SURE_DEFAULT);
        }
        if (!ok) continue;
        /* In Animal+Bird mode, avoid duplicating an existing stock animal entry */
        if (mode == BIRD_ANIMAL_ADD) {
            int dup = 0;
            for (uint32_t i = 0; i < n; i++) {
                const volatile int16_t *se = (const volatile int16_t *)(ctx + 0x1C8u + i * ENTRY);
                if (b_alike(d->cx - se[0] * 16, d->cy - se[1] * 16, d->size, se[2] * 16)) {
                    dup = 1;
                    break;
                }
            }
            if (dup) continue;
        }
        uint32_t entry = ctx + 0x1C8u + n * ENTRY;
        volatile int16_t *e = (volatile int16_t *)entry;
        for (uint32_t i = 0; i < ENTRY / 4u; i++) ((volatile uint32_t *)entry)[i] = 0u;
        int32_t px = b_clamp(d->cx >> 4, 0, (int32_t)STRIDE - 1);
        int32_t py = b_clamp(d->cy >> 4, 0, (int32_t)ROWS_IN - 1);
        int32_t ps = b_clamp(d->size >> 4, 16, 180);
        e[0] = (int16_t)px;
        e[1] = (int16_t)py;
        e[2] = e[3] = (int16_t)ps;
        e[6] = 800;
        e[7] = e[8] = 1;
        if (d->eye_ok) {
            int32_t ex = b_clamp((d->ex + 8) >> 4, 0, (int32_t)STRIDE - 1);
            int32_t ey = b_clamp((d->ey + 8) >> 4, 0, (int32_t)ROWS_IN - 1);
            int32_t half_s = ps / 2 + 4;
            if (ex >= px - half_s && ex <= px + half_s && ey >= py - half_s && ey <= py + half_s) {
                int32_t esize = b_clamp(ps / 4, 6, 28);
                *(volatile uint32_t *)(entry + 0x20u) = 0u;
                e[0x24u / 2u] = (int16_t)ex;
                e[0x26u / 2u] = (int16_t)ey;
                e[0x28u / 2u] = (int16_t)esize;
                e[0x2Au / 2u] = (int16_t)esize;
                e[0x2Cu / 2u] = 800;
#ifdef BIRD_INJECT
                eyes_added++;
#endif
            }
        }
        /* Remember for hysteresis */
        uint32_t slot = was >= 0 ? (uint32_t)was : 0u;
        for (uint32_t i = 0; was < 0 && i < BIRD_TRACK; i++)
            if (B->known[i].seen < B->known[slot].seen) slot = i;
        B->known[slot].cx = d->cx;
        B->known[slot].cy = d->cy;
        B->known[slot].size = d->size;
        B->known[slot].seen = B->seen;
        n++;
        added++;
    }
    if (added) {
        barrier();
        *count = n;
    }
#ifdef BIRD_INJECT
    B->last_added = added;
    B->last_eyes = eyes_added;
    B->hook_us = (uint32_t)time_us() - t0;
#endif
}

#ifdef BIRD_INJECT
int bird_inject_waits(void)
{
    return B && B->now_id && B->out[B->newest].id != B->now_id;
}

void bird_inject_record(volatile uint32_t *to, uint32_t ctx, uint32_t stock_had, uint32_t stock_eyes)
{
    (void)ctx;
    for (uint32_t i = 0; i < 64u; i++) to[i] = 0u;
    if (!B) return;
    const struct bird_out *o = &B->out[B->newest];
    barrier();
    to[0] = o->id;
    to[1] = o->hash;
    to[2] = o->run_us;
    to[3] = o->eye_us;
    to[4] = B->hook_us;
    to[5] = o->s1_n;
    to[6] = o->n;
    to[7] = B->last_added;
    to[8] = B->last_eyes;
    to[9] = stock_had;
    to[10] = stock_eyes;
    to[11] = BIRD_ANIMAL_ADD;
    for (uint32_t i = 0; i < o->n && i < BIRD_PUB_MAX; i++) {
        volatile uint32_t *d = to + 16u + i * 8u;
        d[0] = (uint32_t)o->det[i].cx;
        d[1] = (uint32_t)o->det[i].cy;
        d[2] = (uint32_t)o->det[i].size;
        d[3] = (uint32_t)o->det[i].ex;
        d[4] = (uint32_t)o->det[i].ey;
        d[5] = o->det[i].score;
        d[6] = o->det[i].is_bird;
        d[7] = o->det[i].eye_ok;
    }
}
#endif
