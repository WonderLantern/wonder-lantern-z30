/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* AF shadow log (docs/af-shadow-log.md), research, read only: what the stock AF was given and what
 * it decided, once per AF cycle of a half-press in photo live view, and the tracker's match once a
 * frame. Other rules are replayed on a computer from the same inputs. Nothing in the camera is
 * written but the state and the pool buffer.
 *
 * kind 0: once at load, takes the buffer.      kind 1: after the phase selector 0x101AC8F6.
 * kind 2: after the AF-C decision 0x101B0E32.  kind 3: after the tracker's matcher 0x1019A3E2.
 * Kinds 1 and 2 run in the AF task, one after the other; kind 3 in the tracker's worker. Each ring
 * has one writer. A record's first word (its number, from 1) is 0 while it is being filled. */
#include <stdint.h>
typedef uint32_t u32;

#define WORD(a) (*(volatile u32 *)(uintptr_t)(a))
#define HALF(a) (*(volatile uint16_t *)(uintptr_t)(a))
#define SHALF(a) (*(volatile int16_t *)(uintptr_t)(a))
#define BYTE(a) (*(volatile uint8_t *)(uintptr_t)(a))
#define POOL_ALLOC ((u32 (*)(u32 size, u32 pool))0x10211F4Du)
#define barrier() __asm__ volatile("dmb ish" ::: "memory")

#define MEAS 0xC21A23C0u
#define GLOBAL 0xC1885208u          /* +0x10 raw table, +0x14 recipe, +0x24 parameters */
#define STATE_PTR 0xC18851E8u
#define CANDIDATE_A 0xC21B7354u
#define CANDIDATE_B 0xC21B7674u
#define GRID_PITCH 0xC21B7994u
#define GRID_ORIGIN 0xC21B79A4u
#define GRID_LIMIT 0xC21B79E4u
#define DECISION 0xC18858B4u        /* pointers: [6] input, [7] raw samples, [8] speed, [9] motion, [11] drive, [20] report */
#define AF_MODE 0xC237C7F9u
#define HALF_PRESS 0xC237F680u
#define VIEW_KIND 0xC18292ACu
#define LENS 0xC237F588u
#define MS_CLOCK 0xC18EB098u
#define WORK 0xC23A9FE8u
#define TRACK_STATUS 0xC18DCC88u
#define TRACK_WEAK 0xC18DCD78u
#define TRACK_RECT 0xC29FC93Cu
#define TRACK_CENTRE 0xC18DCCC8u

enum { AF_WORDS = 174, TRACK_WORDS = 16, MAX_A = 25, MAX_B = 9,
       A_CELLS = 24, B_CELLS = 74, RAW = 92, SPEED = 104, MOTION = 114, DRIVE = 129, OUT = 136, REPORT = 155, SAMPLE = 160, CONFIRM = 168 };

struct state { u32 magic, pool, bytes, af_words, af_cap, track_words, track_cap, track_offset;
               volatile u32 af_count, track_count, pending, calls[3]; u32 confirm, spare; };
_Static_assert(sizeof(struct state) == 64, "features/research/af_shadow_log.py STATE_BYTES");

static int ram(u32 a, u32 n) { return !(a & 3u) && a >= 0x80000000u && a < 0xE0000000u - n; }

static void copy(volatile u32 *to, u32 from, u32 words)
{
    int ok = ram(from, words * 4u);
    for (u32 i = 0; i < words; i++) to[i] = ok ? WORD(from + i * 4u) : 0;
}

static int active(void) { return !BYTE(VIEW_KIND) && WORD(HALF_PRESS); }

static void start(struct state *s)
{
    if (s->pool) return;
    u32 size = 3u << 20;                                     /* of a 16 MiB pool stock also uses */
    while (!(s->pool = POOL_ALLOC(size, 0)) && size > 1u << 20) size -= 1u << 20;
    if (!s->pool) return;
    s->bytes = size;
    s->af_words = AF_WORDS; s->track_words = TRACK_WORDS;
    s->track_cap = size / 8u / (TRACK_WORDS * 4u);
    s->track_offset = size - s->track_cap * TRACK_WORDS * 4u;
    s->af_cap = s->track_offset / (AF_WORDS * 4u);
    for (u32 i = 0; i < s->af_cap; i++) WORD(s->pool + i * AF_WORDS * 4u) = 0;
    for (u32 i = 0; i < s->track_cap; i++) WORD(s->pool + s->track_offset + i * TRACK_WORDS * 4u) = 0;
    barrier();
    s->magic = 0x4C534657u;                                  /* "WFSL": ready */
}

/* The candidates near a cell, two words each: x | y << 8 | type << 16 | index << 24, defocus. */
static u32 cells(volatile u32 *to, u32 table, u32 n, u32 max, u32 raw, u32 cx, u32 cy, u32 reach, u32 chosen)
{
    u32 found = 0;
    for (u32 i = 0; i < n && found < max; i++) {
        u32 e = table + i * 16u, xy = WORD(e), x = xy & 65535u, y = xy >> 16, type = WORD(e + 8u);
        if (i != chosen && (x + reach - cx > 2u * reach || y + reach - cy > 2u * reach)) continue;
        /* Reserve the last output slot for a chosen point outside the neighbourhood. */
        if (found + 1u == max && i < chosen && chosen < n) continue;
        if (type > 127u) type = 127u;
        if (raw && WORD(raw + 0x1F8u + i * 0x260u) != xy) type |= 128u;
        to[found * 2u] = (x & 255u) | (y & 255u) << 8 | type << 16 | i << 24;
        to[found * 2u + 1u] = WORD(e + 4u);
        found++;
    }
    return found;
}

static u32 cell_of(u32 aim, u32 grid)
{
    int32_t x = (int32_t)(aim & 65535u) - SHALF(GRID_ORIGIN + grid * 8u);
    int32_t y = (int32_t)(aim >> 16) - SHALF(GRID_ORIGIN + grid * 8u + 2u);
    u32 dx = HALF(GRID_PITCH + grid * 4u), dy = HALF(GRID_PITCH + grid * 4u + 2u);
    return x < 0 || y < 0 || !dx || !dy ? 0xFFFFFFFFu : (u32)x / dx | (u32)y / dy << 16;
}

static volatile u32 *slot(struct state *s)
{
    return (volatile u32 *)(uintptr_t)(s->pool + s->af_count % s->af_cap * AF_WORDS * 4u);
}

static void selected(struct state *s, u32 result)
{
    s->pending = 0;
    if (!active()) return;
    u32 table = WORD(GLOBAL + 0x10u), recipe = WORD(GLOBAL + 0x14u), params = WORD(GLOBAL + 0x24u), used = WORD(STATE_PTR);
    if (!ram(table, 0xC000u) || !ram(recipe, 0x1B0u) || !ram(params, 0x2Cu) || !ram(used, 0x40u)) return;
    volatile u32 *r = slot(s);
    r[0] = 0; barrier();
    u32 grid_a = WORD(recipe + 0x1A8u), grid_b = WORD(recipe + 0x1ACu), n_a = HALF(table + 4u), n_b = HALF(table + 0x76CCu);
    r[4] = BYTE(used + 9u) << 16 | BYTE(used + 0x3Cu) << 24;
    r[5] = WORD(recipe + 0x10u); r[6] = WORD(recipe + 0x80u); r[7] = WORD(recipe + 0x88u);
    r[8] = WORD(recipe + 0x94u); r[9] = WORD(recipe + 0x98u);
    r[10] = (grid_a & 255u) | (grid_b & 255u) << 8 | n_a << 16;
    r[11] = WORD(params + 0x28u);
    r[12] = WORD(MEAS + 0x50u); r[13] = WORD(MEAS + 0x54u);
    r[14] = HALF(MEAS + 0x60u) | WORD(MEAS + 0x64u) << 16;
    r[15] = WORD(MEAS + 0xA8u); r[16] = WORD(MEAS + 0xACu);
    if (n_a > 50u) n_a = 0;
    /* 5 x 6 wide-area B was observed on Z30. MAX_B is only the *output*
       neighbourhood size. Keep the measured count even on rejected input. */
    u32 raw_b = n_b;
    if (n_b > 30u) n_b = 0;
    u32 chosen = HALF(MEAS + 0x60u), first = WORD(MEAS + 0x64u) == 1u, at = r[12], at_b = 0xFFFFFFFFu;
    for (u32 i = 0; i < 6u; i++) r[18u + i] = 0;
    if (grid_a < 4u && grid_b < 4u) {
        r[18] = WORD(GRID_PITCH + grid_a * 4u); r[19] = WORD(GRID_ORIGIN + grid_a * 8u); r[20] = WORD(GRID_LIMIT + grid_a * 4u);
        r[21] = WORD(GRID_PITCH + grid_b * 4u); r[22] = WORD(GRID_ORIGIN + grid_b * 8u); r[23] = WORD(GRID_LIMIT + grid_b * 4u);
        if (r[6] == 1u) at = cell_of(r[15], grid_a);
        at_b = cell_of(r[15], grid_b);
    }
    u32 a = cells(r + A_CELLS, CANDIDATE_A, n_a, MAX_A, table, at & 65535u, at >> 16, 2, first ? chosen : 0xFFFFu);
    u32 b = cells(r + B_CELLS, CANDIDATE_B, n_b, MAX_B, 0, at_b & 65535u, at_b >> 16, 1, first ? 0xFFFFu : chosen);
    r[17] = raw_b | a << 16 | b << 24;
    s->pending = 1u | (result & 255u) << 8;
}

static void decided(struct state *s, u32 out, u32 result)
{
    u32 pending = s->pending;
    s->pending = 0;
    if (!active()) return;
    volatile u32 *r = slot(s);
    r[0] = 0; barrier();
    if (!pending) for (u32 i = 4; i < RAW; i++) r[i] = 0;
    r[1] = WORD(MS_CLOCK);
    r[2] = pending | BYTE(AF_MODE) << 16 | (result & 255u) << 24;
    r[3] = WORD(HALF_PRESS);
    r[4] = (r[4] & 0xFFFF0000u) | HALF(LENS);
    copy(r + RAW, WORD(DECISION + 7u * 4u), 12);
    copy(r + SPEED, WORD(DECISION + 8u * 4u), 10);
    copy(r + MOTION, WORD(DECISION + 9u * 4u), 15);
    copy(r + DRIVE, WORD(DECISION + 11u * 4u), 7);
    copy(r + OUT, out, 19);
    u32 report = WORD(DECISION + 20u * 4u);
    static const uint8_t extra[5] = {0x88, 0xBC, 0xC0, 0xC8, 0xCC};
    for (u32 i = 0; i < 5u; i++) r[REPORT + i] = ram(report, 0x118u) ? WORD(report + extra[i]) : 0;
    u32 input = WORD(DECISION + 6u * 4u);                    /* stock may have cleared [7] by now */
    copy(r + SAMPLE, ram(input, 0xEDE0u) ? input + 0xEDA4u : 0, 8);
    /* photo/af_jump_confirm_ui.py state: the menu choice, then verdict, position, band, place, pending */
    r[CONFIRM] = ram(s->confirm, 60u) ? WORD(s->confirm) : 0;
    static const uint8_t jump[5] = {32, 36, 40, 24, 28};
    for (u32 i = 0; i < 5u; i++) r[CONFIRM + 1u + i] = r[CONFIRM] ? WORD(s->confirm + jump[i]) : 0;
    if (r[CONFIRM]) WORD(s->confirm + 32u) = 0;              /* a cycle without a verdict must not repeat this one */
    barrier();
    r[0] = ++s->af_count;
}

static void matched(struct state *s, u32 started, u32 result)
{
    if (BYTE(VIEW_KIND)) return;
    volatile u32 *r = (volatile u32 *)(uintptr_t)(s->pool + s->track_offset + s->track_count % s->track_cap * TRACK_WORDS * 4u);
    r[0] = 0; barrier();
    r[1] = WORD(MS_CLOCK); r[2] = WORD(WORK + 0x2A4u);
    r[3] = HALF(TRACK_WEAK) | BYTE(TRACK_STATUS) << 16 | (started & 255u) << 24;
    r[4] = result;
    for (u32 i = 0; i < 4u; i++) r[5u + i] = WORD(TRACK_RECT + i * 4u);
    r[9] = WORD(TRACK_CENTRE); r[10] = WORD(TRACK_CENTRE + 4u); r[11] = WORD(WORK + 0x44u);
    r[12] = WORD(HALF_PRESS); r[13] = BYTE(AF_MODE); r[14] = 0; r[15] = 0;
    barrier();
    r[0] = ++s->track_count;
}

__attribute__((section(".text.entry"), used))
void af_shadow_log(u32 kind, struct state *s, u32 a, u32 b)
{
    if (!kind) { start(s); return; }
    if (s->magic != 0x4C534657u || kind > 3u) return;
    s->calls[kind - 1u]++;
    if (kind == 1u) selected(s, b);
    else if (kind == 2u) decided(s, a, b);
    else matched(s, a, b);
}
