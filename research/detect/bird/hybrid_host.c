/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Appended to the shared integer replay kernels. One worker per sequence. */
/* Record the global context in exactly the coordinates used by the crop.
 * Each item is independent. Never use the labels as proposal positions. */
__declspec(dllexport) void hybrid_regions(int n, const struct qnn_model *net,
    const uint8_t *images, const int32_t *centers, uint8_t *features)
{
    uint8_t arena[180000];
    for (int i=0; i<n; ++i,centers+=3) {
        qnn_input_dw3(net,arena,images+i*BW*BH);
        qnn_run(net,arena,1,37);
        peak_describe(net,arena,centers[0],centers[1],centers[2],features+416*i);
    }
}

#ifdef BIRD_PEAK
/* Fit the optional early exit to the actual quantized first heatmap.
 * Keep the raw stem tensor so the test can audit the pooling order. */
__declspec(dllexport) int hybrid_stem(int n, const uint8_t *crops, uint8_t *features, uint8_t *outputs)
{
    const struct qnn_model *m = (const struct qnn_model *)peak_net;
    if (m->hash!=2013886876u || m->nops!=27 || m->arena>25280 ||
        m->op[8].out!=0 || m->op[9].in!=0 || m->out_len[0]!=1152) return 0;
    uint8_t arena[25280];
    for (int i=0; i<n; ++i) {
        memcpy(arena+m->input,crops+2304*i,2304);
        qnn_run(m,arena,0,9);
        memcpy(features+5760*i,arena+m->op[8].out,5760);
        qnn_run(m,arena,9,m->nops);
        memcpy(outputs+1152*i,arena+m->out[0],1152);
    }
    return 1;
}
#endif

/* Training only. Sample four proposed heads without re-running the
 * backbone or letting the first region overwrite the remaining features. */
__declspec(dllexport) void hybrid_top4(int n, const struct qnn_model *net,
    const uint8_t *images, const int32_t *centers, uint8_t *features)
{
    uint8_t arena[180000];
    for (int i=0; i<n; ++i) {
        qnn_input_dw3(net,arena,images+i*BW*BH);
        qnn_run(net,arena,1,37);
        for (int k=0; k<4; ++k,centers+=3,features+=416)
            peak_describe(net,arena,centers[0],centers[1],centers[2],features);
    }
}

/* Offline fitting only. Collect the frozen be24 activations which are live
 * while the first head is evaluated, before the auxiliary arena is reused. */
__declspec(dllexport) int hybrid_features(int n, const struct qnn_model *eye,
    const uint8_t *crops, uint8_t *features)
{
    uint8_t arena[30000];
    if (!eye->nops || eye->arena > sizeof(arena) || eye->arena < 2880 ||
        eye->input > eye->arena-2304) return 0;
    const struct qnn_op *p = &eye->op[eye->nops-1];
    if (p->ic != 80 || p->ih != 6 || p->iw != 6 || p->in > eye->arena-2880) return 0;
    for (int i=0; i<n; ++i) {
        memcpy(arena+eye->input,crops+2304*i,2304);
        qnn_run(eye,arena,0,eye->nops);
        memcpy(features+2880*i,arena+p->in,2880);
    }
    return 1;
}

__declspec(dllexport) void hybrid_replay(int n, const struct qnn_model *net,
    const struct qnn_model *eye, const uint8_t *images, const uint32_t *controls,
    uint32_t *results, int enable)
{
    struct bird_state *state = calloc(1,sizeof(*state));
    if (!state) return;
    uint8_t arena[180000], aux[30000];
    B = state;
    B->arena = arena;
    B->eye_arena = aux;
    B->model = net;
    B->eye = eye;
    struct hybrid_state *h = &B->hybrid;
    hybrid_buffers(h);
    for (int i=0; i<n; ++i) {
        struct bird_out o = {0};
        const uint32_t *c = controls+5*i;
        h->epoch = c[0];
        h->af = c[1];
        h->seq = c[2];
        h->stamp = c[3];
        h->mode = c[4];
        h->baseline = !enable;
        h->no_screen = enable == 2;
        memset(h->front,0,sizeof(h->front));
        memset(h->research,0,sizeof(h->research));
        memset(h->experiment,0,sizeof(h->experiment));
        memcpy(h->pixels, images+i*BW*BH, BW*BH);
        if (!enable) h->locked = h->armed = h->recent = h->quiet = h->ready = 0;
        uint32_t *w = results+128*i;
        unsigned before = h->refreshes;
        unsigned scans = h->scans;
        enum hybrid_result path = hybrid_infer(&o);
        w[0] = path == HYBRID_LOCAL;
        w[6] = path == HYBRID_SCREEN;
        w[1] = o.seen;
        w[2] = o.epoch;
        w[30] = o.n;
        memcpy(w+40,o.det,32*o.n);
        memcpy(w+72,h->experiment,sizeof(h->experiment));
        /* Sample after the worker has returned. A failed background
         * refresh can suppress an otherwise plausible local output. */
        h->suppress = 0;
        if (w[0]) hybrid_refresh();
        if (w[6]) screen_refresh();
        uint32_t ctx[0x708 / 4] = {0};
        ctx[0x1c / 4] = 1;
        if (B->generation != h->epoch) {
            memset(B->known,0,sizeof(B->known));
            memset(B->maybe,0,sizeof(B->maybe));
        }
        B->generation = h->epoch;
        B->profile = h->mode;
        B->seen = h->seq;
        B->out[0] = o;
        bird_publish((uintptr_t)ctx,BIRD_ONLY);
        w[31] = ctx[0x1c4 / 4];
        if (w[31]) {
            const int16_t *entry = (const int16_t *)(ctx+0x1c8/4);
            for (unsigned k=0; k<3; ++k) w[32+k] = entry[k];
            for (unsigned k=0; k<3; ++k) w[35+k] = entry[18+k];
        }
        w[3] = h->refreshes-before;
        if (w[3]) {
            w[26] = h->scan.n;
            w[27] = h->suppress;
            memcpy(w+80,&h->check,32);
            memcpy(w+88,&h->scan.det[0],32);
        }
        w[4] = h->locked;
        w[5] = h->part;
        w[7] = h->scans-scans;
        w[8] = h->quiet;
        w[9] = h->screen_part;
        w[28] = h->aligned;
        w[29] = h->approximate;
        w[38] = h->pan_x;
        w[39] = h->pan_y;
        w[16] = h->peak_route;
        w[17] = h->peak_follow;
        memcpy(w+18,h->research,sizeof(h->research));
        memcpy(w+13,h->front,sizeof(h->front));
        if (path == HYBRID_FULL) {
            w[10] = h->site[0].heat;
            w[11] = h->site[1].heat;
            w[12] = h->extra;
            w[79] = h->candidates;
            for (unsigned k=0; k<h->candidates && k<4; ++k)
                memcpy(w+80+12*k,B->cand+k,12*sizeof(uint32_t));
        }
        if (path == HYBRID_FULL || w[3] || w[7]) {
            /* The legacy hash also includes all unused geometry. Complete
             * it for replay only, after the candidate decisions are final. */
            for (unsigned j=0; j<3; ++j)
                for (unsigned k=0; k<(1120u >> (2*j)); k+=2)
                    bird_geometry(j,k);
            w[25] = qnn_hash(net,arena);
        }
    }
    free(state);
    B = NULL;
}
