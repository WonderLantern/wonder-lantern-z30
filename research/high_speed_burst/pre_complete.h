/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* Called under u_lock, after all leases have been returned. No second
 * exposure is allowed until the owner has restored the release settings
 * and observed a complete key-up. */
__attribute__((used,noinline)) static void pre_complete(struct state *s) {
    struct fast_pre *p=&s->pre;
    if (!p->exported || s->status!=ST_SAVED || !s->log.proof.resources_returned ||
        s->sd_fault || LOAD(s->new_photo) || LOAD(s->native.errors) ||
        !s->active_ptr || LOAD(*s->active_ptr) || s->twof.armed ||
        !p->row || !p->keep || !p->window || (!!p->triggered == !!p->cancel)) goto off;
    if (p->triggered) {
        STORE(p->stage,PRE_FINISH);
        for (U n=0;n<1500u && LOAD(p->stage)==PRE_FINISH;n++) SLEEP(4u);
        /* On timeout keep the original one-shot fallback alive, but
         * withdraw permission to start a new group. */
        U expected=PRE_FINISH;
        if (__atomic_compare_exchange_n(&p->stage,&expected,PRE_FINAL,0,
                                        __ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE)) {
            STORE(p->row,0);
            return;
        }
        if (expected!=PRE_RESUME) goto off;
    }
    for (U n=0;n<1250u;n++) {
        if (LOAD(s->new_photo) || LOAD(*s->active_ptr) || LOAD(s->native.errors)) goto off;
        if (!octet(0xc18a6ff0u) && software_idle() && in_live_view()) {
            U keep=p->keep, window=p->window, row=p->row;
            U cb=s->view.desc[20], ctx=s->view.pixels;
            s->writer_seen=0;
            s->contended[0]=s->contended[1]=0;
            memset(s->live,0,sizeof(s->live));
            menu_action(s,0,s->active_ptr);
            if (read_phase(s)!=RECORDING) goto off;
            view_arm(s,cb,ctx);
            p->keep=keep;
            p->window=window;
            STORE(p->row,row);
            STORE(s->ticket,1);
            STORE(p->stage,PRE_WAIT_UP);
            return;
        }
        SLEEP(4u);
    }
off:
    STORE(p->row,0);
    STORE(p->stage,PRE_OFF);
}
