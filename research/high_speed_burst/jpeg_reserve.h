/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* C20 only. Pool 16 followed by four disjoint, never programmed Pool 0
 * buffers. Addresses are not contiguous. Reserve the whole codec window
 * within one allocation, charge skipped bytes to the next ticket, and
 * only release them once that file has closed successfully. */
#define EXTRA_BANKS 4u
#define JPEG_BANK_BYTES ((RAW_EXTENT - 511u) & ~511u)
#define JPEG_CAPACITY (OUT_BYTES + EXTRA_BANKS * JPEG_BANK_BYTES)
#define JPEG_TICKETS 120u
typedef struct {
    uint32_t base[2], span, cursor, used, high;
    uint32_t put, pop, pending, start, skip, switches;
    Ticket ticket[JPEG_TICKETS];
    uint32_t bank[EXTRA_BANKS], bank_frames, reserved_words[27];
} JQueue;
_Static_assert(sizeof(JQueue)==2096 && JPEG_CAPACITY < 0x40000000u, "queue layout");

static int jq_init(JQueue *q, uint32_t a, uint32_t b) {
    if (b || (a & 511u) || a < 0xd4e00000u || a > 0xe55e8000u - OUT_BYTES) return 0;
    q->base[0] = a;
    q->span = OUT_BYTES;
    return 1;
}

/* Returns the distance to the next bank. At the end of the final bank
 * wrap back to the Pool 16 base. No division in the common case. */
static uint32_t jq_room(const JQueue *q, uint32_t p) {
    if (q->span < OUT_BYTES) return p < q->span ? q->span - p : 0;
    if (p < OUT_BYTES) return OUT_BYTES - p;
    if (p == q->span) return 0;
    return JPEG_BANK_BYTES - (p - OUT_BYTES) % JPEG_BANK_BYTES;
}
static uint32_t jq_address(const JQueue *q, uint32_t p) {
    if (p >= q->span) return 0;
    if (p < OUT_BYTES) return q->base[0]+p;
    uint32_t k = (p-OUT_BYTES)/JPEG_BANK_BYTES;
    if (k >= EXTRA_BANKS || !q->bank[k]) return 0;
    return q->bank[k] + (p-OUT_BYTES)%JPEG_BANK_BYTES;
}
static uint32_t jq_next(const JQueue *q, uint32_t p, uint32_t *pad) {
    uint32_t room = jq_room(q,p);
    *pad = room < OUT_WINDOW ? room : 0;
    p += *pad;
    return p == q->span ? 0 : p;
}
/* The next legal start is monotonic in unwrapped coordinates. Simulate
 * the worst encoded length of each earlier outstanding Y/C image. */
static int jq_headroom(const JQueue *q, uint32_t prior) {
    if (q->used > q->span || q->cursor > q->span || prior > 4) return 0;
    uint32_t pos = q->cursor, need = OUT_WINDOW;
    for (uint32_t k = 0; k <= prior; ++k) {
        uint32_t pad;
        pos = jq_next(q,pos,&pad);
        need += pad;
        if (k < prior) {
            uint32_t stride = (OUT_MAX+511u)&~511u;
            pos += stride;
            need += stride;
        }
    }
    return need <= q->span - q->used;
}
static uint32_t jq_reserve(JQueue *q, uint32_t seq) {
    if (q->pending || seq != q->put || seq >= JPEG_TICKETS ||
        seq < q->pop || !jq_headroom(q,0)) return 0;
    uint32_t pad, p = jq_next(q,q->cursor,&pad);
    uint32_t addr = jq_address(q,p);
    if (!addr || (addr&511u)) return 0;
    q->start=p; q->skip=pad; q->pending=1;
    uint32_t high = q->used + pad + OUT_WINDOW;
    if (high > q->high) q->high=high;
    return addr;
}
static uint32_t jq_reserve_bytes(JQueue *q, uint32_t seq, uint32_t bytes) {
    return bytes >= 600 && bytes <= OUT_MAX ? jq_reserve(q,seq) : 0;
}
static int jq_publish_gen(JQueue *q, uint32_t seq, uint32_t bytes, uint32_t gen, int fence) {
    if (!fence || !q->pending || seq != q->put || seq >= JPEG_TICKETS ||
        bytes < 600 || bytes > OUT_MAX || !jq_headroom(q,0)) return 0;
    uint32_t pad, p = jq_next(q,q->cursor,&pad), addr=jq_address(q,p);
    if (!addr || q->start!=p || q->skip!=pad) return 0;
    uint32_t size = (bytes+511u)&~511u;
    q->ticket[seq]=(Ticket){addr,bytes,pad+size,gen};
    q->cursor=p+size;
    q->used+=pad+size;
    q->bank_frames += p>=OUT_BYTES;
    q->switches += pad!=0;
    q->put++;
    q->pending=0;
    return 1;
}
static const Ticket *jq_front(const JQueue *q, uint32_t seq) {
    return seq==q->pop && seq<q->put && seq<JPEG_TICKETS ? &q->ticket[seq] : 0;
}
static int jq_retire(JQueue *q, uint32_t seq, uint32_t bytes, int closed) {
    const Ticket *t = jq_front(q,seq);
    if (!closed || !t || t->length!=bytes || t->debit>q->used) return 0;
    q->used-=t->debit;
    q->pop++;
    if (!q->used && !q->pending) q->cursor=0;
    return 1;
}
