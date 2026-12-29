/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Car detector on the camera (WL.PATCH research build): run cardet on the stock detector's frame.
 *
 * card_start(window, model) is called once by the WL.PATCH load-time function (IMU task). It
 * takes the work buffer and a log from the stock pool and arms the dsp_hook cell. The mailbox
 * send hook then calls cb(cmd, p1, p2, 0) in the sender's task before each coprocessor command.
 * For one in `every` whole-frame detections (0x9100 person, 0x92C0 animal) it reads the region
 * the detector is about to read (parameter block +0x04 address, +0x10 stride, +0x1C width,
 * +0x18 height) and runs cardet on it right there, synchronously, before the command is sent.
 * Replies (kind 1) and publish calls (kind 2) are ignored.
 *
 * Log (pool, little endian; PTP 0x9FF7 window = {log, bytes}):
 *   header 0x40: "CARDET1\0", slot_bytes, cap, nrec, runs, seen, every, last_t_us,
 *                t_sum_us, t_max_us, work_bytes, hdr_bytes, rejects, overlaps, failures
 *   slot i at hdr_bytes + i * slot_bytes, the first `cap` runs:
 *     +0x00 u32 seq, t_us, seen index, cmd, address, w, h, stride,
 *           t_prep_us, t_infer_us, t_decode_us, nbox, obj max (Q8 logit), obj argmax, 0, 0
 *     +0x40 8 x struct cardet_box (12 bytes)
 *     +0xA0 the 160 x 112 input image cardet_prep produced
 *   Runs after the slots are full only update the header counters.
 * Nothing else in the camera is written.
 */
#include "cardet.h"

typedef void *(*pool_alloc_fn)(uint32_t size, uint32_t flags);
#define POOL_ALLOC ((pool_alloc_fn)0x10211F4Du)
typedef void (*time_us_fn)(uint64_t *out);
#define TIME_US ((time_us_fn)0x101D8301u)
#define DSP_CELL ((volatile uint32_t *)0xC1832D40u)

#define DRAM_LO 0x80100000u
#define DRAM_HI 0xEE000000u
#define PROBES 64u
#define PROBE_BYTES 32u
#define PROBE_OFF 0x40u
#define HDR_BYTES (PROBE_OFF + 16u + PROBES * PROBE_BYTES)
#define START_US 30000000u            /* inference starts 30 s after load */
#ifdef CARDET_NEON
#define BUILD_FLAGS 1u
#else
#define BUILD_FLAGS 0u
#endif
#define REC_HDR 0xA0u
#define MAX_BOX 8u
#define IMG_BYTES (CARDET_IN_W * CARDET_IN_H)
#define SLOT_BYTES (REC_HDR + IMG_BYTES)
#define EVERY 60u                     /* about one run in two seconds at 30 detections a second */
#define EVERY_SLOW 150u               /* if one run took longer than SLOW_US */
#define SLOW_US 30000u
_Static_assert(SLOT_BYTES % 8 == 0, "slot alignment");
_Static_assert(HDR_BYTES % 8 == 0, "header alignment");
_Static_assert(0x40 + MAX_BOX * sizeof(struct cardet_box) == REC_HDR, "record layout");

enum { H_SLOT = 2, H_CAP, H_NREC, H_RUNS, H_SEEN, H_EVERY, H_LAST_T, H_TSUM, H_TMAX, H_WORK, H_HDR,
       H_REJECT, H_OVERLAP, H_FAIL };

static struct {
    uint8_t *log, *work;
    const uint8_t *model;
    uint32_t bytes, cap, every, t_load;
    volatile uint32_t busy, nprobe[2];
} G;

static inline void barrier(void) { __asm__ volatile("dmb" ::: "memory"); }

static uint32_t now_us(void)
{
    uint64_t t = 0;
    TIME_US(&t);
    return (uint32_t)t;
}

static inline uint32_t read_cpsr(void)
{
    uint32_t v;
    __asm__ volatile("mrs %0, cpsr" : "=r"(v));
    return v;
}

static inline uint32_t read_sp(void)
{
    uint32_t v;
    __asm__ volatile("mov %0, sp" : "=r"(v));
    return v;
}

/* FPEXC and CPACR through MRC, so a soft-float build has no VFP instruction at all. */
static inline uint32_t read_fpexc(void)
{
    uint32_t v;
    __asm__ volatile("mrc p10, 7, %0, c8, c0, 0" : "=r"(v));
    return v;
}

static inline uint32_t read_cpacr(void)
{
    uint32_t v;
    __asm__ volatile("mrc p15, 0, %0, c1, c0, 2" : "=r"(v));
    return v;
}

static volatile uint32_t *probe_hdr(void) { return (volatile uint32_t *)(G.log + PROBE_OFF); }

/* slots 0..PROBES/2-1: detection sends (0x9100 / 0x92C0); the rest: every other call */
static void probe(uint32_t kind, uint32_t w0)
{
    uint32_t group = !(kind == 0 && (w0 == 0x9100 || w0 == 0x92C0));
    uint32_t i = __atomic_fetch_add(&G.nprobe[group], 1, __ATOMIC_RELAXED);
    if (i >= PROBES / 2)
        return;
    i += group * (PROBES / 2);
    uint32_t cpsr = read_cpsr();
    int priv = (cpsr & 0x1F) != 0x10;
    uint32_t cpacr = priv ? read_cpacr() : 0xFFFFFFFFu;
    /* FPEXC itself is undefined while CPACR denies cp10 */
    uint32_t fpexc = priv && ((cpacr >> 20) & 3u) ? read_fpexc() : 0xFFFFFFFEu;
    uint32_t v[8] = { now_us(), kind, w0, cpsr, read_sp(), fpexc, cpacr, 0 };
    volatile uint32_t *dst = (volatile uint32_t *)(G.log + PROBE_OFF + 16u + i * PROBE_BYTES);
    for (int k = 0; k < 8; k++)
        dst[k] = v[k];
    barrier();
    __atomic_fetch_add(&probe_hdr()[0], 1, __ATOMIC_RELAXED);
}

static volatile uint32_t *hdr(void) { return (volatile uint32_t *)G.log; }

static int dram(uint32_t a, uint32_t n)
{
    return a >= DRAM_LO && a < DRAM_HI && n < DRAM_HI - a;
}

static void run(uint32_t cmd, uint32_t blk)
{
    volatile uint32_t *h = hdr();
    if (now_us() - G.t_load < START_US)
        return;
    uint32_t seen = h[H_SEEN]++;
    if (seen % G.every)
        return;
    if (!dram(blk, 0x40) || (blk & 3)) { h[H_REJECT]++; return; }
    const volatile uint32_t *p = (const volatile uint32_t *)blk;
    uint32_t addr = p[0x04 / 4], stride = p[0x10 / 4], w = p[0x1C / 4], hh = p[0x18 / 4];
    if (w < CARDET_IN_W || w > 384 || hh < CARDET_IN_H || hh > 256 || stride < w || stride > 4096 ||
        !dram(addr, stride * hh)) {
        h[H_REJECT]++;
        return;
    }
    if (__atomic_exchange_n(&G.busy, 1, __ATOMIC_ACQUIRE)) { h[H_OVERLAP]++; return; }

    volatile uint32_t *stage = probe_hdr() + 1;
    uint32_t t0 = now_us();
    *stage = 1; barrier();
    int bad = cardet_prep(G.model, (const uint8_t *)addr, stride, w, hh, G.work);
    uint32_t t1 = now_us();
    *stage = 2; barrier();
    int32_t *head = bad ? 0 : cardet_infer(G.model, G.work);
    uint32_t t2 = now_us();
    *stage = 3; barrier();
    struct cardet_box boxes[MAX_BOX];
    int n = head ? cardet_decode(G.model, head, w, hh, boxes, MAX_BOX) : -1;
    uint32_t t3 = now_us();
    *stage = 0; barrier();

    uint32_t run_no = h[H_RUNS];
    if (n < 0)
        h[H_FAIL]++;
    uint32_t total = t3 - t0;
    h[H_TSUM] += total;
    if (total > h[H_TMAX])
        h[H_TMAX] = total;
    if (total > SLOW_US)
        G.every = EVERY_SLOW;
    h[H_EVERY] = G.every;
    h[H_LAST_T] = t3;

    uint32_t slot = h[H_NREC];
    if (slot < G.cap) {
        uint8_t *r = G.log + HDR_BYTES + slot * SLOT_BYTES;
        uint32_t *rw = (uint32_t *)r;
        int32_t omax = (int32_t)0x80000000, oarg = -1;
        if (head)
            for (int i = 0; i < CARDET_GRID_W * CARDET_GRID_H; i++)
                if (head[i] > omax) { omax = head[i]; oarg = i; }
        uint32_t v[16] = { run_no, t0, seen, cmd, addr, w, hh, stride, t1 - t0, t2 - t1, t3 - t2,
                           (uint32_t)n, (uint32_t)omax, (uint32_t)oarg, 0, 0 };
        for (int i = 0; i < 16; i++)
            rw[i] = v[i];
        const uint8_t *bs = (const uint8_t *)boxes;
        uint32_t nb = n > 0 ? (uint32_t)n * sizeof(struct cardet_box) : 0;
        for (uint32_t i = 0; i < MAX_BOX * sizeof(struct cardet_box); i++)
            r[0x40 + i] = i < nb ? bs[i] : 0;
        const uint32_t *src = (const uint32_t *)G.work;      /* the input image starts the work buffer */
        uint32_t *dst = (uint32_t *)(r + REC_HDR);
        for (uint32_t i = 0; i < IMG_BYTES / 4; i++)
            dst[i] = src[i];
        barrier();
        h[H_NREC] = slot + 1;
    }
    barrier();
    h[H_RUNS] = run_no + 1;
    __atomic_store_n(&G.busy, 0, __ATOMIC_RELEASE);
}

static void cb(uint32_t w0, uint32_t w1, uint32_t w2, uint32_t kind)
{
    (void)w2;
    if (!G.log)
        return;
    probe(kind, w0);
    if (kind == 0 && (w0 == 0x9100 || w0 == 0x92C0))
        run(w0, w1);
}

static void *alloc8(uint32_t bytes)
{
    uint8_t *p = POOL_ALLOC(bytes + 8, 0);
    return p ? (void *)(((uint32_t)p + 7) & ~7u) : 0;
}

/* window: the two words {base, size} the PTP 0x9FF7 handler reads; model: the CDT1 blob. */
__attribute__((section(".text.entry"), used))
uint32_t card_start(volatile uint32_t *window, const uint8_t *model)
{
    if (*DSP_CELL || G.log)
        return 0;
    uint32_t work = cardet_work_size(model);
    if (!work || !(G.work = alloc8(work)))
        return 0;
    static const uint32_t sizes[] = { 8u << 20, 4u << 20, 2u << 20 };
    for (uint32_t i = 0; i < 3 && !G.log; i++)
        if ((G.log = alloc8(sizes[i])) != 0)
            G.bytes = sizes[i];
    if (!G.log)
        return 0;
    G.model = model;
    G.every = EVERY;
    G.cap = (G.bytes - HDR_BYTES) / SLOT_BYTES;
    volatile uint32_t *h = hdr();
    for (uint32_t i = 0; i < HDR_BYTES / 4; i++)
        h[i] = 0;
    h[0] = 0x44524143u;        /* "CARD" */
    h[1] = 0x00325445u;        /* "ET2\0" */
    h[H_SLOT] = SLOT_BYTES;
    h[H_CAP] = G.cap;
    h[H_EVERY] = G.every;
    h[H_WORK] = work;
    h[H_HDR] = HDR_BYTES;
    G.t_load = now_us();
    probe_hdr()[2] = G.t_load;
    probe_hdr()[3] = BUILD_FLAGS;
    window[1] = G.bytes;
    barrier();
    window[0] = (uint32_t)G.log;
    barrier();
    *DSP_CELL = (uint32_t)cb | 1u;
    barrier();
    return 1;
}
