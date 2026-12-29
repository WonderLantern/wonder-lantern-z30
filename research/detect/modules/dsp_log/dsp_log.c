/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* DSP mailbox log (research, read only): what does the ARM send to the
 * subject-detection coprocessor, and where is the detector's input image?
 *
 * The detector runs on a coprocessor (program 0x105B4C4C, loaded by 0x1019E45A).
 * Every job is one three-word mailbox command {cmd, p1, p2}; p1 is usually a
 * parameter block, which should hold the image address, size and stride. See
 * docs/subject-detect-research.md.
 *
 * The dsp_hook stubs call mailbox(w0, w1, w2, kind) for every command (kind 0,
 * before it is queued, in the sender's task) and every reply (kind 1, after the
 * three words are read). Every event gets a short entry (time, words, subject
 * count and face state at that moment). A full record (0x80 bytes at w1 and 0x40
 * bytes behind each of the first eight pointer-like words of that block) is kept
 * for the first FULL_FIRST events of each key and then for one in FULL_EVERY, so
 * a long session keeps samples from every part of it. A pointer is followed
 * directly, or as a coprocessor address (+0x60000000 data window, +0x40000000
 * program window), only into DRAM 0x80100000..0xEE000000. Nothing in the camera
 * is written apart from the hook cell.
 *
 * Frames: one in FRAME_EVERY whole-frame detections (0x9100 person, 0x92C0
 * animal) also copies the window the detector is about to read (w x h bytes at
 * block +0x04, stride +0x10; at most 320 x 256), with the last refine box
 * (0x9140 / 0x9340 / 0x9180) and the stock AF face box.
 *
 * Two builds of this file:
 *  - SD module (default): Run 1 starts, Run 2 stops and writes A:\Z30\DSnnnnnn.BIN.
 *  - card patch (-DCARD): card_start(window) is called once by the WL.PATCH
 *    load-time function; it takes 16 / 12 / 8 MiB from the pool, logging starts
 *    at once and runs until the tables are full. window[0..1] = {pool, size} is
 *    the PTP 0x9FF7 read window; tools/read_dsp_log.py reads it over USB.
 *
 *    With -DRING as well the frames wrap around (header word 23 = frames taken so
 *    far, frame n in slot n % frame_cap; a slot being written has event 0xFFFFFFFF)
 *    and go on after the event tables are full, so tools/read_dsp_log.py --follow
 *    can read them for as long as the camera is on.
 *
 * Layout (pool and file; little endian), header HDR_WORDS words:
 *   "DSPLOG3\0", rec_bytes, nfull, nev, events, last_t_us, prog_region, data_region
 *   (*0xC18087CC / *0xC18087D0), nkeys, ev_off, full_off, ev_cap, full_cap, ev_bytes,
 *   nframe, frame_off, frame_cap, frame_slot, frame_every, pool_bytes, 0...
 * then NKEYS x { u32 key, u32 count }  (key = kind << 31 | w0 & 0x7FFFFFFF, a
 *   command 0 counts as 0x7FFFFFFF; all events, also after the tables are full)
 * events at ev_off, EV_BYTES each:
 *   u32 t_us, u32 kind | has_full << 8, u32 w0, w1, w2, u32 full index,
 *   u32 subjects (0xC237E3E4) | face state (0xC237E2C0) << 16
 * full records at full_off, REC_BYTES each:
 *   +0x00 u32 event index  +0x04 u32 blk_ok | nptr << 8  +0x08 u32 address read (0 = none)
 *   +0x0C u8 block[0x80]
 *   +0x8C NPTR x { u32 word_index | window << 8, u32 address, u8 data[0x40] }
 * frames at frame_off, frame_slot bytes each: header FRAME_HDR bytes
 *   u32 event, t_us, cmd, address, w, h, stride, subjects | face state << 16,
 *   i32 AF face box x, y, w, h (0xC237F624), last refine: cmd, t_us, frame base,
 *   +0x60 (size), +0x68 (x | y << 16), +0x70; then w * h pixel bytes
 * In the SD module's file the offsets are file offsets (tables packed);
 * in the pool they are pool offsets.
 */
#include "z30_research.h"

typedef void *(*pool_alloc_fn)(uint32_t size, uint32_t flags);
#define POOL_ALLOC ((pool_alloc_fn)0x10211F4Du)
#define DSP_CELL ((volatile uint32_t *)0xC1832D40u)
#define PROG_REGION ((volatile uint32_t *)0xC18087CCu)
#define DATA_REGION ((volatile uint32_t *)0xC18087D0u)
#define SUBJECTS ((volatile uint32_t *)0xC237E3E4u)
#define FACE_STATE ((volatile uint32_t *)0xC237E2C0u)
#define AF_FACE_BOX ((volatile int32_t *)0xC237F624u)     /* debug record +0xAC: x, y, w, h */

#define BLK 0x80u
#define PTR_BYTES 0x40u
#define NPTR 8u
#define EV_BYTES 28u
#define REC_BYTES (0x0Cu + BLK + NPTR * (8u + PTR_BYTES))
#define NKEYS 64u
#define HDR_WORDS 24u
#define HDR (HDR_WORDS * 4u + NKEYS * 8u)
/* frames: the detector's whole-frame window (0x9100 person / 0x92C0 animal) */
#ifndef FRAME_EVERY
#define FRAME_EVERY 30u              /* one in 30 detections: about one frame a second */
#endif
#ifdef RING
#define TABLE_SHARE 64u              /* each table's part of the pool; the rest holds frames */
#else
#define TABLE_SHARE 8u
#endif
#define FRAME_HDR 0x60u
#define FRAME_PIX (320u * 256u)
#define PUB_HDR 0x20u                /* ctx, t_pub, frame_id, skip1, skip2, flags_word, mode, extra_1284 */
#define PUB_LIST 0x544u              /* ctx+0x1C4: u32 count + 24 x 0x38 bytes */
#define PUB_BYTES (PUB_HDR + PUB_LIST)
#define PUB_OFF (FRAME_HDR + FRAME_PIX)
#define FRAME_SLOT (FRAME_HDR + FRAME_PIX + PUB_BYTES)
#define PUB_CMD 0x000AD3F0u
#define REFINE_WORDS 6u
#define FULL_FIRST 64u
#define FULL_EVERY 16u
#define DRAM_LO 0x80100000u
#define DRAM_HI 0xEE000000u
_Static_assert(REC_BYTES == 0x2CCu, "record layout");
_Static_assert(PUB_BYTES == 0x564u, "publish layout");

void *memcpy(void *d, const void *s, uint32_t n)
{ uint8_t *a = d; const uint8_t *b = s; while (n--) *a++ = *b++; return d; }
void *memset(void *d, int v, uint32_t n)
{ uint8_t *a = d; while (n--) *a++ = (uint8_t)v; return d; }

static struct {
    uint8_t *pool; uint8_t *ev, *full, *frame;
    uint32_t ev_cap, full_cap, frame_cap, bytes, file_no;
    volatile uint32_t on, busy, nev, nfull, events, last_t, nkeys, nframe, dets, pending_frame;
    /* last refine command (0x9140 / 0x9340 / 0x9180): cmd, t_us, frame base, +0x60, +0x68, +0x70 */
    volatile uint32_t refine[REFINE_WORDS];
    uint64_t t0;
    volatile uint32_t (*keys)[2];      /* in the pool header: live for a reader */
} G;

static int dram(uint32_t a, uint32_t n) { return (a & 3u) == 0 && a >= DRAM_LO && a < DRAM_HI - n; }

/* 0 = direct, 1 = coprocessor data window, 2 = program window, 3 = not a pointer */
static uint32_t to_arm(uint32_t w, uint32_t n, uint32_t *out)
{
    if (dram(w, n)) { *out = w; return 0; }
    if (w >= 0x20100000u && w < 0x90000000u && dram(w + 0x60000000u, n)) { *out = w + 0x60000000u; return 1; }
    if (w >= 0x40100000u && w < 0xB0000000u && dram(w + 0x40000000u, n)) { *out = w + 0x40000000u; return 2; }
    return 3;
}

static void copy_words(uint8_t *dst, uint32_t src, uint32_t n)
{
    for (uint32_t i = 0; i < n; i += 4) {
        uint32_t v = *(const volatile uint32_t *)(src + i);
        memcpy(dst + i, &v, 4);
    }
}

/* Header words 3..6 (nfull, nev, events, last_t) kept current in the pool, so a
 * reader (the card's PTP window) sees consistent prefixes of both tables. */
static void live(void)
{
    uint32_t *h = (uint32_t *)G.pool;
    h[3] = G.nfull < G.full_cap ? G.nfull : G.full_cap;
    h[4] = G.nev < G.ev_cap ? G.nev : G.ev_cap;
    h[5] = G.events; h[6] = G.last_t; h[9] = G.nkeys;
    h[15] = G.nframe < G.frame_cap ? G.nframe : G.frame_cap;
#ifdef RING
    h[23] = G.nframe;
#endif
}

static uint32_t rd(uint32_t a) { return *(const volatile uint32_t *)a; }

static int is_detect(uint32_t w0) { return w0 == 0x9100u || w0 == 0x92C0u; }
static int is_refine(uint32_t w0) { return w0 == 0x9140u || w0 == 0x9340u || w0 == 0x9180u; }

/* A copy of what the detector is about to read: w x h bytes at +0x04, stride +0x10. */
static void capture(uint32_t ev, uint32_t t, uint32_t w0, uint32_t blk)
{
    uint32_t addr = rd(blk + 0x04), stride = rd(blk + 0x10), w = rd(blk + 0x1C), h = rd(blk + 0x18);
    if (!w || !h || w > stride || stride > 1024u || w * h > FRAME_PIX || (w & 3u) || (stride & 3u) ||
        !dram(addr, stride * (h - 1u) + w))
        return;
    uint32_t n = __atomic_fetch_add(&G.nframe, 1u, __ATOMIC_ACQ_REL);
#ifdef RING
    n %= G.frame_cap;
#endif
    if (n >= G.frame_cap) return;
    uint8_t *f = G.frame + n * FRAME_SLOT;
    *(volatile uint32_t *)f = 0xFFFFFFFFu; barrier();
    uint32_t hd[FRAME_HDR / 4] = { ev, t, w0, addr, w, h, stride, (*SUBJECTS & 0xFFFFu) | *FACE_STATE << 16,
                                   (uint32_t)AF_FACE_BOX[0], (uint32_t)AF_FACE_BOX[1],
                                   (uint32_t)AF_FACE_BOX[2], (uint32_t)AF_FACE_BOX[3] };
    for (uint32_t i = 0; i < REFINE_WORDS; i++) hd[12 + i] = G.refine[i];
    for (uint32_t y = 0; y < h; y++)
        copy_words(f + FRAME_HDR + y * w, addr + y * stride, w);
    memset(f + PUB_OFF, 0, PUB_HDR);    /* pub ctx == 0 until the matching 0x100AD3F0 publish fills it */
    memcpy(f + 4, hd + 1, FRAME_HDR - 4u);
    barrier();
    *(volatile uint32_t *)f = ev;       /* last: a reader skips slots with event 0xFFFFFFFF */
    barrier();
    __atomic_store_n(&G.pending_frame, n, __ATOMIC_RELEASE);
}

static void capture_publish(uint32_t t, uint32_t ctx)
{
    uint32_t n = __atomic_exchange_n(&G.pending_frame, 0xFFFFFFFFu, __ATOMIC_ACQ_REL);
    if (n >= G.frame_cap) return;
    uint8_t *p = G.frame + n * FRAME_SLOT + PUB_OFF;
    uint32_t p0c = rd(ctx + 0x0Cu);
    uint32_t mode = dram(p0c, 8u) ? (rd(p0c + 4u) & 0xFFFFu) : 0xFFFFFFFFu;
    uint32_t extra = dram(ctx, 0x1288u) ? rd(ctx + 0x1284u) : 0u;
    uint32_t ph[PUB_HDR / 4] = { ctx, t, rd(ctx + 0x00u), rd(ctx + 0x04u), rd(ctx + 0x80u),
                                 rd(ctx + 0x1Cu), mode, extra };
    copy_words(p + PUB_HDR, ctx + 0x1C4u, PUB_LIST);
    memcpy(p + 4u, ph + 1, PUB_HDR - 4u);
    barrier();
    memcpy(p, ph, 4u);                  /* ctx word last: non-zero marks publish snapshot complete */
}

/* returns the key's count before this event */
static uint32_t count_key(uint32_t key)
{
    for (uint32_t i = 0; i < NKEYS; i++) {
        uint32_t k = G.keys[i][0];
        if (k == 0) {
            uint32_t zero = 0;
            if (__atomic_compare_exchange_n(&G.keys[i][0], &zero, key, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) {
                k = key;
                __atomic_add_fetch(&G.nkeys, 1u, __ATOMIC_RELAXED);
            }
            else
                k = zero;
        }
        if (k == key) return __atomic_fetch_add(&G.keys[i][1], 1u, __ATOMIC_RELAXED);
    }
    return 0xFFFFFFFFu;               /* key table full: sample like a busy key */
}

static void put32(uint8_t *p, uint32_t v) { memcpy(p, &v, 4); }

static void full_record(uint8_t *r, uint32_t ev, uint32_t w1)
{
    uint32_t src = 0, nptr = 0, ok = to_arm(w1, BLK, &src) != 3;
    if (ok) copy_words(r + 0x0C, src, BLK); else { src = 0; memset(r + 0x0C, 0, BLK); }
    for (uint32_t i = 0; ok && i < BLK / 4 && nptr < NPTR; i++) {
        uint32_t w, a, win;
        memcpy(&w, r + 0x0C + i * 4, 4);
        if ((win = to_arm(w, PTR_BYTES, &a)) == 3) continue;
        uint8_t *p = r + 0x8C + nptr * (8u + PTR_BYTES);
        put32(p, i | win << 8); put32(p + 4, a);
        copy_words(p + 8, a, PTR_BYTES);
        nptr++;
    }
    memset(r + 0x8C + nptr * (8u + PTR_BYTES), 0, (NPTR - nptr) * (8u + PTR_BYTES));
    put32(r, ev); put32(r + 4, ok | nptr << 8); put32(r + 8, src);
}

static void mailbox(uint32_t w0, uint32_t w1, uint32_t w2, uint32_t kind)
{
    __atomic_add_fetch(&G.busy, 1u, __ATOMIC_ACQ_REL);
    if (!G.on) goto out;
    uint32_t t = (uint32_t)(time_us() - G.t0);
    G.last_t = t;
    __atomic_add_fetch(&G.events, 1u, __ATOMIC_RELAXED);
    if (kind == 2u) {
        uint32_t ctx = w0, flags_b = 0, cnt = 0, mode = 0xFFFFu;
        if (dram(ctx, 0x708u)) {
            flags_b = rd(ctx + 0x1Cu) & 0xFFu;
            cnt = rd(ctx + 0x1C4u) & 0xFFu;
            uint32_t p0c = rd(ctx + 0x0Cu);
            if (dram(p0c, 8u)) mode = rd(p0c + 4u) & 0xFFFFu;
            capture_publish(t, ctx);
        }
        w0 = PUB_CMD;
        w1 = ctx;
        w2 = flags_b | (cnt << 8) | (mode << 16);
    }
    uint32_t key = (kind & 1u) << 31 | (w0 & 0x7FFFFFFFu);
    uint32_t seen = count_key(key ? key : 0x7FFFFFFFu);      /* 0 marks a free slot */
    uint32_t ev = __atomic_fetch_add(&G.nev, 1u, __ATOMIC_ACQ_REL);
#ifndef RING
    if (ev >= G.ev_cap) goto out;
#endif
    if (ev < G.ev_cap) {
        uint32_t fi = 0xFFFFFFFFu;
        if (seen < FULL_FIRST || seen % FULL_EVERY == 0) {
            uint32_t f = __atomic_fetch_add(&G.nfull, 1u, __ATOMIC_ACQ_REL);
            if (f < G.full_cap) { fi = f; full_record(G.full + f * REC_BYTES, ev, w1); }
        }
        uint8_t *e = G.ev + ev * EV_BYTES;
        put32(e, t); put32(e + 4, kind | (fi != 0xFFFFFFFFu) << 8);
        put32(e + 8, w0); put32(e + 12, w1); put32(e + 16, w2); put32(e + 20, fi);
        put32(e + 24, (*SUBJECTS & 0xFFFFu) | *FACE_STATE << 16);
    }
    if (kind == 0) {
        uint32_t blk;
        if (is_refine(w0) && to_arm(w1, BLK, &blk) != 3) {
            G.refine[0] = w0; G.refine[1] = t; G.refine[2] = rd(blk + (w0 == 0x9180u ? 0x04u : 0x00u));
            G.refine[3] = rd(blk + 0x60); G.refine[4] = rd(blk + 0x68); G.refine[5] = rd(blk + 0x70);
        } else if (is_detect(w0) && to_arm(w1, BLK, &blk) != 3 &&
                   __atomic_fetch_add(&G.dets, 1u, __ATOMIC_RELAXED) % FRAME_EVERY == 0) {
            capture(ev, t, w0, blk);
        }
    }
    live();
out:
    __atomic_sub_fetch(&G.busy, 1u, __ATOMIC_ACQ_REL);
}

/* Header for the pool (packed = 0) or for the packed file (packed = 1). */
static void header(uint8_t *h, int packed)
{
    uint32_t nev = G.nev < G.ev_cap ? G.nev : G.ev_cap;
    uint32_t nfull = G.nfull < G.full_cap ? G.nfull : G.full_cap;
    uint32_t nframe = G.nframe < G.frame_cap ? G.nframe : G.frame_cap;
    uint32_t ev_off = packed ? HDR : (uint32_t)(G.ev - G.pool);
    uint32_t full_off = packed ? HDR + nev * EV_BYTES : (uint32_t)(G.full - G.pool);
    uint32_t frame_off = packed ? full_off + nfull * REC_BYTES : (uint32_t)(G.frame - G.pool);
    uint32_t w[HDR_WORDS] = { 0x4C505344u, 0x0034474Fu /* "DSPLOG4\0" */, REC_BYTES, nfull, nev, G.events, G.last_t,
                              *PROG_REGION, *DATA_REGION, G.nkeys, ev_off, full_off, G.ev_cap, G.full_cap, EV_BYTES,
                              nframe, frame_off, G.frame_cap, FRAME_SLOT, FRAME_EVERY, G.bytes, PUB_OFF, PUB_BYTES, 0 };
    memcpy(h, w, sizeof w);             /* the key table already sits at h + HDR_WORDS * 4 */
}

static void start(void)
{
    for (uint32_t i = 0; i < NKEYS; i++) { G.keys[i][0] = 0; G.keys[i][1] = 0; }
    G.nev = G.nfull = G.events = G.last_t = G.nkeys = G.nframe = G.dets = 0; G.t0 = time_us();
    G.pending_frame = 0xFFFFFFFFu;
    for (uint32_t i = 0; i < REFINE_WORDS; i++) G.refine[i] = 0;
    header(G.pool, 0);
    G.on = 1; barrier();
    *DSP_CELL = (uint32_t)mailbox;
    barrier();
}

/* 1 / TABLE_SHARE each for events and full records, the rest for frames. */
static int setup(uint32_t bytes)
{
    G.bytes = bytes;
    G.keys = (volatile uint32_t (*)[2])(G.pool + HDR_WORDS * 4u);
    G.ev = G.pool + HDR;
    G.ev_cap = (bytes / TABLE_SHARE) / EV_BYTES;
    G.full = G.ev + ((G.ev_cap * EV_BYTES + 63u) & ~63u);
    G.full_cap = (bytes / TABLE_SHARE) / REC_BYTES;
    G.frame = G.full + ((G.full_cap * REC_BYTES + 63u) & ~63u);
    G.frame_cap = (uint32_t)(G.pool + bytes - G.frame) / FRAME_SLOT;
    return G.full_cap > 0 && G.frame_cap > 0;
}

#ifdef CARD
/* Called once by the WL.PATCH load-time function (IMU task). window: the two
 * words {base, size} the PTP 0x9FF7 handler reads at run time. */
__attribute__((section(".text.entry"), used))
uint32_t card_start(volatile uint32_t *window)
{
    if (*DSP_CELL || G.pool) return 0;
    static const uint32_t sizes[] = { 16u << 20, 12u << 20, 8u << 20 };
    for (uint32_t i = 0; i < 3 && !G.pool; i++)
        if ((G.pool = POOL_ALLOC(sizes[i], 0)) != 0 && !setup(sizes[i])) G.pool = 0;
    if (!G.pool) return 0;
    start();
    window[1] = G.bytes; barrier();
    window[0] = (uint32_t)G.pool; barrier();
    return 1;
}

#else
#include "z30_module_api.h"
typedef int32_t (*fs_open_fn)(const char *path, uint32_t flags);
#define FS_OPEN   ((fs_open_fn)0x102C8AFDu)
typedef int32_t (*fs_write_fn)(int32_t fd, const void *buf, uint32_t len, uint32_t *done);
#define FS_WRITE  ((fs_write_fn)0x102C8A6Bu)
typedef int32_t (*fs_close_fn)(int32_t fd);
#define FS_CLOSE  ((fs_close_fn)0x102C89EFu)
typedef int32_t (*range_fn)(uint32_t addr, uint32_t len, uint32_t op, uint32_t scope);
#define RANGE_SERVICE ((range_fn)0x10035AACu)

struct context { uint32_t runs, pad; char text[40]; };

static int shared_clean(const void *p, uint32_t n)
{
    volatile uint32_t *smp = (volatile uint32_t *)0xC2ABC8B8u;
    if (smp[0] != 1 || *(volatile uint32_t *)0xC18EB038u != 2 || smp[5] != 3 || smp[1] != 1 ||
        *(volatile uint32_t *)0xC2A1C7F0u != 0x100527A8u || !n)
        return 0;
    uint32_t a = (uint32_t)p & ~63u;
    n += (uint32_t)p - a;
    if (RANGE_SERVICE(a, n, 1, 2) <= 0) return 0;
    __asm__ volatile("dsb" ::: "memory");
    return 1;
}

static int write_all(int32_t fd, const uint8_t *p, uint32_t n)
{
    shared_clean(p, n);
    while (n) {
        uint32_t chunk = n > 65536u ? 65536u : n, done = 0;
        FS_WRITE(fd, p, chunk, &done);
        if (done == 0 || done > chunk) return 0;
        p += done; n -= done;
    }
    return 1;
}

static void put_u(char **p, uint32_t v)
{ char b[10]; int n = 0; do { b[n++] = (char)('0' + v % 10u); v /= 10u; } while (v); while (n) *(*p)++ = b[--n]; }
static void put_s(char **p, const char *s) { while (*s) *(*p)++ = *s++; }

static uint32_t say(const struct z30_module_api *api, struct context *c, const char *a, uint32_t n, const char *b)
{
    char *p = c->text;
    put_s(&p, a); put_u(&p, n); put_s(&p, b); *p = 0;
    return api->set_text(c->text);
}

static uint32_t save(const struct z30_module_api *api, struct context *c)
{
    G.on = 0; barrier();
    if (*DSP_CELL == (uint32_t)mailbox) *DSP_CELL = 0;
    barrier();
    for (uint32_t spin = 0; G.busy && spin < 50000000u; spin++) barrier();
    if (G.busy) return say(api, c, "Busy ", 0, ", Run again");
    uint32_t nev = G.nev < G.ev_cap ? G.nev : G.ev_cap;
    uint32_t nfull = G.nfull < G.full_cap ? G.nfull : G.full_cap;
    header(G.pool, 1);
    char path[24] = "A:\\Z30\\DS000000.BIN";
    uint32_t sec = (uint32_t)(time_us() / 1000000u) + G.file_no++;
    for (int i = 14; i >= 9; i--) { path[i] = (char)('0' + sec % 10u); sec /= 10u; }
    int32_t fd = FS_OPEN(path, 0x20);
    uint32_t nframe = G.nframe < G.frame_cap ? G.nframe : G.frame_cap;
    int ok = fd >= 0 && write_all(fd, G.pool, HDR) && write_all(fd, G.ev, nev * EV_BYTES) &&
             write_all(fd, G.full, nfull * REC_BYTES) && write_all(fd, G.frame, nframe * FRAME_SLOT);
    if (fd >= 0) FS_CLOSE(fd);
    if (!ok) return say(api, c, "Save failed ", (uint32_t)fd, "");
    return say(api, c, "Saved ", nev, " events");
}

static uint32_t module_run(const struct z30_module_api *api, void *vctx)
{
    struct context *c = vctx;
    c->runs++;
    if (!G.pool) {
        static const uint32_t sizes[] = { 8u << 20, 4u << 20, 2u << 20 };
        for (uint32_t i = 0; i < 3 && !G.pool; i++)
            if ((G.pool = POOL_ALLOC(sizes[i], 0)) != 0 && !setup(sizes[i])) G.pool = 0;
        if (!G.pool) return say(api, c, "No memory ", 0, "");
    }
    if (G.on) return save(api, c);
    if (*DSP_CELL && *DSP_CELL != (uint32_t)mailbox) return say(api, c, "Mailbox hook in use ", 0, "");
    start();
    return say(api, c, "Logging, Run=save (", G.ev_cap, " events)");
}

__attribute__((section(".text.entry"), used))
uint32_t module_init(const struct z30_module_api *api, void *ctx)
{
    struct context *c = ctx;
    char *p = c->text; put_s(&p, "DSP log ready"); *p = 0;
    api->set_text(c->text);
    return api->set_run_handler(module_run);
}
#endif
