/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * R10. After positive stock handoff, the finder callback may lend its
 * stopped bank to the existing private paired path in short passes.
 * A job owns both engines until its synchronous hardware fence has retired.
 */
enum { PAIR_REQUEST=4, PAIR_STOPPING, PAIR_READY, PAIR_JOB, PAIR_RETURN, PAIR_RESUMING };
#define PAIR_SKIP 0x1000u
#define PAIR_ONE  0x2000u
#define PAIR_WINDOW (175u * 48000u)
#define PAIR_RESERVE (80u * 48000u)

static int pair_change(struct state *s, U old, U next) {
    return __atomic_compare_exchange_n(&s->evf_reinit_frames,&old,next,0,
                                        __ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE);
}
static int pair_idle(void) {
    return !*ADDR_MIPU0_BUSY && !*ADDR_HW_BUSY0 && !*ADDR_HW_BUSY1 &&
           !word(0xc236bb98u,0) && !word(0xc236c488u,0);
}

/* Hook D runs before the original EVF mutex. cfg stays on its own task.
 * No engine may be restarted in the middle of a private command. */
static __attribute__((noinline)) void pair_update(struct state *s,void *cfg) {
    if (!pair_change(s,PAIR_REQUEST,PAIR_STOPPING)) return;
    U *p=s->log.cross[11];
    if (cfg!=ADDR_EVF_DFT_CFG || !lv_owned(s)) goto done;
    U *w=s->log.cross[12];
    ++w[0];
    p[7]=0;
    EVF_STOP(0);
    for (U k=0; k<100 && !pair_idle(); ++k) SLEEP(1);
    if (pair_idle() && !*ADDR_EVF_Q0 && software_idle() && !LOAD(s->new_photo) &&
        !LOAD(s->native.errors) && !LOAD(s->pipe_abort)) {
        U count=p[0];
        p[1]=ticks32();
        if (!w[1]++) s->q0_hdr_snap[7]=p[1];
        STORE(s->evf_reinit_frames,PAIR_READY);
        while (LOAD(s->evf_reinit_frames)!=PAIR_RETURN) {
            if ((ticks32()-p[1]>=PAIR_WINDOW || LOAD(s->pipe_abort)) &&
                pair_change(s,PAIR_READY,PAIR_RETURN)) {
                p[2]=ticks32();
                break;
            }
            SLEEP(1);
        }
        U dt=p[2]-p[1];
        if (dt>w[3]) w[3]=dt;
        w[4]+=dt;
        if (p[0]-count>w[5]) w[5]=p[0]-count;
    }
    U restore_start=ticks32();
    STORE(s->evf_reinit_frames,PAIR_RESUMING);
    for (U k=0;k<100 && !pair_idle();++k) SLEEP(1);
    U rc=0xfeu, resumed=0;
    if (pair_idle() && !*ADDR_EVF_Q0) {
        *ADDR_SW_Q0=0;
        rc=EVF_CFG(0,cfg,ADDR_EVF_DFT_CB);
        for (U k=0;k<50 && !*ADDR_SW_Q0;++k) SLEEP(1);
        if (!rc && *ADDR_SW_Q0) resumed=EVF_RESUME(0,ADDR_EVF_DFT_CB);
    }
    p[4]=(resumed<<8)|(rc&255u);
    p[3]=ticks32();
    w[6]+=p[3]-restore_start;
done:
    STORE(s->evf_reinit_frames,1u);
}

/* Worker. Release before waiting on JPEG or SD. An unclaimed request can
 * be cancelled, but we must join a callback that has started stopping. */
static __attribute__((noinline)) int pair_end(struct state *s) {
    U *p=s->log.cross[11];
    U active=LOAD(s->evf_reinit_frames);
    if (active<PAIR_REQUEST) {
        if (!p[4]) return !p[3] && !p[1];
        if (p[7]) return p[4]==0x100u && p[7]>=2u;
    }
    U before=LOAD(s->evf_valid);
    if (active==PAIR_READY) {
        p[2]=ticks32();
        pair_change(s,PAIR_READY,PAIR_RETURN);
    }
    while (LOAD(s->evf_reinit_frames)>=PAIR_REQUEST) SLEEP(1);
    if (!p[3] && !p[4]) return !p[1];
    for (U k=0;k<240 && LOAD(s->evf_valid)-before<2u;++k) SLEEP(1);
    p[7]=LOAD(s->evf_valid)-before;
    if (p[4]!=0x100u || p[7]<2u || !*ADDR_EVF_Q0) return 0;
    U *w=s->log.cross[12];
    if (!w[2]++ || p[7]<w[7]) w[7]=p[7];
    return 1;
}

static __attribute__((noinline)) int pair_begin(struct state *s) {
    U *p=s->log.cross[11];
    U flags=LOAD(s->test_flags);
    if ((!s->log.cross[1][3] || (p[7]>=2u && p[4]==0x100u && !(flags&PAIR_ONE))) &&
        !(flags&PAIR_SKIP) && LOAD(s->evf_reinit_frames)==1u && lv_owned(s) &&
        !LOAD(s->unsafe_engine) && !LOAD(s->quarantine) && s->log.proof.g0_ok &&
        pair_change(s,1u,PAIR_REQUEST)) {
        for (U k=0;k<80 && LOAD(s->evf_reinit_frames)==PAIR_REQUEST;++k) SLEEP(1);
        pair_change(s,PAIR_REQUEST,1u);
        while (LOAD(s->evf_reinit_frames)==PAIR_STOPPING) SLEEP(1);
    }
    if (LOAD(s->evf_reinit_frames)==PAIR_READY && ticks32()-p[1]<PAIR_WINDOW-PAIR_RESERVE &&
        pair_change(s,PAIR_READY,PAIR_JOB)) return 1;
    return 0;
}
