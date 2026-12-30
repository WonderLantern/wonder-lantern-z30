/* SPDX-License-Identifier: LicenseRef-Wonder-Lantern-Community-2.0
 * Copyright (c) 2026 Wonder Lantern Z30 contributors
 * https://github.com/WonderLantern/wonder-lantern-z30
 * Rescore 40 stride-8 proposals at stride 4. Rerank four separated peaks
 * with contextual features, then verify at most one native-resolution patch.
 */
#ifdef BIRD_INJECT
#define RANK_TRACE(i, v) (o->rank[i] = (v))
#else
#define RANK_TRACE(i, v) ((void)0)
#endif

static inline int rank_mean(const uint8_t *p)
{
    uint32_t a[4];
    __builtin_memcpy(a, p, 16);
    uint32_t s = 8;
    for (int i = 0; i < 4; ++i) s = __usada8(a[i], 0, s);
    return (int)(s >> 4);
}

static void rank_crop(int x, int y, uint8_t *out)
{
    /* Native 32px crop: the generic bilinear sampler has zero fractions here. */
    for (int j = y-16; j < y+16; j += 2) {
        for (int i = x-16; i < x+16; i += 2) {
            *out++ = b_then_px(B->then, i, j);
            *out++ = b_then_px(B->then, i+1, j);
            *out++ = b_then_px(B->then, i, j+1);
            *out++ = b_then_px(B->then, i+1, j+1);
        }
    }
}

#ifdef BIRD_FIELD
/* Same 32x32 sensor crop as the native verifier. Reading all 16 logits
 * avoids gating on a single high-contrast spot. */
static const uint8_t *field_check(int cx, int cy, int *gate, int *pos)
{
    const struct qnn_model *m = (const struct qnn_model *)field_data;
    rank_crop(cx, cy, B->eye_arena + m->input);
    qnn_run(m, B->eye_arena, 0, m->nops);
    const uint8_t *h = B->eye_arena + m->out[0];
    int sum = 8, at = 0;
    for (int j = 0; j < 16; ++j) {
        sum += h[j*4+3];
        if (h[j*4] > h[at*4]) at = j;
    }
    *gate = sum >> 4;
    *pos = at;
    return h;
}
#endif

#ifdef BIRD_WIDE
#include "bird_wide.h"
#ifdef BIRD_FLOW
#include "bird_flow.h"
#endif
#endif

static void rank_refine(struct bird_out *o)
{
#ifdef BIRD_HYBRID
    struct hybrid_state *hybrid = &B->hybrid;
    hybrid->site[0].heat = hybrid->site[1].heat = hybrid->extra = 0;
#endif
    for (unsigned i = 0; i < 8; ++i) RANK_TRACE(i, 0);
    if (o->n) {
        unsigned i = 0;
        while (i < o->n && (o->det[i].eye_ok || o->det[i].size > 768)) ++i;
        if (i == o->n) return;
    }
    const struct qnn_model *m = (const struct qnn_model *)project_data;
    const uint8_t *p3 = B->arena + B->model->op[34].in;
    uint8_t *dst = B->eye_arena + m->input;
    uint16_t cell[40], x[40], y[40];
    int16_t score[40];
    uint8_t sub[40], pick[4], heat[4][4];
    unsigned count = 0;
    for (unsigned j = 0; j < CELLS_V2 && count < 40; ++j) {
        unsigned k = B->order[j];
        if (k >= 1120) continue;
        cell[count++] = (uint16_t)k;
        const uint8_t *px = B->then + (k/40*80 + k%40)*32;
        int a = rank_mean(px), b = rank_mean(px+16);
        int c = rank_mean(px+1280), d = rank_mean(px+1296);
        int bias = 128 - ((a+b+c+d+2)>>2);
        __builtin_memcpy(dst, p3+20*k, 20);
        dst[20] = b_clamp(a+bias, 0, 255);
        dst[21] = b_clamp(b+bias, 0, 255);
        dst[22] = b_clamp(c+bias, 0, 255);
        dst[23] = b_clamp(d+bias, 0, 255);
        dst += 24;
    }
    if (count != 40) return;
    qnn_run(m, B->eye_arena, 0, m->nops);
    const uint8_t *h = B->eye_arena + m->out[0];
    int max_s = 0;
    for (int j = 0; j < 40; ++j) {
        int u = 0;
        for (int i = 1; i < 4; ++i)
            if (h[j*4+i] > h[j*4+u]) u = i;
        sub[j] = u;
        score[j] = h[j*4+u];
        max_s = b_max(max_s, score[j]);
        x[j] = cell[j]%40*8 + u%2*4 + 2;
        y[j] = cell[j]/40*8 + u/2*4 + 2;
    }
#ifdef BIRD_WIDE
#ifdef BIRD_FLOW
    if (!o->n && max_s < 115) {
        if (!B->flow.af || max_s < 110) return;
        int nearby = 0;
        for (int j=0;j<40;j++)
            if (score[j] >= 110 && flow_near(x[j],y[j]) >= 36) nearby = 1;
        if (!nearby) return;
    }
#else
    if (!o->n && max_s < 115) return;
#endif
#else
    if (!o->n && max_s < 117) return;
#endif
    for (int t = 0; t < 4; ++t) {
        int a = 0;
        for (int i = 1; i < 40; ++i)
            if (score[i] > score[a]) a = i;
        pick[t] = a;
        __builtin_memcpy(heat[t], h+4*a, 4);
        for (int i = 0; i < 40; ++i) {
            int dx = x[i]-x[a], dy = y[i]-y[a];
            if (dx*dx+dy*dy <= 144) score[i] = -1;
        }
    }
#if defined(BIRD_KD) && !defined(BIRD_FIELD)
    /* The second heatmap is conditioned on neighbouring features, P4 and
     * local contrast. Evaluate it only at the four existing candidates. */
    m = (const struct qnn_model *)peak_data;
    for (int i = 0; i < 4; ++i)
        p2_features(B->eye_arena + m->input + 240*i, cell[pick[i]]);
    qnn_run(m, B->eye_arena, 0, m->nops);
    uint8_t kd[4];
    for (int i = 0; i < 4; ++i)
        kd[i] = B->eye_arena[m->out[0]+4*i+sub[pick[i]]];
#endif
#if defined(BIRD_KD_GUARD) && !defined(BIRD_FIELD)
    m = (const struct qnn_model *)tail_data;
    for (int i = 0; i < 4; ++i)
        __builtin_memcpy(B->eye_arena + m->input + i*20,
                         B->arena + B->model->op[32].out + cell[pick[i]]*20, 20);
    qnn_run(m, B->eye_arena, 0, m->nops);
    uint8_t response[4];
    for (int i = 0; i < 4; ++i)
        response[i] = B->eye_arena[m->out[0]+12*i];
#endif
    m = (const struct qnn_model *)rank_data;
    dst = B->eye_arena + m->input;
    for (int i = 0; i < 4; ++i) {
        p2_features(dst, cell[pick[i]]);
        for (int j = 0; j < 4; ++j) dst[240+j] = b_clamp(4*heat[i][j]-312, 0, 255);
        dst += 244;
    }
    qnn_run(m, B->eye_arena, 0, m->nops);
    h = B->eye_arena + m->out[0];
    int best = -1, at = 0, slot = 0;
#ifdef BIRD_HYBRID
    /* Keep the heat winner and at most one distinct runner-up. The
     * projection and ranking outputs live in scratch reused by the crops. */
    int merit = 352;
    for (int i=0; i<4; ++i) {
        int j = pick[i], score8 = heat[i][sub[j]];
        int strength = 2*score8 + h[4*i];
        if (i && strength <= merit) continue;
        if (i) merit = strength;
        hybrid->site[i != 0] = (struct bird_site){
            x[j], y[j], score8, B->arena[B->model->out[0]+12*cell[j]]
        };
    }
#endif
    for (int t = 0; t < 4; ++t) {
        int k = pick[t];
        int value = h[4*t] + 2*heat[t][sub[k]];
#if defined(BIRD_KD) && !defined(BIRD_KD_GUARD)
        value = 4*value + kd[t];
#endif
        if (value <= best) continue;
        if (o->n) {
            int distance = 192*192+1;
            for (unsigned i = 0; i < o->n; ++i) {
                struct bird_det *d = &o->det[i];
                if (d->eye_ok || d->size > 768) continue;
                int dx = d->cx - (int)(x[k]+BX)*16, dy = d->cy - (int)(y[k]+BY)*16;
                int d2 = dx*dx + dy*dy;
                if (d2 < distance) { slot = i; distance = d2; }
            }
            if (distance > 192*192) continue;
        }
        at = t;
        best = value;
    }
    if (best < 0) return;
#ifdef BIRD_WIDE
    uint8_t prior[16], context4[16];
    int wide_score = 0, support = 0;
    if (!o->n) {
        int dx0 = x[pick[at]]-160, dy0 = y[pick[at]]-112;
        int outside = dx0*dx0+dy0*dy0 > 48*48;
#ifdef BIRD_FLOW
        int focused = 0;
        for (int k=0;k<4;k++)
            if (flow_near(x[pick[k]],y[pick[k]]) >= 34) focused = 1;
        if (focused) outside = 0;
#endif
        if (outside && heat[at][sub[pick[at]]] >= 117 && h[4*at]+heat[at][sub[pick[at]]] >= 242)
            goto use_prior;
#ifdef BIRD_FLOW
        if (best < (focused ? 331 : 348)) return;
#else
        if (best < 348) return;
#endif
        __builtin_memcpy(prior, h, 16);
        wide_candidates(cell, x, y, pick, sub, heat, prior, context4);
        h = prior;
        /* Keep a strong local winner unless a competing site has clear support. */
        int top = -1, original = at;
        for (int i = 0; i < 4; ++i) {
            int j = pick[i], v = h[4*i] + 2*heat[i][sub[j]];
            int dx = x[j]-160, dy = y[j]-112;
            int focus = b_max(0,36-(dx*dx+dy*dy)/64);
#ifdef BIRD_FLOW
            if (focused || (!B->flow.af && B->flow.prev.valid)) focus = flow_priority(x[j], y[j], focus);
#endif
            int joint = v + context4[4*i] + focus + (i == original ? 9 : 0);
            if (joint > top) {
                top = joint;
                best = v;
                at = i;
            }
        }
        wide_score = context4[4*at];
        for (int i = 0; i < 4; ++i) {
            int dx = x[pick[i]]-x[pick[at]], dy = y[pick[i]]-y[pick[at]];
            if (i != at && dx*dx+dy*dy <= 40*40 && context4[4*i] >= 120) ++support;
        }
    }
use_prior: ;
#endif
    int k = pick[at], cx = x[k], cy = y[k], s = heat[at][sub[k]];
    int z = h[at*4], vis = h[at*4+1];
    RANK_TRACE(0, cell[k]*4+sub[k]);
    RANK_TRACE(1, s);
    RANK_TRACE(2, z);
    RANK_TRACE(3, vis);
    RANK_TRACE(4, at);
#if defined(BIRD_KD) && !defined(BIRD_FIELD)
    int context = kd[at];
#ifdef BIRD_KD_GUARD
    /* Retain the original winner. Only the supplemental acceptance gate
     * consumes the distilled scores, never the main detection or ordering. */
    int response8 = response[at];
    RANK_TRACE(5, best + (context << 12) + (response8 << 20));
#else
    RANK_TRACE(5, best + (context << 12));
#endif
#else
    RANK_TRACE(5, best);
#endif
#ifdef BIRD_WIDE
    RANK_TRACE(5, best + (wide_score << 12) + (support << 20));
#ifdef BIRD_FLOW
    int focus_gain = flow_near(cx,cy), past = flow_past(cx,cy);
    /* Don't spend a crop on a weak, unsupported proposal far from the
     * active AF window. Existing primary detections are never removed. */
    if (!o->n && B->flow.af && past < 12 && s < (focus_gain >= 34 ? 120 : 130)) return;
    if (!o->n && (s < 110 || (focus_gain < 34 &&
        (s < 114 || (z+s < 242 && wide_score < 130))))) return;
#else
    if (!o->n && (s < 114 || (z+s < 242 && wide_score < 130))) return;
#endif
#else
    if (!o->n && (s < 117 || z+s < 242)) return;
#endif
    m = (const struct qnn_model *)verify_data;
    rank_crop(cx, cy, B->eye_arena + m->input);
    qnn_run(m, B->eye_arena, 0, m->nops);
    h = B->eye_arena + m->out[0];
    int g = 8;
    at = 0;
    for (int j = 0; j < 16; ++j) {
        g += h[j*4+3];
        if (h[j*4] > h[at*4]) at = j;
    }
    g >>= 4;
    int peak = h[at*4];
    RANK_TRACE(6, g+256*peak);
    int added = !o->n;
    struct bird_det *d = &o->det[slot];
#ifdef BIRD_FIELD
    int recovered = 0;
#endif
    if (added) {
        int dist = (cx-160)*(cx-160)+(cy-112)*(cy-112);
#ifdef BIRD_FLOW
        int temporal = flow_score(cx,cy,s,z,vis,wide_score,g,peak,focus_gain,past);
        if (B->flow.af) dist = focus_gain >= 34 ? flow_distance(cx,cy) : dist+512;
#else
        int temporal = 0;
#endif
        int evidence = 3*g+z+b_clamp(peak-100,0,45)+b_max(0,84-dist/32)+b_clamp(vis-100,0,32);
#ifdef BIRD_WIDE
        if (wide_score && (evidence < 688 || g < 132)) {
            if (g < (temporal > 0 ? 110 : 120) || evidence + wide_score + support*12 + temporal < 731) return;
            if (dist > 52*52 && !temporal && (g < 142 || s < 125 || wide_score < 124)) return;
            int fg, fi;
            const uint8_t *fh = pair_check(cx, cy, &fg, &fi);
            int fp = fh[4*fi];
            RANK_TRACE(5, best + (wide_score << 12) + (fg << 20));
            int score = evidence + 3*fg + wide_score + 10*support + temporal;
            int cutoff = dist <= 32*32 && (wide_score >= 130 || support) ? 1184 : 1256;
            if (score < cutoff-24 || fg < (temporal >= 48 ? 120 : 130) || fp < 102) return;
            int scene = b_clamp(wide_scene() >> 12, -24, 24);
#ifdef BIRD_FLOW
            if (B->flow.af && !temporal && !past) cutoff += 32;
#endif
            if (score + scene < cutoff) return;
            recovered = 1;
            h = fh;
            at = fi;
            peak = fp;
        }
        else if (!wide_score && (evidence < 688 || g < 132))
#elif defined(BIRD_FIELD)
        if (evidence < 688 || g < 132)
#endif
#ifdef BIRD_FIELD
        {
            if (g < 128 || (dist > 52*52 && s < 125) || evidence < 560 || (evidence < 664 && g < 143)) return;
            int fg, fi;
            const uint8_t *fh = field_check(cx, cy, &fg, &fi);
            int fp = fh[4*fi];
            RANK_TRACE(5, best + (fg << 12) + (fp << 20));
            int rescue = fp >= 103 && ((fg >= 154 && g >= 143) || (evidence >= 664 && fg >= 135));
            if (!rescue) return;
            recovered = 1;
            h = fh;
            at = fi;
            peak = fp;
        }
#elif defined(BIRD_KD_GUARD)
        int consensus = context >= 120 && response8 >= 141 && z >= 126 && g >= 145 && peak >= 107;
        if (g < 132 || (evidence < 688 && !(consensus && evidence >= 620))) return;
#elif defined(BIRD_KD)
        if (g < 132) return;
        if (evidence < 688) {
            if (evidence < 592 || g < 144 || context < 112 || peak < 106) return;
            /* Only borderline proposals get a second look at a wider crop. */
            uint8_t local[64];
            __builtin_memcpy(local, h, 64);
            struct bird_cand zoom;
            zoom.cx = cx*16;
            zoom.cy = cy*16;
            zoom.hw = zoom.hh = 256;
            int body = body_score(&zoom);
            RANK_TRACE(5, best + (context << 12) + (body << 20));
            if (body < 150) return;
            __builtin_memcpy(B->eye_arena + m->out[0], local, 64);
        }
#else
        if (evidence < 688 || g < 132) return;
#endif
        d->cx = (cx+BX)*16;
        d->cy = (cy+BY)*16;
        d->size = 384;
        d->score = s;
        d->is_bird = g;
        d->ex = d->ey = 0;
        d->eye_ok = 0;
        o->n = 1;
        RANK_TRACE(7, 1);
    }
#ifdef BIRD_KD
#ifdef BIRD_FIELD
    if (!added && (peak < 101 || g < 115)) {
        int fg, fi;
        h = field_check(cx, cy, &fg, &fi);
        RANK_TRACE(5, best + (fg << 12) + (h[4*fi] << 20));
        if (fg < 125 || h[4*fi] < 103) return;
        recovered = 1;
        at = fi;
    } else
#endif
    if (peak < 101 || g < 115) return;
#else
    if (peak < 107 || g < 121) return;
#endif
    int32_t ex = cx*16 + (h[at*4+1]*4-510+(at%4*2-3)*255)*512/2040;
    int32_t ey = cy*16 + (h[at*4+2]*4-510+(at/4*2-3)*255)*512/2040;
#ifdef BIRD_FIELD
    if (recovered) pupil_refine_using(&ex, &ey, 128, (const struct qnn_model *)smallpupil_data);
    else
#endif
    pupil_refine_span(&ex, &ey, 128);
    d->ex = ex + BX*16;
    d->ey = ey + BY*16;
    d->eye_ok = 1;
    RANK_TRACE(7, 2+added);
}
#ifdef BIRD_KD_GUARD
/* Only examine a still eye-less small box. Never move a published point or
 * create a detection via this fallback. Limit the extra work to one crop. */
static void kd_missing_eye(struct bird_out *o)
{
    for (unsigned i = 0; i < o->n; ++i) {
        struct bird_det *d = &o->det[i];
        if (d->eye_ok || d->size > 48*16) continue;
        int x = d->cx - 16*(int)BX, y = d->cy - 16*(int)BY;
        int span = b_clamp(2*d->size, 384, 1024);
        const struct qnn_model *m = (const struct qnn_model *)local_data;
        b_scale_from_then(B->then, x, y, span, B->eye_arena + m->input, 32);
        qnn_run(m, B->eye_arena, 0, m->nops);
        const uint8_t *h = B->eye_arena + m->out[0];
        int at = 0, sum = 8;
        for (int j = 0; j < 16; ++j) {
            sum += h[4*j+3];
            if (h[4*j] > h[4*at]) at = j;
        }
        if (sum < 128*16 || h[4*at] < 108) return;
        int32_t ex = x + (h[at*4+1]*4-510+(at%4*2-3)*255)*span/2040;
        int32_t ey = y + (h[at*4+2]*4-510+(at/4*2-3)*255)*span/2040;
        pupil_refine_span(&ex, &ey, b_max(128, span/6));
        if (ex < 0 || ey < 0 || ex >= 320*16 || ey >= 224*16 ||
            4*((ex-x)*(ex-x)+(ey-y)*(ey-y)) > d->size*d->size) return;
        d->ex = ex + BX*16;
        d->ey = ey + BY*16;
        d->eye_ok = 1;
        return;
    }
}
#endif
#undef RANK_TRACE
