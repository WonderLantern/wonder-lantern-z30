/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Sensor IRQ counters, timing witnesses and the stop fence use physical
 * exposure numbers. The JPEG controller only sees a bounded local window.
 * Never recycle an unconfirmed DMA bank or an input borrowed by preview. */
#ifndef SENSOR_SLOTS
#define SENSOR_SLOTS RAW_COUNT
#endif
_Static_assert(offsetof(struct state,pre)==153544, "pre-capture ABI");
static U physical(const struct state *s,U gen) { return s->pre.dropped + gen; }

static int cached(const struct fast_pre *p, U edge) {
    for (U i=0;i<16;i++) if (p->bank[i].length && p->bank[i].edge==edge) return 1;
    return 0;
}

/* ctl_lock held. Keep the most recent exposure in a sensor bank. Older
 * banks with a complete JPEG in Pool 16 can be released preferentially.
 * The two physical events used by the next IRQ check remain adjacent. */
__attribute__((used,noinline)) static int pre_slide(struct state *s) {
    struct fast_pre *p=&s->pre;
    Control *c=&s->ctl;
    U n=c->a;
    if (!n || n>RAW_COUNT || !p->keep) return 0;
    U latest=s->log.proof.edge[n-1];
    for (U j=0;j<16;j++)
        if (p->bank[j].length && latest-p->bank[j].edge>p->window+PERIOD_TICKS)
            p->bank[j].length=0;
    U cut=0;
    if (latest-s->log.proof.edge[0]<p->window+PERIOD_TICKS/2) {
        /* Return at least one whole RAW allocation for the OEM handoff. */
        if (n<RAW_LIMIT && n<RAW_COUNT-1) return 1;
        for (U i=0;i+2<n;i++) {
            if (cached(p,s->log.proof.edge[i])) { cut=i; break; }
        }
    }
    if (n<3 || c->active || c->m || c->r || c->j || c->w ||
        !c->visible || !LOAD(s->twof.a_copy_ready)) return 0;
    U k=c->gen_slot[cut];
    if (k>=SENSOR_SLOTS || p->pin==k+1 || c->raw_state[k]!=RSLOT_READY ||
        !s->frame_ended[k] || !s->twof.frames[k].frame_end) return 0;
    for (U i=cut;i<n;i++) {
        U r=c->gen_slot[i];
        if (r>=SENSOR_SLOTS || c->raw[r]!=i+1 || c->raw_gen[r]!=i ||
            s->frame_gen[r]!=i || (c->raw_state[r]!=RSLOT_CAP && c->raw_state[r]!=RSLOT_READY))
            return 0;
    }
    c->raw[k]=0; c->raw_state[k]=RSLOT_FREE;
    for (U i=cut+1;i<n;i++) {
        U r=c->gen_slot[i];
        c->gen_slot[i-1]=r; c->raw[r]=i;
        c->raw_gen[r]=i-1; s->frame_gen[r]=i-1;
        s->log.proof.edge[i-1]=s->log.proof.edge[i];
        s->log.proof.end[i-1]=s->log.proof.end[i];
        s->log.edge[i-1]=s->log.edge[i];
        s->log.notify[i-1]=s->log.notify[i];
        s->log.frame_end[i-1]=s->log.frame_end[i];
        s->log.pre_gap[i-1]=s->log.pre_gap[i];
    }
    c->a=--n; c->visible--; p->dropped++;
    s->twof.notified=n; s->twof.active_index=n-1;
    return 1;
}

/* Count distinct completed exposures. JPEG copies may overlap RAWs.
 * Use the same time window for the finder and the frozen file plan. */
__attribute__((used,noinline)) static U pre_count(struct state *s,U at) {
    struct fast_pre *p=&s->pre;
    U count=0;
    for (U i=0;i<s->ctl.a;i++) {
        U edge=s->log.proof.edge[i], r=s->ctl.gen_slot[i];
        if (at-edge<p->window && r<SENSOR_SLOTS && s->ctl.raw_state[r]==RSLOT_READY &&
            !cached(p,edge)) count++;
    }
    for (U i=0;i<16;i++)
        if (p->bank[i].length && at-p->bank[i].edge<p->window) count++;
    return count<p->keep ? count:p->keep;
}

__attribute__((used,noinline)) static int pre_boundary(struct state *s,U keys) {
    struct fast_pre *p=&s->pre;
    U fire=LOAD(p->fire);
    if (!fire && (keys & 0x40000000u)) fire=ticks32() | 1u;
    if (fire) { p->triggered=fire; return 0; }
    if (!(keys & 0x80000000u) || LOAD(p->released)) return 0;
    if (!pre_slide(s)) return 0;
    /* The newest bank is still reading out. Report the window ending
     * at the most recent confirmed exposure, as shown in the preview. */
    U n=s->ctl.a;
    STORE(p->ready,n>1 ? pre_count(s,s->log.proof.edge[n-2]):0);
    return 1;
}

/* Separate preview lease, never submitted to the SD queue. Only the main worker
 * calls this function. It cannot give the camera back until the lease ends. */
static int pre_preview(struct state *s, Command *cmd) {
    struct fast_pre *p=&s->pre;
    Control *c=&s->ctl;
    if (!p->keep || LOAD(p->fire) || p->triggered || p->cancel || p->pin || LOAD(s->stream_stop_g0) ||
        LOAD(s->returned) || !c->template_ready || c->error || c->a<2 || LOAD(s->view_busy)) return 0;
    U i=c->a-2, r=c->gen_slot[i], seq=physical(s,i)+1;
    if (p->shown==seq || (p->window==HZ && p->shown && seq-p->shown<2) || r>=SENSOR_SLOTS || c->raw_state[r]!=RSLOT_READY) return 0;
    p->pin=r+1; p->shown=seq;
    *cmd=(Command){START_M, i, r, seq%YC_COUNT, 0, 0};
    return 1;
}
