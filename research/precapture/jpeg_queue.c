// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
// Copyright (c) 2026 Wonder Lantern Z30 contributors, https://github.com/WonderLantern/wonder-lantern-z30. Z30 C 1.20, local SD JPEG (the automatic path also takes RAW without JPEG). No allocation, sleeping or I/O in the copy path.
// A controller supplies proven exposure identities. Never infer ownership from
// the shutter level, a return code, or merely seeing an arbitrary JPEG.
#include <stdint.h>
#include <stddef.h>
#include "../high_speed_burst/pre_capture.h"

typedef uint32_t u32;
typedef uint8_t u8;
#define WORD(p) (*(volatile u32 *)(uintptr_t)(p))
#define BYTE(p) (*(volatile u8 *)(uintptr_t)(p))
#define FW(a,ret,...) ((ret (*)(__VA_ARGS__))(uintptr_t)((a)|1u))
#define LOAD(p) __atomic_load_n(&(p), __ATOMIC_ACQUIRE)
#define STORE(p,v) __atomic_store_n(&(p), (v), __ATOMIC_RELEASE)
#define SDK_OK 0x04370080u
#define FILE_SLOT 0xc1885fc8u
#define CAP 0xc18a6fe8u
#define NOW WORD(0xc18eb098u)
#define MAX_JOBS 64u
#define SLOTS 5u
#define MAGIC 0x314a5150u
#define CANCEL 0xffffffffu
// Z30 base pool table 0x11572a04. Pool 14 contains only eight 512 KiB
// blocks for file jobs. The large photo pool is 16 (entry 0x11573194).
#define JPEG_POOL 16u
#define POOL (0xc1d8c1a0u + JPEG_POOL*0x2f70u)
#define POOL_UNIT 0x34c800u
#define FRAME_BYTES (4u*POOL_UNIT)       // 13.8 MB: a Fine L JPEG at high ISO is about 10 MB
#define WINDOW 500u                      // about five frames at the measured 90 ms
#define STOCK_WORK 0x7c00000u
#define BURST 8u
#define SENSOR_SEEN 24u
#define COPY(dst,src,n) ((void (*)(void *, const void *, u32))0x10199cf0u)((void *)(dst),(const void *)(src),(n))

enum phase { IDLE, LIVE, SEALED, FINISHED, FAULT };
enum state { TRACKED, QUEUED, COPYING, CAPTURED, FORWARDED, RETIRED, NATIVE_DONE, WRITING, SAVED, CANCELLED };
enum outcome { OK, BUSY, INVALID, STOP, IO_ERROR, TIMEOUT, DONE, NO_MEMORY, REFUSED, STARTED };
struct block { u32 lease, node, address, capacity; };
struct stamp {
    u32 epoch, request, owner, info, id, lease, tick;
};
struct job {
    struct stamp tag;
    u32 state, slot, bytes;
    u8 date[12], dimensions[4], detail[2], scene, flag;
};
struct queue {
    u32 magic, phase, epoch, origin, window, arena, stride, edge;
    u32 count, retired, cached, dropped, saved, cancelled, post, fault;
    u32 active, lock, worker, expected, sealed_at, cursor, active_limit;
    u32 watching, units, terminal, progress, callback, stopping, media, released;
    u32 managed, complete, sdk_result;
    struct block blocks[SLOTS];
    // Persistent controller fields survive the per-burst reset.
    u32 enabled, latch, pressed_at, pressed_media, running, key_serial, pressed_serial;
    u32 task[8], config[7], installed, cycles, last_result, done_callback;
    volatile u32 *media_source;
    u32 automatic, monitor, measured, first, last, samples, rejection, media_serial;
    u32 tracing, trace_rc, trace_gate[2], calling;
    u32 save_seen, save_since, save_done, save_failed;
    // Release settings changed for a press (bit per modes[] entry), and the user's values.
    u32 restore, user[4], restore_since, adapted, single, again;
    // The mechanical shot after a press: 1 give settings back, 2 fire, 3 stop at key-up,
    // 4 stop after one frame.
    u32 mechanical, held_burst, shot, shot_since, fired, quiet, slow;
    // fired: 1 no mechanical shot to wait for (or it was given up), 2 it was taken.
    u32 limit;                           // pre-capture frames to keep: 5 or 3
    // Sensor timing observers (trace only): the open run of serial writes, and the mode
    // selections already reported since the trace was cleared.
    u32 spi_open, spi_type, spi_reg, spi_count, spi_start, spi_last, spi_size, spi_tv;
    u32 sensor_seen[SENSOR_SEEN][3], sensor_next;
    u32 dark_at;                         // last live-view frame that starlight view exposed longer
    u32 selecting;
    struct job jobs[MAX_JOBS];
    u32 ticks[MAX_JOBS];
    // Sparse reconstruction for the mode-0 metadata and finalizer calls.
    u8 info[0x265c];
    // Last fast press, same 48 MHz clock as the exposure edge. Retained
    // across the ticket reset for read-only device timing checks.
    u32 fast_raw_file, fast_notified;
    u32 fast_file, fast_ack, fast_skipped, fast_writer;
    u32 fast_edge, fast_offer, fast_submit, fast_count, fast_done, fast_saved;
    struct fast_pre *fast;
    u32 fast_since, fast_serial, fast_format, fast_borrowed;
    u32 tv_saved, tv_mode, tv_applied, tv_check;
};
_Static_assert(sizeof(struct queue) <= 16384, "queue exceeds state allocation");
struct part { u32 addr, logical, pad; };
// Measure-mode trace, read over USB (ReadMemory) after a stock burst. It sits
// after the queue, its 8-byte draw state and media word: q+16400. Header
// {magic, next, capacity, 0}, then entries {seq, type, ms, a, b, c, d, e}.
// Read-only observation: tracing never changes a hook's decision.
#ifndef PC_TRACE
#define PC_TRACE 1                       // 0: the build inside full, no trace block and no A:\WL_PRE.TRC
#endif
#define TRACE_OFFSET 16400u
#define TRACE_MAGIC 0x31545150u
#define TRACE_ENTRIES 1024u
enum trace_type { T_KEYS=1, T_EVENT, T_ENTER, T_OWNER, T_SAVE, T_LEAVE, T_CTRL, T_DECIDE, T_STEP, T_GATE, T_FAULT, T_MODE, T_SPI, T_SENSOR };
static u32 *trace_head(struct queue *q) { return (u32 *)((u8 *)q+TRACE_OFFSET); }
static __attribute__((noinline)) void trace_emit(struct queue *q,u32 type,u32 a,u32 b,u32 c,u32 d,u32 e) {
    u32 *h=trace_head(q);
    if (!LOAD(q->tracing) || LOAD(h[0])!=TRACE_MAGIC) return;
    u32 n=__atomic_fetch_add(&h[1],1,__ATOMIC_ACQ_REL);
    if (n>=TRACE_ENTRIES) return;
    u32 *x=h+4+n*8;
    x[1]=type; x[2]=NOW; x[3]=a; x[4]=b; x[5]=c; x[6]=d; x[7]=e;
    STORE(x[0],n+1);
}
static void trace(struct queue *q,u32 type,u32 a,u32 b,u32 c,u32 d,u32 e) {
    if (PC_TRACE) trace_emit(q,type,a,b,c,d,e);
}
static int ram(u32 p,u32 n);
// Measure and Pre both trace; selecting either clears the trace, Off stops it.
u32 pc_trace(struct queue *q,u32 on) {
    u32 *h=trace_head(q);
    STORE(q->tracing,0);
    if (!on) return 0;
    STORE(h[0],0);
    FW(0x10199c40,void,void *,u32)(h,16+TRACE_ENTRIES*32);
    h[2]=TRACE_ENTRIES;
    q->save_done=0; q->save_failed=0;
    q->trace_rc=0xffffffffu;
    q->spi_open=0; q->sensor_next=0;
    STORE(h[0],TRACE_MAGIC);
    STORE(q->tracing,1);
    return 1;
}
// Sensor request 0xc18e4ebc: +0 drive type (0-5, 10 full-size still; 9 photo live view), +0xa0
// lines per frame, +0xa8 line length in 72 MHz clocks, +0x14 exposure. Entry of the stock serial
// writer 0x1019d868(packet, bytes): one entry per run of writes, closed by a 3 ms pause or a new
// type. Live-view frames count only while a burst is being tracked.
#define SENSOR 0xc18e4ebcu
void pc_spi(struct queue *q,u32 packet,u32 bytes) {
    if (!LOAD(q->tracing)) return;
    u32 type=BYTE(SENSOR), t=NOW;
    if (q->spi_open && (type!=q->spi_type || t-q->spi_last>=3u)) {
        trace(q,T_SPI,q->spi_type|((q->spi_count>255u ? 255u:q->spi_count)<<8)|(q->spi_reg<<16),
              q->spi_size,q->spi_start,q->spi_last-q->spi_start,q->spi_tv);
        q->spi_open=0;
    }
    if (type==9 && LOAD(q->phase)!=LIVE) return;
    if (!q->spi_open) {
        q->spi_type=type; q->spi_count=0; q->spi_start=t;
        q->spi_reg=bytes>=3 ? (BYTE(packet+1)<<8)|BYTE(packet+2):0;
        q->spi_open=1;
    }
    q->spi_count++; q->spi_last=t;
    q->spi_size=(WORD(SENSOR+0xa0)&0xffffu)|(WORD(SENSOR+0xa8)<<16);
    q->spi_tv=WORD(SENSOR+0x14);
}
// Entry of 0x1013d7de(kind, variant, c, d, e, f): kind 0 or 4 is a still; variant 2 selects the
// 27.0 ms full-size readout instead of the 48.6 ms one. Each distinct request and caller once.
void pc_sensor(struct queue *q,u32 *r,u32 caller) {
    if (!LOAD(q->tracing) || ((r[0]&255u)!=0 && (r[0]&255u)!=4u)) return;
    u32 a=(r[0]&255u)|((r[1]&255u)<<8)|((r[2]&255u)<<16)|(r[3]<<24);
    u32 b=(r[6]&255u)|((r[7]&255u)<<8), n=q->sensor_next;
    if (n>SENSOR_SEEN) return;
    for (u32 i=0;i<n;i++)
        if (q->sensor_seen[i][0]==a && q->sensor_seen[i][1]==b && q->sensor_seen[i][2]==caller) return;
    if (n==SENSOR_SEEN) return;
    q->sensor_seen[n][0]=a; q->sensor_seen[n][1]=b; q->sensor_seen[n][2]=caller;
    q->sensor_next=n+1;
    trace(q,T_SENSOR,a,b,caller&~1u,BYTE(SENSOR),LOAD(q->phase));
}
static int traced_event(u32 event) {
    // 0x0410007b-7d come with every live-view frame (about 33 ms): not traced.
    return (event&0xfffffff0u)==0x04100070u && (event<0x0410007bu || event>0x0410007du);
}

u32 pc_size(void) { return sizeof(struct queue); }
// Display is read-only. The renderer owns its previous icon separately so
// resetting a generation cannot lose a pending erase.
u32 pc_icon(struct queue *q) {
    struct fast_pre *p=LOAD(q->fast);
    u32 stage=p ? LOAD(p->stage):0;
    if (stage) return stage==PRE_RUNNING || stage==PRE_DRAIN || stage==PRE_FINAL || stage==PRE_FINISH ? 2:1;
    if (!LOAD(q->enabled)) return 0;
    u32 phase=LOAD(q->phase);
    if (phase==FAULT) return 0;
    if (phase==SEALED || (phase==LIVE && (LOAD(q->watching) || LOAD(q->count) ||
                                        LOAD(q->edge)))) return 2;
    return 1;
}
static int take(u32 *p) {
    u32 zero=0;
    return __atomic_compare_exchange_n(p,&zero,1,0,__ATOMIC_ACQUIRE,__ATOMIC_RELAXED);
}
static u32 unlock(struct queue *q,u32 result) {
    STORE(q->lock,0);
    return result;
}
// Most checks raise the same INVALID, so the trace keeps the source line that raised it.
#define fault(q,code) fault_at(q,code,__LINE__)
static __attribute__((noinline)) u32 fault_at(struct queue *q,u32 code,u32 line) {
    trace(q,T_FAULT,code,line,
          LOAD(q->phase)|(BYTE(CAP+8)<<8)|(BYTE(CAP+1)<<16)|(BYTE(CAP+9)<<24),
          LOAD(q->units)|(WORD(CAP+0x40)<<16),WORD(CAP+0x3c));
    STORE(q->fault,code);
    STORE(q->phase,FAULT);
    return code;
}
static int separate(u32 a,u32 n,u32 b,u32 m) {
    return a+n<=b || b+m<=a;
}
static int ram(u32 p,u32 n) {
    return p>=0xc0000000u && p<0xf0000000u && n<=0xf0000000u-p;
}
static int external(struct queue *q,u32 p,u32 n) {
    if (!ram(p,n) || !separate(p,n,(u32)q,sizeof(*q))) return 0;
    for (u32 i=0;i<SLOTS;i++) {
        struct block *b=&q->blocks[i];
        if (b->address && !separate(p,n,b->address,b->capacity)) return 0;
    }
    return 1;
}
static int private_space(u32 p,u32 n) {
    // Reject known collisions even in a synthetic map. The allocator must
    // still prove ownership and physical separation on the actual body.
    return ram(p,n) && separate(p,n,FILE_SLOT-0x20,0x30) &&
        separate(p,n,CAP,0x100) && separate(p,n,0xc18eb098,4) &&
        separate(p,n,0xc1f87a74,4) && separate(p,n,0xc23a5504,0x120) &&
        separate(p,n,0xc2897b20,512) && separate(p,n,POOL,0x2f70);
}
static void reset_batch(struct queue *q,u32 epoch,u32 origin,u32 window,u32 media) {
    FW(0x10199c40,void,void *,u32)(q,offsetof(struct queue,enabled));
    FW(0x10199c40,void,void *,u32)(q->jobs,sizeof(*q)-offsetof(struct queue,jobs));
    q->epoch=epoch; q->origin=origin; q->window=window; q->media=media;
    q->magic=MAGIC;
}
// Use the ordinary pool API, including its lock, notifications and release
// path. A pool lease is an object; its pixel address is never a free handle.
static int owns_block(struct block *b) {
    return !(b->lease&3) && ram(b->lease,8) && WORD(b->lease)==(u32)b &&
           WORD(b->lease+4)==b->node && !(b->node&3) && ram(b->node,16) &&
           WORD(b->node+8)==b->lease && WORD(b->node)==b->address &&
           WORD(b->node+4)==b->capacity;
}
static int pool_ready(void) {
    // Only this verified variable-block layout. In particular, do not
    // take the fixed block fallback, which ignores the requested size.
    return !WORD(0xc18102a4) && !WORD(POOL+0x2f6c) &&
           WORD(POOL)==0xd4e00000u && WORD(0xc2664734+JPEG_POOL*4)==WORD(POOL) &&
           WORD(POOL+4)==80*POOL_UNIT && WORD(POOL+8)==POOL_UNIT &&
           BYTE(POOL+0xd)==1 && BYTE(POOL+0x2f28)==1 &&
           WORD(POOL+0x10)==80 && WORD(POOL+0x2f24)==0x13c;
}
static int release_blocks(struct queue *q) {
    int complete=1;
    for (u32 i=SLOTS;i;i--) {
        struct block *b=&q->blocks[i-1];
        if (!b->lease) continue;
        if (!pool_ready() || !owns_block(b) ||
            FW(0x100cc588,u32,u32,u32)(b->lease,JPEG_POOL)!=1) {
            complete=0;  // Quarantine this lease, but still return independent blocks.
            continue;
        }
        b->lease=0; b->node=0; b->address=0; b->capacity=0;
    }
    return complete;
}
static int headroom(u32 slots) {
    // Same contiguous-space question used by the stock 0x10146c54 gate.
    return pool_ready() &&
           FW(0x100cc63c,u32,u32,u32)(JPEG_POOL,FRAME_BYTES)>=slots+2 &&
           FW(0x100cc63c,u32,u32,u32)(JPEG_POOL,STOCK_WORK+(slots ? FRAME_BYTES:0))>0;
}
static u32 reserve_blocks(struct queue *q) {
    // Fixed pools ignore the requested byte count. Variable pools can round
    // or clamp it. Validate the actual extent before touching a single byte.
    q->stride=FRAME_BYTES;
    for (u32 i=0;i<SLOTS;i++) {
        if (!headroom(SLOTS-i)) return NO_MEMORY;
        struct block *b=&q->blocks[i];
        u32 lease=FW(0x100cc512,u32,void *,u32,u32)(b,JPEG_POOL,FRAME_BYTES);
        if (!lease) return NO_MEMORY;
        b->lease=lease;
        if ((lease&3) || !ram(lease,8)) return IO_ERROR;
        u32 node=b->node=WORD(lease+4);
        if ((node&3) || !ram(node,16)) return IO_ERROR;
        u32 addr=WORD(node), size=WORD(node+4);
        int usable=addr>=WORD(POOL) && addr<=WORD(POOL)+WORD(POOL+4)-FRAME_BYTES &&
                   !(addr&63) && size==FRAME_BYTES && private_space(addr,size) &&
                   external(q,addr,size) && separate(addr,size,lease,8) &&
                   separate(addr,size,node,16);
        b->address=addr; b->capacity=size;
        if (!owns_block(b)) return IO_ERROR;
        if (!usable) return NO_MEMORY;
    }
    if (!headroom(0)) return NO_MEMORY;
    for (u32 i=0;i<SLOTS;i++)
        FW(0x10204b7c,void,u32,u32)(q->blocks[i].address,FRAME_BYTES);
    return OK;
}
// Caller owns a zeroed state and an exclusive, aligned arena until FINISHED.
// Begin is a quiescent operation, never concurrent with a previous generation.
u32 pc_begin(struct queue *q,u32 epoch,u32 origin,const u32 *config) {
    u32 arena=config[0],stride=config[1],window=config[2];
    if (!LOAD(q->enabled) || !epoch || !config[3] || !window || window>1000 ||
        (arena&63) || (stride&63) ||
        stride<64 || stride>0x1000000 || !private_space(arena,SLOTS*stride) ||
        !private_space((u32)q,sizeof(*q)) ||
        !separate(arena,SLOTS*stride,(u32)q,sizeof(*q))) return INVALID;
    if (q->installed || q->running || (q->magic==MAGIC && (q->phase!=FINISHED || (int32_t)(epoch-q->epoch)<=0 ||
                            q->worker || q->lock))) return BUSY;
    reset_batch(q,epoch,origin,window,config[3]);
    q->arena=arena; q->stride=stride;
    for (u32 i=0;i<SLOTS;i++) {
        q->blocks[i].address=arena+i*stride;
        q->blocks[i].capacity=stride;
    }
    STORE(q->phase,LIVE);
    return OK;
}
// First physical decision wins, even while another task copies a large frame.
// Store time relative to arm, biased by 1 so zero means no decision yet.
u32 pc_edge(struct queue *q,u32 epoch,u32 tick,u32 full) {
    u32 expected=0,delta=tick-q->origin;
    if (LOAD(q->phase)!=LIVE || epoch!=q->epoch || delta>=0x7fffffffu || full>1) return INVALID;
    return __atomic_compare_exchange_n(&q->edge,&expected,full ? delta+1 : CANCEL,
            0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE) ? OK : BUSY;
}
// The SW0 sample at 0x101e3388 sees a full press late: on the camera the
// first stock count event (0x04100078) came 27 ms before it (H+, 90 ms per
// frame, docs/jpeg-precapture-queue.md). Date the press half a frame earlier
// so a frame exposed after the real press is not taken for a pre-capture one.
#define KEY_LAG 45u
static u32 press_tick(struct queue *q,u32 now) {
    return now-q->origin>KEY_LAG && now-q->origin<0x80000000u ? now-KEY_LAG : q->origin;
}
// Called by the controller on an explicit setting change. Disabling must
// not discard a full press or free a buffer that still belongs to the writer.
u32 pc_enable(struct queue *q,u32 on) {
    if (on>1 || (on && LOAD(q->phase)==FAULT)) return INVALID;
    if (!on) {
        STORE(q->latch,0);
        __atomic_fetch_add(&q->key_serial,1,__ATOMIC_RELEASE);
    }
    STORE(q->enabled,on);
    if (!on && LOAD(q->phase)==LIVE && !LOAD(q->edge))
        pc_edge(q,q->epoch,NOW,0);
    return OK;
}
// Key task: sample the original SW0 change before any UI remapping. Never
// allocate, block, or submit a capture here. Remember brief presses that
// would otherwise be lost while the owner waits inside the SDK.
// Same 48 MHz clock used by the sensor edge witnesses. Only compare the
// low word against the most recent second, including across counter wrap.
static u32 fast_ticks(void) {
    u32 lo,hi;
    __asm__ volatile("mrrc p15,0,%0,%1,c14" : "=&r"(lo),"=&r"(hi) :: "memory");
    return lo ? lo:1u;
}
static void fast_latch(struct fast_pre *p) {
    u32 zero=0;
    __atomic_compare_exchange_n(&p->fire,&zero,fast_ticks(),0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
}
void pc_keys(struct queue *q,u32 current,u32 previous) {
    u32 changed=(current^previous)&0xc0000000u;
    if (!changed) return;
    struct fast_pre *p=LOAD(q->fast);
    if (p && (LOAD(p->stage)==PRE_REQUEST || LOAD(p->stage)==PRE_RUNNING)) {
        if (current&0x40000000u) fast_latch(p);
        else if (!(current&0x80000000u) || (previous&0x40000000u)) STORE(p->released,1);
    }
    trace(q,T_KEYS,current,previous,0,0,0);
    __atomic_fetch_add(&q->key_serial,1,__ATOMIC_RELEASE);
    if (!LOAD(q->watching) || LOAD(q->phase)!=LIVE || !q->managed) return;
    if (current&0x40000000u) pc_edge(q,q->epoch,press_tick(q,NOW),1);
    else {
        if (!(current&0x80000000u)) pc_edge(q,q->epoch,NOW,0);
        if (previous&0x40000000u) STORE(q->released,1);
    }
}
// Physical SW2 down (0x1006384c) sets bit 0x01 in 0xc23a63c8 alongside the SDK burst's
// virtual bit 0x10. Stop (0x1020ab86 -> 0x10064eb6) only clears 0x10 and skips sending
// STOP (0x1d) while 0x01 remains set, stalling the silent burst until key-up.
#define SW2_STATE 0xc23a63c8u
#define SW2_LAG 20u
static int native_busy(void);
static u32 sw2_tick(struct queue *q,u32 now) {
    return now-q->origin>SW2_LAG && now-q->origin<0x80000000u ? now-SW2_LAG : q->origin;
}
u32 pc_sw2(struct queue *q) {
    struct fast_pre *p=LOAD(q->fast);
    if (p && (LOAD(p->stage)==PRE_DRAIN || LOAD(p->stage)==PRE_FINAL ||
              LOAD(p->stage)>=PRE_OFFER) && LOAD(p->fire)) return 1;
    if (p && LOAD(p->stage)==PRE_RUNNING) {
        fast_latch(p);
        return 1;
    }
    u32 phase=LOAD(q->phase);
    if (!q->automatic || phase==FAULT) return 0;
    u32 watching=LOAD(q->watching), calling=LOAD(q->calling), shot=LOAD(q->shot);
    if (watching && !calling && phase==LIVE) {
        pc_edge(q,q->epoch,sw2_tick(q,NOW),1);
        trace(q,T_MODE,8,1,WORD(SW2_STATE),shot,phase);
        return 1;
    }
    if (shot==1 || shot==2 ||
        (q->mechanical && LOAD(q->fired)==2 && (LOAD(q->restore)&6u) && native_busy())) {
        trace(q,T_MODE,8,2,WORD(SW2_STATE),shot,phase);
        return 1;
    }
    return 0;
}
// The low four bits of a file ID are its type, and the stock save mode follows them
// (0x10338686): 0 JPEG, 1 RAW. RAW needs no copy, so only the holding path takes it.
static int file_type(struct queue *q,u32 id) {
    u32 type=id&15u;
    return !type || (type==1 && q->automatic);
}
static int match(struct queue *q,const struct stamp *t,int retired) {
    u32 r=t->request,o=t->owner,i=t->info;
    if (((r|o|i)&3) || !external(q,r,0x4734) || !external(q,o,0x3a8) ||
        !external(q,i,sizeof(q->info))) return 0;
    return !WORD(r+4) && WORD(r+12)==o && WORD(o+0x3a4)==i &&
        (!q->managed || (t->id&15u) || BYTE(i+0x228)==3) &&
        !BYTE(i+0xef) && !BYTE(i+0x25ba) && WORD(r+0xb0)==t->id &&
        WORD(r+0xb8)==i && WORD(r+0x7c)==(retired ? 0u:1u) &&
        WORD(o+0x324)==(retired ? 0u:t->lease) && (retired || WORD(o+0x320));
}
// Called by the serialized controller while this single-file request is valid.
// All tracked exposures must be in order. Reserve eight terminal entries.
u32 pc_track(struct queue *q,const struct stamp *t) {
    if (t->epoch!=q->epoch || !t->id || (t->id&0xe0000000u) || !file_type(q,t->id) ||
        !t->lease || (t->tick-q->origin)>=0x7fffffffu || !match(q,t,0)) return INVALID;
    if (!take(&q->lock)) return BUSY;
    u32 n=q->count,phase=LOAD(q->phase);
    if (n>=MAX_JOBS || (phase!=LIVE && !(phase==SEALED && n<q->expected)))
        return unlock(q,INVALID);
    if (n && (int32_t)(t->tick-q->jobs[n-1].tag.tick)<=0) return unlock(q,INVALID);
    for (u32 k=0;k<n;k++) {
        struct job *j=&q->jobs[k];
        if (t->id==j->tag.id || (LOAD(j->state)<RETIRED &&
            (LOAD(j->tag.request)==t->request || LOAD(j->tag.owner)==t->owner ||
             LOAD(j->tag.info)==t->info || LOAD(j->tag.lease)==t->lease)))
            return unlock(q,INVALID);
    }
    struct job *j=&q->jobs[n];
    j->tag=*t;
    COPY(j->date,t->info+0x2624,12);
    j->state=TRACKED;
    STORE(q->count,n+1);
    return unlock(q,n+1>=MAX_JOBS-8 ? STOP:OK);
}
static int owns_capture(u32 callback);

// One published native count per local JPEG. The counter timestamps are
// proxies for capture time, independent of how long SD scheduling takes.
// A missing ticket or inconsistent file group must leave stock in control.
static int bind_file(struct queue *q,u32 r) {
    u32 n=LOAD(q->count);
    if (n>=LOAD(q->units) || n>=MAX_JOBS || (r&3) || !external(q,r,0x4734) ||
        (!LOAD(q->terminal) && !owns_capture(q->callback))) return 0;
    u32 o=WORD(r+12);
    if ((o&3) || !external(q,o,0x3a8) || WORD(o+0x10)!=1 ||
        WORD(o+0x14)!=1 || WORD(o+0x18)!=WORD(r+0xb0)) return 0;
    struct stamp t={q->epoch,r,o,WORD(o+0x3a4),WORD(o+0x18),WORD(o+0x324),q->ticks[n]};
    u32 rc=pc_track(q,&t);
    return rc==OK || rc==STOP;
}
// Report tenths of a frame/second without requiring a divide runtime.
// Only count successive, individual notifications. A pause starts a new run.
static void measure(struct queue *q,u32 now) {
    if (!q->samples || now-q->last>1000 || q->samples>=256) {
        q->first=now; q->samples=1;
    } else {
        u32 elapsed=now-q->first, score=10000*q->samples++;
        if (elapsed && q->samples>=3) {
            u32 lo=0,hi=1000;
            while (hi-lo>1) {
                u32 mid=(hi+lo)/2;
                if (mid*elapsed<=score+elapsed/2) lo=mid;
                else hi=mid;
            }
            STORE(q->measured,lo);
        }
    }
    q->last=now;
}
u32 pc_rate(struct queue *q) { return LOAD(q->measured); }

// 041a0030 runs before assigning FILE_SLOT. Do not claim unrelated jobs.
void pc_enter(struct queue *q,u32 request) {
    u32 phase=LOAD(q->phase);
    if (LOAD(q->fast_borrowed) && LOAD(q->fast_submit) && LOAD(q->fast) &&
        (LOAD(q->fast->stage)==PRE_STOCK || LOAD(q->fast->stage)==PRE_FINISH) &&
        !(request&3) && external(q,request,0x4734) &&
        (!LOAD(q->fast_ack) || (LOAD(q->fast_format)==1 && LOAD(q->fast_notified)==2)) &&
        (LOAD(q->fast->exported) || LOAD(q->fast_skipped) ||
                              WORD(request+12)!=LOAD(q->fast->starter_image))) {
        // 0x1009fbe8 processes records in reverse order at stride 0x90.
        // A paired job can retire both records with one notification.
        u32 id=WORD(request+0xb0), fmt=LOAD(q->fast_format), n=WORD(request+0x7c);
        if (n==2 && fmt==1 && (id&15u)<=1 && (id^WORD(request+0x140))==1u &&
            !LOAD(q->fast_raw_file) && !LOAD(q->fast_file)) {
            STORE(q->fast_file,request);
            STORE(q->fast_raw_file,request);
        } else if (n==1) {
            if ((id&15u)==1 && fmt && !LOAD(q->fast_raw_file)) STORE(q->fast_raw_file,request);
            if (!(id&15u) && fmt!=2 && !LOAD(q->fast_file)) STORE(q->fast_file,request);
        }
    }
    if (LOAD(q->tracing) && !(request&3) && ram(request,0x4734)) {
        u32 o=WORD(request+12);
        trace(q,T_ENTER,request,WORD(request+0x7c),WORD(request+0xb0),o,WORD(FILE_SLOT));
        if (!(o&3) && ram(o,0x3a8))
            trace(q,T_OWNER,WORD(o+0x10),WORD(o+0x14),WORD(o+0x18),WORD(o+0x324),WORD(o+0x3a4));
    }
    if (LOAD(q->monitor) && WORD(request+0x7c)==1) measure(q,NOW);
    // Every burst frame has its file job: this one belongs to the mechanical shot.
    if (q->automatic && phase==SEALED && !LOAD(q->active) && LOAD(q->count)==LOAD(q->units)) { STORE(q->quiet,NOW); return; }
    if (q->automatic && q->managed && (phase==LIVE || phase==SEALED)) {
        if (LOAD(q->active) || WORD(FILE_SLOT) || !bind_file(q,request)) {
            fault(q,INVALID);
            return;
        }
    }
    // One native scheduler owns this slot. A controller publishing the
    // next exposure must never force this frame through to the card.
    if (phase!=LIVE && phase!=SEALED) return;
    if (!LOAD(q->active) && !WORD(FILE_SLOT)) {
        u32 n=LOAD(q->count);
        for (u32 k=0;k<n;k++) {
            struct job *j=&q->jobs[k];
            if (LOAD(j->state)==TRACKED && j->tag.request==request && match(q,&j->tag,0)) {
                q->active_limit=n;
                STORE(j->state,QUEUED);
                STORE(q->active,k+1);
                break;
            }
        }
    }
}
static int parts(struct queue *q,u32 record,struct part *p,u32 length) {
    // Use the body's mode-0 order. Validate all lengths and marker bytes
    // before choosing a victim, so a broken frame cannot evict a good one.
    if (length<4 || length>q->stride || WORD(record+28) ||
        FW(0x102b6fbe,u32,u32)(0)!=6) return 0;
    u32 banks=WORD(record+12),headers=WORD(record+16);
    if ((banks|headers)&3 || !external(q,banks,0x18) || !external(q,headers,0x24)) return 0;
    u32 detail=WORD(banks+0x14);
    if ((detail&1) || !external(q,detail,14)) return 0;
    for (u32 k=0;k<3;k++) {
        u32 node=WORD(banks+(k ? 8+4*k:0));
        if ((!k || node) && ((node&3) || !external(q,node,16))) return 0;
        if (node && (WORD(node+12)<2 || (k==2 && WORD(record+0x24)>WORD(node+12)-2)))
            return 0;
    }
    u32 sum=0,first=0,last=0;
    for (u32 k=0;k<6;k++) {
        u32 kind=FW(0x102b68e0,u32,u32,u32)(0,k);
        u32 rc=FW(0x102b688e,u32,u32,u32,u32,struct part *)(0,record,kind,&p[k]);
        if (rc==1) { p[k].logical=0; continue; }
        u32 n=p[k].logical,pad=p[k].pad;
        if (rc || !n || n>length-sum || pad>512 || pad>n ||
            !external(q,p[k].addr,n-pad)) return 0;
        if (!sum) first=p[k].addr;
        if ((!sum && n-pad<2) || (sum+n==length && (pad || n<2))) return 0;
        last=p[k].addr+n-pad;
        sum+=n;
    }
    return sum==length && BYTE(first)==255 && BYTE(first+1)==216 &&
           BYTE(last-2)==255 && BYTE(last-1)==217;
}
static int keep(const struct queue *q,const struct job *j,u32 edge) {
    u32 t=j->tag.tick-q->origin;
    return edge!=CANCEL && (!edge || (t<edge && edge-1-t<=q->window));
}
static void copy_frame(struct queue *q,struct job *j,u32 record) {
    struct part p[6];
    u32 bytes=WORD(record+24);
    if (!keep(q,j,LOAD(q->edge)) || !parts(q,record,p,bytes)) { q->dropped++; return; }
    u32 banks=WORD(record+12);
    COPY(j->dimensions,WORD(banks)+2,4);
    COPY(j->detail,WORD(banks+0x14)+12,2);
    j->scene=BYTE(j->tag.info+0x2658);
    j->flag=BYTE(j->tag.info+0x344);
    u32 used=0;
    struct job *old=0;
    // The SD task is the only ring producer. Choose the oldest exposure,
    // not the first JPEG to finish encoding.
    for (u32 k=0;k<q->active_limit;k++) {
        struct job *f=&q->jobs[k];
        if (!f->slot) continue;
        used|=1u<<(f->slot-1);
        if (!old) old=f;
    }
    u32 slot=1;
    while (used & (1u<<(slot-1))) slot++;
    if (slot>SLOTS) {
        if (!old || old>j) { q->dropped++; return; }
        slot=old->slot; old->slot=0; q->dropped++;
    }
    struct block *b=&q->blocks[slot-1];
    if (q->managed && !owns_block(b)) { fault(q,IO_ERROR); return; }
    u32 dst=b->address;
    for (u32 k=0;k<6;k++) {
        if (!p[k].logical) continue;
        u32 n=p[k].logical-p[k].pad;
        if (n) COPY(dst,p[k].addr,n);
        if (p[k].pad) COPY(dst+n,0xc2897b20u,p[k].pad);
        dst+=p[k].logical;
    }
    j->bytes=bytes;
    j->slot=slot;
    q->cached++;
}

// Return 1 only for a tracked pre-frame. The caller must still execute the
// stock result store, pool 14 return, count decrement and ready notification.
static u32 intercept(struct queue *q,u32 request,u32 mode,u32 record);
u32 pc_intercept(struct queue *q,u32 request,u32 mode,u32 record) {
    // The initial silent photo is the carrier for the ring, not a
    // requested DCIM file. Retire only its positively identified JPEG.
    // The native completion path (including writer_seen) still runs.
    struct fast_pre *p=LOAD(q->fast);
    if (p && LOAD(q->fast_borrowed) && (LOAD(p->stage)==PRE_DRAIN ||
        LOAD(p->stage)==PRE_OFFER || LOAD(p->stage)==PRE_STOCK) &&
        !LOAD(p->exported) && !LOAD(q->fast_skipped) &&
        !mode && !(request&3) && external(q,request,0x4734) &&
        record==request+0xb0 && WORD(FILE_SLOT)==request && WORD(request+0x7c)==1 &&
        !(WORD(record)&15u)) {
        u32 image=LOAD(p->starter_image), meta=LOAD(p->starter_meta);
        if (image && meta && WORD(request+12)==image && WORD(request+0xb8)==meta &&
            external(q,image,0x3a8) && WORD(image+0x3a4)==meta) {
            STORE(q->fast_skipped,1);
            return 1;
        }
    }
    u32 ticket=LOAD(q->active);
    trace(q,T_SAVE,request,mode,record,WORD(FILE_SLOT),ticket);
    u32 taken=intercept(q,request,mode,record);
    if (ticket && ticket<=MAX_JOBS) {
        struct job *j=&q->jobs[ticket-1];
        trace(q,T_DECIDE,request,ticket,taken,LOAD(j->state)|(j->tag.id<<8),
              (j->tag.tick-q->origin)|(LOAD(q->edge)<<16));
    }
    return taken;
}
// The camera's automatic path never copies a frame. Copies took 0.3 s each and starved the
// controller, and writing them back collided with the stock save of the mechanical shot
// (pre-jpeg9 trace: both failed). Instead the file waits here, in the stock save queue, until
// the press decides: too old, stock drops it; in the window, stock saves it like any photo.
// Returns 1 to let stock save the file.
static int hold(struct queue *q,struct job *j,u32 ticket) {
    for (;;) {
        u32 edge=LOAD(q->edge), t=j->tag.tick-q->origin, phase=LOAD(q->phase);
        if (phase!=LIVE && phase!=SEALED) return 1;
        if (edge==CANCEL) return 0;
        // A press from now on is dated NOW-KEY_LAG at the earliest: too old by then, or already
        // followed by enough frames that such a press would keep.
        if (!edge) {
            u32 now=NOW, newer=0;
            if (now-j->tag.tick>q->window+KEY_LAG) return 0;
            for (u32 k=ticket;k<LOAD(q->units);k++) newer+=now-q->ticks[k]>KEY_LAG;
            if (newer>=q->limit) return 0;
        }
        if (edge) {
            u32 press=edge-1, newer=0;
            if (t<press) {
                if (press-t>q->window) return 0;
                for (u32 k=ticket;k<LOAD(q->units);k++) newer+=q->ticks[k]-q->origin<press;
                if (newer>=q->limit) return 0;
            } else if (q->single && ticket>1 && q->ticks[ticket-2]-q->origin>=press) return 0;
            // The mechanical shot goes first: saving would take processor time from it.
            // Once taken it is the photo of the press, so the silent frame after the press goes.
            u32 fired=LOAD(q->fired);
            if (fired==2 && q->mechanical && t>=press) return 0;
            if (!q->mechanical || fired || NOW-q->origin-press>=1000) return 1;
        }
        FW(0x1021994a,void,u32)(5);
    }
}
static u32 intercept(struct queue *q,u32 request,u32 mode,u32 record) {
    u32 ticket=LOAD(q->active);
    if (!ticket || WORD(FILE_SLOT)!=request || record!=request+0xb0) return 0;
    struct job *j=&q->jobs[ticket-1];
    if (mode!=(j->tag.id&15u)) return 0;
    if (LOAD(j->state)!=QUEUED || j->tag.request!=request || !match(q,&j->tag,0))
        return 0;
    if (q->automatic) {
        int stock=hold(q,j,ticket);
        if (!stock) q->dropped++;
        STORE(j->state,stock ? FORWARDED:CAPTURED);
        return !stock;
    }
    u32 edge=LOAD(q->edge);
    if (edge && edge!=CANCEL && j->tag.tick-q->origin>=edge-1) {
        STORE(j->state,FORWARDED);
        return 0;
    }
    STORE(j->state,COPYING);
    copy_frame(q,j,record);
    STORE(j->state,CAPTURED);
    return 1;
}
// Inspect while the native notification still owns the request. Publish the
// drain count only AFTER forwarding that notification. Never read it again.
u32 pc_leave(struct queue *q,u32 request) {
    u32 ticket=LOAD(q->active);
    if (!ticket && request && (LOAD(q->fast_file)==request || LOAD(q->fast_raw_file)==request) &&
        LOAD(q->fast_borrowed) && LOAD(q->fast)) {
        int raw=LOAD(q->fast_raw_file)==request, jpeg=LOAD(q->fast_file)==request;
        u32 left=WORD(request+0x7c);
        if (raw) STORE(q->fast_raw_file,0);
        if (jpeg) STORE(q->fast_file,0);
        if (raw && jpeg) {
            // 0x100a6e96 tests the remaining count AFTER forwarding
            // 041a0031. With one record left only slot 2 has finished.
            // Slot 1's status is not valid until the next writer pass.
            if (left>1 || BYTE(request+0x19c)) STORE(q->fast_writer,1);
            if (left==1) return (WORD(request+0x140)&15u) ? 0xfffffffeu:0xffffffffu;
        }
        if (BYTE(request+0x10c)) STORE(q->fast_writer,BYTE(request+0x10c));
        if (raw && jpeg) return 0xfffffffdu;
        if (raw && LOAD(q->fast_format)==1 && !left) return 0xfffffffcu;
        return raw ? 0xfffffffeu:0xffffffffu;
    }
    if (LOAD(q->tracing) && !(request&3) && ram(request,0x4734))
        trace(q,T_LEAVE,request,BYTE(request+0x10c),WORD(FILE_SLOT),ticket,0);
    if (!ticket) return 0;
    struct job *j=&q->jobs[ticket-1];
    u32 state=LOAD(j->state);
    if (request!=j->tag.request) return 0;
    if ((state!=CAPTURED && state!=FORWARDED) || WORD(FILE_SLOT) ||
        !match(q,&j->tag,1) || BYTE(request+0x10c)) {
        fault(q,IO_ERROR);
        return 0;
    }
    if (state==FORWARDED) q->post++;
    STORE(j->tag.request,0); STORE(j->tag.owner,0);
    STORE(j->tag.info,0); STORE(j->tag.lease,0);
    STORE(j->state,state==FORWARDED ? NATIVE_DONE:RETIRED);
    return ticket;
}
void pc_ack(struct queue *q,u32 ticket) {
    if (ticket>=0xfffffffcu) {
        u32 mask=ticket==0xfffffffcu ? 2u:0u-ticket;
        u32 seen=__atomic_or_fetch(&q->fast_notified,mask,__ATOMIC_ACQ_REL);
        if (LOAD(q->fast_format)!=1 || seen==3 || ticket==0xfffffffcu) STORE(q->fast_ack,fast_ticks());
        return;
    }
    if (!ticket || LOAD(q->active)!=ticket) return;
    u32 state=LOAD(q->jobs[ticket-1].state);
    if (state==RETIRED || state==NATIVE_DONE) {
        STORE(q->retired,LOAD(q->retired)+1);
        STORE(q->active,0);
    }
}
// Terminal native capture accounting, not the return from the start request.
static u32 seal(struct queue *q,u32 epoch,u32 expected,u32 now) {
    if (epoch!=q->epoch || !LOAD(q->edge) || LOAD(q->phase)!=LIVE) return INVALID;
    if (!take(&q->lock)) return BUSY;
    if (expected<q->count || expected>MAX_JOBS) return unlock(q,fault(q,INVALID));
    q->expected=expected;
    q->sealed_at=now;
    STORE(q->phase,SEALED);
    return unlock(q,OK);
}
// Manual terminal input is only for isolated queue replay.
u32 pc_end(struct queue *q,u32 epoch,u32 expected,u32 now) {
    return LOAD(q->watching) ? INVALID:seal(q,epoch,expected,now);
}
static int native_busy(void) {
    return BYTE(CAP+1) || BYTE(CAP+8) || BYTE(CAP+9);
}
// The caller must own this silent continuous capture before registering.
// Don't attach to an arbitrary burst that happens to have the right flags.
static int owns_capture(u32 callback) {
    return callback && FW(0x10061064,u32,u32)(0x46)==callback &&
           !FW(0x10061064,u32,u32)(0x47);
}
// The SDK entry starts the capture (0x1020a0aa) before it registers the
// completion slot (0x1020ab7a). With AF already locked the first frame is
// counted in between (pre-jpeg5, 45 ms into the call), so during the
// controller's own call an empty slot also means ours. pc_start checks the
// slot again after the call returns.
static int owns_or_starting(struct queue *q) {
    if (owns_capture(q->callback)) return 1;
    return LOAD(q->calling) && q->callback && !FW(0x10061064,u32,u32)(0x46) &&
           !FW(0x10061064,u32,u32)(0x47);
}
u32 pc_watch(struct queue *q,u32 epoch,u32 callback) {
    if (epoch!=q->epoch || q->phase!=LIVE || q->watching || q->count ||
        !owns_capture(callback) ||
        WORD(CAP+0x40) || BYTE(CAP+8)!=2 || WORD(CAP+0x38)!=1 ||
        FW(0x10188776,u32,u32)(0x57b)!=1 || WORD(FILE_SLOT) || WORD(FILE_SLOT+4))
        return INVALID;
    q->callback=callback; q->progress=NOW;
    STORE(q->watching,1);
    return OK;
}
// The native listener owns the argument. Never consume, replay or defer the event.
static u32 input(struct queue *q,u32 event,u32 arg,u32 (*original)(u32,u32));
u32 pc_input(struct queue *q,u32 event,u32 arg,u32 (*original)(u32,u32)) {
    if (event==0x04100078 && LOAD(q->fast_borrowed) && LOAD(q->fast_submit) &&
        !LOAD(q->fast_count) && LOAD(q->fast) &&
        (LOAD(q->fast->stage)==PRE_STOCK || LOAD(q->fast->stage)==PRE_FINAL ||
         LOAD(q->fast->stage)==PRE_FINISH))
        STORE(q->fast_count,fast_ticks());
    if (!LOAD(q->tracing) || !traced_event(event)) return input(q,event,arg,original);
    u32 count=WORD(CAP+0x40), word=(arg && !(arg&3) && ram(arg,4)) ? WORD(arg):0;
    u32 state=(count&0xffffu)|(BYTE(CAP+8)<<16)|((WORD(CAP+0x38)&255u)<<24);
    u32 result=input(q,event,arg,original);
    trace(q,T_EVENT,event,arg,word,state,WORD(CAP+0x40)|(LOAD(q->units)<<16));
    return result;
}
static u32 input(struct queue *q,u32 event,u32 arg,u32 (*original)(u32,u32)) {
    u32 watching=LOAD(q->watching), delta=0, before=0, stage=0, owned=0;
    if (watching && (event==0x04100078 || event==0x04100079)) {
        owned=owns_or_starting(q);
        stage=BYTE(CAP+8);
        before=WORD(CAP+0x40);
        if (event==0x04100078 && arg) delta=WORD(arg);
    }
    u32 timestamp=NOW;
    u32 result=original(event,arg);
    if (!watching || (event!=0x04100078 && event!=0x04100079)) return result;
    if (!owned || LOAD(q->phase)!=LIVE || LOAD(q->terminal) || (stage!=2 && stage!=3) ||
        before!=LOAD(q->units)) {
        fault(q,INVALID);
    } else if (event==0x04100078) {
        if (!delta || delta>MAX_JOBS-before || WORD(CAP+0x40)!=before+delta ||
            (q->automatic && (delta!=1 || (before &&
             (int32_t)(timestamp-q->ticks[before-1])<=0))))
            fault(q,INVALID);
        else {
            if (q->automatic) {
                q->ticks[before]=timestamp;
                measure(q,timestamp);
            }
            STORE(q->units,before+delta);
            STORE(q->progress,NOW);
        }
    } else if (!native_busy() && !WORD(CAP+0x40) && !FW(0x10061064,u32,u32)(0x46) &&
               (!q->managed || LOAD(q->complete))) {
        STORE(q->terminal,1);
    } else fault(q,INVALID);
    return result;
}
static void stop_burst(struct queue *q) {
    u32 zero=0;
    q->stopping=1;
    FW(0x1020ab86,u32,u32 *)(&zero);
    if (q->automatic && (WORD(SW2_STATE)&1u)) {
        u32 rel[2]={1u,0u};
        FW(0x10065334,void,u32 *)(rel);
    }
}
// Serialized owner task. STOP reports one stop request, never completion.
u32 pc_poll(struct queue *q,u32 epoch) {
    if (!LOAD(q->watching) || epoch!=q->epoch || LOAD(q->phase)!=LIVE) return INVALID;
    u32 now=NOW, sw=WORD(FW(0x101e389c,u32,void)()+4);
    if (!LOAD(q->edge)) {
        if (sw&0x40000000u) pc_edge(q,epoch,press_tick(q,now),1);
        else if (!(sw&0x80000000u) || LOAD(q->terminal)) pc_edge(q,epoch,now,0);
    }
    if (LOAD(q->terminal)) {
        u32 result=seal(q,epoch,LOAD(q->units),now);
        if (result==OK) {
            STORE(q->watching,0);
            if (q->mechanical && LOAD(q->edge)!=CANCEL) { q->shot_since=now; STORE(q->shot,1); }
            else STORE(q->fired,1);
        }
        return result;
    }
    u32 elapsed=now-LOAD(q->progress);
    int expired=elapsed>=20000 && elapsed<0x80000000u;
    if (q->stopping || BYTE(CAP+8)==3) return expired ? fault(q,TIMEOUT):BUSY;
    u32 edge=LOAD(q->edge), n=LOAD(q->count), stop=edge==CANCEL;
    if (edge && edge!=CANCEL) {
        if (!(sw&0x40000000u)) STORE(q->released,1);
        // A quick full press can end before the first post-trigger JPEG.
        // Wait for its registration, bounded by two seconds and pressure.
        u32 age=now-q->origin-(edge-1);
        // Go by exposures where they are timed: file jobs run 0.5 s late.
        u32 units=LOAD(q->units), late=age>=2000 && age<0x80000000u;
        int post=q->automatic ? units && q->ticks[units-1]-q->origin>=edge-1 :
                                n && q->jobs[n-1].tag.tick-q->origin>=edge-1;
        // The mechanical shot is waiting; single release needs no key-up.
        stop=q->mechanical || ((q->single || LOAD(q->released)) && (post || late));
    }
    if (expired || !LOAD(q->enabled) || LOAD(q->units)>=MAX_JOBS-8 || n>=MAX_JOBS-8 || stop) {
        if (BYTE(CAP+8)!=2 || WORD(CAP+0x38)!=1 || !owns_capture(q->callback))
            return fault(q,INVALID);
        if (!LOAD(q->edge)) {
            // Still held when the ledger is full (about five seconds): go again after the drain.
            if (!expired && LOAD(q->enabled)) q->again=1;
            pc_edge(q,epoch,now,0);
        }
        stop_burst(q);
        return expired ? fault(q,TIMEOUT):STOP;
    }
    return BUSY;
}
static int rollback(u32 id) {
    // The stock SD rejection path (0x102b692e) discards the flush result.
    // Surface that failure even though ID cleanup itself has no useful ack.
    FW(0x10461c6c,void,u32)(id);
    return FW(0x103636ae,u32,u32)(0) || FW(0x10461fd0,u32,u32)(0)==SDK_OK;
}
static u32 store(struct queue *q,struct job *j) {
    u32 id=j->tag.id;
    struct block *b=&q->blocks[j->slot-1];
    if (q->managed && !owns_block(b)) return IO_ERROR;
    u32 data=b->address;
    u32 record[14] __attribute__((aligned(8)));
    FW(0x10199c40,void,void *,u32)(record,sizeof(record));
    record[0]=id; record[2]=(u32)q->info; record[6]=j->bytes;
    COPY(q->info+0x2624,j->date,12);
    q->info[0x2658]=j->scene; q->info[0x344]=j->flag;
    u32 node[2]={0},detail[4]={0},banks[6]={0},drive=0;
    COPY((u32)node+2,j->dimensions,4);
    COPY((u32)detail+12,j->detail,2);
    banks[0]=(u32)node; banks[5]=(u32)detail; record[3]=(u32)banks;
    FW(0x102b0724,void,u32,u32 *)(0x041e0001,&drive);
    FW(0x102b274c,void,u32,u32 *)(0,record);
    u32 object=FW(0x10461e40,u32,u32)(id);
    if (!object) { rollback(id); return IO_ERROR; }
    if (FW(0x10461ef4,u32,u32)(object)!=SDK_OK) {
        rollback(id);
        FW(0x10461b20,void,u32)(object);
        return IO_ERROR;
    }
    u32 status=0;
    // Unlike the stock segment loop, require the actual count as well as
    // SDK_OK. A failed/short write is terminal, never replay a partial ID.
    FW(0x10204b0c,void,u32,u32)(data,j->bytes);
    for (u32 sent=0;sent<j->bytes;) {
        u32 n=j->bytes-sent,actual=0;
        if (n>0x100000) n=0x100000;
        if (FW(0x102b6d1c,u32,u32)(id) ||
            FW(0x10461ff0,u32,u32,u32,u32,u32 *)(object,data+sent,n,&actual)!=SDK_OK ||
            actual!=n) { status=3; break; }
        sent+=n;
    }
    // Native finalizer owns close, object release, conditional flush and
    // notification. It also handles rollback on a write error.
    u32 result=FW(0x102b6c7c,u32,u32,u32,u32 *)(object,status,record);
    return (status || result) ? IO_ERROR:OK;
}
static u32 step(struct queue *q,u32 now,u32 media) {
    if (LOAD(q->phase)==FAULT) return q->fault;
    if (LOAD(q->phase)==FINISHED) return DONE;
    if (LOAD(q->phase)!=SEALED) return BUSY;
    // Taking dropped frames back must not meet the stock save of the mechanical shot, whose
    // file job starts about 0.5 s after the exposure.
    if (q->automatic && q->mechanical && q->edge!=CANCEL) {
        if (LOAD(q->shot) || native_busy() || WORD(FILE_SLOT) || WORD(FILE_SLOT+4)) STORE(q->quiet,now);
        if (now-q->quiet<1000) { q->sealed_at=now; return BUSY; }
    }
    if (!take(&q->lock)) return BUSY;
    if (media && media!=q->media) return unlock(q,fault(q,IO_ERROR));
    if (LOAD(q->active) || LOAD(q->retired)!=q->expected || !media || native_busy() ||
        WORD(FILE_SLOT) || WORD(FILE_SLOT+4)) {
        u32 elapsed=now-q->sealed_at;
        return unlock(q,elapsed>=20000 && elapsed<0x80000000u ? fault(q,TIMEOUT):BUSY);
    }
    q->sealed_at=now;
    if (q->cursor==q->count) {
        if (q->managed && !release_blocks(q)) return unlock(q,fault(q,IO_ERROR));
        STORE(q->phase,FINISHED);
        return unlock(q,DONE);
    }
    struct job *j=&q->jobs[q->cursor++];
    if (j->state==NATIVE_DONE) return unlock(q,OK);
    if (j->state!=RETIRED) return unlock(q,fault(q,INVALID));
    // A late edge can share a millisecond with a cached exposure. Only an
    // actual FORWARDED completion is evidence that stock wrote the JPEG.
    u32 edge=LOAD(q->edge);
    j->state=WRITING;
    unlock(q,OK);
    // Recheck the same drive and ID gates as 0x102b696a. Never act on an
    // old reservation when media readiness or its generation is uncertain.
    u32 status=0;
    if (FW(0x1036361e,u32,u32,u32,u32 *)(0,1,&status)==SDK_OK+7 ||
        !(FW(0x101993de,u32,u32)(0x3100)&255) ||
        FW(0x102b6d1c,u32,u32)(j->tag.id)) return fault(q,IO_ERROR);
    if (!j->slot || edge==CANCEL || (int32_t)(edge-1-(j->tag.tick-q->origin))>(int32_t)q->window) {
        if (!rollback(j->tag.id)) return fault(q,IO_ERROR);
        j->state=CANCELLED; q->cancelled++;
    } else {
        if (store(q,j)!=OK) return fault(q,IO_ERROR);
        j->state=SAVED; q->saved++;
    }
    j->slot=0;
    return OK;
}
// One reservation per worker turn. Synchronous firmware calls can re-enter
// through notifications, so do not hold the producer lock across them.
// media is a controller-issued generation, zero while blocked.
u32 pc_step(struct queue *q,u32 epoch,u32 now,u32 media) {
    if (epoch!=q->epoch || q->magic!=MAGIC) return INVALID;
    if (!take(&q->worker)) return BUSY;
    u32 result=step(q,now,media);
    STORE(q->worker,0);
    if (result!=BUSY)
        trace(q,T_STEP,result,q->cursor,q->saved|(q->cancelled<<16),
              q->dropped|(LOAD(q->fault)<<16),q->cursor ? q->jobs[q->cursor-1].tag.id:0);
    return result;
}

// Owner task, driven periodically outside the key, file and SDK callbacks.
// One rising edge, one attempt. Observe a complete release before rearming.
enum shutter { WAIT_UP, READY, SETTLING };
static u32 keys(void) {
    return WORD(FW(0x101e389c,u32,void)()+4)&0xc0000000u;
}
static u32 attr(u32 key) { return FW(0x10188776,u32,u32)(key); }
// Each failing condition sets one bit (eligible: ui value in bits 24-31).
// Same checks and order as before; the masks only let the trace say which.
// 0x181A: 0 RAW+JPEG, 1 RAW, 3 JPEG. RAW+JPEG makes two file jobs per exposure: not handled.
static int quality(struct queue *q) {
    u32 v=attr(0x181a)&255u;
    return v==3 || (v==1 && q->automatic);
}
static u32 eligible_mask(struct queue *q) {
    u32 ui=BYTE(0xc181f6fc), m=0;
    if (BYTE(0xc18292ac)) m|=1u<<0;
    if (ui!=1 && ui!=2) m|=1u<<1;
    if (WORD(0xc2016904)) m|=1u<<2;
    if (WORD(0xc20168f8)) m|=1u<<3;
    if (m) return m|(ui<<24);
    u32 drive=attr(0x1900);
    if (drive!=1 && drive!=3) m|=1u<<4;
    if (attr(0x57b)!=1) m|=1u<<5;
    if (!quality(q)) m|=1u<<6;
    if (attr(0x188c)) m|=1u<<7;
    if (attr(0x182a)) m|=1u<<8;
    if (attr(0x182b)) m|=1u<<9;
    if (attr(0x1d04)) m|=1u<<10;
    if ((FW(0x101f5204,u32,u32)(0x11b)&255)==1) m|=1u<<11;
    if ((FW(0x101993de,u32,u32)(0x3100)&255)!=1) m|=1u<<12;
    return m ? m|(ui<<24):0;
}
static int eligible(struct queue *q) { return !eligible_mask(q); }
// ---- Any release mode: silent H+ for the length of a press. ----
// The values and order of the stock release menu's H+ item (0x104a15e4) and silent item
// (0x1049c788). Borrow-and-restore follows the Z7II plugin (MIT, Copyright (c) 2026 JKWTCN).
#define MODE_BITS ((1u<<4)|(1u<<5))      // eligible_mask bits the controller fixes itself
#define MODES 4u
static u32 mode_key(u32 i) { return i==0 ? 0x57bu:i==1 ? 0x209u:i==2 ? 0x20au:8u; }
static u32 mode_want(u32 i) { return i==2 ? 2u:i==3 ? 0u:1u; }
static u32 mode_max(u32 i) { return i==1 ? 4u:i==2 ? 2u:1u; }
static u32 setting(u32 key) { return FW(0x10465984,u32,u32)(key); }
static u32 set(u32 key,u32 value) { return FW(0x10465990,u32,u32,u32)(key,value); }
static void trace_mode(struct queue *q,u32 op,u32 since) {
    trace(q,T_MODE,op,q->restore,q->user[0]|(q->user[1]<<8)|(q->user[2]<<16)|(q->user[3]<<24),
          NOW-since,(attr(0x57b)&255u)|((attr(0x1900)&255u)<<8)|((attr(0x20a)&255u)<<16));
}
// OK: already silent H+. BUSY: changed, wait for the capture side to follow. REFUSED: left alone.
static u32 borrow_mode(struct queue *q) {
    u32 now[MODES], changed=0, t=NOW;
    // Silent photography cancels a flash bracket (0x1010b158): never do that to the user.
    int bracket=setting(0x57b)!=1 && setting(0x570)==2 && (setting(0x571) || setting(0x57e));
    for (u32 i=0;i<MODES;i++) { now[i]=setting(mode_key(i)); bracket|=now[i]>mode_max(i); }
    if (bracket) { trace_mode(q,3,t); return REFUSED; }
    for (u32 i=0;i<MODES;i++) if (now[i]!=mode_want(i)) {
        q->user[i]=now[i]; changed|=1u<<i;
        STORE(q->restore,q->restore|(1u<<i));
    }
    q->single=((q->restore&2u) && !q->user[1]) || ((q->restore&8u) && q->user[3]);
    // Mechanical shutter: the burst ends at the press and the user's own shutter takes over.
    q->held_burst=!q->single;
    q->mechanical=q->restore&1u;
    q->single|=q->mechanical;
    if (!changed) return OK;
    for (u32 i=0;i<MODES;i++)
        if ((changed>>i&1u) && !set(mode_key(i),mode_want(i))) { trace_mode(q,4,t); return REFUSED; }
    trace_mode(q,1,t);
    return BUSY;
}
// Pre-capture stays off when the exposure is slower than 1/60 s (the limit Nikon gives its own pre-release capture modes), and
// the press goes to the stock shutter without the wait for a silent frame. 0x1808 is the exposure
// time in use in every mode, {s16 steps per EV, s32 value}, 0 = 1 s; the stock SDK entry reads it
// the same way (0x1020ac80). 0x1818: 2 Bulb, 3 Time. Half a third-stop of slack keeps a metered
// 1/60 in. An unreadable value does not block.
#define SLOWEST_TV 140
static int too_slow(struct queue *q) {
    u32 kind=attr(0x1818)&255u, tv[2];
    tv[0]=tv[1]=0;
    FW(0x1018917c,u32,u32,u32,u32 *)(0x1808,8,tv);
    int32_t unit=(int16_t)tv[0], value=(int32_t)tv[1];
    int slow=kind==2 || kind==3 ||
             (unit>0 && unit<=0x400 && value>-0x8000 && value<0x8000 && value*24<SLOWEST_TV*unit);
    q->slow=slow;
    if (slow) trace(q,T_MODE,7,tv[0],tv[1],kind,0);
    return slow;
}
static int mode_ready(void) { return attr(0x20a)==2 && attr(0x209)==1 && !attr(8); }
// Returns 0 when a setting could not be written yet.
static int put_back(struct queue *q,u32 bits) {
    for (u32 i=MODES;i--;) if (q->restore&bits&(1u<<i)) {
        if (setting(mode_key(i))==mode_want(i) && !set(mode_key(i),q->user[i])) return 0;
        STORE(q->restore,q->restore&~(1u<<i));
    }
    return 1;
}
// Give the settings back once the press and its files are done, also after a fault. A setting the
// user has changed meanwhile is theirs. The pause keeps quick presses from toggling every time.
static void return_mode(struct queue *q) {
    u32 phase=LOAD(q->phase), now=NOW;
    if (!q->restore || LOAD(q->shot)) return;
    if (q->mechanical && (q->restore&6u) && !(q->restore&1u) && LOAD(q->fired) &&
        phase!=LIVE && !native_busy() &&
        !FW(0x10061064,u32,u32)(0x46) && !FW(0x10061064,u32,u32)(0x47)) {
        if (put_back(q,6u)) trace_mode(q,2,now);
        q->restore_since=now;
        if (!q->restore) return;
    }
    if (keys() || phase==LIVE || phase==SEALED || native_busy() || WORD(FILE_SLOT) || WORD(FILE_SLOT+4) ||
        FW(0x10061064,u32,u32)(0x46) || FW(0x10061064,u32,u32)(0x47)) { q->restore_since=now; return; }
    if (now-q->restore_since<(LOAD(q->enabled) ? 1500u:200u)) return;
    if (!put_back(q,15u)) { q->restore_since=now; return; }
    trace_mode(q,2,now);
}
static u32 press_limit(struct queue *q) { return q->automatic ? 1000u:500u; }
static u32 admitted_mask(void) {
    u32 m=0;
    if (attr(0x1b2e)) m|=1u<<0;
    if (FW(0x1020bbc4,u32,void)()) m|=1u<<1;
    if (FW(0x1020bc2e,u32,void)()) m|=1u<<2;
    if (FW(0x1020bb8a,u32,void)()) m|=1u<<3;
    if (FW(0x1006316e,u32,void)()) m|=1u<<4;
    if (FW(0x10063166,u32,void)()) m|=1u<<5;
    if (FW(0x10065964,u32,void)()) m|=1u<<6;
    if (FW(0x1020baec,u32,void)()) m|=1u<<7;
    if (!FW(0x10062cec,u32,void)()) m|=1u<<8;
    if (FW(0x10061064,u32,u32)(0x46)) m|=1u<<9;
    if (FW(0x10061064,u32,u32)(0x47)) m|=1u<<10;
    if (WORD(CAP+0x40)) m|=1u<<11;
    if (WORD(FILE_SLOT)) m|=1u<<12;
    if (WORD(FILE_SLOT+4)) m|=1u<<13;
    return m;
}
// Half press keeps the AF state 0xc23a63c0 (+0, +0x8c) non-zero for the whole
// press, and the stock SDK entry 0x1020a630 refuses with 0x1d while it is
// (pre-jpeg4 trace, AF-S, 0.5 s per press). The controller starts its burst
// during the half press it owns, so these two are not admission conditions
// here. It calls a private copy of the entry in which only those two getters
// read 0 (features/research/sdk_entry_copy.py); the stock entry and its other
// callers keep the gate. Z7II copies its SDK entry for the same reason.
#define AF_BITS ((1u<<4)|(1u<<5))
#define FILE_BITS ((1u<<12)|(1u<<13))
#define SDK_ENTRY_OFFSET 16396u
static int admitted(void) { return !(admitted_mask()&~AF_BITS); }
// After the silent burst: the user's own release settings, then the shot the press asked for.
// The burst's files may still be draining; pc_enter leaves the shot's own files to stock.
static void mechanical_shot(struct queue *q) {
    u32 state=LOAD(q->shot), now=NOW, age=now-q->shot_since;
    if (!state) return;
    if (state>=3) {
        if (state==3 ? (keys()&0x40000000u)!=0 : BYTE(CAP+8)==2 && !WORD(CAP+0x40) && age<2000) return;
        u32 zero=0;
        if (BYTE(CAP+8)==2 && WORD(CAP+0x38)==1 && owns_capture(q->callback))
            FW(0x1020ab86,u32,u32 *)(&zero);
        STORE(q->shot,0);
        return;
    }
    if (LOAD(q->phase)==FAULT || age>=2000) { trace_mode(q,6,q->shot_since); STORE(q->shot,0); STORE(q->fired,1); return; }
    if (native_busy() || FW(0x10061064,u32,u32)(0x46) || FW(0x10061064,u32,u32)(0x47)) return;
    u32 burst=q->held_burst && (keys()&0x40000000u);
    u32 need=burst ? 7u:1u;
    if (q->restore&need) {
        if (!put_back(q,need)) return;                  // the self-timer stays off for this shot
        trace_mode(q,2,q->shot_since);
    }
    if (state==1) STORE(q->shot,2);
    u32 drive=attr(0x1900);
    if (attr(0x57b)==1 || (burst && !drive) || (admitted_mask()&~(AF_BITS|FILE_BITS))) return;
    u32 request[5];
    // With attribute 0x1818 at 2 or 3 the entry only takes requests with the burst word set
    // (0x1020aa1a), so a single shot is then a burst of one.
    u32 kind=attr(0x1818), word=burst || kind==2 || kind==3;
    request[0]=request[1]=request[3]=0; request[2]=word; request[4]=burst ? MAX_JOBS-8:1;
    u32 entry=*(volatile u32 *)((char *)q+SDK_ENTRY_OFFSET);
    if (q->fast_borrowed) {
        STORE(q->fast_submit,fast_ticks());
        if (LOAD(q->fast->stage)==PRE_STOCK) STORE(q->fast->stock_intent,1);
    }
    u32 rc=((u32 (*)(u32 *,u32))(uintptr_t)entry)(request,q->callback);
    if (rc && q->fast_borrowed) {
        if (LOAD(q->fast->stage)==PRE_STOCK) STORE(q->fast->stock_intent,0);
        STORE(q->fast_submit,0);
    }
    trace(q,T_MODE,5,rc,burst|(kind<<8),NOW-q->shot_since,NOW-now);
    if (!rc) { STORE(q->fired,2); q->shot_since=NOW; STORE(q->shot,burst ? 3:word ? 4:0); }   // refused: try again next turn
}
u32 pc_complete(struct queue *q,u32 event) {
    struct fast_pre *p=LOAD(q->fast);
    if (p && event==0x04100046 && LOAD(p->stage)==PRE_REQUEST) {
        u32 stage=PRE_REQUEST;
        __atomic_compare_exchange_n(&p->stage,&stage,PRE_WAIT_UP,0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
    }
    if (event==0x04100046 && LOAD(q->watching) && q->managed)
        STORE(q->complete,1);
    return 0;
}
static u32 abandon(struct queue *q,u32 reason) {
    STORE(q->watching,0);
    if (!release_blocks(q)) return fault(q,IO_ERROR);
    STORE(q->phase,FINISHED);
    return reason;
}
static u32 start(struct queue *q,volatile u32 *media,u32 callback) {
    u32 epoch=q->epoch+1;
    reset_batch(q,epoch ? epoch:1,q->pressed_at,!q->automatic ? WINDOW:q->limit==3 ? 500u:800u,q->pressed_media);
    q->again=0; q->shot=0; q->fired=0;
    q->managed=1;
    q->samples=0;
    // The automatic path keeps frames in the stock queue (see hold) and leases nothing.
    u32 result=q->automatic ? (headroom(0) ? OK:NO_MEMORY):reserve_blocks(q);
    if (result!=OK) return abandon(q,result);
    // Native five-word format. Do not override quality. Only the half-press AF
    // gate is skipped (see admitted). A full press during admission belongs to stock.
    u32 entry=*(volatile u32 *)((char *)q+SDK_ENTRY_OFFSET);
    u32 request[5];
    request[0]=request[1]=request[3]=0; request[2]=1; request[4]=q->automatic ? MAX_JOBS-8:BURST;
    if (!(entry&1) || !headroom(0) || !eligible(q) || !admitted() ||
        FW(0x10209f1a,u32,u32 *)(request)<2 || !LOAD(q->enabled) ||
        *media!=q->media || NOW-q->origin>=press_limit(q) || keys()!=0x80000000u ||
        LOAD(q->key_serial)!=q->pressed_serial)
        return abandon(q,REFUSED);
    q->callback=callback; q->progress=NOW;
    STORE(q->phase,LIVE);
    STORE(q->watching,1);
    STORE(q->calling,1);
    u32 rc=((u32 (*)(u32 *,u32))(uintptr_t)entry)(request,callback);
    STORE(q->calling,0);
    q->sdk_result=rc;
    if (LOAD(q->phase)==FAULT) return q->fault;
    if (rc) {
        // Only release after a proven rejection, never after partial admission.
        if (native_busy() || LOAD(q->units) || LOAD(q->count) || LOAD(q->complete) ||
            FW(0x10061064,u32,u32)(0x46) || FW(0x10061064,u32,u32)(0x47))
            return fault(q,IO_ERROR);
        return abandon(q,REFUSED);
    }
    if (LOAD(q->terminal)) return pc_poll(q,q->epoch);
    u32 accepted=WORD(CAP+0x3c);
    if (!owns_capture(callback) || BYTE(CAP+8)!=2 || BYTE(CAP+9) ||
        WORD(CAP+0x38)!=1 || !accepted || accepted>(q->automatic ? MAX_JOBS-8:BURST)) return fault(q,INVALID);
    // Sample again after the synchronous SDK call, which can wait for AF.
    result=pc_poll(q,q->epoch);
    return result==BUSY ? STARTED:result;
}
// The AF result: 0 none yet, 1 not in focus, 2 in focus (docs/af-tracking-research.md).
// In manual focus (mode byte outside 1..4) there is none, so a half press alone is enough.
#define AF_RESULT 0xc25a1e70u
#define AF_MODE 0xc237c7f9u
#define SETTLE 80u
// Starlight view gives a live-view frame up to 1/4 s and stops at the half press. Frames already
// under way come out first, so a press waits this long after the last one. An estimate.
#define DARK_SETTLE 600u
void pc_dark(struct queue *q) { STORE(q->dark_at,NOW|1u); }
#define UNFOCUSED (1u<<14)                   // trace only, beside the admission bits
static int focused(void) { return (u32)(BYTE(AF_MODE)-1)>3u || WORD(AF_RESULT)==2; }
static u32 tick(struct queue *q,volatile u32 *media,u32 callback) {
    u32 phase=LOAD(q->phase);
    if (phase==FAULT) {
        if (q->managed && q->watching && !q->stopping && BYTE(CAP+8)==2 &&
            WORD(CAP+0x38)==1 && owns_capture(q->callback)) {
            stop_burst(q);
        }
        return q->fault;
    }
    if (phase==LIVE || phase==SEALED) {
        if (!q->managed || q->callback!=callback) return INVALID;
        if (phase==SEALED) return pc_step(q,q->epoch,NOW,*media);
        if (*media!=q->media) {
            pc_enable(q,0);
            pc_poll(q,q->epoch);
            return fault(q,IO_ERROR);
        }
        return pc_poll(q,q->epoch);
    }
    u32 serial=LOAD(q->key_serial), sw=keys(), now=NOW;
    if (!LOAD(q->enabled) || sw!=0x80000000u) {
        STORE(q->latch,(!sw && LOAD(q->enabled)) ? READY:WAIT_UP);
        return BUSY;
    }
    if (LOAD(q->latch)==WAIT_UP) {
        if (!q->automatic || !q->again || serial!=q->pressed_serial) return BUSY;
        STORE(q->latch,READY);
    }
    if (LOAD(q->latch)==READY) {
        q->pressed_serial=serial;
        q->pressed_at=now; q->pressed_media=*media; STORE(q->latch,SETTLING);
        q->trace_gate[0]=q->trace_gate[1]=0xffffffffu;
        q->adapted=0; q->again=0;
    }
    u32 refuse=serial!=q->pressed_serial ? 1:!*media ? 2:*media!=q->pressed_media ? 3:0;
    u32 emask=refuse ? 0:eligible_mask(q), elapsed=now-q->pressed_at;
    u32 amask=(refuse || emask || elapsed<SETTLE) ? 0:admitted_mask();
    u32 blocked=amask&~AF_BITS, hard=q->automatic ? emask&0xffffffu&~MODE_BITS:emask;
    // A quick half press only to get back to live view must change nothing: the settings are
    // borrowed and the burst started once the AF is in focus. One result is enough, because
    // AF-C drops it between its cycles.
    u32 waiting=q->automatic && !refuse && !hard && elapsed>=SETTLE && !q->adapted &&
        (!focused() || (LOAD(q->dark_at) && now-LOAD(q->dark_at)<DARK_SETTLE));
    if (waiting) amask|=UNFOCUSED;
    // Trace the gates while settling, once per change, and on every refusal.
    if (LOAD(q->tracing) && (refuse || hard || elapsed>=press_limit(q) ||
        emask!=q->trace_gate[0] || amask!=q->trace_gate[1])) {
        q->trace_gate[0]=emask; q->trace_gate[1]=amask;
        trace(q,T_GATE,refuse,emask,amask,elapsed,keys()|LOAD(q->latch));
    }
    if (refuse || hard) {
        STORE(q->latch,WAIT_UP); return REFUSED;
    }
    // The AF may take its time: the press only starts to age when it is in focus.
    if (waiting) { q->pressed_at=now-SETTLE; return BUSY; }
    if (q->automatic && elapsed>=SETTLE && !q->adapted) {
        q->adapted=1;
        if (keys()!=0x80000000u) return BUSY;
        if (too_slow(q)) { STORE(q->latch,WAIT_UP); return REFUSED; }
        u32 rc=borrow_mode(q);
        if (rc==REFUSED) STORE(q->latch,WAIT_UP);
        if (rc!=OK) return rc;
    }
    if (elapsed>=press_limit(q)) { STORE(q->latch,WAIT_UP); return TIMEOUT; }
    if (elapsed<SETTLE || emask || blocked) return BUSY;
    if (q->automatic) {
        // The frame allowance follows the release mode a little later than the setting does.
        u32 request[5];
        request[0]=request[1]=request[3]=0; request[2]=1; request[4]=MAX_JOBS-8;
        if (!mode_ready() || FW(0x10209f1a,u32,u32 *)(request)<2) return BUSY;
    }
    STORE(q->latch,WAIT_UP);
    return start(q,media,callback);
}
u32 pc_tick(struct queue *q,volatile u32 *media,u32 callback) {
    if (!media || !(callback&1) || !private_space((u32)q,sizeof(*q))) return INVALID;
    if (!take(&q->running)) return BUSY;
    u32 result=tick(q,media,callback);
    STORE(q->running,0);
    if (LOAD(q->tracing) && result!=q->trace_rc) {
        q->trace_rc=result;
        u32 phase=LOAD(q->phase);
        trace(q,T_CTRL,result,phase|(LOAD(q->fault)<<8)|(LOAD(q->enabled)<<16)|(LOAD(q->latch)<<24),
              LOAD(q->units)|(LOAD(q->count)<<16),LOAD(q->edge),
              pool_ready() ? FW(0x100cc63c,u32,u32,u32)(JPEG_POOL,POOL_UNIT):0xffffffffu);
    }
    return result;
}

// The card build owns its readiness generation. A sampled loss of SD
// readiness permanently invalidates this batch, including during drain.
// This is not a CID check and cannot see a swap between two samples.
u32 pc_cycle(struct queue *q) {
    if (LOAD(q->installed)!=2) return INVALID;
    volatile u32 *media=q->media_source;
    for (u32 i=0;;i++) {
        if (q->automatic) {
            if ((FW(0x101993de,u32,u32)(0x3100)&255)!=1) *media=0;
            else if (!*media) {
                if (!++q->media_serial) ++q->media_serial;
                *media=q->media_serial;
            }
            if (!*media && LOAD(q->phase)==SEALED) return fault(q,IO_ERROR);
        }
        if (q->automatic) { mechanical_shot(q); return_mode(q); }
        u32 rc=pc_tick(q,media,q->done_callback);
        if (rc==REFUSED || rc==NO_MEMORY || rc==TIMEOUT) STORE(q->rejection,rc);
        if (rc==STARTED) STORE(q->rejection,0);
        // Skip up to eight retired/cancelled entries per turn. A real
        // write still yields to the native scheduler before another one.
        if (!q->automatic || rc!=OK || LOAD(q->phase)!=SEALED || i>=7 ||
            (q->cursor && q->jobs[q->cursor-1].state==SAVED)) return rc;
    }
}

// The trace only lives in RAM, so a restart loses it. Copy it to A:\WL_PRE.TRC once a press has
// been quiet for a second. Same file calls as Live Photo, which are proven on the camera.
// Returns 1 when it wrote the file.
u32 pc_save(struct queue *q) {
    u32 *h=trace_head(q), n=LOAD(h[1]), phase=LOAD(q->phase), now=NOW;
    if (!LOAD(q->tracing) || LOAD(h[0])!=TRACE_MAGIC || !n || n==q->save_done || q->save_failed>=3) return 0;
    if (n!=q->save_seen || keys() || phase==LIVE || phase==SEALED || WORD(FILE_SLOT) || WORD(FILE_SLOT+4)) {
        q->save_seen=n; q->save_since=now;
        return 0;
    }
    // A fault can leave the stock capture state set; its record is the one that matters most.
    if (now-q->save_since<(native_busy() ? 10000u:1000u)) return 0;
    if ((FW(0x101993de,u32,u32)(0x3100)&255)!=1) return 0;
    volatile u32 path[4];
    path[0]=0x575c3a41u; path[1]=0x52505f4cu; path[2]=0x52542e45u; path[3]=0x43u;
    u32 size=16+TRACE_ENTRIES*32, done=0;
    u32 fd=FW(0x102c89c4,u32,volatile u32 *,u32,u32)(path,0x301,0x20);
    if ((int32_t)fd<0) { q->save_failed++; return 0; }
    FW(0x10204b0c,void,void *,u32)(h,size);
    u32 bad=FW(0x102c8a6a,u32,u32,void *,u32,u32 *)(fd,h,size,&done);
    if (FW(0x102c89ee,u32,u32)(fd) || bad || done!=size) { q->save_failed++; return 0; }
    q->save_done=n;
    return 1;
}

// 0x1021986c loads the entry through r1+4 and passes the start argument in
// r0. The native start wrapper supplies the task object itself. Only the
// state, task and media cell persist. Pixel leases belong to one press.
// Only the owner's first silent exposure enters the high-speed sensor
// path. Leave camera settings alone while the picker is open or idle.
static int fast_return(struct queue *q) {
    if (native_busy() || !put_back(q,15)) return 0;
    if (q->fast_format && setting(0x502)==3 && !set(0x502,q->fast_format-1)) return 0;
    q->fast_format=q->fast_borrowed=q->fast_since=0;
    return 1;
}

u32 pc_fast_tick(struct queue *q) {
    struct fast_pre *p=LOAD(q->fast);
    if (!p || LOAD(q->enabled) || LOAD(q->selecting)) return 0;
    u32 stage=LOAD(p->stage);
    // The sensor ring stops independently of the SDK's virtual release.
    // A cancelled C20 run left CAP+8 at 2, slot 46 still ours and SW2
    // at 0x10 indefinitely. Request stop once from the owner, never from
    // the sensor worker. A mechanical follow-up can use the same callback.
    if (q->fast_borrowed && !q->shot && !q->fired &&
        (stage==PRE_DRAIN || stage==PRE_OFFER || stage==PRE_FINAL || stage==PRE_FINISH ||
         stage==PRE_WAIT_UP || stage==PRE_OFF) &&
        native_busy()) {
        if (!q->stopping && BYTE(CAP+8)==2 && WORD(CAP+0x38)==1 &&
            (WORD(SW2_STATE)&0x10u) && owns_capture(q->done_callback))
            stop_burst(q);
        return 1;
    }
    if (stage==PRE_RUNNING || stage==PRE_DRAIN || stage==PRE_REQUEST)
        return stage==PRE_DRAIN || (stage==PRE_RUNNING && LOAD(p->fire));
    if (stage==PRE_OFFER) {
        // Only the owner may claim this gap between OEM return and the
        // first JPEG. The sensor worker may withdraw an unclaimed offer.
        if (!q->fast_borrowed || !q->mechanical) {
            __atomic_compare_exchange_n(&p->stage,&stage,PRE_RESUME,0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
            return 0;
        }
        // A's encoder can still hold the contiguous work area. Retry
        // while the offer is valid instead of deferring until SD drain.
        if (!headroom(0)) return 1;
        if (!__atomic_compare_exchange_n(&p->stage,&stage,PRE_STOCK,0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE)) return 0;
        q->fast_offer=fast_ticks();
        stage=PRE_STOCK;
    }
    if (stage==PRE_STOCK || stage==PRE_FINAL || stage==PRE_FINISH) {
        q->fast_edge=LOAD(p->fire);
        if (stage!=PRE_STOCK && !q->fast_saved) q->fast_saved=fast_ticks();
        if (!q->fast_borrowed || !q->mechanical) {
            if (q->fast_borrowed && !fast_return(q)) return 1;
        } else {
            if (!q->shot && !q->fired) {
                q->held_burst=0; q->callback=q->done_callback;
                q->shot_since=NOW;
                STORE(q->shot,1);
            }
            // Restore the original format and shutter before the stock
            // one-shot request. Do not hand a RAW file to the C20 writer.
            if (q->fast_format && q->shot && !q->fast_submit) {
                if (native_busy()) return 1;
                u32 wanted=q->fast_format-1;
                if (setting(0x502)==3) set(0x502,wanted);
                // The capture side can lag the menu. Never release a
                // JPEG while the user is expecting a NEF.
                if (setting(0x502)!=wanted || (attr(0x181a)&255u)!=wanted) {
                    if (NOW-q->shot_since<2000u) return 1;
                    q->shot=0;
                    q->fired=1;
                }
            }
            mechanical_shot(q);
            if (q->shot || native_busy() || FW(0x10061064,u32,u32)(0x46) ||
                FW(0x10061064,u32,u32)(0x47)) return 1;
            if (stage==PRE_STOCK && q->fired==1 && !q->fast_submit) {
                // No request was accepted. Keep the existing late fallback.
                q->fired=0;
                STORE(p->stage,PRE_RESUME);
                return 0;
            }
            // The SDK drops its callback before the mechanical image has
            // passed MIPU. An empty FILE_SLOT here can mean "not yet".
            // Wait through the original file completion notification.
            if (stage!=PRE_FINAL && q->fast_submit && (WORD(FILE_SLOT) || WORD(FILE_SLOT+4) ||
                LOAD(q->fast_file) || LOAD(q->fast_raw_file) ||
                (!LOAD(q->fast_ack) && NOW-q->shot_since<6000u))) return 1;
            // Z30 C1.20 can save both files but expose only a terminal
            // RAW job here. Allow a separate JPEG callback to arrive.
            // No return while the SDK or either native slot is occupied.
            if (stage!=PRE_FINAL && q->fast_format==1 && LOAD(q->fast_notified)==2 &&
                LOAD(q->fast_ack) && fast_ticks()-LOAD(q->fast_ack)<12000000u) return 1;
            if (!fast_return(q)) return 1;
            q->fast_done=fast_ticks();
        }
        if (stage==PRE_FINISH) {
            u32 next=(!q->mechanical || (q->fast_submit && LOAD(q->fast_ack) &&
                       !LOAD(q->fast_writer))) ? PRE_RESUME:PRE_OFF;
            __atomic_compare_exchange_n(&p->stage,&stage,next,0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
        } else STORE(p->stage,stage==PRE_STOCK ? PRE_RESUME:PRE_OFF);
        return 0;
    }
    if (stage==PRE_OFF) return q->fast_borrowed && !fast_return(q);
    u32 k=keys(), now=NOW, serial=LOAD(q->key_serial);
    if (stage==PRE_WAIT_UP) {
        if (q->fast_borrowed && !fast_return(q)) return 1;
        if (!k) {
            STORE(p->fire,0);
            STORE(p->released,0);
            q->fast_since=0;
            __atomic_compare_exchange_n(&p->stage,&stage,PRE_READY,0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
        }
        return 0;
    }
    if (stage==PRE_READY) {
        if (k!=0x80000000u) { q->fast_since=0; return 0; }
        if (!q->fast_since || q->fast_serial!=serial) {
            q->fast_since=now; q->fast_serial=serial;
            return 1;
        }
        if (now-q->fast_since<SETTLE || too_slow(q) || !focused() || !admitted() ||
            native_busy() || (LOAD(q->dark_at) && now-LOAD(q->dark_at)<DARK_SETTLE) ||
            (eligible_mask(q)&0xffffffu&~(MODE_BITS|(1u<<6))) ||
            keys()!=k || LOAD(q->key_serial)!=serial ||
            !__atomic_compare_exchange_n(&p->stage,&stage,PRE_BORROW,0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))
            return 1;
        q->fast_borrowed=1; q->fired=0; q->stopping=0; q->fast_since=now;
        q->fast_edge=q->fast_offer=q->fast_submit=q->fast_count=q->fast_done=q->fast_saved=0;
        q->fast_file=q->fast_ack=q->fast_skipped=q->fast_writer=0;
        q->fast_raw_file=q->fast_notified=0;
        // Nikon's quality setter 0x1034d3aa uses 0x502 for format,
        // 0x504/503 for JPEG options. Keep the latter unchanged.
        u32 fmt=setting(0x502);
        if (fmt!=3) {
            if ((fmt!=0 && fmt!=1) || !set(0x502,3)) goto cancel;
            q->fast_format=fmt+1;
        }
        if (borrow_mode(q)==REFUSED) goto cancel;
        stage=PRE_BORROW;
    }
    if (stage!=PRE_BORROW) return 0;
    if (k!=0x80000000u || q->fast_serial!=serial || now-q->fast_since>=1000) goto cancel;
    u32 entry=*(volatile u32 *)((char *)q+SDK_ENTRY_OFFSET);
    u32 request[5];
    request[0]=request[1]=request[3]=0; request[2]=request[4]=1;
    if (!(entry&1) || !eligible(q) || !mode_ready() || setting(0x502)!=3 || (attr(0x181a)&255u)!=3 ||
        too_slow(q) || !admitted() || native_busy() || LOAD(q->key_serial)!=serial ||
        keys()!=k || LOAD(q->enabled) ||
        !__atomic_compare_exchange_n(&p->stage,&stage,PRE_REQUEST,0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE))
        return 1;
    u32 rc=((u32 (*)(u32 *,u32))(uintptr_t)entry)(request,q->done_callback);
    if (rc && !native_busy()) {
        stage=PRE_REQUEST;
        __atomic_compare_exchange_n(&p->stage,&stage,PRE_WAIT_UP,0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
    }
    return 0;
cancel:
    STORE(p->stage,PRE_WAIT_UP);
    return 1;
}

// Only the owner task writes Tv. Nikon's 0x500d table at 0x115d6b78
// maps 144/24 (and 140/24 on some scales) to displayed 1/60.
// 0x205 is the dial value. 0x1808 is the separately metered exposure:
// never overwrite that mirror or bypass the final too_slow admission test.
void pc_speed(struct queue *q) {
    if (!q->automatic || LOAD(q->installed)!=2 || LOAD(q->selecting)) return;
    struct fast_pre *p=LOAD(q->fast);
    u32 stage=p ? LOAD(p->stage):0, on=LOAD(q->enabled) || stage;
    if ((!on && !q->tv_applied) || stage>=PRE_REQUEST || LOAD(q->shot) ||
        LOAD(q->watching) || native_busy() || WORD(FILE_SLOT) || WORD(FILE_SLOT+4) ||
        LOAD(q->phase)==LIVE || LOAD(q->phase)==SEALED || LOAD(q->phase)==FAULT) return;
    u32 now=NOW;
    if ((u32)(now-q->tv_check)<48u || keys() || BYTE(0xc18292ac) || attr(0x188c)) return;
    q->tv_check=now;
    // Same normalized exposure mode as 0x103532ec: S and M only.
    u32 mode=FW(0x103346bc,u32,void)();
    if ((mode!=1 && mode!=3) || attr(0x1818)>=2 || setting(0x20e)>=2) return;
    u32 value=setting(0x205);
    if (q->tv_applied) {
        if (mode!=q->tv_mode) return;
        if (value!=q->tv_applied) q->tv_applied=0; // respect a later dial change
        else if (on) return;
        else {
            if (FW(0x10360d8e,u32,u32,u32)(0x205,q->tv_saved) &&
                set(0x205,q->tv_saved)) q->tv_applied=0;
            return;
        }
    }
    if (!on || (int32_t)value>=140 || (int32_t)value < -240) return;
    u32 limit=144;
    if (!FW(0x10360d8e,u32,u32,u32)(0x205,limit)) {
        limit=140;
        if (!FW(0x10360d8e,u32,u32,u32)(0x205,limit)) return;
    }
    if (!LOAD(q->selecting) && set(0x205,limit)) {
        q->tv_saved=value;
        q->tv_mode=mode;
        q->tv_applied=limit;
    }
}

static void owner_task(u32 *task) {
    struct queue *q=(struct queue *)((u8 *)task - offsetof(struct queue,task));
    for (;;) {
        if (LOAD(q->installed)==2 && !q->fast_borrowed && (!q->automatic || LOAD(q->enabled) || LOAD(q->restore) || LOAD(q->shot) ||
            LOAD(q->phase)==LIVE || LOAD(q->phase)==SEALED)) {
            u32 rc=pc_cycle(q);
            STORE(q->last_result,rc);
            STORE(q->cycles,LOAD(q->cycles)+1);
        }
        if (PC_TRACE && LOAD(q->installed)==2 && q->automatic) pc_save(q);
        pc_speed(q);
        u32 wait=pc_fast_tick(q) ? 8u:50u;
        if (q->automatic) {
            u32 phase=LOAD(q->phase), shot=LOAD(q->shot);
            if ((phase==LIVE && LOAD(q->edge)) || shot==1 || shot==2) wait=2;
            else if (phase==LIVE || shot) wait=4;
        }
        FW(0x1021994a,void,u32)(wait);
    }
}
u32 pc_install(struct queue *q,volatile u32 *media,u32 callback) {
    if (!private_space((u32)q,sizeof(*q)) || ((u32)media&3) ||
        !ram((u32)media,4) || !separate((u32)media,4,(u32)q,sizeof(*q)) ||
        !(callback&1) || q->phase!=IDLE) return INVALID;
    if (!take(&q->installed)) return BUSY;
    q->media_source=media; q->done_callback=callback;
    q->config[0]=1; q->config[1]=32; q->config[2]=16384; q->config[3]=0;
    q->config[4]=0x502d4c57; q->config[5]=0x4552; q->config[6]=0;
    // The builder configures the task. It does not start it. Never retry a
    // partially created RTOS object or query its private scheduler record.
    if (FW(0x10219876,u32,u32 *,u32,u32 *)(q->task,(u32)owner_task,q->config) ||
        (int32_t)q->task[0]<=0 || FW(0x10199cd6,u32,u32 *)(q->task)) {
        STORE(q->installed,3);
        return fault(q,IO_ERROR);
    }
    STORE(q->installed,2);
    return OK;
}

// Bind once, without enabling the stock pre-capture queue. The burst
// selector publishes PRE_WAIT_UP only after it owns the idle camera.
u32 pc_fast_bind(struct queue *q,struct fast_pre *p,volatile u32 *media,u32 callback) {
    if (!p || !take(&q->selecting)) return 0;
    int ok=0;
    if (LOAD(q->enabled) || LOAD(q->running) || LOAD(q->watching) || LOAD(q->shot) ||
        LOAD(q->restore) || LOAD(q->phase)==FAULT) goto done;
    if (!LOAD(q->installed)) {
        q->automatic=1;
        if (pc_install(q,media,callback)!=OK) goto done;
    }
    if (LOAD(q->installed)!=2 || !q->automatic || q->media_source!=media ||
        q->done_callback!=callback || (LOAD(q->fast) && LOAD(q->fast)!=p)) goto done;
    STORE(q->fast,p);
    ok=1;
done:
    STORE(q->selecting,0);
    return ok;
}

// Menu selection is volatile. Observation never installs a capture task.
static u32 select_mode(struct queue *q,u32 mode,volatile u32 *media,u32 callback) {
    if (LOAD(q->installed)==1) return BUSY;
    if (!mode) {
        STORE(q->monitor,0);
        pc_trace(q,0);
        return pc_enable(q,0);
    }
    if (mode>3 || LOAD(q->phase)==FAULT) return INVALID;
    if (q->fast_borrowed || (q->fast && LOAD(q->fast->stage))) return BUSY;
    if (LOAD(q->phase)==LIVE || LOAD(q->phase)==SEALED || LOAD(q->running) ||
        native_busy() || WORD(FILE_SLOT) || WORD(FILE_SLOT+4)) return BUSY;
    pc_enable(q,0);
    STORE(q->monitor,0);
    q->samples=0;
    STORE(q->measured,0);
    STORE(q->rejection,0);
    pc_trace(q,PC_TRACE);
    if (mode==1) {
        STORE(q->monitor,1);
        return OK;
    }
    if (!LOAD(q->installed)) {
        q->automatic=1;
        *media=0;
        u32 result=pc_install(q,media,callback);
        if (result!=OK) return result;
    }
    if (!q->automatic || q->media_source!=media || q->done_callback!=callback ||
        LOAD(q->installed)!=2) return INVALID;
    q->limit=mode==3 ? 3:5;
    return pc_enable(q,1);
}
u32 pc_select(struct queue *q,u32 mode,volatile u32 *media,u32 callback) {
    if (!take(&q->selecting)) return BUSY;
    u32 result=select_mode(q,mode,media,callback);
    STORE(q->selecting,0);
    return result;
}
// What still has to finish after a press, also once the row is off. 1 the burst or its files,
// 2 the user's own mechanical shot, 4 release settings not given back yet.
u32 pc_busy(struct queue *q) {
    u32 phase=LOAD(q->phase);
    return (q->fast_borrowed || phase==LIVE || phase==SEALED ? 1u:0u)|(LOAD(q->shot) ? 2u:0u)|(LOAD(q->restore) ? 4u:0u);
}
// Menu row in use: 0 off, 1 measure, 2 five frames, 3 three frames.
u32 pc_row(struct queue *q) {
    return LOAD(q->monitor) ? 1:!LOAD(q->enabled) ? 0:q->limit==3 ? 3:2;
}
u32 pc_status(struct queue *q) {
    if (LOAD(q->phase)==FAULT) return 3;
    if (LOAD(q->monitor)) return 1;
    if (!LOAD(q->enabled)) return 0;
    if (LOAD(q->phase)==LIVE || LOAD(q->phase)==SEALED) return 4;
    // Silent and H+ are borrowed for each press; only the image quality is up to the user.
    if (!quality(q)) return 6;
    if (LOAD(q->rejection)==NO_MEMORY) return 8;
    if (LOAD(q->rejection)) return q->slow ? 10:9;
    return 2;
}
