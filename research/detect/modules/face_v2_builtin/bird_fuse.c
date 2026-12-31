/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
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
#ifdef BIRD_ONE
#include <arm_acle.h>
#endif

#define POOL_ALLOC ((void *(*)(uint32_t size, uint32_t flags))0x10211F4Du)
#define POOL_FREE ((uint32_t (*)(void *))0x10211F5Fu)

#define STRIDE 384u
#define ROWS_IN 256u
#ifdef BIRD_320
#define BW 320u
#define BH 224u
#else
#define BW STRIDE
#define BH ROWS_IN
#endif
#define BX ((STRIDE-BW)/2u)
#define BY ((ROWS_IN-BH)/2u)
#define CELLS_V2 ((BW/8u)*(BH/8u)+(BW/16u)*(BH/16u)+(BW/32u)*(BH/32u))
#define BIRD_TOP 64u
#ifdef BIRD_SPARSE_FAST
#define BIRD_KEEP 4u
#define BIRD_XY_LIMIT 180u
#else
#define BIRD_KEEP 6u
#define BIRD_XY_LIMIT 256u
#endif
#define BIRD_STAGE2_MAX 2u
#define BIRD_PUB_MAX 4u
#define BIRD_TRACK 4u
#define LISTED_MOST 24u
#define ENTRY 0x38u
#define SIDE 48u
#define CTX_4096 6554u                   /* 1.6x head side in Q12 */
#if defined(BIRD_TARGETED) && !defined(BIRD_320)
#error "Targeted gates require the 320x224 local01 model pair"
#endif
#ifdef BIRD_TARGETED
/* Final acceptance happens in refine_birds, before association or publication. */
#ifndef BIRD_SMALL_MIN
#define BIRD_SMALL_MIN 126u
#define BIRD_NORMAL_MIN 132u
#define BIRD_RESCUE_MIN 128u
#endif
#if BIRD_SMALL_MIN > BIRD_RESCUE_MIN || BIRD_RESCUE_MIN > BIRD_NORMAL_MIN
#error "Inconsistent targeted thresholds"
#endif
#if defined(BIRD_SPARSE) || defined(BIRD_BODY)
#include "sparse_weights.h"
#ifdef BIRD_P2
#include "p2_weights.h"
#ifdef BIRD_RANK
#include "rank_weights.h"
#ifdef BIRD_FIELD
#include "field_weights.h"
#endif
#endif
#ifdef BIRD_DENSE
#include "dense_weights.h"
#endif
#endif
#define BIRD_NEW_THR SP_FLOOR
#define BIRD_HOLD_THR SP_FLOOR
#else
#define BIRD_NEW_THR BIRD_SMALL_MIN
#define BIRD_HOLD_THR BIRD_SMALL_MIN
#endif
#define BIRD_GATE_NEW 56u
#define BIRD_GATE_HOLD 56u
#elif defined(BIRD_320)
#define BIRD_NEW_THR 132u
#define BIRD_GATE_NEW 100u
#define BIRD_HOLD_THR 132u
#define BIRD_GATE_HOLD 100u
#else
#define BIRD_NEW_THR 128u                /* sweet spot from 250-img Z30 COCO val2017 sweep (prob >= 0.51) */
#define BIRD_HOLD_THR 124u               /* hysteresis while locked (prob >= 0.44) */
#define BIRD_GATE_NEW 160u               /* be24 is_bird gate (prob >= 0.88) */
#define BIRD_GATE_HOLD 140u              /* hysteresis while locked (prob >= 0.68) */
#endif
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
#if defined(BIRD_SPARSE) || defined(BIRD_BODY)
    const uint8_t *peak;
#endif
};

struct bird_det {
    int32_t cx, cy, size;
    int32_t ex, ey;
    uint32_t score, is_bird, eye_ok;
};

struct bird_out {
    uint32_t seen, n;
#ifdef BIRD_HYBRID
    uint32_t from, linked;
    int32_t from_x, from_y;
#endif
#ifdef BIRD_FLOW
    uint32_t epoch, trace[4];
#endif
#ifdef BIRD_INJECT
    uint32_t id, hash, run_us, eye_us, s1_n;
#ifdef BIRD_P2
    uint32_t p2[4];
#ifdef BIRD_RANK
    uint32_t rank[8];
#endif
#ifdef BIRD_DENSE
    uint32_t dense[4];
#endif
#endif
#endif
    struct bird_det det[BIRD_PUB_MAX];
};

#ifdef BIRD_FLOW
struct flow_point {
    int x, y, gate, valid, eye, ex, ey;
};
struct flow_state {
    struct flow_point prev, next;
    uint32_t stamp, seq, input, af, old_af, epoch, previous_epoch;
    uint8_t scene[24];
    uint32_t trace[4];
};
#ifdef BIRD_HYBRID
/* One replaceable input, one immutable worker image. The producer never
 * touches the scan, active metadata, tracker or either QNN arena. */
enum { BIRD_EMPTY, BIRD_READY, BIRD_WRITING, BIRD_READING };
struct bird_input {
    uint32_t stamp, af, epoch, mode, seq;
};
struct bird_site {
    int x, y, heat, raw;
};
#include "peak_weights.h"
struct bird_signature {
    struct bird_det head;
    uint8_t samples[64];
    int valid, seed, gap;
    int vx, vy, velocity, bridge;
};
struct hybrid_state {
#ifdef FLOW_HOST
    uint32_t baseline, no_screen, candidates, front[3];
    int research[7], experiment[7];
#endif
    uint32_t images[2][BW*BH/4];
    uint32_t *pixels, *snapshot;
    struct bird_input incoming;
    uint32_t stamp, af, epoch, mode, seq;
    uint32_t previous, previous_stamp, previous_af, previous_epoch;
    uint32_t armed, locked, part, scan_seen, scan_stamp, refreshes;
    uint32_t motion, missed, ready, rapid;
    uint32_t scan_jump, verified_turn;
    uint32_t peak_candidate, peak_route, peak_follow, last_primary;
#ifdef BIRD_PEAK_STEM
    unsigned review_hold;
#endif
    int peak_age, peak_x, peak_y, peak_size, peak_ex, peak_ey;
    uint8_t peak_patch[64];
    struct bird_signature last_eye;
#if defined(BIRD_GLIDE) && defined(BIRD_PREDICT)
    struct bird_signature relay;
#endif
    uint32_t feature_age, feature_ready;
#ifdef BIRD_MEMO
    uint32_t memo;
#endif
    int pan_x, pan_y, aligned, approximate;
    int pair_pick, pair_side, pair_x, pair_y, pair_size, pair_filter;
    uint32_t recent, quiet, screen_part, scans, strict_screen;
    int recent_x, recent_y, recent_size;
    struct bird_site site[2];
    uint32_t extra, from_extra, refine_local;
    volatile uint32_t suppress, running;
    struct bird_det ref, check;
    int x, y, dx, dy, scan_dx, scan_dy;
    uint8_t patch[144];
    struct bird_out scan;
};
#endif
#endif

struct bird_state {
#ifdef BIRD_FLOW
    struct flow_state flow;
    uint32_t generation, profile;
#endif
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
    struct { int32_t cx, cy, size; uint32_t seen;
#ifdef BIRD_HYBRID
        uint32_t run;
#endif
    } known[BIRD_TRACK];
    struct { int32_t cx, cy, size; uint32_t seen, run, runs; } maybe[BIRD_TRACK];
    struct bird_cand cand[BIRD_KEEP];
    uint16_t start[257], order[CELLS_V2];
#ifdef BIRD_HYBRID
    struct hybrid_state hybrid;
    const uint8_t *then;
#else
    uint8_t then[BW * BH];
#endif
};

static struct bird_state *B;
static void *allocation;

/* Only called if the shared worker could not be started. */
void bird_cancel(void)
{
    B = 0;
    POOL_FREE(allocation);
    allocation = 0;
}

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
    qnn_pack_window((const volatile uint32_t *)f->base, f->w, f->h, out, BW == 320u);
}

static inline uint8_t b_then_px(const uint8_t *then, int32_t x, int32_t y)
{
    uint32_t u = (uint32_t)b_clamp(x, 0, (int32_t)BW - 1);
    uint32_t v = (uint32_t)b_clamp(y, 0, (int32_t)BH - 1);
    return then[((v >> 2) * (BW / 4u) + (u >> 2)) * 16u + (v & 3u) * 4u + (u & 3u)];
}

#ifdef BIRD_HYBRID
/* The tile address is separable. Reuse the clamped column offsets and
 * interpolation weights for all rows of a head, pupil or body crop. */
static inline uint32_t b_tile_y(int32_t y)
{
    uint32_t v = (uint32_t)b_clamp(y,0,(int32_t)BH-1);
    return (v >> 2)*BW*4u + (v & 3u)*4u;
}

static inline uint16_t b_tile_x(int32_t x)
{
    uint32_t u = (uint32_t)b_clamp(x,0,(int32_t)BW-1);
    return (uint16_t)((u >> 2)*16u + (u & 3u));
}
#endif

static inline void b_scale_from_then(const uint8_t *then, int32_t cx16, int32_t cy16, int32_t side16,
                                     uint8_t *out, uint32_t width)
{
    int32_t step = (side16 << 12) / (int32_t)width;
    int32_t x0 = (2 * cx16 - side16) * 2048 + step / 2 - 32768;
    int32_t y = (2 * cy16 - side16) * 2048 + step / 2 - 32768;
#ifdef BIRD_HYBRID
    struct { uint16_t left, right, fx; } col[SIDE];
    if (width > SIDE) return;
    for (uint32_t i = 0; i < width; ++i, x0 += step) {
        int32_t ix = x0 >> 16;
        col[i].left = b_tile_x(ix);
        col[i].right = b_tile_x(ix+1);
        col[i].fx = (uint16_t)((x0 >> 8) & 255);
    }
#endif
    for (uint32_t j = 0; j < width; j++, y += step) {
        int32_t iy = y >> 16;
        uint32_t fy = (uint32_t)(y >> 8) & 255u;
        uint8_t *to = out + (j >> 1) * width * 2u + (j & 1u) * 2u;
#ifdef BIRD_HYBRID
        const uint8_t *a = then + b_tile_y(iy), *b = then + b_tile_y(iy+1);
        for (uint32_t i = 0; i < width; i++) {
            uint32_t l = col[i].left, r = col[i].right, fx = col[i].fx;
            uint32_t p00 = a[l], p01 = a[r], p10 = b[l], p11 = b[r];
#else
        int32_t x = x0;
        for (uint32_t i = 0; i < width; i++, x += step) {
            int32_t ix = x >> 16;
            uint32_t fx = (uint32_t)(x >> 8) & 255u;
            uint32_t p00 = b_then_px(then, ix, iy);
            uint32_t p01 = b_then_px(then, ix + 1, iy);
            uint32_t p10 = b_then_px(then, ix, iy + 1);
            uint32_t p11 = b_then_px(then, ix + 1, iy + 1);
#endif
            uint32_t top = p00 * (256u - fx) + p01 * fx;
            uint32_t bot = p10 * (256u - fx) + p11 * fx;
            to[((i >> 1) * 4u) + (i & 1u)] = (uint8_t)((top * (256u - fy) + bot * fy + 32768u) >> 16);
        }
    }
}

#ifdef BIRD_HYBRID
#include "bird_heads.h"
#endif

static uint32_t decode_birds(void)
{
    const uint8_t *h8 = B->arena + B->model->out[0];
    const uint8_t *h16 = B->arena + B->model->out[1];
    const uint8_t *h32 = B->arena + B->model->rsv;
    const uint32_t n8 = (BH/8u) * (BW/8u), n16 = (BH/16u) * (BW/16u);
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
        uint32_t cols = BW >> (3u + scale_id);
        const uint8_t *v = (scale_id == 0u ? h8 : scale_id == 1u ? h16 : h32) + 12u * at;
        if (v[0] < BIRD_HOLD_THR) break;
#ifdef BIRD_HYBRID
        bird_geometry(scale_id,at);
#endif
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
#if defined(BIRD_SPARSE) || defined(BIRD_BODY)
        c.peak = v;
#endif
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

#if defined(BIRD_SPARSE) || defined(BIRD_BODY)
/* 336 features = winning cell and 3x3 cells at each of three strides. */
static int32_t sparse_score(const struct bird_cand *c)
{
    uint8_t x[336];
    for (unsigned k = 0; k < 12; ++k) x[k] = c->peak[k];
    unsigned at = 12;
    for (unsigned s = 0; s < 3; ++s) {
        const uint8_t *base = B->arena + (s == 2 ? B->model->rsv : B->model->out[s]);
        int32_t w = BW >> (s + 3), h = BH >> (s + 3);
        int32_t cx = c->cx >> (s + 7), cy = c->cy >> (s + 7);
        for (int j = -1; j <= 1; ++j) {
            int32_t row = w * b_clamp(cy + j, 0, h - 1);
            for (int i = -1; i <= 1; ++i) {
                int cell = row + b_clamp(cx + i, 0, w - 1);
#ifdef BIRD_HYBRID
                bird_geometry(s,cell);
#endif
                const uint8_t *v = base + 12 * cell;
                for (unsigned k = 0; k < 12; ++k) x[at++] = v[k];
            }
        }
    }
    int32_t z = SP_BIAS;
    for (unsigned j = 0; j < 32; ++j) {
        int32_t a = sp_b[j] + 128;
#ifdef BIRD_ONE
        for (unsigned k = 0; k < 336; k += 4) {
            uint32_t u, w;
            __builtin_memcpy(&u, x + k, 4);
            __builtin_memcpy(&w, sp_w + 336*j + k, 4);
            a = __smlad(__uxtb16(u), __sxtb16(w), a);
            a = __smlad(__uxtb16(u >> 8), __sxtb16(w >> 8), a);
        }
#else
        for (unsigned k = 0; k < 336; ++k) a += x[k] * sp_w[336 * j + k];
#endif
        z += b_clamp(a >> 8, 0, 384) * sp_v[j];
    }
    return z;
}

#endif

#ifdef BIRD_SPARSE
static uint32_t sparse_select(uint32_t n)
{
    uint32_t used = 0, best = n;
    int32_t max_score = SP_CUT - 1;
    for (uint32_t i = 0; i < n && used < BIRD_STAGE2_MAX; ++i) {
        const struct bird_cand *c = &B->cand[i];
        uint32_t area = (uint32_t)c->hw * c->hh;
        if (c->score >= BIRD_SMALL_MIN) {
            if (i < BIRD_STAGE2_MAX && (area <= 320u * 320u || c->score >= BIRD_RESCUE_MIN)) {
                if (used != i) B->cand[used] = *c;
                ++used;
            }
        } else if (area <= SP_HALF * SP_HALF) {
            int32_t score = sparse_score(c);
            if (score > max_score) { best = i; max_score = score; }
        }
    }
    if (best < n && used < BIRD_STAGE2_MAX) {
        if (used != best) B->cand[used] = B->cand[best];
        ++used;
    }
    return used;
}

/* Last 1x1 input is live through the final op and does not overlap its output. */
static int32_t eye_delta(unsigned axis)
{
    const uint8_t *p = B->eye_arena + B->eye->op[B->eye->nops-1].in;
    int32_t val = xy_b[axis] + 8192;
    for (unsigned y = 0; y < 4; ++y)
        for (unsigned i = 0; i < 320; ++i)
            val += p[((y + 1) * 6 + 1) * 80 + i] * xy_w[1280 * axis + 320 * y + i];
    return b_clamp(val >> 14, -16, 16);
}
#endif

#ifdef BIRD_BODY
/* Consume the be24 map before reusing its arena for a smaller network. */
static int32_t bird_guard(void)
{
    const uint8_t *p = B->eye_arena + B->eye->op[B->eye->nops-1].in;
    int32_t val = GUARD_BIAS;
    for (unsigned y = 0; y < 6; ++y)
        for (unsigned x = 0; x < 6; ++x) {
            const int16_t *w = guard_w + 80 * ((y / 3) * 2 + x / 3);
            for (unsigned k = 0; k < 80; ++k) val += *p++ * w[k];
        }
    return val;
}

static int32_t body_score(const struct bird_cand *c)
{
    const struct qnn_model *m = (const struct qnn_model *)body_data;
    int32_t span = b_max(256, 3 * b_max(c->hw, c->hh));
    b_scale_from_then(B->then, c->cx, c->cy, span, B->eye_arena + m->input, 32);
    qnn_run(m, B->eye_arena, 0, m->nops);
    const uint8_t *v = B->eye_arena + m->out[0];
    return (v[0] + v[4] + v[8] + v[12] + 2) >> 2;
}

static uint32_t pupil_refine_using(int32_t *ex, int32_t *ey, int32_t span, const struct qnn_model *m)
{
    b_scale_from_then(B->then, *ex, *ey, span, B->eye_arena + m->input, 16);
    qnn_run(m, B->eye_arena, 0, m->nops);
    const uint8_t *h = B->eye_arena + m->out[0];
    int32_t best = -100, dx = 0, dy = 0;
    uint32_t peak = 0;
    uint32_t strongest = 0;
    for (int32_t i = 0; i < 16; ++i) {
        if (h[4*i] > strongest) strongest = h[4*i];
        int32_t x = 2 * (i % 4) - 3, y = 2 * (i / 4) - 3;
        int32_t z = h[4*i] - 10 * (x*x + y*y - 2) / 8;
        if (z > best) {
            best = z;
            peak = h[4*i];
            dx = h[4*i+1] * 4 - 510 + x * 255;
            dy = h[4*i+2] * 4 - 510 + y * 255;
        }
    }
    if (peak >= 96) {
        *ex += dx * span * 3 / 8160;
        *ey += dy * span * 3 / 8160;
    }
    return strongest;
}

static uint32_t pupil_refine_span(int32_t *ex, int32_t *ey, int32_t span)
{
    return pupil_refine_using(ex, ey, span, (const struct qnn_model *)pupil_data);
}

static uint32_t pupil_refine(int32_t *ex, int32_t *ey, int32_t side)
{
    return pupil_refine_span(ex, ey, b_max(128, side * 3 / 8));
}

static void body_rescue(uint32_t n, struct bird_out *o, uint32_t first_area)
{
#ifdef BIRD_ONE
    const int32_t cutoff = first_area <= 448*448 ? 134 : 148;
#else
    (void)first_area;
    const int32_t cutoff = o->n ? 140 : 156;
#endif
    for (unsigned i = 0; i < n && o->n < BIRD_STAGE2_MAX; ++i) {
        const struct bird_cand *c = &B->cand[i];
        if (c->score >= BIRD_SMALL_MIN || c->hw*c->hh > 384*384) continue;
        int32_t rank = sparse_score(c);
#ifdef BIRD_ONE
        if (rank < (o->n ? 2048 : 8192)) continue;
#else
        if (rank < 0) continue;
#endif
        int32_t prior = 2 * ((int32_t)c->score - 120) + (rank >> 11);
        if (prior < -4) continue;
        int32_t p = body_score(c);
#ifdef BIRD_ONE
        /* Only one additional verifier call, including a failed check. */
        if (p < 56) return;
        if (o->n) {
            if (prior + p < cutoff) return;
        } else if (prior + p < 156 &&
                   !(prior >= 15 && p >= 128 && prior + p >= 144 && rank >= 7*2048)) return;
#else
        if (prior + p < cutoff || p < 56) continue;
#endif
        struct bird_det *d = &o->det[o->n++];
        d->cx = c->cx + BX * 16;
        d->cy = c->cy + BY * 16;
        d->size = b_clamp((int32_t)b_root(4u * c->hw * c->hh), 256, 2880);
        d->score = c->score;
        d->is_bird = (uint32_t)p;
        d->ex = d->ey = 0;
        d->eye_ok = 0;
#ifdef BIRD_ONE
        return;
#endif
    }
}
#endif

#ifdef BIRD_P2
#include "bird_p2.h"
#ifdef BIRD_RANK
#include "bird_rank.h"
#ifdef BIRD_HYBRID
#include "bird_quality.h"
#include "bird_peak.h"
#endif
#endif
#ifdef BIRD_DENSE
#include "bird_dense.h"
#endif
#endif
#if defined(BIRD_FIELD) || defined(BIRD_COLLECT)
static void field_features(const struct bird_cand *c, uint8_t *out)
{
    const uint8_t *p = B->eye_arena + B->eye->op[B->eye->nops-1].in;
    for (unsigned y = 0; y < 6; y += 3)
        for (unsigned x = 0; x < 6; x += 3) {
            const uint8_t *a = p + (6*y + x)*80;
            for (int k = 0; k < 80; ++k) {
                int s = a[k] + a[k+80] + a[k+160] + a[k+480] + a[k+560] + a[k+640] +
                        a[k+960] + a[k+1040] + a[k+1120];
                *out++ = (s+4)/9;
            }
        }
    int col = b_clamp(c->cx >> 7, 0, 39), row = b_clamp(c->cy >> 7, 0, 27);
    p2_features(out, row*40+col);
    __builtin_memcpy(out+240, c->peak, 12);
    out[252] = b_clamp(c->hw>>3, 0, 255);
    out[253] = b_clamp(c->hh>>3, 0, 255);
    out[254] = b_clamp(c->hs>>4, 0, 255);
    out[255] = c->score;
}
#endif

static void refine_birds(uint32_t nc, struct bird_out *o)
{
#ifdef BIRD_PEAK
    if (o != &B->hybrid.scan) {
        B->hybrid.peak_candidate = nc;
        B->hybrid.peak_route = 0;
    }
#endif
#ifdef BIRD_FRONTAL
    int top_gate = 0, top_guard = -1;
#endif
#ifdef BIRD_FLOW
    flow_begin();
#endif
#ifdef BIRD_SPARSE
    nc = sparse_select(nc);
#endif
    o->n = 0;
    o->seen = B->input_seen;
    uint32_t tried = 0;
#ifdef BIRD_SKIP_DUP
    int confident = 0;
#endif
#ifdef BIRD_BODY
    uint32_t first_area = 0;
#endif
    for (uint32_t i = 0; i < nc && tried < BIRD_STAGE2_MAX && o->n < BIRD_PUB_MAX; i++) {
        const struct bird_cand *c = &B->cand[i];
#ifdef BIRD_TARGETED
        /* hw/hh are half extents in Q4. sqrt(full area) <= 40 px.
         * Keep the original top-two rank budget even when skipping a crop. */
        if (i >= BIRD_STAGE2_MAX) break;
#ifdef BIRD_BODY
        if (c->score < BIRD_SMALL_MIN) break;
#endif
        int small = (uint32_t)c->hw * (uint32_t)c->hh <= 320u * 320u;
        if (!small && c->score < BIRD_RESCUE_MIN) continue;
#ifdef BIRD_SKIP_DUP
        /* Avoid a second be24 pass for a much weaker view of the same large head. */
        if (confident && c->hw*c->hh >= 640*640 && B->cand[0].score >= c->score + 14u) {
            int32_t dx = c->hcx - B->cand[0].hcx, dy = c->hcy - B->cand[0].hcy;
            if (64u * (uint32_t)(dx*dx + dy*dy) < 9u * first_area) continue;
        }
#endif
#endif
        int32_t side = (int32_t)(((uint32_t)c->hs * CTX_4096) >> 12);
        if (side < 8 * 16) side = 8 * 16;
        b_scale_from_then(B->then, c->hcx, c->hcy, side, B->eye_arena + B->eye->input, SIDE);
        qnn_run(B->eye, B->eye_arena, 0, B->eye->nops);
        tried++;
#ifdef BIRD_PEAK
        if (!i && o != &B->hybrid.scan && c->hs >= 36*16 && c->hw*c->hh >= 640*640 &&
            c->score >= BIRD_RESCUE_MIN && tiny_enabled() && !B->hybrid.af)
            B->hybrid.peak_route = peak_route();
#endif
        const uint8_t *h = B->eye_arena + B->eye->out[0];
        uint32_t avg[7];
        for (uint32_t ch = 0; ch < 7u; ch++) {
            uint32_t s = h[(2u * 6u + 2u) * 8u + ch] + h[(2u * 6u + 3u) * 8u + ch]
                       + h[(3u * 6u + 2u) * 8u + ch] + h[(3u * 6u + 3u) * 8u + ch];
            avg[ch] = (s + 2u) >> 2;
        }
#ifdef BIRD_FRONTAL
        if (!i && c->score < BIRD_NORMAL_MIN && c->score >= BIRD_RESCUE_MIN &&
            !small && avg[6] >= 155 && avg[6] < 180 && tiny_enabled()) {
            top_gate = (int)avg[6];
            top_guard = bird_guard();
        }
#endif
#ifdef BIRD_TARGETED
        uint32_t required = small ? 56u : (c->score >= BIRD_NORMAL_MIN ? 120u : 180u);
#ifdef BIRD_SPARSE
        if (c->score < BIRD_SMALL_MIN) required = SP_GATE;
#endif
#ifdef BIRD_COLLECT
        uint32_t *sample = capture + i * 148;
        sample[0] = c->cx;
        sample[1] = c->cy;
        sample[2] = avg[6];
        sample[3] = 1;
        field_features(c, (uint8_t *)(sample+4));
#endif
        if (avg[6] < required) continue;
#ifdef BIRD_BODY
        int filter = c->score < 138 && avg[6] < 180;
#ifdef BIRD_PROTECT_LARGE
        if (c->hw * c->hh >= 1280 * 1280 && avg[6] >= 150) filter = 0;
#endif
        if (filter && bird_guard() < -314573) continue;
#ifdef BIRD_FIELD
        if (small && c->score < 142) {
            uint8_t feature[576];
            field_features(c, feature);
            int32_t fg = FIELD_BIAS;
            for (unsigned k = 0; k < 576; ++k) fg += feature[k]*field_w[k];
            if (fg < -98304 && avg[6] >= 120) continue;
            if (fg < -98304 && avg[6] < 120) {
                int g, pos;
                field_check((c->cx+8)>>4, (c->cy+8)>>4, &g, &pos);
                if (g < 113) continue;
            }
        }
#endif
        if (small && avg[6] < 150 && body_score(c) < 116) continue;

#endif
#else
        if (avg[6] < BIRD_GATE_HOLD) continue;
#endif
        int32_t rhcx = c->hcx + (side * ((int32_t)avg[3] * 10 - 1275)) / 2550;
        int32_t rhcy = c->hcy + (side * ((int32_t)avg[4] * 10 - 1275)) / 2550;
        int32_t rhs = (int32_t)((((uint32_t)side * EXP_BEYE_Q10[avg[5]]) >> 10) * 10u / 16u);
        int32_t ex8 = (int32_t)avg[0], ey8 = (int32_t)avg[1];
#ifdef BIRD_SPARSE
        if (avg[2] >= BIRD_EYE_VIS_THR && avg[2] < BIRD_XY_LIMIT) {
            ex8 += eye_delta(0);
            ey8 += eye_delta(1);
        }
#endif
        int32_t ex = c->hcx + (side * (ex8 * 12 - 1530)) / 2550;
        int32_t ey = c->hcy + (side * (ey8 * 12 - 1530)) / 2550;
        int use_head = (c->hvis >= BIRD_HEAD_VIS_THR);
#ifdef BIRD_BODY
        uint32_t area = (uint32_t)c->hw * c->hh;
        if (!o->n) first_area = area;
#ifdef BIRD_ONE
        else if (avg[2] < 168) {
            /* Ambiguous duplicate head within a quarter of the larger body. */
            int32_t dx = (use_head ? rhcx : c->cx) + BX*16 - o->det[0].cx;
            int32_t dy = (use_head ? rhcy : c->cy) + BY*16 - o->det[0].cy;
            if (4u * (uint32_t)(dx*dx + dy*dy) <= (first_area > area ? first_area : area)) continue;
        }
#endif
#ifdef BIRD_SKIP_DUP
        if (avg[2] >= BIRD_EYE_VIS_THR) {
            uint32_t peak = pupil_refine(&ex, &ey, side);
            confident = i == 0 && area >= 640*640 && avg[2] >= 150 && peak >= 116;
        }
#else
        if (avg[2] >= BIRD_EYE_VIS_THR) pupil_refine(&ex, &ey, side);
#endif
#endif
        int32_t bsz = (int32_t)b_root((uint32_t)(4 * c->hw * c->hh));
        struct bird_det *d = &o->det[o->n++];
        d->cx = use_head ? rhcx : c->cx;
        d->cy = use_head ? rhcy : c->cy;
        d->size = b_clamp(use_head ? rhs : bsz, 16 * 16, 180 * 16);
        d->cx += BX * 16; d->cy += BY * 16;
        d->ex = ex + BX * 16;
        d->ey = ey + BY * 16;
        d->score = c->score;
        d->is_bird = avg[6];
        d->eye_ok = (avg[2] >= BIRD_EYE_VIS_THR);
    }
#ifdef BIRD_BODY
#ifdef BIRD_P2
    uint32_t primary = o->n;
#endif
    body_rescue(nc, o, first_area);
#ifdef BIRD_P2
    p2_refine(o, primary);
#ifdef BIRD_RANK
    rank_refine(o);
#ifdef BIRD_FLOW
#ifdef BIRD_HYBRID
    tiny_extend(o);
#ifdef BIRD_FRONTAL
    if (nc && tiny_enabled()) frontal_check(o, B->cand, top_gate, top_guard);
#endif
#endif
    flow_finish(o);
#endif
#ifdef BIRD_KD_GUARD
    kd_missing_eye(o);
#endif
#endif
#ifdef BIRD_DENSE
    dense_refine(o);
#endif
#endif
#endif
}

#ifdef BIRD_HYBRID
#include "bird_hybrid.h"
#endif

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
        m->out_len[0] != (BH/8u) * (BW/8u) * 12u || m->out_len[1] != (BH/16u) * (BW/16u) * 12u ||
        m->op[m->nops - 1u].oh != BH/32u || m->op[m->nops - 1u].ow != BW/32u || m->op[m->nops - 1u].oc != 12u)
        return 0;
    if (e->magic != QNN_MAGIC || e->out_len[0] != 6u * 6u * 8u)
        return 0;
#ifdef BIRD_P2
#ifdef BIRD_DENSE
    const struct qnn_model *dense = (const struct qnn_model *)dense_data;
    const struct qnn_model *native = (const struct qnn_model *)native_data;
    if (m->scratch < 57984u || m->scratch > m->arena || dense->arena > m->arena - m->scratch ||
        dense->out_len[0] != 4480u || native->arena > e->arena || native->out_len[0] != 64u) return 0;
#endif
#ifdef BIRD_RANK
#ifdef BIRD_KD
#ifdef BIRD_FIELD
#ifdef BIRD_WIDE
    const struct qnn_model *wide = (const struct qnn_model *)wide_data;
    const struct qnn_model *pair = (const struct qnn_model *)pair_data;
    if (wide->magic != QNN_MAGIC || wide->arena > e->arena || wide->out_len[0] != 16 ||
        wide->input + 2032 > wide->arena || pair->magic != QNN_MAGIC || pair->arena > e->arena ||
        pair->out_len[0] != 64 || pair->input + 2048 > pair->arena) return 0;
#endif
    const struct qnn_model *refiner = (const struct qnn_model *)smallpupil_data;
    if (refiner->magic != QNN_MAGIC || refiner->arena > e->arena || refiner->out_len[0] != 64 ||
        refiner->input + 256 > refiner->arena) return 0;
    const struct qnn_model *field = (const struct qnn_model *)field_data;
    if (field->magic != QNN_MAGIC || field->arena > e->arena || field->out_len[0] != 64 ||
        field->input + 1024 > field->arena) return 0;
#endif
#ifdef BIRD_KD_GUARD
    const struct qnn_model *tail = (const struct qnn_model *)tail_data;
    if (tail->magic != QNN_MAGIC || tail->arena > e->arena || tail->out_len[0] != 48 ||
        tail->input + 80 > tail->arena || m->nops != 37 || m->op[32].out != 67200 ||
        m->op[33].in != 67200 || m->scratch < 89600 || m->scratch > m->arena) return 0;
#endif
    const struct qnn_model *peak = (const struct qnn_model *)peak_data;
    if (peak->magic != QNN_MAGIC || peak->arena > e->arena || peak->out_len[0] != 16 ||
        peak->input + 960 > peak->arena) return 0;
#endif
    const struct qnn_model *project = (const struct qnn_model *)project_data;
    const struct qnn_model *rank = (const struct qnn_model *)rank_data;
    const struct qnn_model *verify = (const struct qnn_model *)verify_data;
    if (project->arena > e->arena || rank->arena > e->arena || verify->arena > e->arena ||
        project->out_len[0] != 160 || rank->out_len[0] != 16 || verify->out_len[0] != 64) return 0;
#endif
    /* The two lateral maps are consumed after the last output head. */
    if (m->nops != 37 || m->arena < 57984 || m->op[34].in != 35584 ||
        m->op[35].in != 6464 || m->op[34].ic != 20 || m->op[35].ic != 24) return 0;
#endif
#if defined(BIRD_SPARSE) || defined(BIRD_BODY)
    if (!e->nops || e->arena > 25280u || e->arena < 2880u) return 0;
#ifdef BIRD_HYBRID
#define CHECK_AUX(name,ops,inputs,outputs) \
    if (!hybrid_valid((const struct qnn_model *)name, sizeof(name), e->arena, ops, inputs, outputs)) return 0
    const struct qnn_op *stem = m->op;
    if (!bird_heads_valid(m) || stem->type != QNN_DW3 || stem->in != m->input || stem->ic != 16 ||
        stem->iw != BW/4 || stem->ih != BH/4) return 0;
    if (e->arena < 128u*107u) return 0;
    CHECK_AUX(tracking_net, 22, 1024, 64);
    CHECK_AUX(screen_net, 10, 4480, 1120);
    CHECK_AUX(tiny_net, 22, 2304, 144);
    CHECK_AUX(correct_net, 19, 576, 144);
    CHECK_AUX(confirm_net, 22, 1024, 64);
    CHECK_AUX(subpixel_net, 22, 1024, 64);
#ifdef BIRD_PEAK
    CHECK_AUX(peak_net, 27, 2304, 1152);
#ifdef BIRD_PAIR
    CHECK_AUX(pair_net, 27, 1024, 512);
#ifdef BIRD_STEREO
    CHECK_AUX(stereo_net, 27, 2304, 1152);
#endif
    if (((const struct qnn_model *)peak_net)->out[0] != 0u ||
        ((const struct qnn_model *)pair_net)->arena > e->arena-1152u) return 0;
#endif
#endif
#ifdef BIRD_FRONTAL
    CHECK_AUX(frontal_net, 21, 2304, 288);
#endif
#undef CHECK_AUX
#endif
    const struct qnn_op *head = &e->op[e->nops-1];
    if (head->ic != 80 || head->ih != 6 || head->iw != 6 || head->in > e->arena - 2880u) return 0;
#endif
    uint32_t sz = (sizeof(struct bird_state) + 63u) & ~63u;
    uint8_t *p = POOL_ALLOC(sz + 64u, 0);
    if (!p) return 0;
    allocation = p;
    p = (uint8_t *)(((uintptr_t)p + 63u) & ~63u);
    for (uint32_t i = 0; i < sz / 4u; i++) ((volatile uint32_t *)p)[i] = 0;
    B = (struct bird_state *)p;
    B->model = m;
    B->eye = e;
    B->arena = shared_arena;
    B->eye_arena = shared_eye_arena;
#ifdef BIRD_HYBRID
    hybrid_buffers(&B->hybrid);
#endif
    return 1u;
}

#if defined(BIRD_FLOW) && defined(BIRD_BUILTIN)
/* Optional read-only diagnostics following the mailbox function cell.
 * No timing hooks or image capture in the live path. */
static volatile uint32_t *flow_status;

void bird_monitor(volatile uint32_t *words)
{
    flow_status = words;
}

void bird_profile(uint32_t profile)
{
    if (!B || B->profile == profile) return;
    B->profile = profile;
    B->active = profile != 0u;
    if (flow_status) flow_status[0] = profile;
    B->generation++;
#ifndef BIRD_HYBRID
    B->flow.stamp = 0;
#endif
    for (unsigned i=0; i<BIRD_TRACK; ++i) {
        B->known[i].seen = B->maybe[i].seen = B->maybe[i].runs = 0;
    }
}
#endif

#ifdef BIRD_BUILTIN
void bird_pause(void)
{
    if (!B) return;
    _Static_assert(BIRD_OLD >= BIRD_HOLD_FOR && BIRD_OLD >= BIRD_MAYBE_FOR, "expiration");
    B->seen += BIRD_OLD + 1u;
    B->started = B->seen;
    B->active = 0;
}
#endif

void bird_frame(const struct seen *f, uint32_t mode)
{
    if (!B || mode == BIRD_OFF) return;
    B->active = 1u;
    B->seen++;
#ifdef BIRD_INJECT
    B->now_id = f ? f->id : 0u;
#endif
    if (!f || !f->base || f->w > 320u || f->h > ROWS_IN || (f->w & 15u)) return;
#ifdef BIRD_HYBRID
    /* Never wait in the camera callback. Replace an unclaimed image when
     * a full pass spans multiple inputs, but never replace a claimed one. */
    uint32_t expected = __atomic_load_n(&B->busy,__ATOMIC_RELAXED);
    if (expected > BIRD_READY ||
        !__atomic_compare_exchange_n(&B->busy,&expected,BIRD_WRITING,0,
                                     __ATOMIC_ACQUIRE,__ATOMIC_RELAXED)) return;
    struct hybrid_state *h = &B->hybrid;
    struct bird_input *input = &h->incoming;
    input->epoch = B->generation;
    input->mode = B->profile;
    input->stamp = (uint32_t)time_us();
    input->af = input->mode == 4u ? 0u : flow_af(f);
    input->seq = B->seen;
    b_prepare(f, h->pixels);
    __atomic_store_n(&B->busy,BIRD_READY,__ATOMIC_RELEASE);
#else
    if (B->busy) return;
    barrier();
#ifdef BIRD_INJECT
    if (f->id ? B->out[B->newest].id == f->id : B->seen - B->started < BIRD_EVERY_DEFAULT) return;
#else
    if (B->seen - B->started < BIRD_EVERY_DEFAULT) return;
#endif
#ifdef BIRD_FLOW
    flow_capture(f);
#endif
    b_prepare(f, (uint32_t *)(B->arena + B->model->input));
    B->input_seen = B->started = B->seen;
#ifdef BIRD_INJECT
    B->input_id = f->id;
#endif
    barrier();
    B->busy = 1u;
#endif
}

int bird_busy(void)
{
#ifdef BIRD_HYBRID
    /* A slot can accept more bird pixels while the current worker still
     * owns the shared QNN arenas. Face preparation must wait for both. */
    return B && (__atomic_load_n(&B->busy,__ATOMIC_ACQUIRE) ||
                 __atomic_load_n(&B->hybrid.running,__ATOMIC_ACQUIRE));
#else
    return B && B->busy;
#endif
}

int bird_task_step(void)
{
    if (!B) return 0;
#ifdef BIRD_HYBRID
    uint32_t expected = BIRD_READY;
    if (!__atomic_compare_exchange_n(&B->busy,&expected,BIRD_READING,0,
                                     __ATOMIC_ACQUIRE,__ATOMIC_RELAXED)) return (int)B->active;
    struct hybrid_state *h = &B->hybrid;
    h->seq = h->incoming.seq;
    h->stamp = h->incoming.stamp;
    h->mode = h->incoming.mode;
    h->af = h->incoming.af;
    h->epoch = h->incoming.epoch;
    if (!B->active || h->epoch != B->generation || B->seen-h->seq > 1u ||
        (uint32_t)time_us()-h->stamp > 40000u) {
        __atomic_store_n(&B->busy,BIRD_EMPTY,__ATOMIC_RELEASE);
        return (int)B->active;
    }
    __atomic_store_n(&h->running,1u,__ATOMIC_RELAXED);
    struct bird_out *o = &B->out[!B->newest];
    int local = hybrid_infer(o);
#ifdef BIRD_REUSE
    /* A reused map keeps the old snapshot. The new pixels belong to the
     * worker through the last crop instead of being exchanged mid-scan. */
    if (local == HYBRID_FULL && h->feature_age > 1u)
        __atomic_store_n(&B->busy,BIRD_EMPTY,__ATOMIC_RELEASE);
#endif
#else
    if (!B->busy) return (int)B->active;
    barrier();
    const uint32_t *from = (const uint32_t *)(B->arena + B->model->input);
    uint32_t *to = (uint32_t *)B->then;
    for (uint32_t i = 0; i < BW * BH / 4u; i++) to[i] = from[i];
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
#endif
    barrier();
    B->newest = !B->newest;
#ifdef BIRD_HYBRID
    barrier();
    B->hybrid.suppress = 0;
#endif
    B->runs++;
#if defined(BIRD_FLOW) && defined(BIRD_BUILTIN)
    if (flow_status) {
        flow_status[1] = B->runs;
#ifdef BIRD_HYBRID
        flow_status[2] += local == HYBRID_LOCAL;
        flow_status[3] = B->hybrid.refreshes + B->hybrid.scans;
#else
        flow_status[2] = o->trace[0];
        flow_status[3] = o->trace[1];
#endif
        flow_status[4] = o->n;
    }
#endif
    barrier();
#ifdef BIRD_HYBRID
    if (local != HYBRID_FULL) {
        __atomic_store_n(&B->busy,BIRD_EMPTY,__ATOMIC_RELEASE);
        if (local == HYBRID_LOCAL) hybrid_refresh();
        else screen_refresh();
    }
    __atomic_store_n(&h->running,0u,__ATOMIC_RELEASE);
#else
    B->busy = 0u;
#endif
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
    /* Validate and consume the same slot even if the worker completes
     * another input between the generation check and publication. */
    const struct bird_out *o = &B->out[B->newest];
    barrier();
#ifdef BIRD_FLOW
    if (o->epoch != B->generation) {
        if (mode == BIRD_ONLY) *count = 0u;
        return;
    }
#endif
    if (mode == BIRD_ONLY) *count = 0u;
    uint32_t n = *count;
    if (n > LISTED_MOST) n = 0u;
#ifdef BIRD_INJECT
    if (!o->seen || (B->now_id ? o->id != B->now_id : B->seen - o->seen > BIRD_OLD)) return;
    uint32_t eyes_added = 0u;
#else
#ifdef BIRD_HYBRID
    if (B->hybrid.suppress || !o->seen || B->seen - o->seen > (B->profile == 2u ? 3u : BIRD_OLD)) return;
#else
    if (!o->seen || B->seen - o->seen > BIRD_OLD) return;
#endif
#endif
#ifdef BIRD_PAIR
    if (o->linked == 3) return;  /* First observation in the separate pair history. */
#endif
    uint32_t added = 0u;
    for (uint32_t k = 0; k < o->n && n < LISTED_MOST; k++) {
        const struct bird_det *d = &o->det[k];
        int was = b_known_idx(d);
#ifdef BIRD_HYBRID
        /* A verified fast step may leave the stationary overlap radius.
         * Match only the immediately preceding worker result and its
         * original position. Repeated publication cannot confirm itself. */
        if (was < 0 && !k && o->from) {
            for (uint32_t i=0; i<BIRD_TRACK; ++i)
                if (B->known[i].seen && B->known[i].run == o->from &&
                    B->seen-B->known[i].seen <= BIRD_HOLD_FOR &&
                    b_alike(o->from_x-B->known[i].cx,o->from_y-B->known[i].cy,d->size,B->known[i].size)) {
                    was = (int)i;
                    break;
                }
        }
#endif
        int ok = 0;
#ifdef BIRD_INJECT
        if (B->now_id) {
            /* Single injected picture stands for itself using exact sweet-spot new-detection gates. */
            ok = (d->score >= BIRD_NEW_THR && d->is_bird >= BIRD_GATE_NEW);
        } else
#endif
#ifdef BIRD_REUSE
        if (o->linked == 2) {
            /* A supplementary eye cannot start or advance the ordinary confirmation history. */
        } else
#endif
        if (was >= 0) {
            ok = (d->score >= BIRD_HOLD_THR && d->is_bird >= BIRD_GATE_HOLD);
        } else if (d->score >= BIRD_NEW_THR && d->is_bird >= BIRD_GATE_NEW) {
            uint32_t at = 0, found = 0;
            for (uint32_t i = 0; i < BIRD_TRACK && !found; i++) {
                if (B->maybe[i].seen && B->seen - B->maybe[i].seen <= BIRD_MAYBE_FOR &&
                    (b_alike(d->cx - B->maybe[i].cx, d->cy - B->maybe[i].cy, d->size, B->maybe[i].size)
#ifdef BIRD_HYBRID
                     || (!k && o->from && B->maybe[i].run == o->from &&
                         b_alike(o->from_x-B->maybe[i].cx,o->from_y-B->maybe[i].cy,d->size,B->maybe[i].size))
#endif
                    )) {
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
#ifdef BIRD_REUSE
        /* The matched crop is an additional confirmation for this input
         * only. Preserve the normal spatial history, including on turns. */
        if (!ok && !(BIRD_SURE_DEFAULT == 2 && o->linked && !k && o->n == 1 &&
                     d->score >= BIRD_NEW_THR && d->is_bird >= BIRD_GATE_NEW)) continue;
#else
        if (!ok) continue;
#endif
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
#ifdef BIRD_REUSE
        if (!ok) {
            ++n;
            ++added;
            continue;
        }
#endif
        uint32_t slot = was >= 0 ? (uint32_t)was : 0u;
        for (uint32_t i = 0; was < 0 && i < BIRD_TRACK; i++)
            if (B->known[i].seen < B->known[slot].seen) slot = i;
        B->known[slot].cx = d->cx;
        B->known[slot].cy = d->cy;
        B->known[slot].size = d->size;
        B->known[slot].seen = B->seen;
#ifdef BIRD_HYBRID
        B->known[slot].run = o->seen;
#endif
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
#ifdef BIRD_FLOW
    for (unsigned i = 0; i < 4; ++i) to[56+i] = o->trace[i];
#endif
#ifdef BIRD_P2
    for (unsigned j = 0; j < 4; ++j) to[12+j] = o->p2[j];
#ifdef BIRD_RANK
    for (unsigned j = 0; j < 8; ++j) to[48+j] = o->rank[j];
#endif
#ifdef BIRD_DENSE
    for (unsigned j = 0; j < 4; ++j) to[48+j] = o->dense[j];
#endif
#endif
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
