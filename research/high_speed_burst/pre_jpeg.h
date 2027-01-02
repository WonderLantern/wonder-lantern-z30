/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Pool 16 belongs to the capture but the regular encoder queue is sealed
 * until pre_flush. Save selected preview conversions in disjoint windows.
 * Never touch the card from preview, sensor or half-press callbacks. */
_Static_assert(PRE_STRIDE >= OUT_MAX && PRE_STRIDE*2 >= OUT_WINDOW &&
               15*PRE_STRIDE+OUT_WINDOW <= PRE_UNITS*OUT_UNIT, "preview cache geometry");
static int pre_encode(struct state *s, const Command *preview, U edge) {
    struct fast_pre *p=&s->pre;
    if (p->window<HZ || LOAD(s->stream_stop_g0) || LOAD(p->fire)) return 1;
    /* The guarded encoder window spans two strides. A completed JPEG
     * fits one. Never encode adjacent to a live successor. */
    U slot=16;
    spin_lock(&s->ctl_lock);
    for (U k=0;k<16;k++) if (!p->bank[k].length &&
        (k==15 || !p->bank[k+1].length)) { slot=k; break; }
    unlock(&s->ctl_lock);
    if (slot==16) return 1;  /* keep the RAW if there is no scratch space */
    Command j={START_J,0,preview->addr,s->parts[0].base+PRE_STRIDE*slot,0,0};
    U length=0;
    if (!run_jpeg_job(s,&j,&length)) return 0;
    spin_lock(&s->ctl_lock);
    p->bank[slot]=(struct pre_jpeg){edge,length,0};
    unlock(&s->ctl_lock);
    return 1;
}

/* Only after G0 stop, hardware handoff and the final preview completion.
 * Number surviving exposures by sensor time, not JPEG completion order.
 * OFF, half-release and a frame starting after the SW2 edge never qualify. */
__attribute__((used,noinline)) static U pre_plan(struct state *s) {
    struct fast_pre *p=&s->pre;
    Control *c=&s->ctl;
    U edges[RAW_COUNT+16], refs[RAW_COUNT+16], count=0;
    for (U k=0;k<RAW_COUNT+16;k++) {
        U e;
        if (k<RAW_COUNT) {
            p->file[k]=0;
            if (k>=c->a) continue;
            e=s->log.proof.edge[k];
        } else {
            struct pre_jpeg *b=&p->bank[k-RAW_COUNT];
            b->output=0;
            if (!b->length) continue;
            e=b->edge;
        }
        U age=p->triggered-e;
        if (!p->triggered || p->cancel || age>=p->window) continue;
        U j=0;
        while (j<count && p->triggered-edges[j]>age) j++;
        if (j<count && edges[j]==e) continue;
        for (U t=count;t>j;t--) { edges[t]=edges[t-1]; refs[t]=refs[t-1]; }
        edges[j]=e; refs[j]=k; count++;
    }
    U first=count>p->keep ? count-p->keep:0;
    for (U i=first;i<count;i++) {
        U index=refs[i], number=i-first+1;
        if (index<RAW_COUNT) p->file[index]=number;
        else p->bank[index-RAW_COUNT].output=number;
    }
    return count-first;
}

/* Main owns u_lock and the empty queues until the native writer
 * acknowledges the mechanical shot. Preserve the observer routes so
 * that the original image A can retire while the SDK takes the shot. */
__attribute__((used,noinline)) static void pre_stock_first(struct state *s) {
    struct fast_pre *p=&s->pre;
    if (!p->triggered || p->cancel || !LOAD(p->fire) || LOAD(p->stage)!=PRE_DRAIN ||
        !s->active_ptr || LOAD(*s->active_ptr)!=(U)s || !LOAD(s->u_lock) ||
        LOAD(s->twof.armed) || !s->log.proof.g0_ok || !LOAD(s->stream_capture_done) ||
        !LOAD(s->returned) || LOAD(s->off_done)!=1 || LOAD(s->oem_m_done)!=1 ||
        LOAD(s->new_photo) || LOAD(s->native.errors) || LOAD(s->unsafe_engine) ||
        LOAD(s->pipe_abort) || s->sd_fault || s->parts[1].h ||
        !s->m_clone || !LOAD(s->p_tpl_ready) || !p16_owned(&s->parts[0]) ||
        p->pin || s->ctl.active || s->ctl.m || s->ctl.j || s->ctl.w ||
        s->ctl.q.put || s->ctl.q.pending) return;
    STORE(p->stage,PRE_OFFER);
    for (U k=0;k<100 && LOAD(p->stage)==PRE_OFFER;k++) SLEEP(2u);
    U stage=PRE_OFFER;
    if (!__atomic_compare_exchange_n(&p->stage,&stage,PRE_DRAIN,0,__ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE)) {
        while (LOAD(p->stage)==PRE_STOCK) SLEEP(2u);
        if (LOAD(p->stage)==PRE_RESUME) STORE(p->stage,PRE_DRAIN);
    }
}

/* Only main can reach this point. SD and both JPEG workers still have no
 * tickets. Release all RAWs outside the time window, without encoding them. */
static int pre_flush(struct state *s, unsigned *batch) {
    struct fast_pre *p=&s->pre;
    Control *c=&s->ctl;
    if (!s->log.proof.g0_ok || !LOAD(s->returned) || !LOAD(s->stream_capture_done) ||
        p->pin || c->active || c->m || c->j || c->q.put || c->q.pending || c->w ||
        c->a!=c->visible || c->a>RAW_COUNT || !p16_owned(&s->parts[0])) return 0;
    /* The original writer may only just have returned its pool space.
     * Try once more before submitting anything if no shot was started. */
    if (p->triggered && !p->cancel && !LOAD(p->stock_intent) && !LOAD(p->stock_image)) {
        pre_stock_first(s);
        if (LOAD(p->stock_intent)) {
            for (U i=0;i<600 && !stock_live_post(s) && !LOAD(s->new_photo) &&
                 !LOAD(s->native.errors);i++) SLEEP(2u);
            if (!stock_live_post(s) || !p16_owned(&s->parts[0])) return 0;
        }
    }
    U count=pre_plan(s);
    if (count) {
        if (!find_free_batch_slot_from(LOAD(s->batch_hint),batch)) return 0;
        STORE(s->batch_hint,*batch+1);
        s->batch=*batch;
        for (U k=0;k<16;k++) {
            struct pre_jpeg *b=&p->bank[k];
            if (!b->output) continue;
            char path[32];
            U addr=s->parts[0].base+k*PRE_STRIDE, o=0,w=0,x=0,rc=0;
            fmt_stream_jpg(path,*batch,b->output-1);
            if (!owns_window(s,addr) || !b->length || b->length>OUT_MAX ||
                !write_direct_file(s,path,(B *)(uintptr_t)addr,b->length,0,&o,&w,&x,&rc)) return 0;
        }
    }
    spin_lock(&s->ctl_lock);
    U kept=0;
    for (U i=0;i<c->a;i++) {
        U r=c->gen_slot[i];
        if (p->file[i]) {
            p->file[kept]=p->file[i];
            c->gen_slot[kept]=r; c->raw[r]=kept+1;
            c->raw_gen[r]=kept; s->frame_gen[r]=kept;
            s->log.proof.edge[kept]=s->log.proof.edge[i];
            s->log.proof.end[kept]=s->log.proof.end[i];
            kept++;
        } else {
            c->raw_state[r]=RSLOT_FREE; c->raw[r]=0;
        }
    }
    c->a=c->visible=kept;
    STORE(s->mipu_done_idx,0);
    STORE(s->jpg_done_idx,0);
    STORE(p->ready,count);
    STORE(p->exported,1);
    unlock(&s->ctl_lock);
    return 1;
}
