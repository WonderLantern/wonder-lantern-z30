/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Flow's three independent output projections have no later consumers
 * inside the network. Keep every score for sorting, but compute the other
 * eleven channels only for decoded cells and sparse context neighbours. */
#ifndef FLOW_HOST
static int bird_heads_valid(const struct qnn_model *m)
{
    /* All three feature tensors must survive all three score writes. */
    if (m->nops != 37 || m->arena < 89600u || m->scratch > m->arena-CELLS_V2/2u) return 0;
    for (unsigned j=0; j<3; ++j) {
        const struct qnn_op *p = &m->op[34+j];
        unsigned input = j == 0 ? 35584u : j == 1 ? 6464u : 4768u;
        unsigned output = j == 0 ? 13184u : j == 1 ? 0u : 3360u;
        if (p->type != QNN_PW || p->oc != 12 || p->ic != (j ? 24 : 20) ||
            p->in != input || p->out != output || (j < 2 ? m->out[j] : m->rsv) != output ||
            p->ow != (40u >> j) || p->oh != (28u >> j)) return 0;
    }
    return 1;
}
#endif

/* The on-demand projection lost time on the camera's paired full searches.
 * Keep the dense projection as the default, including in hybrid builds. */
#ifndef BIRD_LAZY_HEADS
static void bird_scores(void)
{
    qnn_run(B->model,B->arena,34,37);
}
static inline void bird_geometry(unsigned level, unsigned cell)
{
    (void)level;
    (void)cell;
}
#else
static void bird_scores(void)
{
    const struct qnn_model *m = B->model;
    for (unsigned i=34; i<37; ++i) qnn_scores12(m,B->arena,i);
    /* No more depthwise ops in this scan. The auxiliary networks own
     * a separate arena, so padding scratch can mark materialized pairs. */
    uint8_t *valid = B->arena+m->scratch;
    for (unsigned i=0; i<CELLS_V2/2; ++i) valid[i] = 0;
}

static void bird_geometry(unsigned level, unsigned cell)
{
    const struct qnn_model *m = B->model;
    unsigned pair = (level == 0 ? 0 : level == 1 ? 560 : 700) + cell/2;
    uint8_t *valid = B->arena+m->scratch;
    if (valid[pair]) return;
    const struct qnn_op *p = &m->op[34+level];
    unsigned start = cell & ~1u;
    const uint8_t *x = B->arena+p->in + start*p->ic;
    uint8_t *y = B->arena+p->out + start*12;
    const uint8_t *base = (const uint8_t *)m;
    qnn_pw2(x,x+p->ic,(const int16_t *)(base+p->w),(const struct qnn_rq *)(base+p->rq),
            y,y+12,p->ic/4,6);
    valid[pair] = 1;
}
#endif
