/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Test pictures for the stock face detector (research, card patch).
 *
 * The detector reads a 384 x 256 grey frame from the coprocessor's work area. The
 * dsp_hook stubs call mailbox() just before the whole-frame command (0x9100, people)
 * is queued, in the sender's task: here the frame is replaced by a picture that came
 * over USB. At the publish entry (0x100AD3F0) of the same frame the detector's list is
 * copied, and a sample of the frame is compared with the picture, which shows whether the
 * camera wrote over it in between. Without pictures nothing is touched.
 *
 * The detector's hardware leaves every candidate with its score in the command's workspace
 * (block +0xC4); the coprocessor lists only the best of them. The next command reuses the
 * workspace, so the candidates are copied after the detection's reply and before the next
 * command is queued, or at the publish entry when there is none in between.
 *
 * For probe.py the host can have a picture searched with tables of its own. A detector is a description and a
 * table block. The coprocessor's cache keeps what it has read from its program, so what changes must not be there:
 *   - the block goes to the end of the workspace, which every whole-frame command drops from the cache first;
 *   - the descriptions go, once, to the places of the camera angles 1 to 3, which were never read while the camera
 *     was level. If a detection with another angle was seen before, the host's are refused until power-off. From
 *     then on the camera's own detections all use angle 0, the stock tables; and only the same descriptions are
 *     taken again, since the first ones may be in the cache.
 * The descriptions come as a list of pieces of the program (parameters only, never code). A piece is written only
 * over bytes that are still those of the firmware's own copy, and that copy is put back when the host asks for it
 * (0), or leaves the camera without pictures for QUIET detections. All of it is in RAM.
 *
 * A frame is written only when its block has the known shape (stride 384, 288 or 320 wide,
 * at most 256 high) and all of it lies in the coprocessor's work area.
 *
 * Pool (PTP 0x9FF7 reads it, 0x9FFA writes it), little endian words:
 *   0 "DSPINJ4\0"  2 slots  3 slot bytes  4 first slot  5 results in a slot  6 bytes a result  7 most frames a picture
 *   8 pictures sent (host)  9 frames for each picture (host)
 *   10 1 to have the list of pieces in place (host)  11 most candidates for a picture, 0 for the camera's own (host)
 *   12 tables for the pictures (host): 0 the camera's, 1..3 that angle's description and the host's block,
 *      4 the camera's, but the block is put in its place as well  13 start of the list  14 start of the block
 *   15 address the host expects for the block (host)
 *   16 pictures done  17 detections seen  18 frames replaced  19 frames refused  20 longest copy, us
 *   21 results without a list  22 frames damaged  23 last block: w | h << 16  24 stride  25 address
 *   26 results without candidates  27 list in place  28 why the last list was refused (enum below)  29 block +0x34, angle
 *   30 lists put back because the host was quiet  31 workspace of the last command  32 its size
 *   33 blocks that were not the same any more after the detection  34 1: a detection with another angle came first
 * List: word 0 pieces, then {offset in the program, bytes} each; their bytes follow from LIST_DATA on.
 * Picture n is in slot n % slots: 384 x 256 bytes, then a result for each frame:
 *   0 state (0 none, 1 replaced, 2 list copied)  1 time, us  2 copy, us  3 sample words that differ
 *   4 w | h << 16  5 block +0x64  6 list flags | mode << 16  7 faces, then up to ITEMS x 20 bytes:
 *   the nine 16-bit values of a list entry (centre x, y, size, .., score at 6)
 *   At byte 192: 0 state (1 candidates copied)  1..7 the workspace's words from +0x1B8 (count, list as the
 *   coprocessor sees it, time, ..), then up to RAW x 8 bytes: score (22 bits) | type << 24, size | x << 12 | y << 22
 *   Built with -DFUSE: then what fuse_record() writes; words 40 on of the pool are face_fuse.h's
 */
#include "../dsp_log/z30_research.h"
#ifdef FUSE                              /* with our own detector (../face_fuse), whose results follow the candidates */
#include "../face_fuse/face_fuse.h"
#else
#define FUSED 0u
#endif

typedef void *(*pool_alloc_fn)(uint32_t size, uint32_t flags);
#define POOL_ALLOC ((pool_alloc_fn)0x10211F4Du)
#ifdef DSP_REMOTE
#define DSP_CELL (window + 2)  /* private cell immediately after the bounded PTP window */
#else
#define DSP_CELL ((volatile uint32_t *)0xC1832D40u)
#endif
#define WORK_AREA ((volatile uint32_t *)0xC18087D0u)
#define WORK_BYTES 0x1900000u

#define STRIDE 384u
#define ROWS 256u
#define PICTURE (STRIDE * ROWS)
#define ITEMS 8u
#define ITEM 20u
#define LISTED (32u + ITEMS * ITEM)
#define RAW 1024u
#define RAW_ITEM 8u
#define RAW_HEAD 32u
#define RESULT (LISTED + RAW_HEAD + RAW * RAW_ITEM + FUSED)
#define FRAMES 4u
#define WORKSPACE 0x28000u
#define FOUND 0x1B8u                     /* candidates in the workspace: count, .. */
#define SLOT (PICTURE + FRAMES * RESULT)
#define LIST 0x100u
#define LIST_BYTES 0x4000u
#define LIST_DATA 0x100u
#define BLOCK (LIST + 0x3000u)           /* the host's table block */
#define BLOCK_BYTES 0xB00u
#define BLOCK_ROOM 0x1000u               /* it goes this far before the end of the workspace */
#define PIECES 16u
#define HDR (LIST + LIST_BYTES)
#define AGAIN 60u
#define QUIET 900u                       /* detections, about 30 s */
/* The coprocessor's program: the firmware's copy, where it runs, and the part that holds parameters. */
#define PROGRAM_ROM 0x105B4C4Cu
#define PROGRAM_AREA ((volatile uint32_t *)0xC18087CCu)
#define PARAMS_LO 0x22C00u
#define PARAMS_HI 0xCE600u
typedef int (*clean_fn)(uint32_t address, uint32_t bytes);
#define CLEAN ((clean_fn)0x10204B7Du)    /* stock: writes the range back to memory and drops it from the cache */
#define SAMPLE 61u                       /* every 61st word: no two rows at the same place */
#define DRAM_LO 0x80100000u
#define DRAM_HI 0xEE000000u
_Static_assert(LISTED == 192u && RESULT % 16u == 0, "result layout");

enum { SENT = 8, HOLD = 9, LIST_WANTED, LIMIT, USE, PLACE = 15, DONE = 16, SEEN, REPLACED, REFUSED, SLOWEST, NO_LIST, DAMAGED, SHAPE, LAST_STRIDE, LAST_ADDR, NO_RAW, LIST_USED, LIST_WHY, ANGLE, LEFT, SPACE, SPACE_BYTES, CHANGED, TILTED };
enum { STOCK, WATCH = 4 };
enum { FINE, BAD_AREA, BAD_LIST, NOT_STOCK, WAS_TILTED, OTHER_LIST };

void *memcpy(void *d, const void *s, uint32_t n)
{ uint8_t *a = d; const uint8_t *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct {
    volatile uint32_t *h;
    uint32_t slots, step, hold, waiting, frame;       /* waiting: a replaced frame's list is still to come */
    uint32_t space;                                   /* that frame's workspace, until its candidates are copied */
    volatile uint32_t ready;                          /* the coprocessor has finished with that frame */
    uint32_t pieces, quiet;                           /* pieces in place; detections without a picture */
    uint32_t sum;                                     /* of the first list since power-on, never 0 then */
    uint32_t place;                                   /* where the last picture's block is, 0 without one */
    uint32_t again;                                   /* frames more than asked for, until our network is through */
    struct { uint32_t offset, bytes; } piece[PIECES];
} G;

static uint32_t rd(uint32_t a) { return *(const volatile uint32_t *)a; }
static int dram(uint32_t a, uint32_t n) { return (a & 3u) == 0 && a >= DRAM_LO && a < DRAM_HI - n; }

static uint8_t *slot(void) { return (uint8_t *)G.h + HDR + (G.h[DONE] % G.slots) * SLOT; }
static volatile uint32_t *result(void) { return (volatile uint32_t *)(slot() + PICTURE + G.step * RESULT); }

static void copy(uint32_t to, const uint8_t *from, uint32_t bytes)
{
    __asm__ volatile("1: ldmia %1!, {r3, r4, r5, r6}\n stmia %0!, {r3, r4, r5, r6}\n subs %2, #16\n bne 1b"
                     : "+l"(to), "+l"(from), "+l"(bytes) :: "r3", "r4", "r5", "r6", "cc", "memory");
}

static void next(void)
{
    G.waiting = G.space = G.ready = 0;
    if (++G.step < G.hold) return;
    G.step = 0;
    barrier();
    G.h[DONE]++;
    barrier();
}

static uint32_t program(void) { return (*PROGRAM_AREA + 0xFFu) & ~0xFFu; }

static void put(uint32_t offset, const uint8_t *from, uint32_t bytes)
{
    volatile uint32_t *to = (volatile uint32_t *)(program() + offset);
    for (uint32_t i = 0; i < bytes; i += 4u) to[i / 4u] = rd((uint32_t)from + i);
    CLEAN((uint32_t)to, bytes);
}

static void put_back(void)
{
    for (uint32_t i = 0; i < G.pieces; i++)
        put(G.piece[i].offset, (const uint8_t *)(PROGRAM_ROM + G.piece[i].offset), G.piece[i].bytes);
    G.pieces = 0;
    G.h[LIST_USED] = 0;
}

/* Checks all of the list before anything is written. */
static uint32_t take(void)
{
    const uint8_t *data = (const uint8_t *)G.h + LIST;
    const volatile uint32_t *l = (const volatile uint32_t *)data;
    uint32_t n = l[0], at = LIST_DATA, base = program();
    if (!dram(base, PARAMS_HI)) return BAD_AREA;
    if (n == 0u || n > PIECES) return BAD_LIST;
    if (G.h[TILTED]) return WAS_TILTED;
    for (uint32_t i = 0; i < n; i++) {
        uint32_t offset = G.piece[i].offset = l[1u + 2u * i], bytes = G.piece[i].bytes = l[2u + 2u * i];
        if (((offset | bytes) & 3u) || bytes == 0u || bytes > BLOCK - LIST - at || offset < PARAMS_LO ||
            offset >= PARAMS_HI || bytes > PARAMS_HI - offset) return BAD_LIST;
        at += bytes;
        for (uint32_t k = 0; k < bytes; k += 4u)
            if (rd(base + offset + k) != rd(PROGRAM_ROM + offset + k)) return NOT_STOCK;
    }
    uint32_t sum = 1u;
    for (uint32_t k = 0; k < at; k += 4u) sum = (sum ^ rd((uint32_t)data + k)) * 0x01000193u;
    sum |= 1u;
    if (G.sum && sum != G.sum) return OTHER_LIST;
    G.sum = sum;
    at = LIST_DATA;
    for (uint32_t i = 0; i < n; i++) {
        put(G.piece[i].offset, data + at, G.piece[i].bytes);
        at += G.piece[i].bytes;
    }
    G.pieces = n;
    return FINE;
}

/* 1 when there is a picture to show. */
static int lists(void)
{
    uint32_t want = G.h[LIST_WANTED], idle = G.h[DONE] == G.h[SENT];
    if (G.pieces && idle && ++G.quiet > QUIET) {
        put_back();
        G.h[LEFT]++;
        G.h[LIST_WANTED] = want = 0;
        G.h[USE] = STOCK;
    }
    if (!idle) G.quiet = 0;
    if (G.step == 0u && want != G.h[LIST_USED]) {
        put_back();
        G.quiet = 0;
        if (want) {
            uint32_t why = G.h[LIST_WHY] = take();
            if (why != FINE) G.h[LIST_WANTED] = want = 0;
        }
        barrier();
        G.h[LIST_USED] = want;
        barrier();
    }
    return !idle;
}

/* Puts the host's block at the end of the workspace and the angle of its description into the command. */
static int tables(uint32_t block, uint32_t use)
{
    uint32_t place = (rd(block + 0xC4) + WORKSPACE - BLOCK_ROOM) & ~63u;
    if (use > WATCH || rd(block + 0xC8) != WORKSPACE || !dram(rd(block + 0xC4), WORKSPACE) || place != G.h[PLACE] ||
        (use != WATCH && !G.pieces)) return 0;
    copy(place, (const uint8_t *)G.h + BLOCK, BLOCK_BYTES);
    CLEAN(place, BLOCK_BYTES);
    G.place = place;
    if (use == WATCH) return 1;
    *(volatile uint32_t *)(block + 0x34) = use;
    if (G.h[LIMIT] && G.h[LIMIT] < rd(block + 0x54)) *(volatile uint32_t *)(block + 0x54) = G.h[LIMIT];
    return 1;
}

/* The start of the 384 x 256 frame a command is about, 0 if it is not one we know. */
static uint32_t frame_of(uint32_t block, uint32_t *w, uint32_t *h)
{
    uint32_t addr = rd(block + 0x04), stride = rd(block + 0x10), area = *WORK_AREA, base;
    *w = rd(block + 0x1C); *h = rd(block + 0x18);
    base = addr - 32u - (ROWS - *h) / 2u * STRIDE;
    G.h[SHAPE] = *w | *h << 16; G.h[LAST_STRIDE] = stride; G.h[LAST_ADDR] = addr;
    if (stride != STRIDE || (*w != 320u && *w != 288u) || *h > ROWS || *h < 128u || (*h & 1u) || (base & 0xFFu) ||
        !dram(area, WORK_BYTES) || base < area || base - area > WORK_BYTES - PICTURE) return 0;
    return base;
}

static void replace(uint32_t block)
{
    G.h[SEEN]++;
    if (G.waiting) { G.h[NO_LIST]++; next(); }
    int show = lists();
    if (!dram(block, 0xECu)) return;
    G.h[ANGLE] = rd(block + 0x34); G.h[SPACE] = rd(block + 0xC4); G.h[SPACE_BYTES] = rd(block + 0xC8);
    if (G.h[ANGLE]) {
        if (G.sum) *(volatile uint32_t *)(block + 0x34) = 0;
        else G.h[TILTED] = 1;
    }
    if (!show) return;
    uint32_t w, h, base = frame_of(block, &w, &h);
    G.place = 0;
    if (!base || (G.h[USE] != STOCK && !tables(block, G.h[USE]))) {
        G.h[REFUSED]++;
        return;
    }
    if (G.step == 0) {
        uint32_t n = G.h[HOLD];
        G.hold = n < 1u ? 1u : n > FRAMES ? FRAMES : n;
        memset(slot() + PICTURE, 0, FRAMES * RESULT);
    }
    uint64_t t = time_us();
    copy(base, slot(), PICTURE);
    __asm__ volatile("dsb" ::: "memory");       /* in memory before the coprocessor is told */
    uint32_t took = (uint32_t)(time_us() - t);
    if (took > G.h[SLOWEST]) G.h[SLOWEST] = took;
    volatile uint32_t *r = result();
    r[1] = (uint32_t)t; r[2] = took; r[4] = w | h << 16; r[5] = rd(block + 0x64);
    r[0] = 1;
    G.frame = base;
    G.space = rd(block + 0xC4);
    G.ready = 0;
    G.h[REPLACED]++;
    G.waiting = 1;
}

static void candidates(void)
{
    uint32_t from = G.space, n;
    if (!G.waiting || !G.ready || !from) return;
    G.space = 0;
    if (!dram(from, WORKSPACE)) return;
    uint32_t other = 0;
    for (uint32_t i = 0; G.place && i < BLOCK_BYTES; i += 4u) other |= rd(G.place + i) ^ rd((uint32_t)G.h + BLOCK + i);
    if (other) G.h[CHANGED]++;
    volatile uint32_t *r = result() + LISTED / 4u;
    for (uint32_t i = 0; i < 7u; i++) r[1u + i] = rd(from + FOUND + i * 4u);
    n = r[1];
    n = n < 64u ? 64u : n > RAW ? RAW : (n + 1u) & ~1u;    /* some in any case: they show whether the count is right */
    copy((uint32_t)(r + RAW_HEAD / 4u), (const uint8_t *)((from + 0x2CFu) & ~0xFFu), n * RAW_ITEM);
    r[0] = 1;
}

static void list(uint32_t ctx)
{
    if (!G.waiting || !dram(ctx, 0x708u)) return;
    candidates();
    volatile uint32_t *r = result();
    const uint32_t *p = (const uint32_t *)slot();
    uint32_t bad = 0;
    for (uint32_t i = 0; i < PICTURE / 4u; i += SAMPLE) bad += rd(G.frame + i * 4u) != p[i];
    uint32_t n = rd(ctx + 0x1C4u), info = rd(ctx + 0x0Cu);
    if (n > 24u) n = 0;
    r[3] = bad;
    if (bad) G.h[DAMAGED]++;
    r[6] = (rd(ctx + 0x1Cu) & 0xFFu) | (dram(info, 8u) ? rd(info + 4u) << 16 : 0xFFFF0000u);
    r[7] = n;
    for (uint32_t i = 0; i < n && i < ITEMS; i++)
        for (uint32_t k = 0; k < ITEM / 4u; k++)
            r[8u + i * (ITEM / 4u) + k] = rd(ctx + 0x1C8u + i * 0x38u + k * 4u);
    if (!r[LISTED / 4u]) G.h[NO_RAW]++;
#ifdef FUSE
    fuse_record(r + (RESULT - FUSED) / 4u, ctx);
    if (G.step + 1u == G.hold && fuse_waits() && ++G.again < AGAIN) {
        G.waiting = G.space = G.ready = 0;             /* the same picture once more, in the same place */
        return;
    }
    G.again = 0;
#endif
    r[0] = 2;
    next();
}

#ifdef FUSE
static void ours(uint32_t block)
{
    struct seen f = { 0, 0, 0, G.waiting ? G.h[DONE] + 1u : 0u };
    if (!dram(block, 0xECu)) return;
    f.base = frame_of(block, &f.w, &f.h);
    uint32_t space = rd(block + 0xC4);
    fuse_frame(&f, dram(space, WORKSPACE) ? space : 0u);
}
#endif

static void mailbox(uint32_t w0, uint32_t w1, uint32_t w2, uint32_t kind)
{
    (void)w2;
    if (kind == 0u) {
        candidates();
#ifdef FUSE
        fuse_collect();
#endif
        if (w0 == 0x9100u) {
            replace(w1);
#ifdef FUSE
            ours(w1);
#endif
        }
    } else if (kind == 1u) {
        if (w0 == 0x1100u) {                                 /* in the reply handler: nothing else here */
            if (G.waiting) G.ready = 1;
#ifdef FUSE
            fuse_reply();
#endif
        }
    } else if (kind == 2u) {
#ifdef FUSE
        if (dram(w0, 0x708u)) {
            fuse_list(w0);
            fuse_published(w0);
        }
        list(w0);
    } else if (kind == 3u) {                                 /* before stock picks a face to look for eyes */
        if (dram(w0, 0x708u)) fuse_list(w0);
#else
        list(w0);
#endif
    }
}

/* Called once by the WL.PATCH load-time function. window: {pool, size} for PTP 0x9FF7 / 0x9FFA. */
__attribute__((section(".text.entry"), used))
#ifdef FUSE
#ifdef EYE
uint32_t card_start(volatile uint32_t *window, const void *model, const void *fusion, const void *chooser,
                    const void *eye)
#else
uint32_t card_start(volatile uint32_t *window, const void *model, const void *fusion, const void *chooser)
#endif
#else
uint32_t card_start(volatile uint32_t *window)
#endif
{
    if (*DSP_CELL || G.h) return 0;
    uint32_t bytes = 0;
    void *pool = 0;
    for (uint32_t mib = 16u; mib >= 4u && !pool; mib -= 4u) pool = POOL_ALLOC(bytes = mib << 20, 0);
    if (!pool) return 0;
    memset(pool, 0, LIST);
    volatile uint32_t *h = pool;
#ifdef FUSE
    uint32_t shots = bytes - SHOTS * SHOT_BYTES;
    G.slots = (shots - HDR) / SLOT;
#else
    G.slots = (bytes - HDR) / SLOT;
#endif
    h[0] = 0x49505344u; h[1] = 0x00344A4Eu;          /* "DSPINJ4\0" */
    h[2] = G.slots; h[3] = SLOT; h[4] = HDR; h[5] = PICTURE; h[6] = RESULT; h[7] = FRAMES; h[HOLD] = 1; h[13] = LIST; h[14] = BLOCK;
    G.h = h;
    barrier();
#ifdef FUSE
#ifndef CHOOSE
    chooser = 0;                         /* the patch passes nothing here */
#endif
#ifndef EYE
    const void *eye = 0;
#endif
    if (chooser && *(const uint32_t *)chooser == 0u) chooser = 0;
    h[FUSE_WORDS + F_SHOTS_AT] = shots;
    fuse_start(h + FUSE_WORDS, model, fusion, chooser, eye, (uint8_t *)pool + shots);
    barrier();
#endif
    window[1] = bytes; barrier();
    window[0] = (uint32_t)pool; barrier();
    *DSP_CELL = (uint32_t)mailbox;
    barrier();
    return 1;
}
