/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30 */
/* All selectors are serialized by the Nikon UI task. The selected code
 * stays pinned until the capture workers have released the state. */
typedef struct {
    volatile U mode, pending;
    struct state *s;
    volatile U *active;
    void (*action)(struct state *, U, volatile U *);
    volatile U *strip;
    volatile U *ready;
#ifdef BOOST97
    volatile U options[2];
#endif
} BurstChoice;
_Static_assert(offsetof(BurstChoice, strip) == 20, "selector ABI");

#define UI_FN __attribute__((used,noinline))
#define UI_GET ((U (*)(U))0x10465985u)

#ifdef BOOST97
/* burst_lut.py recognizes only the command built in this aligned bank. */
_Static_assert(offsetof(struct state, priv_q0_raw) == 145952, "Fast LUT private bank ABI");
_Static_assert(offsetof(PrivateBank, cmd) == 0x34, "Fast LUT command ABI");

UI_FN U burst_option(BurstChoice *c, U option, U value) {
    if (option > 1 || value > option+1 || LOAD(c->s->u_lock) || LOAD(c->s->wake) ||
        LOAD(c->s->twof.armed) || (LOAD(*c->active) && LOAD(c->s->ticket) != 1)) return 0;
    STORE(c->options[option], value);
    if (option == 0) STORE(c->s->oldest_first, value);
    else STORE(c->s->border_mode, value);
    return 1;
}
#endif

UI_FN U burst_current(BurstChoice *c) {
    return LOAD(*c->active) == (U)c->s && LOAD(c->s->ticket) == 1 &&
           read_phase(c->s) == RECORDING ? LOAD(c->mode) : 0;
}

#ifdef BOOST97
UI_FN U burst_display(BurstChoice *c) {
    return LOAD(c->s->pre.stage) ? 0u : burst_current(c);
}
#endif

UI_FN U burst_select(BurstChoice *c, U mode) {
    struct state *s = c->s;
    if (mode > 2 || LOAD(s->u_lock) || LOAD(s->wake) || LOAD(s->twof.armed)) return 0;
#ifdef BOOST97
    U stage=LOAD(s->pre.stage);
    if (stage==PRE_FINAL || stage==PRE_BORROW) return 0;
    if (stage>=PRE_REQUEST) {
        if (LOAD(*c->active) || read_phase(s)==RECORDING) return 0;
        STORE(s->pre.stage,PRE_OFF);
    }
#endif
    if (!mode && !LOAD(*c->active)) return 1;
    if (!LOAD(*c->ready) || !software_idle()) return 0;
#ifdef BOOST97
    if (mode && LOAD(s->pre.row) && !LOAD(*c->active)) {
        if (UI_GET(0x188c)) return 0;
    } else
#endif
    if (mode && (UI_GET(0x188c) || UI_GET(0x57b) != 1 ||
                 (UI_GET(0x181a) & 255) != 3)) return 0;
    if (LOAD(*c->active)) {
        if (!burst_current(c)) return 0;
#ifdef BOOST97
        if (stage) {
            if (!__atomic_compare_exchange_n(&s->pre.stage,&stage,PRE_OFF,0,
                                              __ATOMIC_ACQ_REL,__ATOMIC_ACQUIRE)) return 0;
        } else
#endif
        if (mode == LOAD(c->mode)) return 1;
        c->action(s, 1, c->active);
        if (LOAD(*c->active)) {
#ifdef BOOST97
            if (stage) STORE(s->pre.stage,stage);
#endif
            return 0;
        }
    }
#ifdef BOOST97
    if (stage) {
        s->pre.keep=0;
        STORE(s->pre.row,0);
    }
#endif
    if (!mode) return 1;
    U drive = UI_GET(0x209);
#ifdef BOOST97
    /* S can leave LCD requests unlatched and replace bank 0 mid-burst.
     * H+ keeps scanout enabled. The group guard suppresses extra releases. */
    U change = !LOAD(s->pre.row) && (UI_GET(8) || drive != 1 || UI_GET(0x20a) != 2);
#else
    U change = UI_GET(8) || (drive && (drive != 1 || UI_GET(0x20a) != 2));
#endif
    STORE(c->mode, mode);
    s->max_frames = 0;
    c->action(s, 0, c->active);
    if (burst_current(c) != mode) return 0;
    /* Do not change release mode on a failed arm. */
    if (change) ((void (*)(void))0x104a15e5u)();
    return 1;
}

UI_FN U burst_stock(BurstChoice *c, U idx) {
    if (idx >= 5 || !burst_select(c, 0)) return 0;
    switch (idx) {
        case 0: return ((U (*)(void))0x104a1589u)();
        case 1: return ((U (*)(void))0x104a15a1u)();
        case 2: return ((U (*)(void))0x104a15c3u)();
        case 3: return ((U (*)(void))0x104a15e5u)();
        default: return ((U (*)(void))0x104a1607u)();
    }
}

UI_FN void burst_finish(BurstChoice *c) {
    U initial = c->pending;
    c->pending = 0;
    if (!initial || !c->strip) return;
    volatile U *row = (volatile U *)c->strip[4];
    if (!row) return;
    U index = row[2];
    if (index >= 7 || index + 1 == initial) return;
    if (index >= 5) burst_select(c, index - 4);
    else burst_stock(c, index);
}

#ifdef BOOST97
/* The pre-capture menu uses two independent JPEG rows. Zero only cancels
 * the selected row. A normal C20/C30 selection always clears pre-capture. */
UI_FN U burst_preselect(BurstChoice *c,U mode,U duration) {
    struct state *s=c->s;
    if (mode<1 || mode>2 || duration>3) return 0;
    if (!duration) {
        if (!LOAD(s->pre.stage) || LOAD(c->mode)!=mode) return 1;
        return burst_select(c,0);
    }
    if (LOAD(s->u_lock) || LOAD(s->wake) || LOAD(s->twof.armed) ||
        LOAD(s->pre.stage)>=PRE_REQUEST || !LOAD(*c->ready) || !software_idle()) return 0;
    U tenths=duration==1 ? 3u : duration==2 ? 5u : 10u;
    if (LOAD(*c->active) && !burst_select(c,0)) return 0;
    STORE(s->pre.row,3*(mode-1)+duration);
    if (!burst_select(c,mode)) {
        STORE(s->pre.row,0);
        return 0;
    }
    s->pre.keep=(mode==1 ? 2u:3u)*tenths;
    s->pre.window=tenths*(HZ/10u);
    STORE(s->pre.row,3*(mode-1)+duration);
    STORE(s->pre.stage,PRE_WAIT_UP);
    return 1;
}
#endif
