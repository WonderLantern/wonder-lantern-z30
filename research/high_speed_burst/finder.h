/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Z30 C 1.20. Rebuild the photo finder only after the last private ISP job.
 * Included by the C30 adapter after the state and the v89 register helpers.
 */
enum { LV_REQUEST = 2, LV_RUNNING = 3 };

static int lv_owned(struct state *s) {
#ifdef DUAL_BURST
    if (!photo_view()) return 0;
#endif
    return !LOAD(s->new_photo) && !LOAD(s->native.errors) &&
           *ADDR_EVF_Q0 && *ADDR_EVF_CB == (U)(uintptr_t)ADDR_EVF_DFT_CB &&
           !word(0xc236bb98u, 0) && !word(0xc236c488u, 0) &&
           !*ADDR_HW_BUSY1 && software_idle();
}

/* This call site precedes EVF_UPDATE's own mutex. Never retain the caller's
 * descriptor, and never stop an engine from the worker or an interrupt. */
static __attribute__((noinline)) void lv_update(struct state *s, void *cfg) {
    U expected = LV_REQUEST;
    if (!__atomic_compare_exchange_n(&s->evf_reinit_frames, &expected, LV_RUNNING,
                                      0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return;
    U next = 0;
    if (cfg != ADDR_EVF_DFT_CFG || !lv_owned(s)) goto out;
    if (!s->evf_peak) {
        /* Photo IQ initialization, as used by the native menu exit. */
        ((void (*)(void))0x10098ee9u)();
        s->evf_peak = 1;
        next = LV_REQUEST;
        goto out;
    }
    U lut = word((U)(uintptr_t)cfg, 0x360);
    if (!ram(lut, 0x3a0c)) goto out;
    U dirty = 0;
    for (U j = 0; j < 100; ++j)
        dirty += ((volatile B *)(uintptr_t)lut)[0x39a8 + j] != 0;
    if (dirty > s->evf_peak) s->evf_peak = dirty;
    if (dirty >= 20 && ++s->hook_d_rebuilt == 2) {
        U start = ticks32();
        EVF_STOP(0);
        U rc = 0xfeu, resumed = 0;
        /* After STOP the MIPU software flag can clear a frame before the
         * hardware fence. Wait for the actual bank to retire as well. */
        U k = 0;
        while ((*ADDR_MIPU0_BUSY || *ADDR_HW_BUSY0 || *ADDR_HW_BUSY1) && k < 100) {
            SLEEP(1);
            ++k;
        }
        if (k < 100
#ifdef DUAL_BURST
            && photo_view()
#endif
        ) {
            *ADDR_SW_Q0 = 0;
            rc = EVF_CFG(0, cfg, ADDR_EVF_DFT_CB);
            for (U k = 0; !*ADDR_SW_Q0 && k < 50; ++k) SLEEP(1);
        }
        if (*ADDR_SW_Q0
#ifdef DUAL_BURST
            && photo_view()
#endif
        ) resumed = EVF_RESUME(0, ADDR_EVF_DFT_CB);
        s->hook_d_recfg_wait = ticks32() - start;
        s->hook_d_recfg_ret = (dirty << 16) | (resumed << 8) | (rc & 255);
        s->hook_d_recfg_done = !rc && resumed == 1;
        if (!s->hook_d_recfg_done) goto out;
    }
    if (s->hook_d_rebuilt < 4) next = LV_REQUEST;
out:
    STORE(s->evf_reinit_frames, next);
}

/* The worker owns the batch until the rebuild has returned. On a
 * missing frame cancel only an unclaimed request, never a live callback. */
static __attribute__((noinline)) void lv_finish(struct state *s) {
    if (s->status != ST_SAVED || !s->log.proof.g0_ok || !s->priv_submit_used ||
        s->quarantine || s->unsafe_engine || !lv_owned(s)) return;
    STORE(s->evf_reinit_frames, LV_REQUEST);
    for (U n = 0; LOAD(s->evf_reinit_frames); ++n) {
        U pending = LV_REQUEST;
        if (n >= 300 && __atomic_compare_exchange_n(&s->evf_reinit_frames,
            &pending, 0u, 0, __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) break;
        SLEEP(2);
    }
    if (s->evf_peak && *ADDR_EVF_IQ_INIT && !LOAD(s->new_photo)
#ifdef DUAL_BURST
        && photo_view()
#endif
    ) {
        *ADDR_EVF_IQ_INIT = 0;
        *ADDR_EVF_IQ_PHASE = 1;
    }
}
