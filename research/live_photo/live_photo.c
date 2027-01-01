// SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0 AND MIT
// Copyright (c) 2026 Wonder Lantern Z30 contributors
// https://github.com/WonderLantern/wonder-lantern-z30
// Z30 C 1.20 Live Photo. The session order, encoder pacing, exit guards and file layout follow
// the Live Photo feature of wonder-lantern-z5 (C140, MIT, Copyright (c) 2026 Z5 Extensions
// contributors, licenses/Z5-Extensions-MIT.txt), rewritten for the Z30's addresses, encoder
// event codes and PTP file calls. See docs/live-photo.md.
//
// Half-press in photo mode -> memory profile 3 (the movie layout) without leaving photo mode ->
// the 1080p source's frames go through the hardware H.264 encoder into its own ring. Full press
// -> stop feeding at once; the stock shot runs untouched. Then the encoder is stopped and closed,
// profile 3 is left, and LVP_nnnn.JPG = the camera's JPEG + XMP + MP4 + Samsung trailer.
#include <stdint.h>
#include <stddef.h>

typedef uint32_t u32;
typedef uint8_t u8;
#define WORD(p) (*(volatile u32 *)(uintptr_t)(p))
#define BYTE(p) (*(volatile u8 *)(uintptr_t)(p))
#define SHORT(p) (*(volatile uint16_t *)(uintptr_t)(p))
#define FW(a,ret,...) ((ret (*)(__VA_ARGS__))(uintptr_t)((a)|1u))
#define ARM(a,ret,...) ((ret (*)(__VA_ARGS__))(uintptr_t)(a))
#define LOAD(p) __atomic_load_n(&(p), __ATOMIC_ACQUIRE)
#define STORE(p,v) __atomic_store_n(&(p), (v), __ATOMIC_RELEASE)
#define FENCE() __atomic_thread_fence(__ATOMIC_SEQ_CST)
#define NOW WORD(0xc18eb098u)

#define PROFILE BYTE(0xc2664874u)
#define POOL_BASE(id) WORD(0xc2664734u+(id)*4u)
#define P3_HANDLE WORD(0xc18c7558u)
#define PHASE BYTE(0xc18a6811u)      // CaptureService: 9 = live view idle
#define KEEP_P3 BYTE(0xc18a683du)
#define PENDING WORD(0xc18a7028u)    // stock callbacks still outstanding
#define FILE_SLOT 0xc1885fc8u
#define CAPSVC_QUEUE 0xc239c324u
#define CAPSVC_FLAG 0xc239c2f0u
#define ENC 0xc1808868u              // +0 state, +4 event object, +8/+c callbacks
#define ENC_ACK 0xc1d6eaa8u
#define HALF 0x80000000u
#define FULL 0x40000000u

#define ID1D_STRIDE 0x339800u
#define ID1D_BYTES (5u*ID1D_STRIDE)
#define ID2E_BYTES (192u<<20)
#define STAGE 0x900000u
#define STAGE_STRIDE 0x2fe000u
#define STAGE_UV 0x200000u
#define STAGES 9u
// Photo live view reads the full 3:2 sensor and squeezes it into the stock 1920x1080 frame. The
// session's hooks ask for square pixels instead: 102x68 macroblocks, exactly 3:2.
#define SQUARE (1088u<<16|1632u)
#define STOCK (1080u<<16|1920u)
#define GOP 15u
#define CLIP_FRAMES 72u              // 3 s: the source runs at 24 fps on the camera
#define MAX_MS 20000u                // ID2E holds more than this at 40 Mbps: it never wraps
#define JPEG_WAIT_MS 30000u
#define SAVE_GRACE_MS 40000u          // covers the JPEG wait and the normal card write
#define MIN_FRAMES 10u
#define AUS 256u
#define IO 0x40000u
#define NALS 1024u
#define HEAD 1024u                    // start of the stream: the only copy of the SPS and PPS
#define TRACE_ENTRIES 512u
#define MAGIC 0x3150564cu

enum mode { OFF, PROBE, LIVE };
enum step { IDLE, ENTERING, RECORDING, STOPPING, LEAVING, WAIT_JPEG, SAVING };
// The menu row's texts (features/research/live_photo_ui.py STATUS) follow this order.
enum result { R_NONE, R_SAVED, R_PROBE_OK, R_NO_FRAMES, R_NOT_READY, R_LOW_MEMORY, R_ENTER,
              R_ENCODER, R_TOO_SHORT, R_NO_JPEG, R_CLIP, R_WRITE, R_LONG };
enum p3 { P3_OK=1, P3_REFUSED, P3_PARTIAL, P3_RETRY, P3_MOVIE, P3_QUEUE, P3_TIMEOUT };
enum trace_type { T_SESSION=1, T_REFUSED, T_P3, T_POOLS, T_PROBE, T_SLOT, T_STOP, T_CLIP, T_SAVED,
                  T_RESULT, T_FAULT, T_FEED, T_FILE, T_EVENT, T_SHAPE, T_JPEG, T_SAVE, T_POWER };

struct part { u32 addr, bytes; };
struct nal { u32 at, len; };
struct sample { u32 first, count, bytes, idr; };
struct live {
    // Filled by the builder (features/research/live_photo.py CONFIG).
    u32 callback, probe_path;
    struct part xmp[5];
    // Persistent.
    u32 magic, mode, installed, step, result, hold, owned, sessions, saved, fps10;
    u32 task[8], config[7];
    u32 held, held_since, latched, retry_at, retries;
    // Profile requests: the closure answers for the generation it was sent with.
    u32 gen, p3_done, p3_running, p3_rc;
    // Hooks.
    u32 armed, watch, photo_id, other_id;
    u32 square, stopping;            // encoder hooks: 1632x1088, short stop timer
    // Per session (cleared from here).
    u32 wr, prev[4], ring[16], pub[16], calls;
    struct shape { u32 size, pitch, uv; } was[4], shape[16], frame;   // size: height << 16 | width
    u32 id1d, id2e, id34, rd, first;
    u32 returned, stopped, error, batches, au_count, ack_head, ack_tail, acks[16];
    struct part head;                // first access unit
    struct part au[AUS], src[AUS];   // src: {source index, publication time}
    u32 fed, real, stage, last, kick_at, kicks, copy_errors, rate;
    u32 clip_raw, clip, clip_lo, clip_first, clip_count, clip_head;
    u32 key_us;
    u32 trace_head[4], trace[TRACE_ENTRIES*8];
    // Kept after the trace so existing readers can still find it by signature.
    u32 writer_id, save_started, full_seen, power_waited;
    u32 selecting;
};
_Static_assert(sizeof(struct live) <= 24576, "live photo state allocation");

static void sleep(u32 ms) { FW(0x1021994au,void,u32)(ms); }
static u32 attr(u32 key) { return FW(0x10188776u,u32,u32)(key); }
static u32 keys(void) { return WORD(FW(0x101e389cu,u32,void)()+4)&(HALF|FULL); }
static void zero(void *p,u32 n) { FW(0x10199c40u,void,void *,u32)(p,n); }
static void copy(void *d,const void *s,u32 n) { if (n) ARM(0x10199cf0u,void,void *,const void *,u32)(d,s,n); }
static void clean(const void *p,u32 n) { FW(0x10204b0cu,void,const void *,u32)(p,n); }
static void invalidate(const void *p,u32 n) { FW(0x10204b7cu,void,const void *,u32)(p,n); }
static u32 heap(u32 n) { return FW(0x10211f4cu,u32,u32,u32)(n,0); }
static void release(u32 p) { if (p) FW(0x10211f5eu,void,u32)(p); }
static u32 dma(u32 d,u32 s,u32 n) { return FW(0x101e2772u,u32,u32,u32,u32)(d,s,n); }
static int ram(u32 p) { return p>=0xc0000000u && p<0xe0000000u && !(p&3); }
static u32 div(u32 a,u32 b) {
    u32 q=0,bit=1;
    if (!b) return 0;
    while (b<a && !(b&0x80000000u)) { b<<=1; bit<<=1; }
    for (;bit;bit>>=1,b>>=1) if (a>=b) { a-=b; q|=bit; }
    return q;
}

// Read over USB with ReadMemory. Entries: {seq, type, ms, a, b, c, d, e}.
static void trace(struct live *s,u32 type,u32 a,u32 b,u32 c,u32 d,u32 e) {
    u32 n=__atomic_fetch_add(&s->trace_head[1],1,__ATOMIC_ACQ_REL);
    u32 *x=s->trace+(n&(TRACE_ENTRIES-1))*8;
    STORE(x[0],0);
    x[1]=type; x[2]=NOW; x[3]=a; x[4]=b; x[5]=c; x[6]=d; x[7]=e;
    STORE(x[0],n+1);
}

// ---- Hook handlers: every one returns at once unless a session armed it. ----

// 0x100edf18(3, descriptors, count): the 1080p source's current write queue. A slot that was in
// the previous list and is not in this one has been written completely.
void lp_frames(struct live *s,u32 kind,u32 list,int count) {
    if (kind!=3 || !LOAD(s->armed) || count<=0 || !ram(list)) return;
    u32 lo=s->id1d ? s->id1d : POOL_BASE(0x1d), now[4];
    struct shape is[4];
    now[0]=now[1]=now[2]=now[3]=0;
    if (count>4) count=4;
    for (int i=0;i<count;i++) {
        u32 d=list+(u32)i*0x68, a=WORD(d+0x2c);
        if (!lo || a-lo>=ID1D_BYTES) continue;
        now[i]=a;
        is[i].size=(u32)SHORT(d+0x24)<<16|SHORT(d+0x22);
        is[i].pitch=SHORT(d+0x1a); is[i].uv=WORD(d+0x30)-a;
    }
    for (u32 i=0;i<4;i++) {
        u32 a=s->prev[i], seen=!a;
        for (u32 j=0;j<i;j++) seen|=a==s->prev[j];
        for (u32 j=0;j<4;j++) seen|=a==now[j];
        if (seen) continue;
        u32 n=s->wr;
        s->ring[n&15]=a; s->pub[n&15]=NOW; s->shape[n&15]=s->was[i];
        STORE(s->wr,n+1);
    }
    for (u32 i=0;i<4;i++) { s->prev[i]=now[i]; if (now[i]) s->was[i]=is[i]; }
    s->calls++;
}
// CaptureService's later file notification is also a fallback for writer paths we do not observe.
void lp_photo(struct live *s,u32 request) {
    if (!LOAD(s->watch) || !ram(request)) return;
    u32 id=WORD(request+0xb0);
    if (!id) return;
    if (id&15) {
        if (!LOAD(s->other_id)) trace(s,T_JPEG,2,id,0,0,0);
        STORE(s->other_id,id);
    } else if (!LOAD(s->photo_id)) {
        trace(s,T_JPEG,2,id,0,0,0);
        STORE(s->photo_id,id);
    }
}

// Local JPEG writer: 0x1033df28 has returned from writing and finalizing the original file.
// Its result and the descriptor's own ID distinguish a successful JPEG from RAW or an error.
void lp_jpeg_written(struct live *s,u32 id,u32 result) {
    if (!LOAD(s->watch) || !id || (id&15) || LOAD(s->writer_id)) return;
    trace(s,T_JPEG,1,id,result,0,0);
    if (!result) STORE(s->writer_id,id);
}

// Called only by the stock power-down readiness check. Return quickly so its own retry
// timer, CaptureService and the filesystem worker can continue. The clock bounds even a
// stuck encoder or file call, and a half-press without a shot must not delay power-down.
u32 lp_power_wait(struct live *s) {
    u32 start=LOAD(s->save_started);
    if (!start || !LOAD(s->watch) || (NOW|1u)-start>=SAVE_GRACE_MS) return 0;
    if (!LOAD(s->full_seen) && !LOAD(s->writer_id) && !LOAD(s->photo_id) && !LOAD(s->other_id)) return 0;
    if (!__atomic_exchange_n(&s->power_waited,1,__ATOMIC_ACQ_REL))
        trace(s,T_POWER,1,LOAD(s->step),(NOW|1u)-start,0,0);
    return 1;
}
// Encoder callback, in the codec task: log and queue only.
void lp_encoder(struct live *s,u32 event,u32 arg) {
    if (event==0x420b0002u) __atomic_fetch_add(&s->returned,1,__ATOMIC_ACQ_REL);
    else if (event==0x420b0003u && ram(arg)) {
        u32 n=WORD(arg+0x3c8), at=s->au_count, head=s->ack_head;
        if (n>60) { n=0; STORE(s->error,1); }
        for (u32 i=0;i<n;i++) {
            u32 p=arg+8+i*16;
            s->au[(at+i)&(AUS-1)].addr=WORD(p);
            // A split access unit means the ring wrapped: this clip cannot use it.
            s->au[(at+i)&(AUS-1)].bytes=WORD(p+12) ? 0:WORD(p+4);
        }
        if (!at && n) s->head=s->au[0];
        STORE(s->au_count,at+n);
        if (head-LOAD(s->ack_tail)<16) { s->acks[head&15]=WORD(arg+4); STORE(s->ack_head,head+1); }
        else STORE(s->error,2);
        s->batches++;
        trace(s,T_EVENT,3,n,s->fed,s->returned,BYTE(ENC));
    } else if (event==0x420b0001u) {
        trace(s,T_EVENT,1,s->au_count,s->fed,s->returned,BYTE(ENC));
        STORE(s->stopped,1);
    }
    else if (event==0x420b0081u || event==0x420b0082u) STORE(s->error,event);
}

// ---- Memory profile, changed only inside the CaptureService task. ----

static int left(void) { return PROFILE==2 && !POOL_BASE(0x2e) && !POOL_BASE(0x34) && !P3_HANDLE; }
static u32 enter(void) {
    if (PROFILE!=2 || KEEP_P3 || PHASE!=9) return P3_REFUSED;
    u32 req[8];
    for (u32 i=0;i<8;i++) ((volatile u32 *)req)[i]=0;
    FW(0x101521a6u,void,u32,u32,u32 *)(3,0,req);
    if (!FW(0x10141602u,u32,u32 *)(req)) return P3_REFUSED;
    u32 ok=FW(0x1014166eu,u32,u32 *)(req);
    if (!ok || PROFILE!=3 || !POOL_BASE(0x1d) || !POOL_BASE(0x2e) || !POOL_BASE(0x34) || !P3_HANDLE)
        return P3_PARTIAL;
    KEEP_P3=3;
    return P3_OK;
}
static u32 leave(void) {
    if (PROFILE==2) { KEEP_P3=0; return left() ? P3_OK:P3_RETRY; }
    // The dial moved to movie: profile 3 is the stock state there, so it is no longer ours.
    if (PROFILE!=3) { KEEP_P3=0; return P3_MOVIE; }                      // e.g. playback took over
    if (attr(0x188c)) return P3_MOVIE;
    if (PHASE!=9) return P3_RETRY;
    FW(0x101642bcu,void,void)();
    if (PROFILE!=2) return P3_RETRY;
    KEEP_P3=0;
    return left() ? P3_OK:P3_RETRY;
}
void lp_closure(u32 *slot) {
    struct live *s=(struct live *)slot[4];
    STORE(s->p3_running,1);
    FENCE();
    if (LOAD(s->gen)==slot[3]) {
        s->p3_rc=slot[2] ? leave():enter();
        STORE(s->p3_done,slot[3]);
    }
    FENCE();
    STORE(s->p3_running,0);
}
static u32 profile(struct live *s,u32 out) {
    u32 item[23], gen=s->gen+1, rc=P3_TIMEOUT;
    zero(item,sizeof(item));
    item[0]=(u32)lp_closure|1; item[2]=out; item[3]=gen; item[4]=(u32)s;
    STORE(s->gen,gen);
    if (!FW(0x1006e3e8u,u32,u32,u32 *,u32)(CAPSVC_QUEUE,item,sizeof(item))) rc=P3_QUEUE;
    else {
        FW(0x10199cdcu,void,u32,u32)(CAPSVC_FLAG,1);
        for (u32 i=0;i<300 && LOAD(s->p3_done)!=gen;i++) sleep(10);
        if (LOAD(s->p3_done)!=gen) {
            // Void the request first, then make sure it is not being carried out right now.
            STORE(s->gen,gen+1);
            FENCE();
            while (LOAD(s->p3_running)) sleep(10);
        }
        if (LOAD(s->p3_done)==gen) rc=s->p3_rc;
    }
    trace(s,T_P3,out,rc,PROFILE|PHASE<<8|KEEP_P3<<16,POOL_BASE(0x2e),POOL_BASE(0x34));
    return rc;
}
static int settle(void) {
    u32 quiet=0, start=NOW;
    while (quiet<30 && PROFILE==3 && NOW-start<1500) {
        sleep(10);
        quiet=PHASE==9 ? quiet+1:0;
    }
    return PROFILE!=3 || quiet==30;
}
static int try_leave(struct live *s) {
    u32 rc=profile(s,1);
    if (rc!=P3_OK && rc!=P3_MOVIE) return 0;
    STORE(s->owned,0);
    s->retries=0;
    return 1;
}
// Profile 3 stays owned when this fails; the worker keeps trying between sessions.
static void leave_profile(struct live *s) {
    STORE(s->step,LEAVING);
    for (u32 i=0;i<10 && settle();i++) {
        if (try_leave(s)) return;
        // The encoder is closed and the clip is already in the heap. Save it before
        // retrying a profile change that the stock shutdown sequence may be delaying.
        if (s->clip_raw && LOAD(s->power_waited)) break;
        sleep(300);
    }
    s->retry_at=NOW;
    trace(s,T_FAULT,2,PROFILE,PHASE,0,0);
}

// ---- Encoder. ----

static void drain(struct live *s) {
    while (s->ack_tail!=LOAD(s->ack_head)) {
        u32 value=s->acks[s->ack_tail&15];
        STORE(s->ack_tail,s->ack_tail+1);
        if (value) FW(0x102bbef4u,void,u32)(value);
    }
}
static void kick(struct live *s,u32 gap) {
    if (NOW-s->kick_at<gap) return;
    s->kick_at=NOW;
    s->kicks+=FW(0x102bbeecu,u32,void)();
    drain(s);
}
static int feed(struct live *s,u32 from,u32 uv,u32 index,u32 when) {
    u32 to=s->id34+STAGE+s->stage*STAGE_STRIDE, f[5];
    u32 y=s->frame.pitch*(s->frame.size>>16);
    if (dma(to,from,y) || dma(to+STAGE_UV,from+uv,y/2)) { s->copy_errors++; return 0; }
    f[0]=s->frame.size; f[1]=to; f[2]=s->frame.pitch; f[3]=to+STAGE_UV; f[4]=s->frame.pitch;
    if (!FW(0x102bbef0u,u32,u32 *)(f)) return 0;
    s->src[s->fed&(AUS-1)].addr=index; s->src[s->fed&(AUS-1)].bytes=when;
    s->stage=s->stage==STAGES-1 ? 0:s->stage+1;
    s->last=to;
    s->fed++;
    return 1;
}
// The next complete frame that the ISP will not overwrite during the copy (pacing from Z5 S91/S98).
static int next(struct live *s,u32 *addr,u32 *index,u32 *when) {
    u32 wr=LOAD(s->wr), n=wr-s->rd;
    if (!n) return 0;
    u32 age=NOW-s->pub[(wr-1)&15];
    if (n<3 && !(n==2 && age>=9) && age<42) return 0;
    if (n>2) s->rd=wr-2;
    *index=s->rd; *addr=s->ring[s->rd&15]; *when=s->pub[s->rd&15];
    struct shape *q=&s->shape[s->rd&15];
    s->rd++;
    // Slots queued before the switch belong to another memory layout.
    return *addr-s->id1d<ID1D_BYTES && q->size==s->frame.size && q->pitch==s->frame.pitch && q->uv==s->frame.uv;
}
// The layout comes from the first finished frame's own descriptor, not from the hook's request.
static int layout(struct live *s) {
    u32 t=NOW;
    while (!LOAD(s->wr) && NOW-t<600 && (keys()&(HALF|FULL))==HALF && PHASE==9) sleep(5);
    if (!LOAD(s->wr)) return 0;
    struct shape *f=&s->frame;
    *f=s->shape[(s->wr-1)&15];
    trace(s,T_SHAPE,f->size,f->pitch,f->uv,NOW-t,0);
    u32 y=f->pitch*(f->size>>16);
    return (f->size==SQUARE || f->size==STOCK) && f->pitch>=(f->size&0xffff) && f->pitch<=1920 && !(f->pitch&63) &&
           y<=f->uv && f->uv<ID1D_STRIDE && f->uv+y/2<=ID1D_STRIDE && y<=STAGE_UV && STAGE_UV+y/2<=STAGE_STRIDE;
}
static int encoder_open(struct live *s) {
    u32 cfg[5], mem[8];
    FW(0x105159c0u,void,void)();
    FW(0x102bbed8u,void,u32,u32)(s->callback,s->callback);
    cfg[0]=0x00010201; cfg[1]=GOP; cfg[2]=s->rate*1000000u; cfg[3]=s->rate*800000u; cfg[4]=0;
    mem[0]=s->id2e; mem[1]=ID2E_BYTES;
    mem[2]=s->id34; mem[3]=0x2fd000;
    mem[4]=s->id34+0x2fd000; mem[5]=0x5fa000;
    mem[6]=s->id34+0x8f7000; mem[7]=0x8000;
    FW(0x102bbedcu,void,u32 *,u32 *)(cfg,mem);
    sleep(60);
    return BYTE(ENC)!=0;
}
static void fault(struct live *s,u32 what) {
    if (s->hold) return;
    STORE(s->hold,1);
    trace(s,T_FAULT,what,BYTE(ENC),s->fed,s->returned,s->error);
}
// The stock worker confirms a close below state 6 WITHOUT cleaning up, so close only after the
// stop is confirmed; until then the buffers and profile 3 must stay (Z5 C140 guard).
static void encoder_close(struct live *s,u32 old0,u32 old1) {
    u32 t=NOW, tries=0;
    trace(s,T_EVENT,0,s->au_count,s->fed,LOAD(s->returned),BYTE(ENC));
    STORE(s->stopping,1);
    FW(0x102bbee0u,void,void)();
    while (!LOAD(s->stopped) && BYTE(ENC)<6) {
        drain(s);
        if (NOW-t>5000) fault(s,1);
        if (!s->hold) { kick(s,35); sleep(5); }
        else { if (tries++<200) kick(s,35); sleep(50); }
    }
    drain(s);
    trace(s,T_STOP,s->fed,s->real,s->au_count,s->copy_errors<<16|s->batches,NOW-t);
    t=NOW;
    FW(0x10199cdcu,void,u32,u32)(WORD(ENC+4),4);
    while (!FW(0x10199e4eu,u32,u32,u32,u32 *,u32)(ENC_ACK,4,0,100)) if (NOW-t>3000) fault(s,3);
    FW(0x10199e0au,void,u32,u32)(ENC_ACK,4);
    FW(0x102bbed8u,void,u32,u32)(old0,old1);
    FW(0x10515a3eu,void,void)();
    STORE(s->stopping,0);
    STORE(s->hold,0);
}
// Rate from the largest free heap block: the clip is copied there before profile 3 is left.
static u32 pick_rate(void) {
    for (u32 mib=15;mib>=5;mib--) {
        u32 p=heap(mib<<20);
        if (!p) continue;
        release(p);
        u32 rate=mib*2;                     // about 3.5 s at 1.15 times the average rate
        return rate>28 ? 28:rate<12 ? 12:rate;
    }
    return 0;
}

// Keep the last CLIP_FRAMES real frames, from an IDR; fewer if the heap cannot hold them.
static int gather(struct live *s) {
    u32 end=s->au_count<s->real ? s->au_count:s->real, from=0;
    if (s->head.bytes<HEAD || (s->head.addr&63) || s->head.addr-s->id2e>=ID2E_BYTES) return 0;
    if (end>CLIP_FRAMES) from=div(end-CLIP_FRAMES,GOP)*GOP;
    for (;from+MIN_FRAMES<=end;from+=GOP) {
        struct part *a=&s->au[from&(AUS-1)], *z=&s->au[(end-1)&(AUS-1)];
        u32 lo=a->addr&~63u, at=lo;
        for (u32 i=from;i<end;i++) {
            struct part *p=&s->au[i&(AUS-1)];
            if (!p->bytes || p->addr<at || p->addr-s->id2e>=ID2E_BYTES || p->bytes>ID2E_BYTES) return 0;
            at=p->addr+p->bytes;
        }
        u32 span=(z->addr+z->bytes-lo+63)&~63u;
        if (span>(24u<<20)) return 0;
        u32 raw=heap(span+HEAD+128);
        if (!raw) continue;
        s->clip_raw=raw; s->clip=(raw+63)&~63u;
        invalidate((void *)s->clip,span+HEAD);
        if (dma(s->clip+span,s->head.addr,HEAD)) { release(raw); s->clip_raw=0; return 0; }
        for (u32 o=0;o<span;o+=0x100000) {
            u32 n=span-o>0x100000 ? 0x100000:span-o;
            if (dma(s->clip+o,lo+o,n)) { release(raw); s->clip_raw=0; return 0; }
        }
        invalidate((void *)s->clip,span+HEAD);
        s->clip_head=s->clip+span;
        s->clip_lo=lo; s->clip_first=from; s->clip_count=end-from;
        trace(s,T_CLIP,from,end-from,span,s->rate,0);
        return 1;
    }
    return 0;
}

// ---- LVP file. ----

struct out { u8 *b; u32 n, fd, ok; };
static void flush(struct out *o) {
    u32 done=0;
    if (!o->n || !o->ok) return;
    clean(o->b,o->n);
    if (FW(0x102c8a6au,u32,u32,void *,u32,u32 *)(o->fd,o->b,o->n,&done) || done!=o->n) o->ok=0;
    o->n=0;
}
static void put(struct out *o,const void *p,u32 n) {
    const u8 *s=p;
    while (n && o->ok) {
        u32 k=IO-o->n<n ? IO-o->n:n;
        copy(o->b+o->n,s,k);
        o->n+=k; s+=k; n-=k;
        if (o->n==IO) flush(o);
    }
}
static void be(u8 *p,u32 v,u32 n) { while (n--) { p[n]=(u8)v; v>>=8; } }
static void le(u8 *p,u32 v,u32 n) { for (u32 i=0;i<n;i++) { p[i]=(u8)v; v>>=8; } }
struct in { u8 *b; u32 fd, at, n; };
// N readable bytes at file offset OFF, or fewer at the end of the file.
static u8 *view(struct in *f,u32 off,u32 want,u32 *have) {
    if (off<f->at || off+want>f->at+f->n) {
        u32 at=off&~0x7fffu, got=0;
        f->at=at; f->n=0;
        FW(0x102c8a98u,u32,u32,u32,u32,u32 *)(f->fd,at,0,&got);
        got=0;
        invalidate(f->b,IO);
        FW(0x102c8a3au,u32,u32,void *,u32,u32 *)(f->fd,f->b,IO,&got);
        invalidate(f->b,IO);
        f->n=got<=IO ? got:0;
    }
    *have=off<f->at+f->n ? f->at+f->n-off:0;
    return f->b+(off-f->at);
}
static u32 get(const u8 *p,u32 n,u32 big) {
    u32 v=0;
    for (u32 i=0;i<n;i++) v|=(u32)p[i]<<(big ? 8*(n-1-i):8*i);
    return v;
}
// EXIF segment: orientation, and the comment OPPO phones look for. The comment is written only
// over an empty UserComment, so text the user entered survives in the copy too.
static u32 exif(u8 *seg,u32 len) {
    u8 *t=seg+10;
    if (len<32) return 1;
    u32 n=len-10, big=t[0]=='M', turn=1, ifd=get(t+4,4,big), sub=0;
    for (u32 pass=0;pass<2;pass++) {
        if (ifd>n || n-ifd<2) break;
        u32 count=get(t+ifd,2,big);
        for (u32 i=0;i<count && i<96;i++) {
            u32 e=ifd+2+i*12;
            if (e+12>n) break;
            u32 tag=get(t+e,2,big);
            if (!pass && tag==0x112) turn=get(t+e+8,2,big);
            if (!pass && tag==0x8769) sub=get(t+e+8,4,big);
            if (pass && tag==0x9286) {
                u32 size=get(t+e+4,4,big), at=get(t+e+8,4,big), blank=1;
                if (size<21 || at>n || size>n-at) break;
                for (u32 k=8;k<size;k++) blank&=!t[at+k] || t[at+k]==' ';
                if (!blank) break;
                if (big) be(t+e+4,21,4); else le(t+e+4,21,4);
                be(t+at,0x41534349,4); be(t+at+4,0x49000000,4);          // "ASCII\0\0\0"
                be(t+at+8,0x6f706c75,4); be(t+at+12,0x735f3833,4);       // "oplus_83"
                be(t+at+16,0x38383630,4); t[at+20]='8';                  // "88608"
            }
        }
        if (!sub) break;
        ifd=sub;
    }
    return turn;
}

struct box { u8 *b; u32 n, cap; };
static void w(struct box *o,u32 v,u32 n) { if (o->n+n<=o->cap) be(o->b+o->n,v,n); o->n+=n; }
static void w0(struct box *o,u32 n) { while (n--) w(o,0,1); }
static void bytes(struct box *o,const u8 *p,u32 n) { while (n--) w(o,*p++,1); }
static u32 open(struct box *o,u32 tag) { u32 at=o->n; w(o,0,4); w(o,tag,4); return at; }
static void close(struct box *o,u32 at) { if (o->n<=o->cap) be(o->b+at,o->n-at,4); }
static void matrix(struct box *o,u32 turn) {
    u32 one=0x10000, minus=0xffff0000;
    w(o,turn==3 ? minus:turn==6 || turn==8 ? 0:one,4); w(o,turn==6 ? one:turn==8 ? minus:0,4); w0(o,4);
    w(o,turn==6 ? minus:turn==8 ? one:0,4); w(o,turn==3 ? minus:turn==6 || turn==8 ? 0:one,4); w0(o,4);
    w0(o,8); w(o,0x40000000,4);
}
struct movie { struct nal *nal, sps, pps; struct sample *sample; u32 count, payload; };
// The Annex-B NAL unit at or after *AT, without trailing zeros. *AT moves to the next start code.
static int nal(const u8 *b,u32 n,u32 *next_at,struct nal *unit) {
    u32 at=*next_at;
    while (at+3<=n && !(b[at]==0 && b[at+1]==0 && b[at+2]==1)) at++;
    if (at+3>=n) return 0;
    u32 from=at+3, to=from;
    while (to+3<=n && !(b[to]==0 && b[to+1]==0 && b[to+2]<=1)) to++;
    u32 end=to+3<=n ? to:n;
    *next_at=end;
    while (end>from && !b[end-1]) end--;
    unit->at=(u32)b+from; unit->len=end-from;
    return 1;
}
// Access units -> samples of length-prefixed NAL units. The encoder writes the SPS and PPS once,
// before the first frame, so a clip cut later takes them from the saved start of the stream.
static int parse(struct live *s,struct movie *m) {
    u32 used=0, at=0;
    struct nal unit;
    while (nal((const u8 *)s->clip_head,HEAD,&at,&unit) && at<HEAD) {
        u32 type=unit.len ? *(const u8 *)unit.at&31:0;
        if (type==7) m->sps=unit;
        else if (type==8) m->pps=unit;
    }
    for (u32 i=0;i<s->clip_count;i++) {
        struct part *p=&s->au[(s->clip_first+i)&(AUS-1)];
        const u8 *b=(const u8 *)(s->clip+p->addr-s->clip_lo);
        struct sample *q=&m->sample[i];
        q->first=used; q->count=0; q->bytes=0; q->idr=0;
        at=0;
        while (nal(b,p->bytes,&at,&unit)) {
            u32 type=unit.len ? *(const u8 *)unit.at&31:0;
            if (type!=1 && type!=5) continue;
            if (used==NALS) return 0;
            m->nal[used++]=unit;
            q->count++; q->bytes+=4+unit.len; q->idr|=type==5;
        }
        if (!q->count || (!i && !q->idr)) return 0;
        m->payload+=q->bytes;
    }
    m->count=s->clip_count;
    return m->sps.len>=8 && m->sps.len<=64 && m->pps.len && m->pps.len<=32;
}
#define TAG(a,b,c,d) ((u32)(a)<<24|(u32)(b)<<16|(u32)(c)<<8|(u32)(d))
static u32 length(struct live *s,u32 i,u32 base) {
    if (i+1>=s->clip_count) return base;
    u32 at=s->clip_first+i, n=s->src[(at+1)&(AUS-1)].addr-s->src[at&(AUS-1)].addr;
    return (n>=1 && n<=15 ? n:1)*base;
}
static void moov(struct live *s,struct movie *m,struct box *o,u32 turn) {
    // 30000 units a second; the frame period comes from the source's own publication times.
    struct part *a=&s->src[s->clip_first&(AUS-1)], *z=&s->src[(s->clip_first+m->count-1)&(AUS-1)];
    u32 base=div((z->bytes-a->bytes)*30u,z->addr-a->addr), total=0;
    if (base<480 || base>1300 || (base>980 && base<1022)) base=1001;
    for (u32 i=0;i<m->count;i++) { s->key_us=div(total*100u,3); total+=length(s,i,base); }
    const u8 *sps=(const u8 *)m->sps.at;
    u32 mv=open(o,TAG('m','o','o','v')), t, tr, md, mi, st, sd, av;
    t=open(o,TAG('m','v','h','d')); w0(o,12); w(o,30000,4); w(o,total,4); w(o,0x10000,4); w(o,0x100,2);
    w0(o,10); matrix(o,1); w0(o,24); w(o,2,4); close(o,t);
    tr=open(o,TAG('t','r','a','k'));
    t=open(o,TAG('t','k','h','d')); w(o,7,4); w0(o,8); w(o,1,4); w0(o,4); w(o,total,4); w0(o,16);
    u32 wide=s->frame.size&0xffff, high=s->frame.size>>16;
    matrix(o,turn); w(o,wide<<16,4); w(o,high<<16,4); close(o,t);
    md=open(o,TAG('m','d','i','a'));
    t=open(o,TAG('m','d','h','d')); w0(o,12); w(o,30000,4); w(o,total,4); w(o,0x55c4,2); w0(o,2); close(o,t);
    t=open(o,TAG('h','d','l','r')); w0(o,8); w(o,TAG('v','i','d','e'),4); w0(o,13); close(o,t);
    mi=open(o,TAG('m','i','n','f'));
    t=open(o,TAG('v','m','h','d')); w(o,1,4); w0(o,8); close(o,t);
    t=open(o,TAG('d','i','n','f')); av=open(o,TAG('d','r','e','f')); w0(o,4); w(o,1,4);
    sd=open(o,TAG('u','r','l',' ')); w(o,1,4); close(o,sd); close(o,av); close(o,t);
    st=open(o,TAG('s','t','b','l'));
    sd=open(o,TAG('s','t','s','d')); w0(o,4); w(o,1,4);
    av=open(o,TAG('a','v','c','1')); w0(o,6); w(o,1,2); w0(o,16); w(o,wide,2); w(o,high,2);
    w(o,0x480000,4); w(o,0x480000,4); w0(o,4); w(o,1,2); w0(o,32); w(o,24,2); w(o,0xffff,2);
    t=open(o,TAG('a','v','c','C')); w(o,1,1); bytes(o,sps+1,3); w(o,0xffe1,2);
    w(o,m->sps.len,2); bytes(o,sps,m->sps.len); w(o,1,1);
    w(o,m->pps.len,2); bytes(o,(const u8 *)m->pps.at,m->pps.len);
    if (sps[1]>=100) w(o,0xfdf8f800,4);                                  // 4:2:0, 8 bit
    close(o,t); close(o,av); close(o,sd);
    t=open(o,TAG('s','t','t','s')); w0(o,4); w(o,m->count,4);
    for (u32 i=0;i<m->count;i++) { w(o,1,4); w(o,length(s,i,base),4); }
    close(o,t);
    u32 idr=0;
    for (u32 i=0;i<m->count;i++) idr+=m->sample[i].idr;
    t=open(o,TAG('s','t','s','s')); w0(o,4); w(o,idr,4);
    for (u32 i=0;i<m->count;i++) if (m->sample[i].idr) w(o,i+1,4);
    close(o,t);
    t=open(o,TAG('s','t','s','c')); w0(o,4); w(o,1,4); w(o,1,4); w(o,m->count,4); w(o,1,4); close(o,t);
    t=open(o,TAG('s','t','s','z')); w0(o,8); w(o,m->count,4);
    for (u32 i=0;i<m->count;i++) w(o,m->sample[i].bytes,4);
    close(o,t);
    t=open(o,TAG('s','t','c','o')); w0(o,4); w(o,1,4); w(o,40,4); close(o,t);
    close(o,st); close(o,mi); close(o,md); close(o,tr); close(o,mv);
}
static u32 decimal(u8 *p,u32 v) {
    u8 d[10];
    u32 n=0;
    do { u32 q=div(v,10); d[n++]=(u8)('0'+v-q*10); v=q; } while (v);
    for (u32 i=0;i<n;i++) p[i]=d[n-1-i];
    return n;
}
static u32 xmp(struct live *s,u8 *b,u32 mp4) {
    u32 n=4, value[4]={ s->key_us, s->key_us, mp4, mp4+32 };
    be(b,0xffe10000,4);
    for (u32 i=0;i<5;i++) {
        copy(b+n,(void *)s->xmp[i].addr,s->xmp[i].bytes);
        n+=s->xmp[i].bytes;
        if (i<4) n+=decimal(b+n,value[i]);
    }
    be(b+2,n-2,2);
    return n;
}
static int photo_path(u32 id,char *path) {
    u32 file=FW(0x10461e40u,u32,u32)(id), at=0, name=0;
    if (!ram(file)) return 0;
    const char *p=FW(0x104621a2u,const char *,u32)(file);
    if (p) {
        for (;at<47 && p[at];at++) { path[at]=p[at]; if (p[at]=='\\') name=at+1; }
        path[at]=0;
    }
    FW(0x10461b20u,void,u32)(file);
    // "A:\DCIM\100NZ_30\DSC_0001.JPG": an 8.3 name with four digits.
    if (!name || at!=name+12 || path[name+8]!='.' ||
        path[name+9]!='J' || path[name+10]!='P' || path[name+11]!='G') return 0;
    for (u32 i=4;i<8;i++) if (path[name+i]<'0' || path[name+i]>'9') return 0;
    return (int)name;
}
static u32 file_open(const char *path,u32 flags) { return FW(0x102c89c4u,u32,const char *,u32,u32)(path,flags,0x20); }
static u32 file_close(u32 fd) { return FW(0x102c89eeu,u32,u32)(fd); }
static void file_delete(const char *path) { FW(0x10338460u,u32,const char *)(path); }

static int file_exists(const char *path) {
    u32 fd=file_open(path,0);
    if ((int)fd<0) return 0;
    file_close(fd);
    return 1;
}

u32 lp_merge(struct live *s,u32 id) {
    char path[48], name[48], temp[48];
    u32 at=(u32)photo_path(id,path), fd=~0u, rc=R_WRITE;
    trace(s,T_SAVE,3,id,at,0,0);
    if (!at) return R_NO_JPEG;
    u32 raw=heap(2*IO+0x10000+64);
    if (!raw) return R_LOW_MEMORY;
    u8 *base=(u8 *)((raw+63)&~63u), *work=base+2*IO;
    struct in f={ base, 0, 0, 0 };
    struct out o={ base+IO, 0, 0, 1 };
    struct movie m={ (struct nal *)work, {0,0}, {0,0}, (struct sample *)(work+NALS*8), 0, 0 };
    struct box b={ work+NALS*8+AUS*16, 0, 0x4000 };
    u8 *text=b.b+0x4000, tail[32], h[40];
    if (!parse(s,&m)) { release(raw); return R_CLIP; }
    for (u32 i=0;i<50 && (int)fd<0;i++) { fd=file_open(path,0); if ((int)fd<0) sleep(100); }
    trace(s,T_SAVE,4,id,(int)fd>=0,0,0);
    if ((int)fd<0) { release(raw); return R_NO_JPEG; }
    f.fd=fd;
    // Pass 1: the segments before the scan. Only the orientation is needed yet.
    u32 off=2, n, turn=1, scan=0;
    u8 *p=view(&f,0,4,&n);
    if (n>=4 && p[0]==0xff && p[1]==0xd8) for (u32 i=0;i<64;i++) {
        p=view(&f,off,0x10010,&n);
        if (n<16 || p[0]!=0xff) break;
        if (p[1]==0xda) { scan=off; break; }
        u32 len=2+get(p+2,2,1);
        if (len>n) break;
        if (p[1]==0xe1 && get(p+4,4,1)==TAG('E','x','i','f')) turn=exif(p,len);
        off+=len;
    }
    moov(s,&m,&b,turn);
    if (!scan || b.n>b.cap) { file_close(fd); release(raw); return scan ? R_CLIP:R_NO_JPEG; }
    u32 mp4=40+m.payload+b.n;
    // Never write over an existing file: later numbers are free after a counter reset.
    for (u32 i=0;i<=at+12;i++) name[i]=path[i];
    name[at]='L'; name[at+1]='V'; name[at+2]='P'; name[at+3]='_';
    for (u32 i=0;;i++) {
        for (u32 n=0;n<=at+12;n++) temp[n]=name[n];
        temp[at+9]='T'; temp[at+10]='M'; temp[at+11]='P';
        if (!file_exists(name) && !file_exists(temp)) break;
        if (i==20) { file_close(fd); release(raw); return R_WRITE; }
        for (u32 d=at+7;d>=at+4;d--) { if (name[d]!='9') { name[d]++; break; } name[d]='0'; }
    }
    o.fd=file_open(temp,0x301);
    if ((int)o.fd>=0) {
        be(h,0xffd8,2);
        put(&o,h,2);
        put(&o,text,xmp(s,text,mp4));
        f.at=f.n=0;                                                      // pass 1 patched the buffer
        for (off=2;off<scan && o.ok;) {
            p=view(&f,off,0x10010,&n);
            u32 len=n<16 ? 0:2+get(p+2,2,1), tag=n<16 ? 0:get(p+4,4,1);
            if (!len || len>n) { o.ok=0; break; }
            if (p[1]==0xe1 && tag==TAG('E','x','i','f')) exif(p,len);
            // An XMP packet would be a second one; MPF offsets no longer hold.
            if (!(p[1]==0xe1 && tag==TAG('h','t','t','p')) && !(p[1]==0xe2 && tag==TAG('M','P','F',0)))
                put(&o,p,len);
            off+=len;
        }
        // Scan data up to its end marker; the previews MPF appended after it are left out.
        for (u32 last=0,end=0;o.ok && !end;off+=n) {
            p=view(&f,off,1,&n);
            if (!n) { o.ok=0; break; }
            u32 k=0;
            while (k<n && !end) { end=last==0xff && p[k]==0xd9; last=p[k++]; }
            put(&o,p,k);
        }
        // Samsung block header, then the MP4 (ftyp, mdat, moov), then the Samsung directory.
        le(tail,0x0a300000,4); le(tail+4,16,4);
        be(tail+8,TAG('M','o','t','i'),4); be(tail+12,TAG('o','n','P','h'),4);
        be(tail+16,TAG('o','t','o','_'),4); be(tail+20,TAG('D','a','t','a'),4);
        put(&o,tail,24);
        be(h,32,4); be(h+4,TAG('f','t','y','p'),4); be(h+8,TAG('i','s','o','m'),4); be(h+12,512,4);
        be(h+16,TAG('i','s','o','m'),4); be(h+20,TAG('i','s','o','2'),4);
        be(h+24,TAG('a','v','c','1'),4); be(h+28,TAG('m','p','4','1'),4);
        be(h+32,8+m.payload,4); be(h+36,TAG('m','d','a','t'),4);
        put(&o,h,40);
        for (u32 i=0;i<m.count;i++) for (u32 k=0;k<m.sample[i].count;k++) {
            struct nal *u=&m.nal[m.sample[i].first+k];
            be(h,u->len,4);
            put(&o,h,4);
            put(&o,(void *)u->at,u->len);
        }
        put(&o,b.b,b.n);
        be(tail,TAG('S','E','F','H'),4); le(tail+4,107,4); le(tail+8,1,4); le(tail+12,0x0a300000,4);
        le(tail+16,24+mp4,4); le(tail+20,24+mp4,4); le(tail+24,24,4); be(tail+28,TAG('S','E','F','T'),4);
        put(&o,tail,32);
        flush(&o);
        if (file_close(o.fd)) o.ok=0;
        if (!o.ok) file_delete(temp);
        else if (!file_exists(name) &&
                 FW(0x103384f6u,u32,const char *,const char *)(temp,name)==0x04370080u) rc=R_SAVED;
        // A complete temporary file is kept if just the publication step failed.
    }
    file_close(fd);
    release(raw);
    trace(s,T_FILE,id,rc,mp4,m.count,turn);
    return rc;
}

// ---- Sessions. ----

// Bits of the "not ready" trace entry; the UI value is in bits 24-31.
static u32 blocked(void) {
    u32 ui=BYTE(0xc181f6fcu), m=0;
    if (BYTE(0xc18292acu)) m|=1u<<0;
    if (ui!=1 && ui!=2) m|=1u<<1;
    if (WORD(0xc2016904u)) m|=1u<<2;
    if (WORD(0xc20168f8u)) m|=1u<<3;
    if (attr(0x188c)) m|=1u<<4;                                          // not photo mode
    if ((FW(0x101993deu,u32,u32)(0x3100)&255)!=1) m|=1u<<5;              // card not ready
    if (WORD(FILE_SLOT)) m|=1u<<6;
    if (WORD(FILE_SLOT+4)) m|=1u<<7;
    if (PENDING) m|=1u<<8;
    if (PHASE!=9) m|=1u<<9;
    if (PROFILE!=2) m|=1u<<10;
    if (KEEP_P3) m|=1u<<11;
    if (BYTE(ENC)) m|=1u<<12;                                            // encoder in use
    return m ? m|ui<<24:0;
}
static void measure(struct live *s,u32 t0) {
    u32 ms=NOW-t0;
    s->fps10=ms ? div((LOAD(s->wr)-s->first)*10000u,ms):0;
    trace(s,T_PROBE,s->wr-s->first,ms,s->calls,s->fps10,s->id1d);
    for (u32 i=0;i<5 && i<s->wr;i++) trace(s,T_SLOT,i,s->ring[i],s->pub[i],s->ring[i]-s->id1d,s->shape[i].size);
}
// Test without the encoder: enter, count frames, keep one raw slot, leave.
static u32 probe(struct live *s) {
    u32 t0=NOW, raw=0, at=0;
    s->first=LOAD(s->wr);
    while (NOW-t0<1500 && (keys()&(HALF|FULL))==HALF && PHASE==9) sleep(5);
    measure(s,t0);
    layout(s);
    if (s->wr-s->first>=3 && PHASE==9 && (raw=heap(ID1D_STRIDE+128))) {
        at=(raw+63)&~63u;
        invalidate((void *)at,ID1D_STRIDE);
        if (dma(at,s->ring[(s->wr-1)&15],ID1D_STRIDE)) at=0;
        invalidate((void *)(((raw+63)&~63u)),ID1D_STRIDE);
    }
    STORE(s->armed,0);
    leave_profile(s);
    if (at) {
        u32 fd=file_open((const char *)s->probe_path,0x301), done=0;
        if ((int)fd>=0) {
            FW(0x102c8a6au,u32,u32,void *,u32,u32 *)(fd,(void *)at,ID1D_STRIDE,&done);
            file_close(fd);
        }
        trace(s,T_FILE,0,done,ID1D_STRIDE,0,0);
    }
    release(raw);
    return s->wr-s->first>=3 ? R_PROBE_OK:R_NO_FRAMES;
}
static u32 record(struct live *s) {
    u32 old0=WORD(ENC+8), old1=WORD(ENC+12), t0, shot=0, rc=R_NONE, addr, index, when;
    if (!layout(s)) {
        u32 k=keys();
        rc=s->wr ? R_NO_FRAMES:(k&FULL) || PHASE!=9 ? R_TOO_SHORT:k&HALF ? R_NO_FRAMES:R_NONE;
        STORE(s->armed,0);
        leave_profile(s);
        return rc;
    }
    // Only while the encoder is being constructed: a movie recorded later must get its stock size.
    STORE(s->square,s->frame.size==SQUARE);
    int opened=encoder_open(s);
    STORE(s->square,0);
    if (!opened) {
        // Not opened: nothing to stop. Give the clocks and callbacks back.
        FW(0x102bbed8u,void,u32,u32)(old0,old1);
        FW(0x10515a3eu,void,void)();
        STORE(s->armed,0);
        leave_profile(s);
        return R_ENCODER;
    }
    STORE(s->step,RECORDING);
    t0=NOW; s->kick_at=t0; s->rd=s->first=LOAD(s->wr);
    for (;;) {
        u32 k=keys();
        if ((k&FULL) || PHASE!=9) {
            shot=1;
            if (s->real>=MIN_FRAMES) {
                STORE(s->full_seen,!!(k&FULL));
                STORE(s->save_started,NOW|1u);
            }
            break;
        }
        if (!(k&HALF) || LOAD(s->mode)!=LIVE) break;
        if (LOAD(s->error)) { rc=R_ENCODER; break; }
        if (NOW-t0>MAX_MS) { rc=R_LONG; break; }
        drain(s);
        if (s->fed>=6) kick(s,20);
        if (s->fed-LOAD(s->returned)>=8 || !next(s,&addr,&index,&when)) { sleep(2); continue; }
        if (feed(s,addr,s->frame.uv,index,when)) s->real++;
        if (s->fed>=6) kick(s,20);
    }
    STORE(s->step,STOPPING);
    measure(s,t0);
    // The encoder works in banks of three: clones of the last frame push the real ones out.
    u32 extra=3, odd=s->fed-div(s->fed,3)*3;
    if (odd) extra+=3-odd;
    while (s->fed+extra<9) extra+=3;
    while (extra-- && !LOAD(s->error)) {
        for (u32 i=0;i<50 && s->fed-LOAD(s->returned)>=8;i++) { drain(s); kick(s,20); sleep(2); }
        if (s->fed-s->returned>=8) break;
        if (!(s->last ? feed(s,s->last,STAGE_UV,~0u,0):feed(s,s->id1d,s->frame.uv,~0u,0))) break;
        kick(s,20);
    }
    STORE(s->armed,0);
    encoder_close(s,old0,old1);
    if (!rc && LOAD(s->error)) rc=R_ENCODER;
    int clip=shot && !rc && s->real>=MIN_FRAMES && gather(s);
    if (shot && !rc && !clip) rc=s->real>=MIN_FRAMES ? R_CLIP:R_TOO_SHORT;
    leave_profile(s);
    if (!clip) return rc;
    STORE(s->step,WAIT_JPEG);
    u32 start=NOW, id, writer;
    trace(s,T_SAVE,1,0,0,0,0);
    do {
        writer=LOAD(s->writer_id);
        id=writer ? writer:LOAD(s->photo_id);
        if (id || NOW-start>=JPEG_WAIT_MS) break;
        sleep(20);
    } while (1);
    STORE(s->step,SAVING);
    trace(s,T_SAVE,2,id,writer!=0,NOW-start,0);
    if (!id) rc=R_NO_JPEG;
    else {
        STORE(s->photo_id,id);
        rc=lp_merge(s,id);
    }
    release(s->clip_raw);
    s->clip_raw=0;
    if (rc==R_SAVED) s->saved++;
    return rc;
}
static u32 session(struct live *s,u32 mode) {
    zero(&s->wr,offsetof(struct live,trace_head)-offsetof(struct live,wr));
    STORE(s->photo_id,0); STORE(s->other_id,0);
    STORE(s->writer_id,0); STORE(s->power_waited,0);
    STORE(s->save_started,0); STORE(s->full_seen,0);
    s->sessions++;
    u32 quality=attr(0x181a)&255u;
    if (mode==LIVE && quality==1) return R_NO_JPEG;                      // NEF only, no JPEG writer
    if (mode==LIVE && !(s->rate=pick_rate())) return R_LOW_MEMORY;
    trace(s,T_SESSION,s->sessions,mode,s->rate,attr(0x1900),quality);
    STORE(s->step,ENTERING);
    STORE(s->watch,mode==LIVE);
    // Armed before the switch: the 1080p source is configured while profile 3 is being entered.
    STORE(s->armed,1);
    u32 rc=profile(s,0);
    if (rc!=P3_OK) {
        STORE(s->armed,0);
        if (PROFILE==3 && rc!=P3_REFUSED) { STORE(s->owned,1); leave_profile(s); }
        return R_ENTER;
    }
    STORE(s->owned,1);
    s->id1d=POOL_BASE(0x1d); s->id2e=POOL_BASE(0x2e); s->id34=POOL_BASE(0x34);
    trace(s,T_POOLS,s->id1d,s->id2e,s->id34,POOL_BASE(0x33),POOL_BASE(0x31));
    if ((s->id2e|s->id34)&255) { STORE(s->armed,0); leave_profile(s); return R_ENTER; }
    return mode==PROBE ? probe(s):record(s);
}
void lp_tick(struct live *s) {
    u32 mode=LOAD(s->mode);
    if (LOAD(s->owned)) {
        // A failed exit: never start another session on top of it.
        if (s->retries<30 && NOW-s->retry_at>2000 && PHASE==9) { s->retries++; try_leave(s); s->retry_at=NOW; }
        return;
    }
    if (!mode) { s->held=0; s->latched=0; return; }
    u32 k=keys();
    if (!(k&HALF)) { s->held=0; s->latched=0; return; }
    if (s->latched) return;
    if (k&FULL) { s->latched=1; return; }
    if (!s->held) { s->held=1; s->held_since=NOW; return; }
    if (NOW-s->held_since<300) return;
    s->latched=1;
    u32 mask=blocked();
    if (mask) { trace(s,T_REFUSED,mask,PROFILE,PHASE,BYTE(ENC),PENDING); STORE(s->result,R_NOT_READY); return; }
    u32 rc=session(s,mode);
    STORE(s->watch,0);
    STORE(s->save_started,0);
    if (LOAD(s->power_waited)) trace(s,T_POWER,2,LOAD(s->step),0,rc,0);
    trace(s,T_RESULT,rc,s->photo_id,s->other_id,s->real,s->saved);
    // Still held after the longest clip: start a new one. R_NONE: released without a shot.
    if (rc==R_LONG) { s->latched=0; s->held_since=NOW; }
    else if (rc!=R_NONE) STORE(s->result,rc);
    STORE(s->step,IDLE);
}
static void worker(u32 *task) {
    struct live *s=(struct live *)((u8 *)task-offsetof(struct live,task));
    for (;;) { lp_tick(s); sleep(10); }
}

// 0 off, 1 test, 2 Live Photo. Return 1 applied, 2 retry later, 0 rejected.
u32 lp_select(struct live *s,u32 mode) {
    if (mode>LIVE) return 0;
    if (__atomic_exchange_n(&s->selecting,1,__ATOMIC_ACQUIRE)) return 2;
    if (LOAD(s->installed)==1) {
        STORE(s->selecting,0);
        return 2;
    }
    if (mode && !LOAD(s->installed)) {
        STORE(s->installed,1);
        s->magic=MAGIC; s->trace_head[0]=MAGIC; s->trace_head[2]=TRACE_ENTRIES;
        s->config[0]=1; s->config[1]=0x32; s->config[2]=16384; s->config[3]=0;
        s->config[4]=0x4c2d4c57; s->config[5]=0x5650; s->config[6]=0;    // "WL-LPV"
        if (FW(0x10219876u,u32,u32 *,u32,u32 *)(s->task,(u32)worker|1,s->config) ||
            (int)s->task[0]<=0 || FW(0x10199cd6u,u32,u32 *)(s->task)) STORE(s->installed,3);
        else STORE(s->installed,2);
    }
    STORE(s->result,R_NONE);
    u32 ok=!mode || LOAD(s->installed)==2;
    STORE(s->mode,ok ? mode:OFF);
    STORE(s->selecting,0);
    return ok;
}
// 0 off, 1 armed, 2 busy, 3 restart the camera, 4.. the last result.
u32 lp_status(struct live *s) {
    if (LOAD(s->hold) || LOAD(s->installed)==3 || (LOAD(s->owned) && s->retries>=30)) return 3;
    if (LOAD(s->step)) return 2;
    if (LOAD(s->result)) return 3+LOAD(s->result);
    return LOAD(s->mode) ? 1:0;
}
// A session, or profile 3 still owned after one: the photo memory is not back yet.
u32 lp_busy(struct live *s) { return LOAD(s->step) || LOAD(s->owned) || LOAD(s->armed); }
// Live-view icon: shown while Live Photo is on and can work.
u32 lp_icon(struct live *s) { return LOAD(s->mode) && lp_status(s)!=3; }
